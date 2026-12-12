"""Thread-safe application state & core orchestration for the WebView2 desktop UI."""

from __future__ import annotations

from collections import OrderedDict
import copy
from dataclasses import asdict
from io import BytesIO
from pathlib import Path
import queue
import threading
import time
from typing import Any, Callable

from PIL import Image, ImageOps

from ObyG.core.api_errors import PER_KEY_FATAL_KINDS, classify_api_error
from ObyG.core.batch_runner import OcrBatchRunner, PageResult, ProgressSnapshot, format_progress_status
from ObyG.core.config import (
    AppConfig,
    CHECKPOINTS_DIR,
    CONFIG_FILE,
    DEFAULT_MAX_RETRY_DELAY_SEC,
    DEFAULT_REQUEST_DELAY_SEC,
    MAX_LOG_LINES,
    MAX_PAGE_RETRIES,
    RuntimeBatchConfig,
    apply_config_patch,
    build_checkpoint_path,
    build_ocr_key_pool,
    clear_all_checkpoints,
    clear_checkpoint,
    find_checkpoint_by_exported_path,
    is_sfx_prompt_mode,
    list_saved_checkpoints,
    load_checkpoint,
    load_checkpoint_summary,
    load_config,
    mask_api_key,
    normalize_api_mode,
    normalize_bilingual_export_mode,
    normalize_edit_split_ratio,
    normalize_editor_font_px,
    normalize_editor_text_size,
    normalize_honorifics_mode,
    normalize_num_threads,
    normalize_ocr_api_keys,
    normalize_prompt_mode,
    normalize_theme,
    normalize_translation_mode,
    normalize_translation_view_mode,
    save_checkpoint,
    save_config,
    write_text_atomic,
)
from ObyG.core.editor_session import EditorSession
from ObyG.core.editor_state import (
    EditPageHistory,
    EditSnapshot,
    renumber_edit_items,
)
from ObyG.core.export import (
    build_default_export_path,
    derive_bilingual_export_paths,
    derive_interleaved_export_path,
    folder_export_path,
    format_chapter_export_text,
    format_chapter_interleaved_export_text,
    has_any_translation,
)
from ObyG.core.furigana import PageRuby, parse_segments, strip_ruby
from ObyG.core.gemini_client import (
    DEFAULT_FALLBACK_MODELS,
    FatalOcrError,
    ModelOption,
    _sanitize_error_message,
    build_thinking_config_kwargs,
    create_genai_client,
    fetch_available_models,
    format_friendly_api_error,
    is_fatal_api_error,
    probe_api_key,
)
from ObyG.core.image_utils import (
    OCR_TARGET_SIZE,
    build_page_checkpoint_keys,
    collect_image_files,
    common_image_root,
    enlarge_small_crop,
    prepare_cropped_image_bytes,
    prepare_image_bytes,
    render_boxes_overlay,
)
from ObyG.core.key_pool import AllKeysExhaustedError, ApiKeyPool, check_api_keys_health, promote_healthy_primary
from ObyG.core.prompts import (
    REGION_RUBY_PROMPT,
    build_multi_region_crop_prompt,
    get_ocr_prompt,
    parse_multi_region_response,
    parse_ocr_response_items,
    parse_ocr_response_texts,
)
from ObyG.core.local_ocr_pipeline import build_local_ocr_request, local_detector_supported, save_raw_response
from ObyG.core.text_boxes import refine_boxes_with_ink
from ObyG.core.translation_policy import resolve_translation_policy
from ObyG.core.translator import translate_chapter
from ObyG.core.updater import (
    UpdateCancelledError,
    UpdateError,
    UpdateManifest,
    check_for_update,
    cleanup_stale_installers,
    download_update_file,
    get_installer_download_path,
    get_local_build_identity,
    launch_windows_installer,
)
from ObyG.core.workspace_state import (
    InvalidStateTransitionError,
    JobKind,
    JobSnapshot,
    WorkspaceMachine,
    WorkspacePhase,
)

PREVIEW_CACHE_MAX = 5
THUMB_CACHE_MAX = 250
THUMB_SIZE = (140, 198)


def _box_2d_to_pixel_crop(box_2d: list[int], orig_w: int, orig_h: int) -> tuple[int, int, int, int]:
    """Convert normalized [ymin, xmin, ymax, xmax] (0..1000) into pixel (left, top, right, bottom)."""
    ymin, xmin, ymax, xmax = box_2d
    left = max(0, min(orig_w - 1, round(xmin / 1000.0 * orig_w)))
    top = max(0, min(orig_h - 1, round(ymin / 1000.0 * orig_h)))
    right = max(left + 1, min(orig_w, round(xmax / 1000.0 * orig_w)))
    bottom = max(top + 1, min(orig_h, round(ymax / 1000.0 * orig_h)))
    return (left, top, right, bottom)


