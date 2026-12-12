"""Post-OCR and in-editor Japanese-to-Vietnamese translation workflow mixin."""

from __future__ import annotations

import copy
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Sequence

import customtkinter as ctk

from ObyG.core.config import (
    DEFAULT_HONORIFICS_MODE,
    HONORIFICS_LABELS,
    HONORIFICS_MODES,
    PROMPT_MODE_MANGA_VI,
    THINKING_OPTIONS,
    TRANSLATION_MODE_AFTER,
    TRANSLATION_MODE_BEFORE,
    TRANSLATION_MODE_NONE,
    normalize_honorifics_mode,
    normalize_prompt_mode,
    normalize_translation_mode,
    save_checkpoint,
)
from ObyG.core.gemini_client import create_genai_client
from ObyG.core.image_utils import build_page_checkpoint_keys
from ObyG.core.key_pool import ApiKeyPool
from ObyG.core.translator import TranslationResult, load_context_text_file, translate_chapter
from ObyG.ui.dropdown import MenuAction, MenuDrilldown, MenuSection, MenuSeparator, ModernPopupMenu
from ObyG.ui.theme import (
    BG_INPUT,
    BG_PANEL,
    BORDER,
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    BTN_PR_HOVER,
    CORNER,
    CORNER_PANEL,
    FONT_BODY,
    FONT_BUTTON,
    FONT_CAPTION,
    FONT_TITLE,
    LOG_COLOR_ERROR,
    TEXT_MAIN,
    TEXT_MUTED,
    TEXT_ON_ACCENT,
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
        ws = getattr(self, "workspace", None)
        if ws is not None:
            if active:
                ws.start_translation()
            else:
                ws.finish_translation(enter_edit=False)
        else:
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

    def _resolve_translate_key_pool(self, primary_key: str) -> tuple[str, ...]:
        resolve_fn = getattr(self, "_resolve_all_api_keys", None)
        if resolve_fn is not None:
            keys = resolve_fn()
            if keys:
                return keys
        return (primary_key,) if primary_key else ()

    def start_post_ocr_translation(self) -> None:
        """Translate full chapter on main panel before entering Edit Mode."""
        api_key, model_name, thinking_level, supports_thinking, api_mode = self._resolve_translate_config()
        if not self._validate_api_key(api_key, "Dịch"):
            self.enter_edit_mode(just_translated=False)
            return
        all_keys = self._resolve_translate_key_pool(api_key)
        effective_primary = all_keys[0] if all_keys else api_key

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
            honorifics_mode = self._get_honorifics_mode()
            custom_context = self._get_active_translation_context()

            def _on_status(msg: str) -> None:
                self.after(
                    0,
                    lambda m=msg: (
                        self.lbl_status_main.configure(text=m, text_color=TEXT_MAIN)
                        if hasattr(self, "lbl_status_main")
                        else None
                    ),
                )

            try:
                pool = ApiKeyPool(all_keys, overrides=getattr(self, "rpm_overrides", {}))
                promote_fn = getattr(self, "_promote_primary_key_on_failure", None)
                result = translate_chapter(
                    client=None,
                    model=model_name,
                    thinking_level=thinking_level,
                    supports_thinking=supports_thinking,
                    ocr_results=snapshot_results,
                    target_pages=None,
                    cancel_event=cancel_event,
                    on_chunk_progress=_on_chunk_progress,
                    api_key=effective_primary,
                    honorifics_mode=honorifics_mode,
                    custom_context=custom_context,
                    enable_global_brief=True,
                    on_status=_on_status,
                    key_pool=pool,
                    client_factory=lambda k: create_genai_client(k, api_mode=api_mode),
                    on_key_disabled=(
                        (
                            lambda fk, rsn, rep: self.after(
                                0,
                                lambda f=fk, r=rsn, p=rep: promote_fn(f, replacement_key=p, reason=r),
                            )
                        )
                        if promote_fn is not None
                        else None
                    ),
                    on_log=getattr(self, "log", None),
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
                items = self.ocr_results[idx]
                pages_payload[label] = self._with_furigana(idx, items) if hasattr(self, "_with_furigana") else items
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
    def _get_honorifics_mode(self) -> str:
        combo = self.__dict__.get("combo_honorifics")
        if combo is not None:
            return normalize_honorifics_mode(combo.get())
        return normalize_honorifics_mode(getattr(self, "translation_honorifics", DEFAULT_HONORIFICS_MODE))

    def _set_honorifics_mode(self, mode: str) -> None:
        normalized = normalize_honorifics_mode(mode)
        self.translation_honorifics = normalized
        combo = self.__dict__.get("combo_honorifics")
        if combo is not None:
            try:
                combo.set(HONORIFICS_LABELS[normalized])
            except (tk.TclError, AttributeError):
                pass
        if hasattr(self, "save_settings"):
            self.save_settings()

    def _get_active_translation_context(self) -> str:
        if not bool(getattr(self, "translation_context_enabled", False)):
            return ""
        return str(getattr(self, "translation_context_text", "") or "").strip()

    def _refresh_translation_context_button(self) -> None:
        btn = self.__dict__.get("btn_translation_context")
        if btn is None:
            return
        active = bool(getattr(self, "translation_context_enabled", False)) and bool(
            str(getattr(self, "translation_context_text", "") or "").strip()
        )
        try:
            btn.configure(text="Context dịch (Bật)" if active else "Context dịch...")
        except (tk.TclError, AttributeError):
            pass

    def open_translation_context_dialog(self) -> None:
        """Open modal dialog for editing or loading (.txt/.md) custom translation context."""
        dialog = ctk.CTkToplevel(self)
        dialog.title("Context bổ sung khi dịch")
        dialog.geometry("540x430")
        dialog.minsize(420, 340)
        try:
            dialog.transient(self)
            dialog.grab_set()
        except tk.TclError:
            pass

        container = ctk.CTkFrame(dialog, fg_color=BG_PANEL, corner_radius=CORNER_PANEL)
        container.pack(fill="both", expand=True, padx=12, pady=12)

        enabled_var = tk.BooleanVar(value=bool(getattr(self, "translation_context_enabled", False)))
        chk_enable = ctk.CTkCheckBox(
            container,
            text="Bật gửi Context bổ sung khi dịch",
            variable=enabled_var,
            font=FONT_TITLE,
            text_color=TEXT_MAIN,
        )
        chk_enable.pack(anchor="w", padx=12, pady=(12, 6))

        lbl_hint = ctk.CTkLabel(
            container,
            text="Nhập tên nhân vật, cách xưng hô, thuật ngữ, giọng văn hoặc nạp từ file .txt / .md:",
            font=FONT_CAPTION,
            text_color=TEXT_MUTED,
            anchor="w",
        )
        lbl_hint.pack(fill="x", padx=12, pady=(0, 6))

        textbox = ctk.CTkTextbox(
            container,
            font=FONT_BODY,
            fg_color=BG_INPUT,
            text_color=TEXT_MAIN,
            border_width=1,
            border_color=BORDER,
            wrap="word",
        )
        textbox.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        existing = str(getattr(self, "translation_context_text", "") or "")
        if existing:
            textbox.insert("1.0", existing)

        btn_row = ctk.CTkFrame(container, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(0, 12))

        def _on_load_file() -> None:
            file_path = filedialog.askopenfilename(
                parent=dialog,
                title="Chọn file Context (.txt / .md)",
                filetypes=[("Text / Markdown", "*.txt *.md"), ("All files", "*.*")],
            )
            if not file_path:
                return
            try:
                content = load_context_text_file(file_path)
            except ValueError as exc:
                messagebox.showerror("Lỗi đọc file Context", str(exc), parent=dialog)
                return
            textbox.delete("1.0", "end")
            textbox.insert("1.0", content)
            enabled_var.set(True)

        def _on_clear() -> None:
            textbox.delete("1.0", "end")

        def _on_save() -> None:
            self.translation_context_enabled = bool(enabled_var.get())
            self.translation_context_text = textbox.get("1.0", "end").strip()
            self._refresh_translation_context_button()
            if hasattr(self, "save_settings"):
                self.save_settings()
            dialog.destroy()

        ctk.CTkButton(
            btn_row,
            text="Nạp từ file (.txt / .md)",
            height=30,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=_on_load_file,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text="Xóa nhanh",
            height=30,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=_on_clear,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row,
            text="Lưu",
            width=76,
            height=30,
            corner_radius=CORNER,
            fg_color=BTN_PRIMARY,
            hover_color=BTN_PR_HOVER,
            text_color=TEXT_ON_ACCENT,
            font=FONT_BUTTON,
            command=_on_save,
        ).pack(side="right", padx=(6, 0))

        ctk.CTkButton(
            btn_row,
            text="Hủy",
            width=68,
            height=30,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=dialog.destroy,
        ).pack(side="right")

    def _set_translate_overrides(self, model_name: str | None, thinking_level: str | None) -> None:
        self.translate_model_override = model_name
        self.translate_thinking_override = thinking_level

    def show_translate_options_menu(self, event=None) -> None:
        if not getattr(self, "is_edit_mode", False) or getattr(self, "is_reocr_running", False) or getattr(self, "is_translating", False):
            return
        main_model = self.combo_model.get()
        override_model = getattr(self, "translate_model_override", None)
        override_think = getattr(self, "translate_thinking_override", None)
        active_model = override_model or main_model
        active_think = override_think or self.combo_thinking.get()
        is_default = override_model is None and override_think is None

        model_items = [
            MenuAction(
                label=m_name,
                checked=(override_model == m_name),
                command=lambda n=m_name: self._set_translate_overrides(n, getattr(self, "translate_thinking_override", None)),
            )
            for m_name in self.model_options
        ]
        entries: list = [
            MenuSection("PHẠM VI DỊCH"),
            MenuAction("Dịch cả chương", command=lambda: self.trigger_translate_in_edit_mode(scope="all")),
            MenuAction("Dịch các trang chưa dịch", command=lambda: self.trigger_translate_in_edit_mode(scope="untranslated")),
            MenuAction("Dịch lại trang này", command=lambda: self.trigger_translate_in_edit_mode(scope="current_page")),
            MenuSeparator(),
            MenuSection("CẤU HÌNH DỊCH"),
            MenuAction(
                label=f"Mặc định ({main_model})",
                checked=is_default,
                command=lambda: self._set_translate_overrides(None, None),
            ),
            MenuDrilldown(
                label="Model dịch",
                value_hint=active_model,
                title="Chọn Model dịch",
                items=model_items,
            ),
        ]

        opt = self.model_options.get(active_model)
        if opt is None or opt.supports_thinking:
            think_items = [
                MenuAction(
                    label=lvl,
                    checked=(override_think == lvl),
                    command=lambda lv=lvl: self._set_translate_overrides(getattr(self, "translate_model_override", None), lv),
                )
                for lvl in THINKING_OPTIONS
            ]
            entries.append(
                MenuDrilldown(
                    label="Thinking Level",
                    value_hint=active_think,
                    title="Chọn Thinking Level",
                    items=think_items,
                )
            )

        active_hon = self._get_honorifics_mode()
        hon_items = [
            MenuAction(
                label=HONORIFICS_LABELS[m],
                checked=(active_hon == m),
                command=lambda mode=m: self._set_honorifics_mode(mode),
            )
            for m in HONORIFICS_MODES
        ]
        entries.extend(
            [
                MenuDrilldown(
                    label="Hậu tố tiếng Nhật",
                    value_hint=HONORIFICS_LABELS[active_hon],
                    title="Chọn xử lý hậu tố tiếng Nhật",
                    items=hon_items,
                ),
                MenuAction(
                    label="Context bổ sung...",
                    checked=bool(self._get_active_translation_context()),
                    command=self.open_translation_context_dialog,
                ),
            ]
        )

        menu = ModernPopupMenu(self, entries, min_width=250, trigger_widget=getattr(self, "btn_translate_menu", None))
        if event is not None:
            menu.show_at(event.x_root, event.y_root)
        elif hasattr(self, "btn_translate_menu"):
            menu.show_below(self.btn_translate_menu)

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
        all_keys = self._resolve_translate_key_pool(api_key)
        effective_primary = all_keys[0] if all_keys else api_key

        cancel_event = threading.Event()
        self._translate_cancel_event = cancel_event
        self._set_translate_busy(True)
        snapshot_results = copy.deepcopy(self.ocr_results)

        def _worker() -> None:
            honorifics_mode = self._get_honorifics_mode()
            custom_context = self._get_active_translation_context()

            def _on_status(msg: str) -> None:
                self.after(
                    0,
                    lambda m=msg: (
                        self.lbl_reocr_status.configure(text=m)
                        if hasattr(self, "lbl_reocr_status")
                        else None
                    ),
                )

            try:
                pool = ApiKeyPool(all_keys, overrides=getattr(self, "rpm_overrides", {}))
                promote_fn = getattr(self, "_promote_primary_key_on_failure", None)
                result = translate_chapter(
                    client=None,
                    model=model_name,
                    thinking_level=thinking_level,
                    supports_thinking=supports_thinking,
                    ocr_results=snapshot_results,
                    target_pages=target_pages,
                    cancel_event=cancel_event,
                    api_key=effective_primary,
                    honorifics_mode=honorifics_mode,
                    custom_context=custom_context,
                    enable_global_brief=True,
                    on_status=_on_status,
                    key_pool=pool,
                    client_factory=lambda k: create_genai_client(k, api_mode=api_mode),
                    on_key_disabled=(
                        (
                            lambda fk, rsn, rep: self.after(
                                0,
                                lambda f=fk, r=rsn, p=rep: promote_fn(f, replacement_key=p, reason=r),
                            )
                        )
                        if promote_fn is not None
                        else None
                    ),
                    on_log=getattr(self, "log", None),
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
