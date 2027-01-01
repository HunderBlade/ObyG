"""Thread-safe application state facade for the WebView2 desktop UI."""

from __future__ import annotations

from pathlib import Path
import queue
import threading
from typing import Any, Callable

from ObyG.editor.document import ChapterDocument
from ObyG.editor.export import (
    build_default_export_path,
    folder_export_path,
    has_any_translation,
)
from ObyG.editor.state import EditPageHistory
from ObyG.infra.agy_cli import list_agy_models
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
from ObyG.workspace.checkpoints import CheckpointStore
from ObyG.workspace.config import (
    CHECKPOINTS_DIR,
    CONFIG_FILE,
    MAX_LOG_LINES,
    THINKING_OPTIONS,
    AppConfig,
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
        self._checkpoint_store = CheckpointStore(self._checkpoints_dir, self._external_registry_file)
        self._config: AppConfig = load_config(self._config_file)

        self.model_options: dict[str, ModelOption] = {m.name: m for m in DEFAULT_FALLBACK_MODELS}
        self.doc = ChapterDocument()

        self.output_file: Path | None = None
        self.folder_output_path: Path | None = None
        self.saved_output_path: Path | None = None
        self.saved_export_paths: list[str] = []
        self.active_checkpoint_file: Path | None = None
        self.active_backup_checkpoint_file: Path | None = None
        self.active_work_dir: Path | None = None
        self._pending_chapter_name: str | None = None

        self._workspace = WorkspaceMachine()
        self._job_meta = JobSnapshot(kind=JobKind.IDLE)
        self._active_key_pool: ApiKeyPool | None = None
        self._session_key_pool: ApiKeyPool | None = None
        self._session_key_pool_sig: tuple[Any, ...] | None = None
        self.progress_ratio: float = 0.0
        self.status_text: str = "Ready" if self._config.ui_language == "en" else "Sẵn sàng xử lý"

        self._runner: OcrBatchRunner | None = None
        self._reocr_cancel_event: threading.Event | None = None
        self._translate_cancel_event: threading.Event | None = None
        self._translate_enter_edit: bool = False
        self._last_translation_settings: dict[str, Any] = {}
        self._agy_models_cache: dict[str, Any] | None = None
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

    @property
    def is_en(self) -> bool:
        return self._config.ui_language == "en"

    @property
    def image_files(self) -> list[Path]:
        return self.doc.image_files

    @image_files.setter
    def image_files(self, value: list[Path]) -> None:
        self.doc.image_files = value

    @property
    def has_page_images(self) -> list[bool]:
        return self.doc.has_page_images

    @has_page_images.setter
    def has_page_images(self, value: list[bool]) -> None:
        self.doc.has_page_images = value

    @property
    def current_img_index(self) -> int:
        return self.doc.current_page

    @current_img_index.setter
    def current_img_index(self, value: int) -> None:
        self.doc.current_page = value

    @property
    def media_revision(self) -> int:
        return self.doc.media_revision

    @media_revision.setter
    def media_revision(self, value: int) -> None:
        self.doc.media_revision = value

    @property
    def ocr_results(self) -> dict[int, list[dict[str, Any]]]:
        return self.doc.ocr_results

    @ocr_results.setter
    def ocr_results(self, value: dict[int, list[dict[str, Any]]]) -> None:
        self.doc.ocr_results = value

    @property
    def original_ocr_results(self) -> dict[int, list[dict[str, Any]]]:
        return self.doc.original_ocr_results

    @original_ocr_results.setter
    def original_ocr_results(self, value: dict[int, list[dict[str, Any]]]) -> None:
        self.doc.original_ocr_results = value

    @property
    def page_ruby(self) -> dict[int, PageRuby]:
        return self.doc.page_ruby

    @page_ruby.setter
    def page_ruby(self, value: dict[int, PageRuby]) -> None:
        self.doc.page_ruby = value

    @property
    def edit_histories(self) -> dict[int, EditPageHistory]:
        return self.doc.edit_histories

    @edit_histories.setter
    def edit_histories(self, value: dict[int, EditPageHistory]) -> None:
        self.doc.edit_histories = value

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
                except (queue.Empty, queue.Full):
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
            "translation_provider": cfg.translation_provider,
            "translation_model": cfg.translation_model,
            "agy_translation_model": cfg.agy_translation_model,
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
            "export_include_source": bool(cfg.export_include_source),
            "export_include_vi": bool(cfg.export_include_vi),
            "export_include_bilingual": bool(cfg.export_include_bilingual),
            "export_jp_prefix": cfg.export_jp_prefix,
            "export_vi_prefix": cfg.export_vi_prefix,
            "export_pair_separator": cfg.export_pair_separator,
            "export_include_line_numbers": bool(cfg.export_include_line_numbers),
            "open_folder_on_close": bool(cfg.open_folder_on_close),
            "check_update": bool(cfg.check_update),
            "checkpoint_storage_mode": cfg.checkpoint_storage_mode,
            "theme": cfg.theme,
            "ui_language": cfg.ui_language,
            "target_language": cfg.target_language,
            "edit_split_ratio": cfg.edit_split_ratio,
        }

    def _serialize_translation_policy(self) -> dict[str, bool]:
        policy = resolve_translation_policy(
            self._config.translation_mode,
            self._config.prompt_mode,
            source_language=self._config.source_language,
            target_language=self._config.target_language,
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

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            pages_summary = {str(idx): len(items) for idx, items in self.ocr_results.items()}
            can_reopen = (
                bool(self.image_files)
                and any(self.has_page_images)
                and self._checkpoint_store.can_reopen(common_image_root(self.image_files))
            )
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
        status_changed: str | None = None
        with self._lock:
            old_lang = self._config.ui_language
            new_cfg = apply_config_patch(self._config, patch)
            self._config = new_cfg
            save_config(self._config_file, new_cfg)
            if new_cfg.ui_language != old_lang and self.status_text in ("Sẵn sàng xử lý", "Ready"):
                self.status_text = "Ready" if new_cfg.ui_language == "en" else "Sẵn sàng xử lý"
                status_changed = self.status_text
            data = self._serialize_config()
        self.publish("config", data)
        if status_changed is not None:
            self.publish("progress", {"status_text": status_changed})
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

    def get_agy_models(self, refresh: bool = False) -> dict[str, Any]:
        if not refresh:
            with self._lock:
                cached = self._agy_models_cache
            if cached is not None:
                return cached
        data = list_agy_models()
        with self._lock:
            self._agy_models_cache = data if data.get("available") else None
        return data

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
            with self._lock:
                current_pool = list(build_ocr_key_pool(self._config.api_key, self._config.ocr_api_keys))
                should_reorder = current_pool == target_keys
            if should_reorder:
                self.update_config({"api_key": new_keys[0], "ocr_api_keys": new_keys[1:]})
        return {
            "results": [
                {
                    "index": idx,
                    "label": r.label,
                    "ok": r.ok,
                    "kind": str(r.error_kind) if r.error_kind is not None else None,
                    "detail": (r.message_en or r.message_vi) if cfg.ui_language == "en" else r.message_vi,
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
            for kind, cand in self._checkpoint_store.probe_folder(Path(paths[0])):
                if kind == "json":
                    return self.open_checkpoint(str(cand))
                try:
                    return self.reopen_exported_txt(str(cand))
                except ValueError:
                    continue

        if not extracted:
            raise ValueError("Không tìm thấy ảnh hợp lệ trong đường dẫn đã chọn.")
        with self._lock:
            self._workspace.on_files_loaded(True)
            self.doc.reset_for_images(extracted)
            self.output_file = build_default_export_path(self.doc.image_files)
            self.folder_output_path = folder_export_path(paths, self.doc.image_files)
            self.saved_output_path = None
            self.saved_export_paths.clear()
            self.active_checkpoint_file = None
            self.active_backup_checkpoint_file = None
            self.active_work_dir = common_image_root(extracted)
            self._pending_chapter_name = None
            self._last_translation_settings.clear()
            self._job_meta = JobSnapshot(kind=JobKind.IDLE)
            self.progress_ratio = 0.0
            is_en = self.is_en
            self.status_text = "Ready" if is_en else "Sẵn sàng xử lý"
            self._media.clear()
            self.media_revision += 1
        self.log(
            f"📁 Loaded {len(extracted)} files."
            if is_en
            else f"📁 Đã nạp {len(extracted)} ảnh.",
            clear=True,
        )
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
    def build_key_pool(self) -> ApiKeyPool:
        """Return a session-scoped ApiKeyPool synced with the current config (preserving 429 cooldowns)."""
        keys = tuple(build_ocr_key_pool(self._config.api_key, self._config.ocr_api_keys))
        overrides = self._config.rpm_overrides
        api_mode = self._config.api_mode
        sig = (keys, api_mode, tuple(sorted((overrides or {}).items())))
        if self._session_key_pool is None:
            self._session_key_pool = ApiKeyPool(
                keys,
                overrides=overrides,
                api_mode=api_mode,
            )
            self._session_key_pool_sig = sig
        elif self._session_key_pool_sig != sig:
            self._session_key_pool.set_overrides(overrides)
            self._session_key_pool.set_api_mode(api_mode)
            self._session_key_pool.update_keys(keys)
            self._session_key_pool_sig = sig
        return self._session_key_pool

    def start_batch_ocr(self) -> dict[str, Any]:
        return self._ocr.start_batch_ocr()

    def pause_ocr(self) -> dict[str, Any]:
        return self._ocr.pause_ocr()

    def resume_ocr(self) -> dict[str, Any]:
        return self._ocr.resume_ocr()

    def cancel_ocr(self) -> dict[str, Any]:
        return self._ocr.cancel_ocr()

    def cancel_reocr(self) -> dict[str, Any]:
        return self._ocr.cancel_reocr()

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
        target_language: str | None = None,
        translation_provider: str | None = None,
        enter_edit_after: bool = False,
    ) -> dict[str, Any]:
        return self._translation.start_translation(
            scope=scope,
            page_index=page_index,
            context_text=context_text,
            honorifics_mode=honorifics_mode,
            model=model,
            thinking=thinking,
            target_language=target_language,
            translation_provider=translation_provider,
            enter_edit_after=enter_edit_after,
        )

    def cancel_translation(self) -> dict[str, Any]:
        return self._translation.cancel_translation()

    # ------------------------------------------------------------------
    # Edit Mode, Export & Checkpoints Delegation
    # ------------------------------------------------------------------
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

    def save_draft_export(self) -> dict[str, Any]:
        return self._edit.save_draft_export()

    def export_chapter(self, dest_path: str | None = None) -> dict[str, Any]:
        return self._edit.export_chapter(dest_path=dest_path)

    def list_checkpoints(self) -> list[dict[str, Any]]:
        return self._edit.list_checkpoints()

    def list_checkpoint_folders(self) -> list[str]:
        return self._edit.list_checkpoint_folders()

    def set_checkpoint_folder(self, checkpoint_path: str, folder: str) -> dict[str, Any]:
        return self._edit.set_checkpoint_folder(checkpoint_path, folder)

    def create_checkpoint_folder(self, name: str) -> list[str]:
        return self._edit.create_checkpoint_folder(name)

    def rename_checkpoint_folder(self, old_name: str, new_name: str) -> dict[str, Any]:
        return self._edit.rename_checkpoint_folder(old_name, new_name)

    def delete_checkpoint_folder(self, name: str) -> dict[str, Any]:
        return self._edit.delete_checkpoint_folder(name)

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
        self.cancel_reocr()
        self.cancel_translation()
        self.cancel_update_download()

    def set_exit_handler(self, fn: Callable[[], None] | None) -> None:
        with self._lock:
            self._on_request_exit = fn

    def get_update_state(self) -> dict[str, Any]:
        return self._updater.get_update_state()

    def check_update(self, manual: bool = False) -> dict[str, Any]:
        return self._updater.check_update(manual=manual)

    def start_update_download(self) -> dict[str, Any]:
        return self._updater.start_update_download()

    def cancel_update_download(self) -> dict[str, Any]:
        return self._updater.cancel_update_download()
