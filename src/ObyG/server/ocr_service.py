"""OCR batch execution, single-page/region Re-OCR, and furigana coordination service."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import threading
import time
from typing import TYPE_CHECKING, Any, Callable

from ObyG.infra.api_errors import (
    ApiErrorKind,
    PER_KEY_FATAL_KINDS,
    RATE_LIMIT_KINDS,
    classify_api_error,
)

from ObyG.infra.gemini_client import (
    FatalOcrError,
    _sanitize_error_message,
    build_thinking_config_kwargs,
    create_genai_client,
    is_fatal_api_error,
)
from ObyG.infra.image_utils import (
    build_page_checkpoint_keys,
    common_image_root,
)
from ObyG.ocr.batch_runner import (
    OcrBatchRunner,
    PageResult,
    ProgressSnapshot,
    format_progress_status,
)
from ObyG.ocr.page_ocr import ocr_page, ocr_regions
from ObyG.translation.policy import resolve_translation_policy
from ObyG.workspace.checkpoints import (
    clear_checkpoint,
    load_checkpoint_summary,
)
from ObyG.workspace.config import (
    CHECKPOINT_STORAGE_OCR_FOLDER,
    DEFAULT_RATE_PAUSE_SEC,
    RuntimeBatchConfig,
    build_ocr_key_pool,
    resolve_request_delay_sec,
)
from ObyG.workspace.state import JobKind, JobSnapshot, WorkspacePhase

if TYPE_CHECKING:
    from ObyG.server.state import ServerAppState


REOCR_MAX_ROUNDS = 3
REOCR_ROUND_BACKOFF_SECS = (1.0, 2.0)
_REAL_TIME_SLEEP = time.sleep


class _ReocrCancelledError(Exception):
    """Internal signal raised when an in-flight Re-OCR / region OCR request is cancelled."""


class OcrService:
    """Orchestrates batch OCR, Re-OCR, and Gemini client lifecycle."""

    def __init__(self, state: ServerAppState) -> None:
        self._state = state

    def build_runtime_config(
        self,
        model_override: str | None = None,
        thinking_override: str | None = None,
    ) -> RuntimeBatchConfig:
        s = self._state
        cfg = s._config
        model_name = model_override or cfg.model
        opt = s.model_options.get(model_name)
        supports_thinking = opt.supports_thinking if opt else True
        thinking = thinking_override or cfg.thinking_level
        eff_key = cfg.api_key.strip() or (cfg.ocr_api_keys[0].strip() if cfg.ocr_api_keys else "")
        return RuntimeBatchConfig(
            api_key=eff_key,
            ocr_api_keys=tuple(cfg.ocr_api_keys),
            api_mode=cfg.api_mode,
            model=model_name,
            thinking_level=thinking,
            supports_thinking=supports_thinking,
            num_threads=cfg.num_threads,
            prompt_mode=cfg.prompt_mode,
            source_language=cfg.source_language,
            reading_direction=cfg.reading_direction,
            include_sfx=cfg.include_sfx,
        )

    def call_gemini(self, client: Any, cfg: RuntimeBatchConfig, contents: Any, schema: Any) -> str:
        from google.genai import types
        from ObyG.ocr.prompts import SAFETY_SETTINGS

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

    def _call_gemini_with_key_rotation(
        self,
        cfg: RuntimeBatchConfig,
        keys: list[str],
        contents: Any,
        schema: Any,
        key_pool: Any = None,
        cancel_event: threading.Event | None = None,
    ) -> str:
        from google import genai

        s = self._state
        active_keys = list(keys)
        last_exc: Exception | None = None

        def _order_keys(candidates: list[str]) -> list[str]:
            if key_pool is None:
                return list(candidates)
            now = time.monotonic()
            healthy: list[str] = []
            paused: list[str] = []
            with key_pool._lock:
                slot_map = {slot.key: slot for slot in key_pool._slots}
                for k in candidates:
                    slot = slot_map.get(k)
                    if slot is not None and slot.disabled:
                        continue
                    if slot is not None and slot.pause_until > now:
                        paused.append(k)
                    else:
                        healthy.append(k)
            return healthy + paused if (healthy or paused) else list(candidates)

        for round_idx in range(REOCR_MAX_ROUNDS):
            if cancel_event is not None and cancel_event.is_set():
                raise _ReocrCancelledError()
            if not active_keys:
                break
            if round_idx > 0:
                delay = REOCR_ROUND_BACKOFF_SECS[min(round_idx - 1, len(REOCR_ROUND_BACKOFF_SECS) - 1)]
                if cancel_event is not None:
                    if cancel_event.is_set():
                        raise _ReocrCancelledError()
                    if time.sleep is not _REAL_TIME_SLEEP:
                        time.sleep(delay)
                    elif cancel_event.wait(delay):
                        raise _ReocrCancelledError()
                else:
                    time.sleep(delay)

            for key in _order_keys(active_keys):
                if cancel_event is not None and cancel_event.is_set():
                    raise _ReocrCancelledError()
                attempt_cfg = replace(cfg, api_key=key)
                client = create_genai_client(key, api_mode=cfg.api_mode, genai_module=genai)
                try:
                    return self.call_gemini(client, attempt_cfg, contents, schema)
                except Exception as exc:
                    last_exc = exc
                    root_exc = exc.__cause__ or exc
                    classified = classify_api_error(root_exc)
                    if classified.kind == ApiErrorKind.MODEL_NOT_FOUND:
                        raise
                    if classified.kind in PER_KEY_FATAL_KINDS:
                        if key in active_keys:
                            active_keys.remove(key)
                        err_msg = classified.message(s._config.ui_language)
                        if key_pool is not None:
                            key_pool.disable_key(key, err_msg)
                        if s.is_en:
                            s.log(
                                f"⚠️ Re-OCR: removed API Key (...{key[-4:]}) on round {round_idx + 1}/{REOCR_MAX_ROUNDS} "
                                f"due to {err_msg}"
                            )
                        else:
                            s.log(
                                f"⚠️ Re-OCR: loại API Key (...{key[-4:]}) ở vòng {round_idx + 1}/{REOCR_MAX_ROUNDS} "
                                f"do {err_msg}"
                            )
                    else:
                        err_msg = classified.message(s._config.ui_language)
                        if key_pool is not None and classified.kind in RATE_LIMIT_KINDS:
                            key_pool.pause_key(key, classified.retry_after_sec or DEFAULT_RATE_PAUSE_SEC)
                        if s.is_en:
                            s.log(
                                f"⚠️ Re-OCR round {round_idx + 1}/{REOCR_MAX_ROUNDS} (Key ...{key[-4:]}) "
                                f"failed: {err_msg}"
                            )
                        else:
                            s.log(
                                f"⚠️ Re-OCR vòng {round_idx + 1}/{REOCR_MAX_ROUNDS} (Key ...{key[-4:]}) "
                                f"thất bại: {err_msg}"
                            )
                finally:
                    if hasattr(client, "close"):
                        try:
                            client.close()
                        except Exception:
                            pass

        assert last_exc is not None
        raise last_exc

    def ocr_single_page(
        self,
        image_path: Path,
        cfg: RuntimeBatchConfig,
        *,
        generate_fn: Callable[[Any, Any], str] | None = None,
    ) -> list[dict[str, Any]]:
        s = self._state
        debug_dir = s._checkpoints_dir.parent / "debug"
        if generate_fn is not None:
            return ocr_page(
                image_path,
                cfg,
                generate_fn,
                debug_dir=debug_dir,
                log=s.log,
            )

        from google import genai

        client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)
        try:
            return ocr_page(
                image_path,
                cfg,
                lambda contents, schema: self.call_gemini(client, cfg, contents, schema),
                debug_dir=debug_dir,
                log=s.log,
            )
        finally:
            if hasattr(client, "close"):
                try:
                    client.close()
                except Exception:
                    pass

    def start_batch_ocr(self) -> dict[str, Any]:
        s = self._state
        with s._lock:
            if not s.image_files:
                raise ValueError("Chưa chọn ảnh để OCR.")
            cfg = self.build_runtime_config()
            if not cfg.api_key and not cfg.ocr_api_keys:
                raise ValueError("Chưa nhập API Key.")
            s._workspace.start_ocr()
            key_pool = s.build_key_pool()
            request_delay = resolve_request_delay_sec(s._config.api_mode, s._config.request_delay_sec)
            s._active_key_pool = key_pool
            files = list(s.image_files)
            root_dir = common_image_root(files)
            cp_file, backup_file = s._checkpoint_store.storage_paths(
                root_dir, s._config.checkpoint_storage_mode
            )
            prev_primary, _ = s._checkpoint_store.resolve_existing(root_dir)
            prev_summary = load_checkpoint_summary(prev_primary) if prev_primary is not None else None
            preserved_chapter_name = prev_summary.chapter_name if prev_summary is not None else None
            s.progress_ratio = 0.0
            s._job_meta = JobSnapshot(kind=JobKind.OCR_RUNNING, progress_ratio=0.0, total=len(files))
            ui_lang = s._config.ui_language
            s.status_text = (
                f"Initializing {len(files)} pages..."
                if ui_lang == "en"
                else f"Đang khởi tạo {len(files)} trang..."
            )

        s.publish("state", s.get_snapshot())

        runner_box: list[OcrBatchRunner] = []

        def _is_active_runner() -> bool:
            return bool(runner_box) and s._runner is runner_box[0]

        def _on_progress(snap: ProgressSnapshot) -> None:
            ratio = (snap.completed_total / snap.total) if snap.total > 0 else 1.0
            status = format_progress_status(
                snap.completed_total,
                snap.total,
                snap.active_threads,
                snap.eta_sec,
                ui_language=ui_lang,
            )
            with s._lock:
                if not _is_active_runner():
                    return
                s.progress_ratio = ratio
                s.status_text = status
                s._job_meta = JobSnapshot(
                    kind=s._workspace.job,
                    progress_ratio=ratio,
                    completed=snap.completed_total,
                    total=snap.total,
                    active_threads=snap.active_threads,
                    eta_sec=snap.eta_sec,
                )
                pool_snap = (
                    s._active_key_pool.get_status_snapshot(s._config.model)
                    if s._active_key_pool is not None
                    else []
                )
                job_dict = s._job_meta.to_dict()
            s.publish("progress", {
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
            with s._lock:
                if not _is_active_runner():
                    return
                if not s.is_paused and s.is_running:
                    s.current_img_index = task.page_index
            s.publish("page_started", {"index": task.page_index})

        def _on_page_completed(res: PageResult) -> None:
            if res.items is not None:
                with s._lock:
                    if not _is_active_runner():
                        return
                    cleaned = s.doc.set_page_ocr_result(res.page_index, res.items)
                    s._workspace.has_ocr_results = True
                s.publish("page_updated", {"index": res.page_index, "line_count": len(cleaned)})

        def _on_complete(results: dict[int, PageResult]) -> None:
            should_auto_translate = False
            with s._lock:
                if not _is_active_runner():
                    return
                s._runner = None
                s._active_key_pool = None
                for idx, res in results.items():
                    if res.items is not None:
                        s.doc.set_page_ocr_result(idx, res.items)
                s._workspace.has_ocr_results = bool(s.ocr_results)
                s.progress_ratio = 1.0
                s._job_meta = JobSnapshot(
                    kind=JobKind.IDLE,
                    progress_ratio=1.0,
                    completed=len(s.ocr_results),
                    total=len(s.image_files),
                )
                s.status_text = (
                    f"OCR complete ({len(s.ocr_results)}/{len(s.image_files)} pages)"
                    if ui_lang == "en"
                    else f"Hoàn tất OCR ({len(s.ocr_results)}/{len(s.image_files)} trang)"
                )
                has_jp_text = any(
                    str(it.get("text", "")).strip()
                    for items in s.ocr_results.values()
                    for it in items
                )
                should_auto_translate = resolve_translation_policy(
                    s._config.translation_mode,
                    s._config.prompt_mode,
                    has_jp_text,
                    source_language=s._config.source_language,
                    target_language=s._config.target_language,
                ).auto_after_ocr
                s._workspace.finish_ocr(enter_edit=not should_auto_translate)
                if not should_auto_translate and s.image_files:
                    s.current_img_index = 0
                    s.doc.ensure_page_history(0)
            s._edit.persist_checkpoint()
            if should_auto_translate:
                try:
                    s.start_translation(scope="chapter", enter_edit_after=True)
                    s.publish("job_done", {"kind": "ocr_to_translate", "snapshot": s.get_snapshot()})
                except Exception as exc:
                    with s._lock:
                        s._workspace.phase = WorkspacePhase.EDITING
                        if s.image_files:
                            s.current_img_index = 0
                            s.doc.ensure_page_history(0)
                        s.status_text = (
                            f"Auto-translation skipped: {exc}"
                            if ui_lang == "en"
                            else f"Bỏ qua tự động dịch: {exc}"
                        )
                    s.log(
                        f"⚠️ Could not start auto-translation: {exc}"
                        if ui_lang == "en"
                        else f"⚠️ Không thể bắt đầu tự động dịch: {exc}"
                    )
                    s.publish("job_done", {"kind": "ocr", "snapshot": s.get_snapshot()})
            else:
                s.publish("job_done", {"kind": "ocr", "snapshot": s.get_snapshot()})

        def _on_fatal(exc: Exception) -> None:
            with s._lock:
                if not _is_active_runner():
                    return
                s._workspace.finish_ocr(enter_edit=False)
                s._runner = None
                s._active_key_pool = None
                s._job_meta = JobSnapshot(
                    kind=JobKind.IDLE,
                    error_code="OCR_FATAL",
                    error_message=str(exc),
                )
                s.status_text = (
                    f"Stopped due to error: {exc}"
                    if ui_lang == "en"
                    else f"Dừng do lỗi: {exc}"
                )
            s.log(f"❌ Fatal error: {exc}" if ui_lang == "en" else f"❌ Lỗi nghiêm trọng: {exc}")
            s.publish("job_done", {"kind": "ocr_error", "error": str(exc), "snapshot": s.get_snapshot()})

        try:
            runner = OcrBatchRunner(
                image_files=files,
                initial_config=cfg,
                ocr_page_fn=self.ocr_single_page,
                on_log=s.log,
                on_progress_snapshot=_on_progress,
                on_page_started=_on_page_started,
                on_page_completed=_on_page_completed,
                on_complete=_on_complete,
                on_fatal_error=_on_fatal,
                checkpoint_file=cp_file,
                clear_on_complete=False,
                page_keys=build_page_checkpoint_keys(files),
                request_delay=request_delay,
                key_pool=key_pool,
                checkpoint_source_dir=str(root_dir),
                checkpoint_chapter_name=preserved_chapter_name,
                backup_checkpoint_file=backup_file,
                ui_language=ui_lang,
            )
        except Exception:
            with s._lock:
                s._workspace.finish_ocr(enter_edit=False)
                s._runner = None
                s._active_key_pool = None
                s._job_meta = JobSnapshot(kind=JobKind.IDLE)
            raise
        runner_box.append(runner)
        with s._lock:
            if s._workspace.job != JobKind.OCR_RUNNING:
                return {"started": False}
            clear_checkpoint(cp_file)
            if backup_file is not None:
                clear_checkpoint(backup_file)
            s.active_checkpoint_file = cp_file
            s.active_backup_checkpoint_file = backup_file
            s.active_work_dir = root_dir
            if s._config.checkpoint_storage_mode == CHECKPOINT_STORAGE_OCR_FOLDER:
                s._checkpoint_store.register_external(cp_file)
            s._pending_chapter_name = preserved_chapter_name
            s.doc.reset_for_ocr()
            if s._workspace.phase == WorkspacePhase.EDITING:
                s._workspace.phase = WorkspacePhase.READY
            s._runner = runner
        try:
            runner.start()
        except Exception:
            with s._lock:
                s._workspace.finish_ocr(enter_edit=False)
                if s._runner is runner:
                    s._runner = None
                s._active_key_pool = None
                s._job_meta = JobSnapshot(kind=JobKind.IDLE)
            raise
        return {"started": True}

    def pause_ocr(self) -> dict[str, Any]:
        s = self._state
        with s._lock:
            runner = s._runner
            changed = s._workspace.pause_ocr()
            if not changed:
                return {"paused": True}
            s.status_text = "Pausing..." if s.is_en else "Đang tạm dừng..."
        if runner is not None:
            runner.pause()
        s.publish("state", s.get_snapshot())
        return {"paused": True}

    def resume_ocr(self) -> dict[str, Any]:
        s = self._state
        with s._lock:
            runner = s._runner
            changed = s._workspace.resume_ocr()
            if not changed:
                return {"resumed": True}
            cfg = self.build_runtime_config()
            if s._active_key_pool is not None:
                s._active_key_pool.set_overrides(s._config.rpm_overrides)
                s._active_key_pool.set_api_mode(s._config.api_mode)
            s.status_text = "Resuming OCR..." if s.is_en else "Đang tiếp tục OCR..."
        if runner is not None:
            runner.resume(cfg)
        s.publish("state", s.get_snapshot())
        return {"resumed": True}

    def cancel_ocr(self) -> dict[str, Any]:
        s = self._state
        with s._lock:
            runner = s._runner
            changed = s._workspace.request_stop_ocr()
            if not changed and runner is None:
                return {"cancelled": False}
            s._runner = None
            s._active_key_pool = None
            s._workspace.finish_ocr(enter_edit=False)
            s._job_meta = JobSnapshot(kind=JobKind.IDLE)
            s.status_text = "OCR cancelled" if s.is_en else "Đã hủy tác vụ OCR"
        if runner is not None:
            try:
                runner.stop()
            except Exception:
                pass
        s.publish("state", s.get_snapshot())
        return {"cancelled": True}

    def cancel_reocr(self) -> dict[str, Any]:
        """Cancel an in-flight Re-OCR page or region OCR request immediately (detached-owner)."""
        s = self._state
        with s._lock:
            ev = s._reocr_cancel_event
            running = s._workspace.is_reocr_running or ev is not None
            if running:
                s._reocr_cancel_event = None
                s._workspace.finish_reocr()
                s._job_meta = JobSnapshot(kind=JobKind.IDLE)
                s.status_text = "Re-OCR cancelled" if s.is_en else "Đã hủy Re-OCR"
        if ev is not None:
            ev.set()
        if running:
            s.publish("state", s.get_snapshot())
        return {"cancelling": bool(running)}

    def reocr_page(
        self,
        index: int,
        regions: list[list[int]] | None = None,
        model: str | None = None,
        thinking: str | None = None,
    ) -> dict[str, Any]:
        s = self._state
        with s._lock:
            if not (0 <= index < len(s.image_files)):
                raise IndexError("Page index out of range")
            if 0 <= index < len(s.has_page_images) and not s.has_page_images[index]:
                raise ValueError("Trang này không có ảnh gốc để Re-OCR (chế độ chỉ văn bản).")
            cfg = self.build_runtime_config(model_override=model, thinking_override=thinking)
            if regions and thinking is None and cfg.supports_thinking:
                cfg = replace(cfg, thinking_level="minimal")
            keys = build_ocr_key_pool(s._config.api_key, s._config.ocr_api_keys)
            if not keys:
                raise ValueError("Chưa nhập API Key.")
            key_pool = s.build_key_pool()
            s._workspace.start_reocr()
            cancel_ev = threading.Event()
            s._reocr_cancel_event = cancel_ev
            s._job_meta = JobSnapshot(kind=JobKind.REOCR_PAGE, target_page=index)
            if regions:
                s.status_text = "OCR cropped region..." if s.is_en else "Đang OCR vùng khoanh..."
            else:
                s.status_text = f"Re-OCR page {index + 1}..." if s.is_en else f"Đang Re-OCR trang {index + 1}..."
            img_path = s.image_files[index]
        s.publish("state", s.get_snapshot())

        reocr_generate = lambda contents, schema: self._call_gemini_with_key_rotation(  # noqa: E731
            cfg,
            keys,
            contents,
            schema,
            key_pool=key_pool,
            cancel_event=cancel_ev,
        )

        try:
            if regions:
                new_items = ocr_regions(
                    img_path,
                    regions,
                    cfg,
                    reocr_generate,
                )
                if cancel_ev.is_set():
                    return {"index": index, "items": [], "cancelled": True}

                if new_items:
                    new_items = s._translation.maybe_translate_region_items(
                        index,
                        new_items,
                        cancel_event=cancel_ev,
                    )

                with s._lock:
                    if s._reocr_cancel_event is not cancel_ev or cancel_ev.is_set():
                        return {"index": index, "items": [], "cancelled": True}
                    merged = s.doc.append_region_items(index, new_items)
                    res_items = s.doc.attach_ruby_field(index, merged)
            else:
                full_items = self.ocr_single_page(img_path, cfg, generate_fn=reocr_generate)
                with s._lock:
                    if s._reocr_cancel_event is not cancel_ev or cancel_ev.is_set():
                        return {"index": index, "items": [], "cancelled": True}
                    cleaned = s.doc.set_page_ocr_result(index, full_items, record_history=True)
                    res_items = s.doc.attach_ruby_field(index, cleaned)
        except _ReocrCancelledError:
            return {"index": index, "items": [], "cancelled": True}
        finally:
            with s._lock:
                owner = s._reocr_cancel_event is cancel_ev
                if owner:
                    s._reocr_cancel_event = None
                    s._workspace.finish_reocr()
                    s._workspace.has_ocr_results = bool(s.ocr_results)
                    s._job_meta = JobSnapshot(kind=JobKind.IDLE)
            if owner:
                s._edit.persist_checkpoint()
                s.publish("state", s.get_snapshot())

        return {"index": index, "items": res_items}
