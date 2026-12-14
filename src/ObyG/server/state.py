"""Thread-safe application state facade for the WebView2 desktop UI."""

from __future__ import annotations

from pathlib import Path
import queue
import threading
from typing import Any, Callable

from ObyG.editor.export import (
    build_default_export_path,
    folder_export_path,
    has_any_translation,
)
from ObyG.editor.session import EditorSession
from ObyG.editor.state import EditPageHistory
from ObyG.infra.api_errors import PER_KEY_FATAL_KINDS
from ObyG.infra.gemini_client import (
    DEFAULT_FALLBACK_MODELS,
    ModelOption,
    fetch_available_models,
    probe_api_key,
)
from ObyG.infra.image_utils import collect_image_files, common_image_root
from ObyG.infra.key_pool import ApiKeyPool, check_api_keys_health
from ObyG.infra.updater import UpdateManifest
from ObyG.ocr.batch_runner import OcrBatchRunner
from ObyG.ocr.furigana import PageRuby
from ObyG.server.edit_service import EditService
from ObyG.server.media_cache import MediaCacheService
from ObyG.server.ocr_service import OcrService
from ObyG.server.translation_service import TranslationService
from ObyG.server.update_service import UpdateService
from ObyG.translation.policy import resolve_translation_policy
from ObyG.workspace.checkpoints import (
    build_checkpoint_path,
    build_folder_checkpoint_path,
    load_checkpoint_summary,
    register_external_checkpoint,
    resolve_chapter_checkpoint,
    unregister_external_checkpoint,
)
from ObyG.workspace.config import (
    CHECKPOINTS_DIR,
    CHECKPOINT_STORAGE_OCR_FOLDER,
    CONFIG_FILE,
    FOLDER_CHECKPOINT_FILENAME,
    MAX_LOG_LINES,
    THINKING_OPTIONS,
    AppConfig,
    RuntimeBatchConfig,
    apply_config_patch,
    build_ocr_key_pool,
    load_config,
    normalize_api_mode,
    normalize_ocr_api_keys,
    save_config,
)
from ObyG.workspace.state import JobKind, JobSnapshot, WorkspaceMachine


