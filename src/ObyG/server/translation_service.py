"""Chapter/page translation orchestration and instant cancellation service."""

from __future__ import annotations

import copy
import threading
from typing import TYPE_CHECKING, Any

from ObyG.editor.export import has_any_translation
from ObyG.infra.api_errors import redact_secrets
from ObyG.infra.gemini_client import create_genai_client
from ObyG.translation.policy import resolve_translation_policy
from ObyG.translation.translator import TRANSLATION_CONTEXT_TAIL_LINES, translate_chapter
from ObyG.workspace.config import (
    DEFAULT_AGY_TRANSLATION_MODEL,
    TRANSLATION_PROVIDER_AGY_CLI,
    apply_config_patch,
    normalize_honorifics_mode,
    normalize_source_language,
    normalize_target_language,
    normalize_translation_provider,
    save_config,
)
from ObyG.workspace.state import JobKind, JobSnapshot

if TYPE_CHECKING:
    from ObyG.server.state import ServerAppState


REGION_TRANSLATION_CONTEXT_LINES = 10
REGION_TRANSLATION_MAX_THINKING = "low"
TRANSLATION_GENAI_TIMEOUT_MS = 180_000


def _collect_region_context_tail(
    ocr_results: dict[int, list[dict[str, Any]]],
    page_index: int,
    max_lines: int = TRANSLATION_CONTEXT_TAIL_LINES,
) -> list[tuple[str, str]]:
    """Collect up to max_lines existing (source, vi) pairs as translation context for region lines."""
    if max_lines <= 0:
        return []
    pairs: list[tuple[str, str]] = []
    for p in sorted(ocr_results.keys()):
        if p > page_index:
            continue
        for item in ocr_results.get(p, []):
            src = str(item.get("text", "")).strip()
            vi = str(item.get("vi_text", "")).strip()
            if src and vi:
                pairs.append((src, vi))
    if pairs:
        return pairs[-max_lines:]

    for p in sorted(ocr_results.keys()):
        if p <= page_index:
            continue
        for item in ocr_results.get(p, []):
            src = str(item.get("text", "")).strip()
            vi = str(item.get("vi_text", "")).strip()
            if src and vi:
                pairs.append((src, vi))
                if len(pairs) >= max_lines:
                    return pairs
    return pairs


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
        target_language: str | None = None,
        translation_provider: str | None = None,
        enter_edit_after: bool = False,
    ) -> dict[str, Any]:
        s = self._state
        with s._lock:
            source_lang = normalize_source_language(s._config.source_language)
            eff_target = (
                normalize_target_language(target_language)
                if target_language is not None
                else normalize_target_language(s._config.target_language)
            )
            if source_lang == eff_target:
                raise ValueError("Ngôn ngữ nguồn và ngôn ngữ đích đang giống nhau — không cần dịch.")
            if not s.ocr_results:
                raise ValueError("Chưa có dữ liệu OCR để dịch.")
            eff_provider = (
                normalize_translation_provider(translation_provider)
                if translation_provider is not None
                else normalize_translation_provider(s._config.translation_provider)
            )
            is_agy = eff_provider == TRANSLATION_PROVIDER_AGY_CLI
            current_tr_model = s._config.translation_model.strip() or s._config.model
            current_agy_model = s._config.agy_translation_model.strip() or DEFAULT_AGY_TRANSLATION_MODEL
            current_tr_thinking = s._config.translation_thinking_level.strip() or s._config.thinking_level
            req_model = (model or "").strip()
            req_thinking = (thinking or "").strip()
            patch_updates: dict[str, Any] = {}
            if translation_provider is not None and eff_provider != normalize_translation_provider(
                s._config.translation_provider
            ):
                patch_updates["translation_provider"] = eff_provider
            if is_agy:
                eff_model = req_model or current_agy_model
                eff_thinking = current_tr_thinking
                if req_model and req_model != current_agy_model:
                    patch_updates["agy_translation_model"] = req_model
            else:
                eff_model = req_model or current_tr_model
                eff_thinking = req_thinking or current_tr_thinking
                if req_model and req_model != current_tr_model:
                    patch_updates["translation_model"] = req_model
                if req_thinking and req_thinking != current_tr_thinking:
                    patch_updates["translation_thinking_level"] = req_thinking
            if target_language is not None and eff_target != normalize_target_language(s._config.target_language):
                patch_updates["target_language"] = eff_target
            if patch_updates:
                s._config = apply_config_patch(s._config, patch_updates)
                save_config(s._config_file, s._config, on_error=s.log)
            cfg = s._ocr.build_runtime_config(
                model_override=None if is_agy else eff_model,
                thinking_override=None if is_agy else eff_thinking,
            )
            if not is_agy and not cfg.api_key:
                raise ValueError("Chưa nhập API Key.")
            if scope == "page":
                if not isinstance(page_index, int) or isinstance(page_index, bool) or page_index not in s.ocr_results:
                    raise ValueError(
                        "Invalid page_index for scope='page'."
                        if s._config.ui_language == "en"
                        else "page_index không hợp lệ cho chế độ dịch 1 trang."
                    )
                target_pages = [page_index]
            else:
                target_pages = sorted(s.ocr_results.keys())
            s._workspace.start_translation()
            key_pool = None if is_agy else s.build_key_pool()
            s._active_key_pool = key_pool
            redact_keys = (cfg.api_key, *cfg.ocr_api_keys)
            hon = normalize_honorifics_mode(honorifics_mode or s._config.translation_honorifics)
            if context_text is None:
                context_text = (
                    s._config.translation_context_text.strip()
                    if s._config.translation_context_enabled
                    else ""
                )
            s._last_translation_settings = {
                "translation_provider": eff_provider,
                "model": eff_model,
                "thinking": eff_thinking,
                "honorifics_mode": hon,
                "context_text": context_text,
            }
            plain_text_snapshots = {
                p: [str(it.get("text", "")) for it in s.ocr_results[p]]
                for p in target_pages
                if p in s.ocr_results
            }
            snapshot_results = {
                p: s.doc.with_furigana(p, copy.deepcopy(s.ocr_results[p]))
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
            ui_lang = s._config.ui_language
            s.status_text = "Translating..." if ui_lang == "en" else "Đang dịch..."
        s.publish("state", s.get_snapshot())

        def _worker() -> None:
            client = None
            crashed = False
            had_error = False
            try:
                if is_agy:
                    res = translate_chapter(
                        client=None,
                        model=eff_model,
                        thinking_level="",
                        supports_thinking=False,
                        ocr_results=snapshot_results,
                        target_pages=target_pages,
                        cancel_event=cancel_ev,
                        honorifics_mode=hon,
                        custom_context=context_text,
                        enable_global_brief=(scope != "page"),
                        on_status=lambda msg: s.publish("progress", {"status_text": msg}),
                        on_log=s.log,
                        source_language=source_lang,
                        target_language=eff_target,
                        ui_language=ui_lang,
                        translation_provider=TRANSLATION_PROVIDER_AGY_CLI,
                    )
                else:
                    from google import genai

                    res = translate_chapter(
                        client=None,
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
                        client_factory=lambda k: create_genai_client(
                            k,
                            api_mode=cfg.api_mode,
                            genai_module=genai,
                            timeout_ms=TRANSLATION_GENAI_TIMEOUT_MS,
                        ),
                        on_status=lambda msg: s.publish("progress", {"status_text": msg}),
                        on_log=s.log,
                        source_language=source_lang,
                        target_language=eff_target,
                        ui_language=ui_lang,
                    )
                had_error = bool(res.error_message) or bool(res.failed_pages)
                with s._lock:
                    # A cancelled run is detached (cancel_translation cleared the owner
                    # event): drop its results instead of overwriting the user's data.
                    if s._translate_cancel_event is cancel_ev:
                        for p, vi_lines in res.translations.items():
                            snap_texts = plain_text_snapshots.get(p)
                            cur_items = s.ocr_results.get(p)
                            if (
                                snap_texts is not None
                                and cur_items is not None
                                and [str(it.get("text", "")) for it in cur_items] != snap_texts
                            ):
                                s.log(
                                    f"⚠️ Page {p + 1} changed during translation; skipped applying stale lines."
                                    if ui_lang == "en"
                                    else f"⚠️ Trang {p + 1} đã được sửa trong lúc dịch; bỏ qua ghi đè."
                                )
                                continue
                            s.doc.apply_page_translation(p, vi_lines)
                        if res.error_message:
                            if ui_lang == "en":
                                s.status_text = (
                                    f"Translation error ({len(res.completed_pages)} pages done): {res.error_message}"
                                    if res.completed_pages
                                    else f"Translation error: {res.error_message}"
                                )
                            else:
                                s.status_text = (
                                    f"Lỗi dịch ({len(res.completed_pages)} trang xong): {res.error_message}"
                                    if res.completed_pages
                                    else f"Lỗi dịch: {res.error_message}"
                                )
                        elif res.failed_pages:
                            if ui_lang == "en":
                                s.status_text = (
                                    f"Translated {len(res.completed_pages)} pages "
                                    f"({len(res.failed_pages)} failed)"
                                )
                            else:
                                s.status_text = (
                                    f"Đã dịch {len(res.completed_pages)} trang "
                                    f"({len(res.failed_pages)} trang lỗi)"
                                )
                        else:
                            s.status_text = (
                                f"Translation complete ({len(res.completed_pages)} pages)"
                                if ui_lang == "en"
                                else f"Đã dịch xong ({len(res.completed_pages)} trang)"
                            )
                if res.error_message:
                    s.log(
                        f"❌ Translation error: {res.error_message}"
                        if ui_lang == "en"
                        else f"❌ Lỗi dịch: {res.error_message}"
                    )
            except Exception as exc:
                crashed = True
                safe_err = redact_secrets(str(exc), redact_keys).strip() or type(exc).__name__
                s.log(
                    f"❌ Translation error: {safe_err}"
                    if ui_lang == "en"
                    else f"❌ Lỗi dịch: {safe_err}"
                )
                with s._lock:
                    if s._translate_cancel_event is cancel_ev:
                        s.status_text = (
                            f"Translation error: {safe_err}"
                            if ui_lang == "en"
                            else f"Lỗi dịch: {safe_err}"
                        )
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
                            s.doc.ensure_page_history(0)
                        s._active_key_pool = None
                        s._translate_cancel_event = None
                        s._job_meta = JobSnapshot(kind=JobKind.IDLE)
                if owner:
                    s._edit.persist_checkpoint()
                    done_kind = "translate_error" if (crashed or had_error) else "translate"
                    s.publish("job_done", {"kind": done_kind, "snapshot": s.get_snapshot()})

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
                    s.doc.ensure_page_history(0)
                s._active_key_pool = None
                s._job_meta = JobSnapshot(kind=JobKind.IDLE)
                s.status_text = "Translation cancelled" if s.is_en else "Đã hủy dịch"
        if ev is not None:
            ev.set()
        if changed:
            s._edit.persist_checkpoint()
            s.publish("job_done", {"kind": "translate_cancelled", "snapshot": s.get_snapshot()})
        return {"cancelling": bool(changed)}

    def maybe_translate_region_items(
        self,
        page_index: int,
        new_items: list[dict[str, Any]],
        *,
        cancel_event: threading.Event | None = None,
    ) -> list[dict[str, Any]]:
        """Auto-translate ONLY newly cropped region items when the chapter already has translations."""
        if not new_items:
            return new_items
        if cancel_event is not None and cancel_event.is_set():
            return new_items
        s = self._state
        with s._lock:
            source_lang = normalize_source_language(s._config.source_language)
            eff_target = normalize_target_language(s._config.target_language)
            policy = resolve_translation_policy(
                s._config.translation_mode,
                s._config.prompt_mode,
                source_language=source_lang,
                target_language=eff_target,
            )
            if not policy.enabled or not has_any_translation(s.ocr_results):
                return new_items

            last = dict(getattr(s, "_last_translation_settings", {}) or {})
            eff_provider = normalize_translation_provider(
                last.get("translation_provider") or s._config.translation_provider
            )
            is_agy = eff_provider == TRANSLATION_PROVIDER_AGY_CLI
            eff_model = (
                (s._config.agy_translation_model.strip() or DEFAULT_AGY_TRANSLATION_MODEL)
                if is_agy
                else (s._config.translation_model.strip() or s._config.model)
            )
            eff_thinking = s._config.translation_thinking_level.strip() or s._config.thinking_level
            cfg = s._ocr.build_runtime_config(
                model_override=None if is_agy else eff_model,
                thinking_override=None if is_agy else eff_thinking,
            )
            if not is_agy and cfg.supports_thinking and cfg.thinking_level in ("medium", "high", "xhigh"):
                cfg = s._ocr.build_runtime_config(
                    model_override=eff_model,
                    thinking_override=REGION_TRANSLATION_MAX_THINKING,
                )
            if not is_agy and not cfg.api_key and not cfg.ocr_api_keys:
                return new_items
            hon = normalize_honorifics_mode(last.get("honorifics_mode") or s._config.translation_honorifics)
            if "context_text" in last:
                context_text = str(last["context_text"] or "")
            else:
                context_text = (
                    s._config.translation_context_text.strip()
                    if s._config.translation_context_enabled
                    else ""
                )
            key_pool = None if is_agy else s.build_key_pool()
            context_tail = _collect_region_context_tail(
                s.ocr_results,
                page_index,
                max_lines=REGION_TRANSLATION_CONTEXT_LINES,
            )
            ui_lang = s._config.ui_language

        s.publish("progress", {
            "status_text": (
                "Auto-translating cropped region..."
                if ui_lang == "en"
                else "Đang tự động dịch vùng vừa khoanh..."
            )
        })
        try:
            if is_agy:
                res = translate_chapter(
                    client=None,
                    model=eff_model,
                    thinking_level="",
                    supports_thinking=False,
                    ocr_results={page_index: copy.deepcopy(new_items)},
                    target_pages=[page_index],
                    cancel_event=cancel_event,
                    honorifics_mode=hon,
                    custom_context=context_text,
                    on_log=s.log,
                    source_language=source_lang,
                    target_language=eff_target,
                    initial_context_tail=context_tail,
                    ui_language=ui_lang,
                    translation_provider=TRANSLATION_PROVIDER_AGY_CLI,
                )
            else:
                from google import genai

                res = translate_chapter(
                    client=None,
                    model=cfg.model,
                    thinking_level=cfg.thinking_level,
                    supports_thinking=cfg.supports_thinking,
                    ocr_results={page_index: copy.deepcopy(new_items)},
                    target_pages=[page_index],
                    cancel_event=cancel_event,
                    api_key=cfg.api_key,
                    honorifics_mode=hon,
                    custom_context=context_text,
                    key_pool=key_pool,
                    client_factory=lambda k: create_genai_client(k, api_mode=cfg.api_mode, genai_module=genai),
                    on_log=s.log,
                    source_language=source_lang,
                    target_language=eff_target,
                    initial_context_tail=context_tail,
                    ui_language=ui_lang,
                )
        except Exception as exc:
            if ui_lang == "en":
                s.log(f"⚠️ Cropped region OCR'd, but auto-translate failed: {exc}")
            else:
                s.log(f"⚠️ Đã OCR vùng khoanh nhưng tự động dịch lỗi: {exc}")
            return new_items

        vi_lines = res.translations.get(page_index)
        if not vi_lines or page_index in res.failed_pages:
            err_msg = res.error_message or (
                "no valid translation received" if ui_lang == "en" else "không nhận được bản dịch hợp lệ"
            )
            if ui_lang == "en":
                s.log(f"⚠️ Cropped region OCR'd, but auto-translate failed: {err_msg}")
            else:
                s.log(f"⚠️ Đã OCR vùng khoanh nhưng tự động dịch lỗi: {err_msg}")
            return new_items

        translated = copy.deepcopy(new_items)
        for i, item in enumerate(translated):
            if i < len(vi_lines):
                item["vi_text"] = vi_lines[i]
        return translated
