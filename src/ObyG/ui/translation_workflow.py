"""Post-OCR and in-editor Japanese-to-Vietnamese translation workflow mixin."""

from __future__ import annotations

import copy
import threading
import tkinter as tk
from tkinter import messagebox
from typing import Sequence

from ObyG.core.config import (
    PROMPT_MODE_MANGA_VI,
    THINKING_OPTIONS,
    TRANSLATION_MODE_AFTER,
    TRANSLATION_MODE_BEFORE,
    TRANSLATION_MODE_NONE,
    normalize_prompt_mode,
    normalize_translation_mode,
    save_checkpoint,
)
from ObyG.core.gemini_client import create_genai_client
from ObyG.core.image_utils import build_page_checkpoint_keys
from ObyG.core.translator import TranslationResult, translate_chapter
from ObyG.ui.theme import (
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    LOG_COLOR_ERROR,
    TEXT_MAIN,
    TEXT_MUTED,
    TEXT_ON_ACCENT,
    menu_style,
)


class TranslationWorkflowMixin:
    """Mixin orchestrating post-OCR translation prompt, worker thread, cancel, and Edit Mode translate menu."""

    def _has_translatable_japanese_text(self) -> bool:
        for items in getattr(self, "ocr_results", {}).values():
            for item in items:
                if str(item.get("text", "")).strip():
                    return True
        return False

    def _get_effective_translation_mode(self) -> str:
        prompt_combo = self.__dict__.get("combo_prompt_mode")
        if prompt_combo is not None and normalize_prompt_mode(prompt_combo.get()) == PROMPT_MODE_MANGA_VI:
            return TRANSLATION_MODE_NONE
        trans_combo = self.__dict__.get("combo_translation_mode")
        if trans_combo is not None:
            return normalize_translation_mode(trans_combo.get())
        if "translation_mode" in self.__dict__:
            return normalize_translation_mode(self.__dict__["translation_mode"])
        return TRANSLATION_MODE_AFTER

    def _maybe_prompt_and_translate(self) -> None:
        """Start post-OCR translation immediately when configured to 'before', otherwise enter Edit Mode."""
        if self._get_effective_translation_mode() == TRANSLATION_MODE_BEFORE and self._has_translatable_japanese_text():
            self.start_post_ocr_translation()
        else:
            self.enter_edit_mode(just_translated=False)

    def _resolve_translate_config(self) -> tuple[str, str, str, bool, str]:
        """Return (api_key, model_name, thinking_level, supports_thinking, api_mode)."""
        cfg = self._build_runtime_config()
        model_name = getattr(self, "translate_model_override", None) or cfg.model
        thinking_level = getattr(self, "translate_thinking_override", None) or cfg.thinking_level
        opt = getattr(self, "model_options", {}).get(model_name)
        supports_thinking = opt.supports_thinking if opt is not None else cfg.supports_thinking
        return cfg.api_key, model_name, thinking_level, supports_thinking, cfg.api_mode

    def _set_main_translating_ui(self, active: bool) -> None:
        self.is_translating = active
        if active:
            self.set_config_controls_state("disabled")
            if hasattr(self, "btn_start"):
                self.btn_start.configure(state="disabled")
            if hasattr(self, "btn_pause"):
                self.btn_pause.configure(state="disabled")
            if hasattr(self, "btn_stop") and self.btn_stop is not None:
                self.btn_stop.configure(
                    state="normal",
                    text="Hủy dịch",
                    command=self.cancel_translation,
                    fg_color=LOG_COLOR_ERROR,
                    text_color=TEXT_ON_ACCENT,
                )
            if hasattr(self, "lbl_status_main"):
                self.lbl_status_main.configure(text="Đang dịch...", text_color=TEXT_MAIN)
        else:
            if hasattr(self, "btn_stop") and self.btn_stop is not None:
                self.btn_stop.configure(
                    state="disabled",
                    text="Dừng & xem",
                    command=self.stop_and_review,
                    fg_color=BTN_IDLE,
                    text_color=TEXT_MAIN,
                )

    def cancel_translation(self) -> None:
        ev = getattr(self, "_translate_cancel_event", None)
        if ev is not None:
            ev.set()
        if hasattr(self, "lbl_status_main") and not getattr(self, "is_edit_mode", False):
            self.lbl_status_main.configure(text="Đang hủy dịch...", text_color=TEXT_MUTED)
        if hasattr(self, "lbl_reocr_status") and getattr(self, "is_edit_mode", False):
            self.lbl_reocr_status.configure(text="Đang hủy dịch...")

    def start_post_ocr_translation(self) -> None:
        """Translate full chapter on main panel before entering Edit Mode."""
        api_key, model_name, thinking_level, supports_thinking, api_mode = self._resolve_translate_config()
        if not self._validate_api_key(api_key, "Dịch"):
            self.enter_edit_mode(just_translated=False)
            return

        cancel_event = threading.Event()
        self._translate_cancel_event = cancel_event
        self._set_main_translating_ui(True)
        snapshot_results = copy.deepcopy(self.ocr_results)
        self.log(f"🌐 Bắt đầu dịch toàn chương sang tiếng Việt ({model_name})...")

        def _on_chunk_progress(chunk_idx: int, total_chunks: int) -> None:
            if total_chunks > 1:
                self.after(
                    0,
                    lambda c=chunk_idx, t=total_chunks: (
                        self.lbl_status_main.configure(text=f"Đang dịch... (lô {c}/{t})", text_color=TEXT_MAIN)
                        if hasattr(self, "lbl_status_main")
                        else None
                    ),
                )

        def _worker() -> None:
            try:
                client = create_genai_client(api_key, api_mode=api_mode)
                result = translate_chapter(
                    client=client,
                    model=model_name,
                    thinking_level=thinking_level,
                    supports_thinking=supports_thinking,
                    ocr_results=snapshot_results,
                    target_pages=None,
                    cancel_event=cancel_event,
                    on_chunk_progress=_on_chunk_progress,
                    api_key=api_key,
                )
            except Exception as exc:
                result = TranslationResult(error_message=str(exc))

            def _finish_on_ui() -> None:
                self._translate_cancel_event = None
                self._set_main_translating_ui(False)
                applied = self._apply_translation_result(result)
                self.enter_edit_mode(just_translated=applied)
                self._notify_translation_outcome(result)

            self.after(0, _finish_on_ui)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_translation_result(self, result: TranslationResult) -> bool:
        """Merge translated vi_text lines into ocr_results & original_ocr_results and persist checkpoint."""
        if not result.translations:
            return False

        for page_idx, vi_lines in result.translations.items():
            items = self.ocr_results.get(page_idx, [])
            orig_items = self.original_ocr_results.get(page_idx, [])
            for i, vi_line in enumerate(vi_lines):
                if i < len(items):
                    if vi_line:
                        items[i]["vi_text"] = vi_line
                    else:
                        items[i].pop("vi_text", None)
                if i < len(orig_items):
                    if vi_line:
                        orig_items[i]["vi_text"] = vi_line
                    else:
                        orig_items[i].pop("vi_text", None)

        self._persist_translation_checkpoint()
        return True

    def _persist_translation_checkpoint(self) -> None:
        cp_file = getattr(self, "active_checkpoint_file", None)
        image_files = getattr(self, "image_files", [])
        if cp_file is None or not image_files:
            return
        keys = build_page_checkpoint_keys(image_files)
        pages_payload: dict[str, list[dict]] = {}
        for idx, label in enumerate(keys):
            if idx in self.ocr_results:
                pages_payload[label] = self.ocr_results[idx]
        if pages_payload:
            save_checkpoint(cp_file, pages_payload, on_error=self.log)

    def _notify_translation_outcome(self, result: TranslationResult) -> None:
        if result.cancelled:
            self.log(f"⏹️ Đã hủy dịch ({len(result.completed_pages)} trang đã dịch xong).")
            messagebox.showinfo(
                "Đã hủy dịch",
                f"Đã dừng quá trình dịch. Đã giữ lại bản Nhật và {len(result.completed_pages)} trang đã dịch được.",
            )
            return
        if result.error_message:
            self.log(f"⚠️ Lỗi dịch: {result.error_message}")
            messagebox.showwarning(
                "Dịch chưa hoàn tất",
                f"Quá trình dịch gặp lỗi:\n{result.error_message}\n\n"
                "Bản Nhật vẫn được giữ nguyên. Bạn có thể bấm 'Dịch' trong màn hình chỉnh sửa để thử lại.",
            )
            return
        if result.mismatched_pages:
            pages_desc = ", ".join(str(p + 1) for p in sorted(result.mismatched_pages))
            self.log(f"⚠️ Lệch số dòng khi dịch ở trang: {pages_desc}")
            messagebox.showwarning(
                "Lưu ý số dòng dịch",
                f"Một số trang có số dòng dịch khác bản Nhật (trang: {pages_desc}).\n"
                "Hệ thống đã giữ đúng số dòng bản Nhật; bạn có thể sửa tay hoặc bấm 'Dịch lại trang'.",
            )
            return
        if result.completed_pages:
            self.log(f"✓ Đã dịch xong {len(result.completed_pages)} trang sang tiếng Việt.")

    # ================================
    # EDIT MODE TRANSLATE CONTROLS
    # ================================
    def _set_translate_overrides(self, model_name: str | None, thinking_level: str | None) -> None:
        self.translate_model_override = model_name
        self.translate_thinking_override = thinking_level

    def show_translate_options_menu(self, event=None) -> None:
        if not getattr(self, "is_edit_mode", False) or getattr(self, "is_reocr_running", False) or getattr(self, "is_translating", False):
            return
        style = menu_style(self)
        menu = tk.Menu(self, **style)
        menu.add_command(
            label="Dịch cả chương",
            command=lambda: self.trigger_translate_in_edit_mode(scope="all"),
        )
        menu.add_command(
            label="Dịch các trang chưa dịch",
            command=lambda: self.trigger_translate_in_edit_mode(scope="untranslated"),
        )
        menu.add_command(
            label="Dịch lại trang này",
            command=lambda: self.trigger_translate_in_edit_mode(scope="current_page"),
        )
        menu.add_separator()

        main_model = self.combo_model.get()
        menu.add_command(
            label=f"Model mặc định ({main_model})",
            command=lambda: self._set_translate_overrides(None, None),
        )
        model_menu = tk.Menu(menu, **style)
        for m_name in self.model_options:
            prefix = "✓ " if getattr(self, "translate_model_override", None) == m_name else "   "
            model_menu.add_command(
                label=f"{prefix}{m_name}",
                command=lambda n=m_name: self._set_translate_overrides(n, getattr(self, "translate_thinking_override", None)),
            )
        menu.add_cascade(label="Chọn Model dịch", menu=model_menu)

        active_model = getattr(self, "translate_model_override", None) or main_model
        opt = self.model_options.get(active_model)
        if opt is None or opt.supports_thinking:
            think_menu = tk.Menu(menu, **style)
            for lvl in THINKING_OPTIONS:
                prefix = "✓ " if getattr(self, "translate_thinking_override", None) == lvl else "   "
                think_menu.add_command(
                    label=f"{prefix}{lvl}",
                    command=lambda lv=lvl: self._set_translate_overrides(getattr(self, "translate_model_override", None), lv),
                )
            menu.add_cascade(label="Chọn Thinking Level", menu=think_menu)

        try:
            if event is not None:
                menu.tk_popup(event.x_root, event.y_root)
            elif hasattr(self, "btn_translate_menu"):
                bx = self.btn_translate_menu.winfo_rootx()
                by = self.btn_translate_menu.winfo_rooty() + self.btn_translate_menu.winfo_height()
                menu.tk_popup(bx, by)
        finally:
            menu.grab_release()

    def _set_translate_busy(self, busy: bool) -> None:
        self.is_translating = busy
        state = "disabled" if busy else "normal"
        if hasattr(self, "lbl_reocr_status"):
            self.lbl_reocr_status.configure(text="Đang dịch..." if busy else "")
        for attr in (
            "btn_move_up", "btn_move_down", "btn_add_box", "btn_del_box", "btn_reset",
            "btn_reocr", "btn_reocr_menu", "btn_translate", "btn_translate_menu",
            "btn_save_draft", "btn_cancel_edit", "btn_done", "seg_export",
            "seg_trans_view", "btn_toggle_lang", "btn_crop_ocr", "btn_prev", "btn_next",
        ):
            widget = getattr(self, attr, None)
            if widget is not None:
                try:
                    widget.configure(state=state)
                except (tk.TclError, AttributeError):
                    pass
        if busy:
            for attr in ("btn_undo", "btn_redo", "btn_ruby"):
                widget = getattr(self, attr, None)
                if widget is not None:
                    widget.configure(state="disabled")
        else:
            if hasattr(self, "_update_undo_redo_buttons"):
                self._update_undo_redo_buttons()
            if hasattr(self, "_sync_ruby_view"):
                self._sync_ruby_view()
            idx = getattr(self, "current_img_index", 0)
            if hasattr(self, "btn_prev"):
                self.btn_prev.configure(state="normal" if idx > 0 else "disabled")
            if hasattr(self, "btn_next"):
                self.btn_next.configure(state="normal" if idx < len(self.image_files) - 1 else "disabled")
        if hasattr(self, "_sync_overlay_toggle_button"):
            self._sync_overlay_toggle_button()
        for row in getattr(self, "edit_rows", []):
            for key in ("entry", "jp_entry", "vi_entry"):
                w = row.get(key)
                if w is not None:
                    try:
                        w.configure(state=state)
                    except (tk.TclError, AttributeError):
                        pass

    def _select_target_pages_for_scope(self, scope: str) -> list[int]:
        if scope == "current_page":
            return [self.current_img_index]
        if scope == "untranslated":
            pages: list[int] = []
            for p, items in sorted(self.ocr_results.items()):
                has_jp = any(str(it.get("text", "")).strip() for it in items)
                has_vi = any(str(it.get("vi_text", "")).strip() for it in items)
                if has_jp and not has_vi:
                    pages.append(p)
            return pages
        return sorted(self.ocr_results.keys())

    def trigger_translate_in_edit_mode(self, scope: str = "untranslated") -> None:
        if not getattr(self, "is_edit_mode", False) or getattr(self, "is_reocr_running", False) or getattr(self, "is_translating", False):
            return
        if not getattr(self, "image_files", []):
            return

        self._flush_typing_snapshot()
        self.save_current_edit_text()
        target_pages = self._select_target_pages_for_scope(scope)
        if not target_pages and scope == "untranslated":
            target_pages = [self.current_img_index]

        api_key, model_name, thinking_level, supports_thinking, api_mode = self._resolve_translate_config()
        if not self._validate_api_key(api_key, "Dịch"):
            return

        cancel_event = threading.Event()
        self._translate_cancel_event = cancel_event
        self._set_translate_busy(True)
        snapshot_results = copy.deepcopy(self.ocr_results)

        def _worker() -> None:
            try:
                client = create_genai_client(api_key, api_mode=api_mode)
                result = translate_chapter(
                    client=client,
                    model=model_name,
                    thinking_level=thinking_level,
                    supports_thinking=supports_thinking,
                    ocr_results=snapshot_results,
                    target_pages=target_pages,
                    cancel_event=cancel_event,
                    api_key=api_key,
                )
            except Exception as exc:
                result = TranslationResult(error_message=str(exc))

            def _finish_on_ui() -> None:
                self._translate_cancel_event = None
                self._set_translate_busy(False)
                if not getattr(self, "is_edit_mode", False):
                    return
                applied = self._apply_translation_result(result)
                if applied:
                    if hasattr(self, "edit_histories"):
                        for p in result.translations:
                            self.edit_histories.pop(p, None)
                    if self.translation_view_mode == "toggle":
                        self.show_vi_in_toggle = True
                    if hasattr(self, "_sync_translation_view_controls"):
                        self._sync_translation_view_controls()
                    self.populate_edit_table(self.current_img_index)
                self._notify_translation_outcome(result)

            self.after(0, _finish_on_ui)

        threading.Thread(target=_worker, daemon=True).start()