class ServerAppState:
    """Thread-safe controller facade backing the REST + SSE API for the desktop UI."""

    def __init__(
        self,
        config_file: Path = CONFIG_FILE,
        checkpoints_dir: Path = CHECKPOINTS_DIR,
    ) -> None:
        self._lock = threading.RLock()
        self._config_file = Path(config_file)
        self._checkpoints_dir = Path(checkpoints_dir)
        self._external_registry_file = self._checkpoints_dir.parent / "external_checkpoints.json"
        self._config: AppConfig = load_config(self._config_file)

        self.model_options: dict[str, ModelOption] = {m.name: m for m in DEFAULT_FALLBACK_MODELS}
        self.image_files: list[Path] = []
        self.has_page_images: list[bool] = []
        self.current_img_index: int = 0
        self.media_revision: int = 0
        self.ocr_results: dict[int, list[dict[str, Any]]] = {}
        self.original_ocr_results: dict[int, list[dict[str, Any]]] = {}
        self.page_ruby: dict[int, PageRuby] = {}
        self.edit_histories: dict[int, EditPageHistory] = {}

        self.output_file: Path | None = None
        self.folder_output_path: Path | None = None
        self.saved_output_path: Path | None = None
        self.saved_export_paths: list[str] = []
        self.active_checkpoint_file: Path | None = None
        self.active_backup_checkpoint_file: Path | None = None
        self.active_work_dir: Path | None = None
        self._pending_chapter_name: str | None = None

        self._workspace = WorkspaceMachine()
        self._editor_session = EditorSession(self._workspace)
        self._job_meta = JobSnapshot(kind=JobKind.IDLE)
        self._active_key_pool: ApiKeyPool | None = None
        self.progress_ratio: float = 0.0
        self.status_text: str = "Sẵn sàng xử lý"

        self._runner: OcrBatchRunner | None = None
        self._translate_cancel_event: threading.Event | None = None
        self._translate_enter_edit: bool = False
        self._last_translation_settings: dict[str, Any] = {}
        self._logs: list[str] = []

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

        self._media = MediaCacheService(self)
        self._ocr = OcrService(self)
        self._translation = TranslationService(self)
        self._edit = EditService(self)
        self._updater = UpdateService(self)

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
            "translation_model": cfg.translation_model,
            "translation_thinking_level": cfg.translation_thinking_level,
            "num_threads": cfg.num_threads,
            "prompt_mode": cfg.prompt_mode,
            "source_language": cfg.source_language,
            "reading_direction": cfg.reading_direction,
            "include_sfx": bool(cfg.include_sfx),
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
            "checkpoint_storage_mode": cfg.checkpoint_storage_mode,
            "theme": cfg.theme,
            "edit_split_ratio": cfg.edit_split_ratio,
        }

    def _serialize_translation_policy(self) -> dict[str, bool]:
        policy = resolve_translation_policy(
            self._config.translation_mode,
            self._config.prompt_mode,
            source_language=self._config.source_language,
        )
        return {"enabled": policy.enabled, "auto_after_ocr": policy.auto_after_ocr}

    def _serialize_models(self) -> list[dict[str, Any]]:
        return [
            {
                "name": m.name,
                "display_name": m.name,
                "supports_thinking": m.supports_thinking,
                "thinking_levels": list(THINKING_OPTIONS),
                "is_preview": "preview" in m.name.lower(),
            }
            for m in self.model_options.values()
        ]

    def _compute_storage_paths(self, chapter_dir: Path) -> tuple[Path, Path | None]:
        if self._config.checkpoint_storage_mode == CHECKPOINT_STORAGE_OCR_FOLDER:
            return (
                build_folder_checkpoint_path(chapter_dir),
                build_checkpoint_path(self._checkpoints_dir, chapter_dir),
            )
        return (build_checkpoint_path(self._checkpoints_dir, chapter_dir), None)

    def _resolve_existing_checkpoint(self, chapter_dir: Path) -> tuple[Path | None, Path | None]:
        return resolve_chapter_checkpoint(self._checkpoints_dir, chapter_dir)

    def _register_external_checkpoint(self, cp_file: Path) -> None:
        try:
            if not cp_file.resolve().is_relative_to(self._checkpoints_dir.resolve()):
                register_external_checkpoint(self._external_registry_file, cp_file)
        except OSError:
            pass

    def _unregister_external_checkpoint(self, cp_file: Path) -> None:
        unregister_external_checkpoint(self._external_registry_file, cp_file)

    def _can_reopen_checkpoint(self) -> bool:
        if not self.image_files or not any(self.has_page_images):
            return False
        primary, _ = self._resolve_existing_checkpoint(common_image_root(self.image_files))
        return primary is not None

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            pages_summary = {str(idx): len(items) for idx, items in self.ocr_results.items()}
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
                    {
                        "index": i,
                        "name": p.name,
                        "path": str(p),
                        "has_image": self.has_page_images[i] if i < len(self.has_page_images) else True,
                    }
                    for i, p in enumerate(self.image_files)
                ],
                "is_text_only": bool(self.image_files) and not any(self.has_page_images),
                "current_img_index": self.current_img_index,
                "media_revision": self.media_revision,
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

    def check_keys_health(
        self,
        keys: list[str] | None = None,
        api_mode: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            cfg = self._config
            target_keys = (
                list(normalize_ocr_api_keys(keys, ""))
                if keys is not None
                else list(build_ocr_key_pool(cfg.api_key, cfg.ocr_api_keys))
            )
            eff_api_mode = normalize_api_mode(api_mode) if api_mode is not None else cfg.api_mode
        if not target_keys:
            raise ValueError("Chưa có API Key để kiểm tra.")
        results = check_api_keys_health(target_keys, lambda k: probe_api_key(k, api_mode=eff_api_mode))
        dead_set = {r.key for r in results if not r.ok and r.error_kind in PER_KEY_FATAL_KINDS}
        new_keys = [k for k in target_keys if k not in dead_set] + [k for k in target_keys if k in dead_set]
        by_key = {r.key: r for r in results}
        ordered_results = [by_key[k] for k in new_keys if k in by_key]
        if keys is None and new_keys and new_keys != target_keys:
            self.update_config({"api_key": new_keys[0], "ocr_api_keys": new_keys[1:]})
        return {
            "results": [
                {
                    "index": idx,
                    "label": r.label,
                    "ok": r.ok,
                    "kind": str(r.error_kind) if r.error_kind is not None else None,
                    "detail": r.message_vi,
                }
                for idx, r in enumerate(ordered_results)
            ],
            "reordered_keys": new_keys,
        }

    # ------------------------------------------------------------------
    # Files, Images & Thumbnails
    # ------------------------------------------------------------------
    def load_paths(self, paths: list[str]) -> dict[str, Any]:
        if len(paths) == 1:
            single = Path(paths[0])
            if single.is_file():
                suf = single.suffix.lower()
                if suf == ".json":
                    return self.open_checkpoint(str(single))
                if suf == ".txt":
                    return self.reopen_exported_txt(str(single))

        extracted = collect_image_files(paths)
        if not extracted and len(paths) == 1 and Path(paths[0]).is_dir():
            folder = Path(paths[0])
            preferred_cp = folder / FOLDER_CHECKPOINT_FILENAME
            if load_checkpoint_summary(preferred_cp) is not None:
                return self.open_checkpoint(str(preferred_cp))
            for cand_json in sorted(folder.glob("*.json")):
                if load_checkpoint_summary(cand_json) is not None:
                    return self.open_checkpoint(str(cand_json))
            for cand_txt in sorted(folder.glob("*.txt")):
                try:
                    return self.reopen_exported_txt(str(cand_txt))
                except ValueError:
                    continue

        if not extracted:
            raise ValueError("Không tìm thấy ảnh hợp lệ trong đường dẫn đã chọn.")
        with self._lock:
            self._workspace.on_files_loaded(True)
            self.image_files = extracted
            self.has_page_images = [True] * len(extracted)
            self.current_img_index = 0
            self.ocr_results.clear()
            self.original_ocr_results.clear()
            self.page_ruby.clear()
            self.edit_histories.clear()
            self.output_file = build_default_export_path(self.image_files)
            self.folder_output_path = folder_export_path(paths, self.image_files)
            self.saved_output_path = None
            self.saved_export_paths.clear()
            self.active_checkpoint_file = None
            self.active_backup_checkpoint_file = None
            self.active_work_dir = common_image_root(extracted)
            self._pending_chapter_name = None
            self._last_translation_settings.clear()
            self._job_meta = JobSnapshot(kind=JobKind.IDLE)
            self.progress_ratio = 0.0
            self.status_text = "Sẵn sàng xử lý"
            self._media.clear()
            self.media_revision += 1
        self.log(f"📁 Loaded {len(extracted)} files.", clear=True)
        snap = self.get_snapshot()
        self.publish("state", snap)
        return snap

    def get_image_bytes(self, index: int) -> tuple[bytes, str]:
        return self._media.get_image_bytes(index)

    def get_thumbnail_bytes(self, index: int, show_overlay: bool = False) -> tuple[bytes, str]:
        return self._media.get_thumbnail_bytes(index, show_overlay=show_overlay)

    # ------------------------------------------------------------------
    # OCR Delegation
    # ------------------------------------------------------------------
    def _build_runtime_config(
        self,
        model_override: str | None = None,
        thinking_override: str | None = None,
    ) -> RuntimeBatchConfig:
        return self._ocr.build_runtime_config(model_override=model_override, thinking_override=thinking_override)

    def build_key_pool(self) -> ApiKeyPool:
        """Build an ApiKeyPool from the current config (caller holds _lock or reads atomically)."""
        return ApiKeyPool(
            build_ocr_key_pool(self._config.api_key, self._config.ocr_api_keys),
            overrides=self._config.rpm_overrides,
            api_mode=self._config.api_mode,
        )

    def _build_edit_items_from_parsed(self, parsed_items: list[dict], image_path: Path | None = None) -> list[dict]:
        return self._ocr.build_edit_items_from_parsed(parsed_items, image_path=image_path)

    def _call_gemini(self, client: Any, cfg: RuntimeBatchConfig, contents: Any, schema: Any) -> str:
        return self._ocr.call_gemini(client, cfg, contents, schema)

    def _prepare_page_request(self, image_path: Path, cfg: RuntimeBatchConfig):
        return self._ocr.prepare_page_request(image_path, cfg)

    def _ocr_single_page(self, image_path: Path, cfg: RuntimeBatchConfig) -> list[dict[str, Any]]:
        return self._ocr.ocr_single_page(image_path, cfg)

    def _take_furigana(self, page_index: int, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return self._ocr.take_furigana(page_index, items)

    def _with_furigana(self, page_index: int, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return self._ocr.with_furigana(page_index, items)

    def _attach_ruby_field(self, page_index: int, plain_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return self._ocr.attach_ruby_field(page_index, plain_items)

    def start_batch_ocr(self) -> dict[str, Any]:
        return self._ocr.start_batch_ocr()

    def pause_ocr(self) -> dict[str, Any]:
        return self._ocr.pause_ocr()

    def resume_ocr(self) -> dict[str, Any]:
        return self._ocr.resume_ocr()

    def cancel_ocr(self) -> dict[str, Any]:
        return self._ocr.cancel_ocr()

    def reocr_page(
        self,
        index: int,
        regions: list[list[int]] | None = None,
        model: str | None = None,
        thinking: str | None = None,
    ) -> dict[str, Any]:
        return self._ocr.reocr_page(index, regions=regions, model=model, thinking=thinking)

    # ------------------------------------------------------------------
    # Translation Delegation
    # ------------------------------------------------------------------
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
        return self._translation.start_translation(
            scope=scope,
            page_index=page_index,
            context_text=context_text,
            honorifics_mode=honorifics_mode,
            model=model,
            thinking=thinking,
            enter_edit_after=enter_edit_after,
        )

    def cancel_translation(self) -> dict[str, Any]:
        return self._translation.cancel_translation()

    # ------------------------------------------------------------------
    # Edit Mode, Export & Checkpoints Delegation
    # ------------------------------------------------------------------
    def _ensure_page_history(self, index: int) -> EditPageHistory:
        return self._edit.ensure_page_history(index)

    def _persist_checkpoint(self) -> None:
        self._edit.persist_checkpoint()

    def enter_edit_mode(self, index: int | None = None) -> dict[str, Any]:
        return self._edit.enter_edit_mode(index=index)

    def exit_edit_mode(self) -> dict[str, Any]:
        return self._edit.exit_edit_mode()

    def get_edit_page(self, index: int) -> dict[str, Any]:
        return self._edit.get_edit_page(index)

    def update_edit_page(
        self,
        index: int,
        items: list[dict[str, Any]],
        record_history: bool = True,
        selected_row: int = 0,
        cursor_pos: int = 0,
    ) -> dict[str, Any]:
        return self._edit.update_edit_page(
            index,
            items,
            record_history=record_history,
            selected_row=selected_row,
            cursor_pos=cursor_pos,
        )

    def undo_page(self, index: int) -> dict[str, Any]:
        return self._edit.undo_page(index)

    def redo_page(self, index: int) -> dict[str, Any]:
        return self._edit.redo_page(index)

    def reset_page(self, index: int) -> dict[str, Any]:
        return self._edit.reset_page(index)

    def _export_to_path(self, dest: Path) -> list[str]:
        return self._edit.export_to_path(dest)

    def save_draft_export(self) -> dict[str, Any]:
        return self._edit.save_draft_export()

    def export_chapter(self, dest_path: str | None = None) -> dict[str, Any]:
        return self._edit.export_chapter(dest_path=dest_path)

    def list_checkpoints(self) -> list[dict[str, Any]]:
        return self._edit.list_checkpoints()

    def rename_checkpoint(self, checkpoint_path: str, chapter_name: str) -> dict[str, Any]:
        return self._edit.rename_checkpoint(checkpoint_path, chapter_name)

    def open_checkpoint(self, checkpoint_path: str) -> dict[str, Any]:
        return self._edit.open_checkpoint(checkpoint_path)

    def reopen_exported_txt(self, txt_path: str) -> dict[str, Any]:
        return self._edit.reopen_exported_txt(txt_path)

    def delete_checkpoint(self, checkpoint_path: str) -> bool:
        return self._edit.delete_checkpoint(checkpoint_path)

    def attach_image_folder(self, folder_path: str) -> dict[str, Any]:
        return self._edit.attach_image_folder(folder_path)

    def clear_all_checkpoints(self) -> int:
        return self._edit.clear_all_checkpoints()

    # ------------------------------------------------------------------
    # Lifecycle & Auto-Update Delegation
    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        self.cancel_ocr()
        self.cancel_translation()
        self.cancel_update_download()

    def set_exit_handler(self, fn: Callable[[], None] | None) -> None:
        with self._lock:
            self._on_request_exit = fn

    def get_update_state(self) -> dict[str, Any]:
        return self._updater.get_update_state()

    def _publish_update_state(self) -> dict[str, Any]:
        return self._updater.publish_update_state()

    def check_update(self, manual: bool = False) -> dict[str, Any]:
        return self._updater.check_update(manual=manual)

    def start_update_download(self) -> dict[str, Any]:
        return self._updater.start_update_download()

    def _run_update_download(self, manifest: UpdateManifest, cancel_ev: Any) -> None:
        self._updater.run_update_download(manifest, cancel_ev)

    def cancel_update_download(self) -> dict[str, Any]:
        return self._updater.cancel_update_download()