class ServerAppState:
    """Thread-safe controller backing the REST + SSE API for the desktop UI."""

    def __init__(
        self,
        config_file: Path = CONFIG_FILE,
        checkpoints_dir: Path = CHECKPOINTS_DIR,
    ) -> None:
        self._lock = threading.RLock()
        self._config_file = Path(config_file)
        self._checkpoints_dir = Path(checkpoints_dir)
        self._config: AppConfig = load_config(self._config_file)

        self.model_options: dict[str, ModelOption] = {m.name: m for m in DEFAULT_FALLBACK_MODELS}
        self.image_files: list[Path] = []
        self.current_img_index: int = 0
        self.ocr_results: dict[int, list[dict[str, Any]]] = {}
        self.original_ocr_results: dict[int, list[dict[str, Any]]] = {}
        self.page_ruby: dict[int, PageRuby] = {}
        self.edit_histories: dict[int, EditPageHistory] = {}

        self.output_file: Path | None = None
        self.folder_output_path: Path | None = None
        self.saved_output_path: Path | None = None
        self.active_checkpoint_file: Path | None = None

        self._workspace = WorkspaceMachine()
        self._editor_session = EditorSession(self._workspace)
        self._job_meta = JobSnapshot(kind=JobKind.IDLE)
        self._active_key_pool: ApiKeyPool | None = None
        self.progress_ratio: float = 0.0
        self.status_text: str = "Sẵn sàng xử lý"

        self._runner: OcrBatchRunner | None = None
        self._translate_cancel_event: threading.Event | None = None
        self._translate_enter_edit: bool = False
        self._logs: list[str] = []

        self._preview_cache: OrderedDict[Path, bytes] = OrderedDict()
        self._thumb_cache: OrderedDict[tuple[Path, int, bool, tuple], bytes] = OrderedDict()

        self._sub_lock = threading.Lock()
        self._subscribers: set[queue.Queue[tuple[str, dict[str, Any]]]] = set()

        self._update_status: str = "idle"
        self._update_manifest: UpdateManifest | None = None
        self._update_error: str = ""
        self._update_downloaded: int = 0
        self._update_total: int = 0
        self._update_cancel_event: threading.Event | None = None
        self._update_thread: threading.Thread | None = None
        self._on_request_exit: Callable[[], None] | None = None

    # ------------------------------------------------------------------
    # SSE Pub/Sub & Logging
    # ------------------------------------------------------------------
    def subscribe(self) -> queue.Queue[tuple[str, dict[str, Any]]]:
        q: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=256)
        with self._sub_lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[tuple[str, dict[str, Any]]]) -> None:
        with self._sub_lock:
            self._subscribers.discard(q)

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        with self._sub_lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait((event, payload))
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait((event, payload))
                except queue.Empty:
                    pass

    def log(self, message: str, clear: bool = False) -> None:
        with self._lock:
            if clear:
                self._logs.clear()
            self._logs.append(message)
            if len(self._logs) > MAX_LOG_LINES:
                self._logs = self._logs[-MAX_LOG_LINES:]
        self.publish("log", {"message": message, "clear": clear})

    def clear_logs(self) -> None:
        with self._lock:
            self._logs.clear()
        self.publish("log", {"message": "", "clear": True})

    # ------------------------------------------------------------------
    # Legacy boolean properties (backed by WorkspaceMachine)
    # ------------------------------------------------------------------
    @property
    def is_running(self) -> bool:
        return self._workspace.is_running

    @is_running.setter
    def is_running(self, value: bool) -> None:
        self._workspace.sync_legacy_flag("is_running", value)

    @property
    def is_paused(self) -> bool:
        return self._workspace.is_paused

    @is_paused.setter
    def is_paused(self, value: bool) -> None:
        self._workspace.sync_legacy_flag("is_paused", value)

    @property
    def is_translating(self) -> bool:
        return self._workspace.is_translating

    @is_translating.setter
    def is_translating(self, value: bool) -> None:
        self._workspace.sync_legacy_flag("is_translating", value)

    @property
    def is_reocr_running(self) -> bool:
        return self._workspace.is_reocr_running

    @is_reocr_running.setter
    def is_reocr_running(self, value: bool) -> None:
        self._workspace.sync_legacy_flag("is_reocr_running", value)

    @property
    def is_edit_mode(self) -> bool:
        return self._workspace.is_edit_mode

    @is_edit_mode.setter
    def is_edit_mode(self, value: bool) -> None:
        self._workspace.sync_legacy_flag("is_edit_mode", value)

    # ------------------------------------------------------------------
    # Snapshot & Config
    # ------------------------------------------------------------------
    def has_active_job(self) -> bool:
        with self._lock:
            return self._workspace.has_active_job

    def _serialize_config(self) -> dict[str, Any]:
        cfg = self._config
        return {
            "api_key": cfg.api_key,
            "ocr_api_keys": list(cfg.ocr_api_keys),
            "api_mode": cfg.api_mode,
            "model": cfg.model,
            "thinking_level": cfg.thinking_level,
            "num_threads": cfg.num_threads,
            "prompt_mode": cfg.prompt_mode,
            "translation_mode": cfg.translation_mode,
            "honorifics_mode": cfg.translation_honorifics,
            "translation_context_enabled": bool(cfg.translation_context_enabled),
            "translation_context_text": cfg.translation_context_text,
            "translation_view_mode": cfg.translation_view_mode,
            "editor_text_size": cfg.editor_text_size,
            "editor_font_px": cfg.editor_font_px,
            "export_furigana": bool(cfg.export_furigana),
            "bilingual_export_mode": cfg.bilingual_export_mode,
            "export_jp_prefix": cfg.export_jp_prefix,
            "export_vi_prefix": cfg.export_vi_prefix,
            "export_pair_separator": cfg.export_pair_separator,
            "export_include_line_numbers": bool(cfg.export_include_line_numbers),
            "check_update": bool(cfg.check_update),
            "theme": cfg.theme,
            "edit_split_ratio": cfg.edit_split_ratio,
        }

    def _serialize_translation_policy(self) -> dict[str, bool]:
        policy = resolve_translation_policy(self._config.translation_mode, self._config.prompt_mode)
        return {"enabled": policy.enabled, "auto_after_ocr": policy.auto_after_ocr}

    def _serialize_models(self) -> list[dict[str, Any]]:
        return [
            {
                "name": m.name,
                "display_name": m.name,
                "supports_thinking": m.supports_thinking,
                "thinking_levels": ["off", "minimal", "low", "medium", "high"],
                "is_preview": "preview" in m.name.lower(),
            }
            for m in self.model_options.values()
        ]

    def _can_reopen_checkpoint(self) -> bool:
        if not self.image_files:
            return False
        cp_file = build_checkpoint_path(self._checkpoints_dir, common_image_root(self.image_files))
        summary = load_checkpoint_summary(cp_file)
        return summary is not None and summary.page_count > 0

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            pages_summary = {
                str(idx): len(items) for idx, items in self.ocr_results.items()
            }
            can_reopen = self._can_reopen_checkpoint()
            self._job_meta.kind = self._workspace.job
            self._job_meta.progress_ratio = self.progress_ratio
            key_pool_status = (
                self._active_key_pool.get_status_snapshot(self._config.model)
                if self._active_key_pool is not None
                else []
            )
            return {
                "config": self._serialize_config(),
                "models": self._serialize_models(),
                "files": [
                    {"index": i, "name": p.name, "path": str(p)}
                    for i, p in enumerate(self.image_files)
                ],
                "current_img_index": self.current_img_index,
                "phase": self._workspace.phase.value,
                "job": self._job_meta.to_dict(),
                "allowed_actions": self._workspace.allowed_actions(
                    has_ocr_results=bool(self.ocr_results),
                    can_reopen_checkpoint=can_reopen,
                ),
                "key_pool": key_pool_status,
                "is_running": self.is_running,
                "is_paused": self.is_paused,
                "is_translating": self.is_translating,
                "is_reocr_running": self.is_reocr_running,
                "is_edit_mode": self.is_edit_mode,
                "progress_ratio": self.progress_ratio,
                "status_text": self.status_text,
                "can_reopen_checkpoint": can_reopen,
                "has_any_translation": has_any_translation(self.ocr_results),
                "translation_policy": self._serialize_translation_policy(),
                "output_file": str(self.output_file) if self.output_file else "",
                "saved_output_path": str(self.saved_output_path) if self.saved_output_path else "",
                "pages_line_counts": pages_summary,
                "logs": list(self._logs),
            }

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            new_cfg = apply_config_patch(self._config, patch)
            self._config = new_cfg
            save_config(self._config_file, new_cfg)
            data = self._serialize_config()
        self.publish("config", data)
        return data

    # ------------------------------------------------------------------
    # Models & Key Health
    # ------------------------------------------------------------------
    def refresh_models(self) -> list[dict[str, Any]]:
        with self._lock:
            api_key = self._config.api_key
            api_mode = self._config.api_mode
        if not api_key:
            raise ValueError("Chưa nhập API Key.")
        opts = fetch_available_models(api_key, api_mode=api_mode)
        with self._lock:
            self.model_options = {m.name: m for m in opts}
            serialized = self._serialize_models()
        self.publish("models", {"models": serialized})
        return serialized

    def check_keys_health(self, keys: list[str] | None = None) -> dict[str, Any]:
        with self._lock:
            cfg = self._config
            target_keys = normalize_ocr_api_keys(keys if keys is not None else cfg.ocr_api_keys, cfg.api_key)
            api_mode = cfg.api_mode
        if not target_keys:
            raise ValueError("Chưa có API Key để kiểm tra.")
        results = check_api_keys_health(target_keys, lambda k: probe_api_key(k, api_mode=api_mode))
        dead_set = {r.key for r in results if not r.ok and r.kind in PER_KEY_FATAL_KINDS}
        new_keys = promote_healthy_primary(target_keys, dead_set)
        if new_keys and new_keys != target_keys:
            self.update_config({"api_key": new_keys[0], "ocr_api_keys": new_keys})
        return {
            "results": [
                {
                    "index": r.index,
                    "label": r.label,
                    "ok": r.ok,
                    "kind": r.kind,
                    "detail": r.detail,
                }
                for r in results
            ],
            "reordered_keys": new_keys,
        }

    # ------------------------------------------------------------------
    # Files, Images & Thumbnails
    # ------------------------------------------------------------------
    def load_paths(self, paths: list[str]) -> dict[str, Any]:
        extracted = collect_image_files(paths)
        if not extracted:
            raise ValueError("Không tìm thấy ảnh hợp lệ trong đường dẫn đã chọn.")
        with self._lock:
            self._workspace.on_files_loaded(True)
            self.image_files = extracted
            self.current_img_index = 0
            self.ocr_results.clear()
            self.original_ocr_results.clear()
            self.page_ruby.clear()
            self.edit_histories.clear()
            self.output_file = build_default_export_path(self.image_files)
            self.folder_output_path = folder_export_path(paths, self.image_files)
            self.saved_output_path = None
            self.active_checkpoint_file = None
            self._job_meta = JobSnapshot(kind=JobKind.IDLE)
            self.progress_ratio = 0.0
            self.status_text = "Sẵn sàng xử lý"
            self._preview_cache.clear()
            self._thumb_cache.clear()
        self.log(f"📁 Loaded {len(extracted)} files.", clear=True)
        snap = self.get_snapshot()
        self.publish("state", snap)
        return snap

    def get_image_bytes(self, index: int) -> tuple[bytes, str]:
        with self._lock:
            if not (0 <= index < len(self.image_files)):
                raise IndexError("Page index out of range")
            path = self.image_files[index]
            hit = self._preview_cache.get(path)
            if hit is not None:
                self._preview_cache.move_to_end(path)
                return hit, "image/jpeg"

        with Image.open(path) as raw:
            img = ImageOps.exif_transpose(raw).convert("RGB")
            buf = BytesIO()
            img.save(buf, format="JPEG", quality=92)
            data = buf.getvalue()

        with self._lock:
            self._preview_cache[path] = data
            self._preview_cache.move_to_end(path)
            while len(self._preview_cache) > PREVIEW_CACHE_MAX:
                self._preview_cache.popitem(last=False)
        return data, "image/jpeg"

    def get_thumbnail_bytes(self, index: int, show_overlay: bool = False) -> tuple[bytes, str]:
        with self._lock:
            if not (0 <= index < len(self.image_files)):
                raise IndexError("Page index out of range")
            path = self.image_files[index]
            items = copy.deepcopy(self.ocr_results.get(index)) if show_overlay else None
            try:
                mtime_ns = path.stat().st_mtime_ns
            except OSError:
                mtime_ns = 0
            sig = tuple(
                (it.get("id", i + 1), tuple(it["box_2d"]))
                for i, it in enumerate(items or [])
                if isinstance(it, dict) and it.get("box_2d") is not None
            )
            key = (path, mtime_ns, bool(show_overlay), sig)
            hit = self._thumb_cache.get(key)
            if hit is not None:
                self._thumb_cache.move_to_end(key)
                return hit, "image/jpeg"

        with Image.open(path) as raw:
            raw.draft("RGB", (THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2))
            thumb = ImageOps.exif_transpose(raw).convert("RGB")
        thumb.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
        if show_overlay and items:
            thumb = render_boxes_overlay(thumb, items)
        buf = BytesIO()
        thumb.save(buf, format="JPEG", quality=85)
        data = buf.getvalue()

        with self._lock:
            self._thumb_cache[key] = data
            self._thumb_cache.move_to_end(key)
            while len(self._thumb_cache) > THUMB_CACHE_MAX:
                self._thumb_cache.popitem(last=False)
        return data, "image/jpeg"

    # ------------------------------------------------------------------
    # OCR Helpers & Batch Runner
    # ------------------------------------------------------------------
    def _build_runtime_config(
        self,
        model_override: str | None = None,
        thinking_override: str | None = None,
    ) -> RuntimeBatchConfig:
        cfg = self._config
        model_name = model_override or cfg.model
        opt = self.model_options.get(model_name)
        supports_thinking = opt.supports_thinking if opt else True
        thinking = thinking_override or cfg.thinking_level
        return RuntimeBatchConfig(
            api_key=cfg.api_key,
            ocr_api_keys=tuple(cfg.ocr_api_keys),
            api_mode=cfg.api_mode,
            model=model_name,
            thinking_level=thinking,
            supports_thinking=supports_thinking,
            num_threads=cfg.num_threads,
            prompt_mode=cfg.prompt_mode,
        )

    def _build_edit_items_from_parsed(self, parsed_items: list[dict], image_path: Path | None = None) -> list[dict]:
        if image_path is not None and parsed_items:
            parsed_items = refine_boxes_with_ink(image_path, parsed_items)
        out: list[dict] = []
        for idx, item in enumerate(parsed_items, start=1):
            entry: dict[str, Any] = {"id": idx, "text": str(item.get("text", ""))}
            if item.get("box_2d") is not None:
                entry["box_2d"] = list(item["box_2d"])
            out.append(entry)
        return out

    def _call_gemini(self, client: Any, cfg: RuntimeBatchConfig, contents: Any, schema: Any) -> str:
        from google.genai import types
        from ObyG.core.prompts import SAFETY_SETTINGS

        config_kwargs: dict[str, Any] = {
            "temperature": 0.0,
            "response_mime_type": "application/json",
            "response_schema": schema,
            "safety_settings": SAFETY_SETTINGS,
        }
        thinking_kwargs = build_thinking_config_kwargs(cfg.thinking_level, cfg.supports_thinking)
        if thinking_kwargs:
            config_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)
        try:
            response = client.models.generate_content(
                model=cfg.model,
                contents=contents,
                config=types.GenerateContentConfig(**config_kwargs),
            )
        except Exception as exc:
            if is_fatal_api_error(exc):
                raise FatalOcrError(_sanitize_error_message(exc, cfg.api_key)) from exc
            raise
        raw_text = getattr(response, "text", None) or ""
        if not raw_text.strip():
            raise ValueError("Empty response from Gemini")
        return raw_text

    def _prepare_page_request(self, image_path: Path, cfg: RuntimeBatchConfig):
        from google.genai import types
        from ObyG.core.prompts import OcrBoxItem

        if local_detector_supported(cfg.prompt_mode):
            request = build_local_ocr_request(
                image_path,
                OCR_TARGET_SIZE,
                furigana=True,
                include_sfx=is_sfx_prompt_mode(cfg.prompt_mode),
            )
            if request is not None:
                def _parse_local(text: str):
                    save_raw_response(self._checkpoints_dir.parent / "debug", image_path, text)
                    items, has_invalid = request.parse(text)
                    return self._build_edit_items_from_parsed(items), has_invalid

                return request.contents, request.schema, _parse_local

        img_bytes, mime_type = prepare_image_bytes(image_path, OCR_TARGET_SIZE)
        image_part = types.Part.from_bytes(data=img_bytes, mime_type=mime_type)

        def _parse_plain(text: str):
            items, has_invalid = parse_ocr_response_items(text)
            return self._build_edit_items_from_parsed(items, image_path), has_invalid

        plain_prompt = get_ocr_prompt(cfg.prompt_mode, is_region=False)
        if local_detector_supported(cfg.prompt_mode):
            plain_prompt += REGION_RUBY_PROMPT
        return [image_part, plain_prompt], list[OcrBoxItem], _parse_plain

    def _ocr_single_page(self, image_path: Path, cfg: RuntimeBatchConfig) -> list[dict[str, Any]]:
        from google import genai

        contents, schema, parse = self._prepare_page_request(image_path, cfg)
        client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)
        try:
            items: list[dict] = []
            for box_attempt in range(2):
                raw_text = self._call_gemini(client, cfg, contents, schema)
                items, has_invalid = parse(raw_text)
                if not items or not has_invalid:
                    break
                if box_attempt == 0:
                    self.log(f"⚠️ {image_path.name}: Thiếu box_2d hợp lệ, thử OCR lại 1 lần...")
            return items
        finally:
            if hasattr(client, "close"):
                try:
                    client.close()
                except Exception:
                    pass

    def _take_furigana(self, page_index: int, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ruby = PageRuby()
        cleaned = ruby.take(items)
        self.page_ruby[page_index] = ruby
        return cleaned

    def _with_furigana(self, page_index: int, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ruby = self.page_ruby.get(page_index)
        return ruby.restore(items) if ruby is not None else items

    def _attach_ruby_field(self, page_index: int, plain_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        plain_copy = [
            {**it, "text": strip_ruby(str(it.get("text", "")))}
            for it in copy.deepcopy(plain_items)
        ]
        annotated = self._with_furigana(page_index, copy.deepcopy(plain_copy))
        out: list[dict[str, Any]] = []
        for plain_it, ann_it in zip(plain_copy, annotated):
            entry = dict(plain_it)
            entry["ruby_text"] = str(ann_it.get("text", plain_it["text"]))
            out.append(entry)
        return out

    def _persist_checkpoint(self) -> None:
        with self._lock:
            if not self.image_files:
                return
            cp_file = self.active_checkpoint_file or build_checkpoint_path(
                self._checkpoints_dir, common_image_root(self.image_files)
            )
            self.active_checkpoint_file = cp_file
            page_keys = build_page_checkpoint_keys(self.image_files)
            pages_payload: dict[str, list[dict[str, Any]]] = {}
            for idx in sorted(self.ocr_results.keys()):
                if 0 <= idx < len(page_keys):
                    pages_payload[page_keys[idx]] = self._with_furigana(
                        idx, copy.deepcopy(self.ocr_results[idx])
                    )
            source_dir = str(common_image_root(self.image_files))
            chapter_name = common_image_root(self.image_files).name
            exported = [str(self.saved_output_path)] if self.saved_output_path else None
        save_checkpoint(
            cp_file,
            pages_payload,
            source_dir=source_dir,
            chapter_name=chapter_name,
            exported_paths=exported,
        )

    def start_batch_ocr(self) -> dict[str, Any]:
        with self._lock:
            if not self.image_files:
                raise ValueError("Chưa chọn ảnh để OCR.")
            cfg = self._build_runtime_config()
            if not cfg.api_key and not cfg.ocr_api_keys:
                raise ValueError("Chưa nhập API Key.")
            self._workspace.start_ocr()
            key_pool = ApiKeyPool(build_ocr_key_pool(self._config.api_key, self._config.ocr_api_keys))
            self._active_key_pool = key_pool
            files = list(self.image_files)
            cp_file = build_checkpoint_path(self._checkpoints_dir, common_image_root(files))
            clear_checkpoint(cp_file)
            self.active_checkpoint_file = cp_file
            self.ocr_results.clear()
            self.original_ocr_results.clear()
            self.page_ruby.clear()
            self.edit_histories.clear()
            if self._workspace.phase == WorkspacePhase.EDITING:
                self._workspace.phase = WorkspacePhase.READY
            self.progress_ratio = 0.0
            self._job_meta = JobSnapshot(kind=JobKind.OCR_RUNNING, progress_ratio=0.0, total=len(files))
            self.status_text = f"Đang khởi tạo {len(files)} trang..."

        self.publish("state", self.get_snapshot())

        def _on_progress(snap: ProgressSnapshot) -> None:
            ratio = (snap.completed_total / snap.total) if snap.total > 0 else 1.0
            status = format_progress_status(snap.completed_total, snap.total, snap.active_threads, snap.eta_sec)
            with self._lock:
                self.progress_ratio = ratio
                self.status_text = status
                self._job_meta = JobSnapshot(
                    kind=self._workspace.job,
                    progress_ratio=ratio,
                    completed=snap.completed_total,
                    total=snap.total,
                    active_threads=snap.active_threads,
                    eta_sec=snap.eta_sec,
                )
                pool_snap = (
                    self._active_key_pool.get_status_snapshot(self._config.model)
                    if self._active_key_pool is not None
                    else []
                )
                job_dict = self._job_meta.to_dict()
            self.publish("progress", {
                "ratio": ratio,
                "completed": snap.completed_total,
                "total": snap.total,
                "active": snap.active_threads,
                "eta_sec": snap.eta_sec,
                "status_text": status,
                "job": job_dict,
                "key_pool": pool_snap,
            })

        def _on_page_started(task) -> None:
            with self._lock:
                if not self.is_paused and self.is_running:
                    self.current_img_index = task.page_index
            self.publish("page_started", {"index": task.page_index})

        def _on_page_completed(res: PageResult) -> None:
            if res.items is not None:
                items = copy.deepcopy(res.items)
                with self._lock:
                    self.ocr_results[res.page_index] = items
                    self.original_ocr_results[res.page_index] = copy.deepcopy(items)
                    self._workspace.has_ocr_results = True
                self.publish("page_updated", {"index": res.page_index, "line_count": len(items)})

        def _on_complete(results: dict[int, PageResult]) -> None:
            should_auto_translate = False
            with self._lock:
                self._runner = None
                self._active_key_pool = None
                for idx, res in results.items():
                    if res.items is not None:
                        cleaned = self._take_furigana(idx, copy.deepcopy(res.items))
                        self.ocr_results[idx] = cleaned
                        self.original_ocr_results[idx] = copy.deepcopy(cleaned)
                self._workspace.has_ocr_results = bool(self.ocr_results)
                self.progress_ratio = 1.0
                self._job_meta = JobSnapshot(
                    kind=JobKind.IDLE,
                    progress_ratio=1.0,
                    completed=len(self.ocr_results),
                    total=len(self.image_files),
                )
                self.status_text = f"Hoàn tất OCR ({len(self.ocr_results)}/{len(self.image_files)} trang)"
                has_jp_text = any(
                    str(it.get("text", "")).strip()
                    for items in self.ocr_results.values()
                    for it in items
                )
                should_auto_translate = resolve_translation_policy(
                    self._config.translation_mode, self._config.prompt_mode, has_jp_text
                ).auto_after_ocr
                self._workspace.finish_ocr(enter_edit=not should_auto_translate)
                if not should_auto_translate and self.image_files:
                    self.current_img_index = 0
                    self._ensure_page_history(0)
            self._persist_checkpoint()
            if should_auto_translate:
                self.start_translation(scope="chapter", enter_edit_after=True)
                self.publish("job_done", {"kind": "ocr_to_translate", "snapshot": self.get_snapshot()})
            else:
                self.publish("job_done", {"kind": "ocr", "snapshot": self.get_snapshot()})

        def _on_fatal(exc: Exception) -> None:
            self.log(f"❌ Lỗi nghiêm trọng: {exc}")
            with self._lock:
                self._workspace.finish_ocr(enter_edit=False)
                self._runner = None
                self._active_key_pool = None
                self._job_meta = JobSnapshot(
                    kind=JobKind.IDLE,
                    error_code="OCR_FATAL",
                    error_message=str(exc),
                )
                self.status_text = f"Dừng do lỗi: {exc}"
            self.publish("job_done", {"kind": "ocr_error", "error": str(exc), "snapshot": self.get_snapshot()})

        runner = OcrBatchRunner(
            image_files=files,
            initial_config=cfg,
            ocr_page_fn=self._ocr_single_page,
            on_log=self.log,
            on_progress_snapshot=_on_progress,
            on_page_started=_on_page_started,
            on_page_completed=_on_page_completed,
            on_complete=_on_complete,
            on_fatal_error=_on_fatal,
            checkpoint_file=cp_file,
            clear_on_complete=False,
            page_keys=build_page_checkpoint_keys(files),
            key_pool=key_pool,
        )
        with self._lock:
            self._runner = runner
        runner.start()
        return {"started": True}

    def pause_ocr(self) -> dict[str, Any]:
        with self._lock:
            runner = self._runner
            changed = self._workspace.pause_ocr()
            if not changed:
                return {"paused": True}
            self.status_text = "Đang tạm dừng..."
        if runner is not None:
            runner.pause()
        self.publish("state", self.get_snapshot())
        return {"paused": True}

    def resume_ocr(self) -> dict[str, Any]:
        with self._lock:
            runner = self._runner
            changed = self._workspace.resume_ocr()
            if not changed:
                return {"resumed": True}
            cfg = self._build_runtime_config()
            self.status_text = "Đang tiếp tục OCR..."
        if runner is not None:
            runner.resume(cfg)
        self.publish("state", self.get_snapshot())
        return {"resumed": True}

    def cancel_ocr(self) -> dict[str, Any]:
        with self._lock:
            runner = self._runner
            changed = self._workspace.request_stop_ocr()
            if not changed and runner is None:
                return {"cancelled": False}
            self._runner = None
            self._active_key_pool = None
            self._workspace.finish_ocr(enter_edit=False)
            self._job_meta = JobSnapshot(kind=JobKind.IDLE)
            self.status_text = "Đã hủy tác vụ OCR"
        if runner is not None:
            try:
                runner.stop()
            except Exception:
                pass
        self.publish("state", self.get_snapshot())
        return {"cancelled": True}

    # ------------------------------------------------------------------
    # Edit Mode, Undo/Redo, Re-OCR & Translation
    # ------------------------------------------------------------------
    def _ensure_page_history(self, index: int) -> EditPageHistory:
        hist = self.edit_histories.get(index)
        if hist is None:
            hist = EditPageHistory()
            items = copy.deepcopy(self.ocr_results.get(index, []))
            hist.reset(EditSnapshot.from_items(items, selected_row=0 if items else -1, cursor_pos=0))
            self.edit_histories[index] = hist
        return hist

    def enter_edit_mode(self, index: int | None = None) -> dict[str, Any]:
        with self._lock:
            if not self.image_files:
                raise ValueError("Chưa có ảnh để chỉnh sửa.")
            policy = resolve_translation_policy(self._config.translation_mode, self._config.prompt_mode)
            self._editor_session.current_page = self.current_img_index
            self._editor_session.histories = self.edit_histories
            self.current_img_index = self._editor_session.enter(
                self.ocr_results,
                len(self.image_files),
                index=index,
                translation_enabled=policy.enabled,
            )
            self.saved_output_path = None
        snap = self.get_snapshot()
        self.publish("state", snap)
        return snap

    def exit_edit_mode(self) -> dict[str, Any]:
        with self._lock:
            self._editor_session.exit(clear_histories=False)
            self.saved_output_path = None
        self._persist_checkpoint()
        snap = self.get_snapshot()
        self.publish("state", snap)
        return snap

    def get_edit_page(self, index: int) -> dict[str, Any]:
        with self._lock:
            if not (0 <= index < len(self.image_files)):
                raise IndexError("Page index out of range")
            self.current_img_index = index
            items = self._attach_ruby_field(index, self.ocr_results.get(index, []))
            hist = self._ensure_page_history(index)
            return {
                "index": index,
                "items": items,
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def update_edit_page(
        self,
        index: int,
        items: list[dict[str, Any]],
        record_history: bool = True,
        selected_row: int = 0,
        cursor_pos: int = 0,
    ) -> dict[str, Any]:
        with self._lock:
            if not (0 <= index < len(self.image_files)):
                raise IndexError("Page index out of range")
            plain_in = [{**it, "text": strip_ruby(str(it.get("text", "")))} for it in items]
            cleaned = renumber_edit_items(plain_in)
            self.ocr_results[index] = cleaned
            hist = self._ensure_page_history(index)
            if record_history:
                hist.push(EditSnapshot.from_items(cleaned, selected_row=selected_row, cursor_pos=cursor_pos))
            res = {
                "index": index,
                "items": self._attach_ruby_field(index, cleaned),
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }
        self.publish("page_updated", {"index": index, "line_count": len(cleaned)})
        return res

    def undo_page(self, index: int) -> dict[str, Any]:
        with self._lock:
            hist = self._ensure_page_history(index)
            snap = hist.undo()
            if snap is not None:
                items = snap.to_items()
                self.ocr_results[index] = items
            else:
                items = copy.deepcopy(self.ocr_results.get(index, []))
            return {
                "index": index,
                "items": self._attach_ruby_field(index, items),
                "selected_row": snap.selected_row if snap else 0,
                "cursor_pos": snap.cursor_pos if snap else 0,
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def redo_page(self, index: int) -> dict[str, Any]:
        with self._lock:
            hist = self._ensure_page_history(index)
            snap = hist.redo()
            if snap is not None:
                items = snap.to_items()
                self.ocr_results[index] = items
            else:
                items = copy.deepcopy(self.ocr_results.get(index, []))
            return {
                "index": index,
                "items": self._attach_ruby_field(index, items),
                "selected_row": snap.selected_row if snap else 0,
                "cursor_pos": snap.cursor_pos if snap else 0,
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def reset_page(self, index: int) -> dict[str, Any]:
        with self._lock:
            orig = copy.deepcopy(self.original_ocr_results.get(index, []))
            self.ocr_results[index] = orig
            hist = self._ensure_page_history(index)
            hist.push(EditSnapshot.from_items(orig, selected_row=0 if orig else -1, cursor_pos=0))
            return {
                "index": index,
                "items": self._attach_ruby_field(index, orig),
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def reocr_page(
        self,
        index: int,
        regions: list[list[int]] | None = None,
        model: str | None = None,
        thinking: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if not (0 <= index < len(self.image_files)):
                raise IndexError("Page index out of range")
            cfg = self._build_runtime_config(model_override=model, thinking_override=thinking)
            if not cfg.api_key:
                raise ValueError("Chưa nhập API Key.")
            self._workspace.start_reocr()
            self._job_meta = JobSnapshot(kind=JobKind.REOCR_PAGE, target_page=index)
            img_path = self.image_files[index]
        self.publish("state", self.get_snapshot())

        try:
            if regions:
                from PIL import Image, ImageOps
                from google import genai
                from google.genai import types
                from ObyG.core.prompts import MultiRegionCropEntry

                with Image.open(img_path) as raw_img:
                    orig_w, orig_h = ImageOps.exif_transpose(raw_img).size

                region_prompt = get_ocr_prompt(cfg.prompt_mode, is_region=True)
                client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)
                new_items: list[dict[str, Any]] = []
                try:
                    if len(regions) > 1:
                        batch_contents: list[Any] = []
                        parts: list[Any] = []
                        for i, box in enumerate(regions, start=1):
                            pixel_box = _box_2d_to_pixel_crop(box, orig_w, orig_h)
                            raw_b, mime = prepare_cropped_image_bytes(img_path, pixel_box)
                            part = types.Part.from_bytes(data=enlarge_small_crop(raw_b), mime_type=mime)
                            parts.append(part)
                            batch_contents.extend([f"REGION {i}:", part])
                        batch_contents.append(build_multi_region_crop_prompt(region_prompt, len(regions)))
                        raw_txt = self._call_gemini(client, cfg, batch_contents, list[MultiRegionCropEntry])
                        parsed = parse_multi_region_response(raw_txt, len(regions))
                        for idx_b, box in enumerate(regions):
                            texts = parsed.get(idx_b)
                            if texts is None:
                                r_txt = self._call_gemini(client, cfg, [parts[idx_b], region_prompt], list[str])
                                texts = parse_ocr_response_texts(r_txt)
                            for t in texts:
                                new_items.append({"text": t, "box_2d": list(box)})
                    else:
                        box = regions[0]
                        pixel_box = _box_2d_to_pixel_crop(box, orig_w, orig_h)
                        raw_b, mime = prepare_cropped_image_bytes(img_path, pixel_box)
                        part = types.Part.from_bytes(data=enlarge_small_crop(raw_b), mime_type=mime)
                        r_txt = self._call_gemini(client, cfg, [part, region_prompt], list[str])
                        for t in parse_ocr_response_texts(r_txt):
                            new_items.append({"text": t, "box_2d": list(box)})
                finally:
                    if hasattr(client, "close"):
                        client.close()

                with self._lock:
                    existing = list(self.ocr_results.get(index, []))
                    ruby_obj = self.page_ruby.get(index)
                    if ruby_obj is None:
                        ruby_obj = PageRuby()
                        self.page_ruby[index] = ruby_obj
                    plain_new = ruby_obj.take(new_items)
                    merged = renumber_edit_items(existing + plain_new)
                    self.ocr_results[index] = merged
                    hist = self._ensure_page_history(index)
                    hist.push(EditSnapshot.from_items(merged, selected_row=max(0, len(merged) - 1), cursor_pos=0))
                    res_items = self._attach_ruby_field(index, merged)
            else:
                full_items = self._ocr_single_page(img_path, cfg)
                with self._lock:
                    cleaned = self._take_furigana(index, copy.deepcopy(full_items))
                    self.ocr_results[index] = cleaned
                    self.original_ocr_results[index] = copy.deepcopy(cleaned)
                    hist = self._ensure_page_history(index)
                    hist.push(EditSnapshot.from_items(cleaned, selected_row=0 if cleaned else -1, cursor_pos=0))
                    res_items = self._attach_ruby_field(index, cleaned)
        finally:
            with self._lock:
                self._workspace.finish_reocr()
                self._workspace.has_ocr_results = bool(self.ocr_results)
                self._job_meta = JobSnapshot(kind=JobKind.IDLE)
            self._persist_checkpoint()
            self.publish("state", self.get_snapshot())

        return {"index": index, "items": res_items}

    def start_translation(
        self,
        scope: str = "chapter",
        page_index: int | None = None,
        context_text: str | None = None,
        honorifics_mode: str | None = None,
        model: str | None = None,
        thinking: str | None = None,
        enter_edit_after: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if not self.ocr_results:
                raise ValueError("Chưa có dữ liệu OCR để dịch.")
            cfg = self._build_runtime_config(model_override=model, thinking_override=thinking)
            if not cfg.api_key:
                raise ValueError("Chưa nhập API Key.")
            self._workspace.start_translation()
            key_pool = ApiKeyPool(build_ocr_key_pool(self._config.api_key, self._config.ocr_api_keys))
            self._active_key_pool = key_pool
            hon = normalize_honorifics_mode(honorifics_mode or self._config.translation_honorifics)
            if context_text is None:
                context_text = (
                    self._config.translation_context_text.strip()
                    if self._config.translation_context_enabled
                    else ""
                )
            target_pages = [page_index] if scope == "page" and page_index is not None else sorted(self.ocr_results.keys())
            snapshot_results = {
                p: self._with_furigana(p, copy.deepcopy(self.ocr_results[p]))
                for p in target_pages
                if p in self.ocr_results
            }
            cancel_ev = threading.Event()
            self._translate_cancel_event = cancel_ev
            self._translate_enter_edit = enter_edit_after
            self._job_meta = JobSnapshot(
                kind=JobKind.TRANSLATING,
                target_page=page_index if scope == "page" else None,
            )
            self.status_text = "Đang dịch..."
        self.publish("state", self.get_snapshot())

        def _worker() -> None:
            from google import genai

            client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)
            try:
                res = translate_chapter(
                    client=client,
                    model=cfg.model,
                    thinking_level=cfg.thinking_level,
                    supports_thinking=cfg.supports_thinking,
                    ocr_results=snapshot_results,
                    target_pages=target_pages,
                    cancel_event=cancel_ev,
                    api_key=cfg.api_key,
                    honorifics_mode=hon,
                    custom_context=context_text,
                    key_pool=key_pool,
                    client_factory=lambda k: create_genai_client(k, api_mode=cfg.api_mode, genai_module=genai),
                    on_status=lambda s: self.publish("progress", {"status_text": s}),
                    on_log=self.log,
                )
                with self._lock:
                    # A cancelled run is detached (cancel_translation cleared the owner
                    # event): drop its results instead of overwriting the user's data.
                    if self._translate_cancel_event is cancel_ev:
                        for p, vi_lines in res.translations.items():
                            cur = self.ocr_results.get(p, [])
                            for i, vi in enumerate(vi_lines):
                                if i < len(cur):
                                    cur[i]["vi_text"] = vi
                            self.edit_histories.pop(p, None)
                        self.status_text = f"Đã dịch xong ({len(res.completed_pages)} trang)"
            except Exception as exc:
                self.log(f"❌ Lỗi dịch: {exc}")
                with self._lock:
                    if self._translate_cancel_event is cancel_ev:
                        self.status_text = f"Lỗi dịch: {exc}"
            finally:
                if hasattr(client, "close"):
                    try:
                        client.close()
                    except Exception:
                        pass
                with self._lock:
                    owner = self._translate_cancel_event is cancel_ev
                    if owner:
                        self._workspace.finish_translation(enter_edit=enter_edit_after)
                        if enter_edit_after and self.image_files:
                            self.current_img_index = 0
                            self._ensure_page_history(0)
                        self._active_key_pool = None
                        self._translate_cancel_event = None
                        self._job_meta = JobSnapshot(kind=JobKind.IDLE)
                if owner:
                    self._persist_checkpoint()
                    self.publish("job_done", {"kind": "translate", "snapshot": self.get_snapshot()})

        threading.Thread(target=_worker, daemon=True).start()
        return {"started": True}

    def cancel_translation(self) -> dict[str, Any]:
        """Cancel the running translation immediately.

        The worker thread cannot interrupt an in-flight API call, so the run is
        detached: state returns to idle now, and whatever the call returns later is
        discarded by the worker (it no longer owns ``_translate_cancel_event``).
        """
        with self._lock:
            changed = self._workspace.request_cancel_translation()
            ev = self._translate_cancel_event
            if changed:
                self._translate_cancel_event = None
                enter_edit = bool(getattr(self, "_translate_enter_edit", False))
                self._workspace.finish_translation(enter_edit=enter_edit)
                if enter_edit and self.image_files:
                    self.current_img_index = 0
                    self._ensure_page_history(0)
                self._active_key_pool = None
                self._job_meta = JobSnapshot(kind=JobKind.IDLE)
                self.status_text = "Đã hủy dịch"
        if ev is not None:
            ev.set()
        if changed:
            self._persist_checkpoint()
            self.publish("job_done", {"kind": "translate_cancelled", "snapshot": self.get_snapshot()})
        return {"cancelling": bool(changed)}

    # ------------------------------------------------------------------
    # Export & Checkpoints
    # ------------------------------------------------------------------
    def _export_to_path(self, dest: Path) -> list[str]:
        with self._lock:
            files = list(self.image_files)
            export_furi = bool(self._config.export_furigana)
            bilingual_mode = normalize_bilingual_export_mode(self._config.bilingual_export_mode)
            jp_prefix = self._config.export_jp_prefix
            vi_prefix = self._config.export_vi_prefix
            pair_sep = self._config.export_pair_separator
            include_nums = bool(self._config.export_include_line_numbers)
            results = {
                idx: (
                    self._with_furigana(idx, copy.deepcopy(items))
                    if export_furi
                    else copy.deepcopy(items)
                )
                for idx, items in self.ocr_results.items()
            }
        has_trans = has_any_translation(results)
        jp_text = format_chapter_export_text(files, results, field="text")
        written: list[str] = []
        if has_trans:
            if bilingual_mode in ("separate", "all"):
                jp_path, vi_path = derive_bilingual_export_paths(dest)
                vi_text = format_chapter_export_text(files, results, field="vi_text")
                write_text_atomic(jp_path, jp_text)
                write_text_atomic(vi_path, vi_text)
                written.extend([str(jp_path), str(vi_path)])
            if bilingual_mode in ("interleaved", "all"):
                bi_path = derive_interleaved_export_path(dest)
                bi_text = format_chapter_interleaved_export_text(
                    files,
                    results,
                    jp_prefix=jp_prefix,
                    vi_prefix=vi_prefix,
                    pair_separator=pair_sep,
                    include_line_numbers=include_nums,
                )
                write_text_atomic(bi_path, bi_text)
                written.append(str(bi_path))
        else:
            write_text_atomic(dest, jp_text)
            written = [str(dest)]
        with self._lock:
            self.saved_output_path = Path(written[0])
        self._persist_checkpoint()
        return written

    def save_draft_export(self) -> dict[str, Any]:
        self._persist_checkpoint()
        dest = self.saved_output_path or self.folder_output_path or self.output_file
        if dest is None:
            raise ValueError("Chưa có đường dẫn xuất file.")
        written = self._export_to_path(dest)
        self.log(f"💾 Đã lưu nháp: {', '.join(Path(p).name for p in written)}")
        return {"paths": written}

    def export_chapter(self, dest_path: str | None = None) -> dict[str, Any]:
        dest = Path(dest_path) if dest_path else (self.saved_output_path or self.folder_output_path or self.output_file)
        if dest is None:
            raise ValueError("Chưa có đường dẫn xuất file.")
        written = self._export_to_path(dest)
        self.log(f"✅ Đã xuất file: {', '.join(Path(p).name for p in written)}")
        return {"paths": written}

    def list_checkpoints(self) -> list[dict[str, Any]]:
        return [
            {
                "checkpoint_file": str(s.checkpoint_file),
                "chapter_name": s.chapter_name,
                "source_dir": s.source_dir,
                "page_count": s.page_count,
                "updated_at": s.updated_at,
                "has_translation": s.has_translation,
                "exported_paths": list(s.exported_paths),
            }
            for s in list_saved_checkpoints(self._checkpoints_dir)
        ]

    def open_checkpoint(self, checkpoint_path: str) -> dict[str, Any]:
        cp_file = Path(checkpoint_path)
        cp = load_checkpoint(cp_file)
        if not cp.pages:
            raise ValueError("Checkpoint rỗng hoặc không hợp lệ.")
        if not cp.source_dir or not Path(cp.source_dir).exists():
            raise ValueError("Thư mục ảnh gốc của checkpoint không còn tồn tại.")
        files = collect_image_files([cp.source_dir])
        if not files:
            raise ValueError("Không tìm thấy ảnh trong thư mục gốc của checkpoint.")
        page_keys = build_page_checkpoint_keys(files)
        with self._lock:
            self._workspace.open_checkpoint()
            self.image_files = files
            self.current_img_index = 0
            self.ocr_results.clear()
            self.original_ocr_results.clear()
            self.page_ruby.clear()
            self.edit_histories.clear()
            self._preview_cache.clear()
            self._thumb_cache.clear()
            self.active_checkpoint_file = cp_file
            self.output_file = build_default_export_path(files)
            self.folder_output_path = folder_export_path([cp.source_dir], files)
            self.saved_output_path = Path(cp.exported_paths[0]) if cp.exported_paths else None
            for idx, key in enumerate(page_keys):
                raw_items = cp.pages.get(key) or cp.pages.get(files[idx].name)
                if raw_items is not None:
                    cleaned = self._take_furigana(idx, copy.deepcopy(raw_items))
                    self.ocr_results[idx] = cleaned
                    self.original_ocr_results[idx] = copy.deepcopy(cleaned)
            self._workspace.has_ocr_results = bool(self.ocr_results)
            self._job_meta = JobSnapshot(kind=JobKind.IDLE)
            self.status_text = f"Đã mở lại Edit Mode ({len(self.ocr_results)} trang)"
        snap = self.get_snapshot()
        self.publish("state", snap)
        return snap

    def reopen_exported_txt(self, txt_path: str) -> dict[str, Any]:
        cp_file = find_checkpoint_by_exported_path(self._checkpoints_dir, txt_path)
        if cp_file is None or not cp_file.exists():
            raise ValueError(
                "Không tìm thấy checkpoint local tương ứng với file .txt này. "
                "Hãy chọn lại thư mục ảnh gốc hoặc mở từ danh sách chương đã lưu."
            )
        return self.open_checkpoint(str(cp_file))

    def delete_checkpoint(self, checkpoint_path: str) -> bool:
        return clear_checkpoint(Path(checkpoint_path))

    def clear_all_checkpoints(self) -> int:
        return clear_all_checkpoints(self._checkpoints_dir)

    def shutdown(self) -> None:
        self.cancel_ocr()
        self.cancel_translation()
        self.cancel_update_download()

    # ------------------------------------------------------------------
    # Auto-Update
    # ------------------------------------------------------------------
    def set_exit_handler(self, fn: Callable[[], None] | None) -> None:
        with self._lock:
            self._on_request_exit = fn

    def get_update_state(self) -> dict[str, Any]:
        with self._lock:
            local = get_local_build_identity()
            manifest_dict = asdict(self._update_manifest) if self._update_manifest is not None else None
            total = self._update_total
            downloaded = self._update_downloaded
            ratio = (downloaded / total) if total > 0 else 0.0
            return {
                "status": self._update_status,
                "local_build": asdict(local),
                "remote_manifest": manifest_dict,
                "error": self._update_error,
                "downloaded_bytes": downloaded,
                "total_bytes": total,
                "progress_ratio": min(1.0, max(0.0, ratio)),
            }

    def _publish_update_state(self) -> dict[str, Any]:
        snap = self.get_update_state()
        self.publish("update_state", snap)
        return snap

    def check_update(self, manual: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._update_status in ("downloading", "installing"):
                return self.get_update_state()
            self._update_status = "checking"
            self._update_error = ""
            self._update_downloaded = 0
            self._update_total = 0
        self._publish_update_state()

        try:
            cleanup_stale_installers()
        except Exception:
            pass

        result = check_for_update()
        with self._lock:
            self._update_status = str(result.status)
            self._update_manifest = result.remote_manifest
            self._update_error = result.error_message or ""
        return self._publish_update_state()

    def start_update_download(self) -> dict[str, Any]:
        with self._lock:
            if self.has_active_job():
                raise InvalidStateTransitionError(
                    "Đang có tác vụ OCR hoặc dịch đang chạy. Vui lòng chờ hoàn tất hoặc hủy trước khi cập nhật.",
                    action="install_update",
                    phase=self._workspace.phase,
                    job=self._workspace.job,
                    allowed_actions=self._workspace.allowed_actions(),
                )
            if self._update_status in ("downloading", "installing"):
                return self.get_update_state()
            if self._update_manifest is None or self._update_status != "update_available":
                raise ValueError("Hiện chưa có bản cập nhật khả dụng.")
            manifest = self._update_manifest
            cancel_ev = threading.Event()
            self._update_cancel_event = cancel_ev
            self._update_status = "downloading"
            self._update_error = ""
            self._update_downloaded = 0
            self._update_total = 0

        snap = self._publish_update_state()
        t = threading.Thread(
            target=self._run_update_download,
            args=(manifest, cancel_ev),
            daemon=True,
            name="ObyG-UpdateDownload",
        )
        with self._lock:
            self._update_thread = t
        t.start()
        return snap

    def _run_update_download(self, manifest: UpdateManifest, cancel_ev: threading.Event) -> None:
        last_emit = 0.0

        def _on_progress(downloaded: int, total: int) -> None:
            nonlocal last_emit
            now = time.monotonic()
            with self._lock:
                self._update_downloaded = downloaded
                self._update_total = total
            if now - last_emit >= 0.1 or (total > 0 and downloaded >= total):
                last_emit = now
                self._publish_update_state()

        try:
            dest = get_installer_download_path(manifest)
            download_update_file(
                manifest.download_url,
                dest,
                expected_sha256=manifest.sha256,
                on_progress=_on_progress,
                cancel_event=cancel_ev,
            )
            launch_windows_installer(
                dest,
                silent=True,
                expected_sha256=manifest.sha256,
            )
            with self._lock:
                self._update_status = "installing"
                exit_fn = self._on_request_exit
            self._publish_update_state()
            if exit_fn is not None:
                timer = threading.Timer(0.4, exit_fn)
                timer.daemon = True
                timer.start()
        except UpdateCancelledError:
            with self._lock:
                self._update_status = "update_available"
                self._update_error = ""
                self._update_downloaded = 0
                self._update_total = 0
            self._publish_update_state()
        except UpdateError as exc:
            with self._lock:
                self._update_status = "error"
                self._update_error = str(exc)
            self._publish_update_state()
        except Exception as exc:
            with self._lock:
                self._update_status = "error"
                self._update_error = f"Lỗi khi cập nhật: {exc}"
            self._publish_update_state()

    def cancel_update_download(self) -> dict[str, Any]:
        with self._lock:
            if self._update_cancel_event is not None:
                self._update_cancel_event.set()
        return self.get_update_state()
