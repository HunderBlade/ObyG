"""Chapter/page translation orchestration and instant cancellation service."""

from __future__ import annotations

import copy
import threading
from typing import TYPE_CHECKING, Any

from ObyG.infra.gemini_client import create_genai_client
from ObyG.infra.key_pool import ApiKeyPool
from ObyG.translation.translator import translate_chapter
from ObyG.workspace.config import build_ocr_key_pool, normalize_honorifics_mode
from ObyG.workspace.state import JobKind, JobSnapshot

if TYPE_CHECKING:
    from ObyG.server.state import ServerAppState


class TranslationService:
    """Runs background JP -> VI translation and supports detached cancellation."""

    def __init__(self, state: ServerAppState) -> None:
        self._state = state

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
        s = self._state
        with s._lock:
            if not s.ocr_results:
                raise ValueError("Chưa có dữ liệu OCR để dịch.")
            cfg = s._build_runtime_config(model_override=model, thinking_override=thinking)
            if not cfg.api_key:
                raise ValueError("Chưa nhập API Key.")
            s._workspace.start_translation()
            key_pool = ApiKeyPool(build_ocr_key_pool(s._config.api_key, s._config.ocr_api_keys))
            s._active_key_pool = key_pool
            hon = normalize_honorifics_mode(honorifics_mode or s._config.translation_honorifics)
            if context_text is None:
                context_text = (
                    s._config.translation_context_text.strip()
                    if s._config.translation_context_enabled
                    else ""
                )
            target_pages = [page_index] if scope == "page" and page_index is not None else sorted(s.ocr_results.keys())
            snapshot_results = {
                p: s._with_furigana(p, copy.deepcopy(s.ocr_results[p]))
                for p in target_pages
                if p in s.ocr_results
            }
            cancel_ev = threading.Event()
            s._translate_cancel_event = cancel_ev
            s._translate_enter_edit = enter_edit_after
            s._job_meta = JobSnapshot(
                kind=JobKind.TRANSLATING,
                target_page=page_index if scope == "page" else None,
            )
            s.status_text = "Đang dịch..."
        s.publish("state", s.get_snapshot())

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
                    on_status=lambda msg: s.publish("progress", {"status_text": msg}),
                    on_log=s.log,
                )
                with s._lock:
                    # A cancelled run is detached (cancel_translation cleared the owner
                    # event): drop its results instead of overwriting the user's data.
                    if s._translate_cancel_event is cancel_ev:
                        for p, vi_lines in res.translations.items():
                            cur = s.ocr_results.get(p, [])
                            for i, vi in enumerate(vi_lines):
                                if i < len(cur):
                                    cur[i]["vi_text"] = vi
                            s.edit_histories.pop(p, None)
                        s.status_text = f"Đã dịch xong ({len(res.completed_pages)} trang)"
            except Exception as exc:
                s.log(f"❌ Lỗi dịch: {exc}")
                with s._lock:
                    if s._translate_cancel_event is cancel_ev:
                        s.status_text = f"Lỗi dịch: {exc}"
            finally:
                if hasattr(client, "close"):
                    try:
                        client.close()
                    except Exception:
                        pass
                with s._lock:
                    owner = s._translate_cancel_event is cancel_ev
                    if owner:
                        s._workspace.finish_translation(enter_edit=enter_edit_after)
                        if enter_edit_after and s.image_files:
                            s.current_img_index = 0
                            s._ensure_page_history(0)
                        s._active_key_pool = None
                        s._translate_cancel_event = None
                        s._job_meta = JobSnapshot(kind=JobKind.IDLE)
                if owner:
                    s._persist_checkpoint()
                    s.publish("job_done", {"kind": "translate", "snapshot": s.get_snapshot()})

        threading.Thread(target=_worker, daemon=True).start()
        return {"started": True}

    def cancel_translation(self) -> dict[str, Any]:
        """Cancel the running translation immediately."""
        s = self._state
        with s._lock:
            changed = s._workspace.request_cancel_translation()
            ev = s._translate_cancel_event
            if changed:
                s._translate_cancel_event = None
                enter_edit = bool(getattr(s, "_translate_enter_edit", False))
                s._workspace.finish_translation(enter_edit=enter_edit)
                if enter_edit and s.image_files:
                    s.current_img_index = 0
                    s._ensure_page_history(0)
                s._active_key_pool = None
                s._job_meta = JobSnapshot(kind=JobKind.IDLE)
                s.status_text = "Đã hủy dịch"
        if ev is not None:
            ev.set()
        if changed:
            s._persist_checkpoint()
            s.publish("job_done", {"kind": "translate_cancelled", "snapshot": s.get_snapshot()})
        return {"cancelling": bool(changed)}
