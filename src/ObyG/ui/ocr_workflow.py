"""OCR batch workflow, single-page Re-OCR/Region OCR workers, edit mode transitions, and export mixin."""

from __future__ import annotations

import copy
import os
from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

from google import genai
from google.genai import types

from ObyG.core.batch_runner import OcrBatchRunner, PageResult, ProgressSnapshot, format_progress_status
from ObyG.core.config import (
    CHECKPOINTS_DIR,
    MAX_PAGE_RETRIES,
    MAX_RECOMMENDED_BATCH_SIZE,
    MAX_RETRY_DELAY,
    REQUEST_DELAY,
    RuntimeBatchConfig,
    THINKING_OPTIONS,
    THINKING_UNSUPPORTED_LABEL,
    build_checkpoint_path,
    clear_checkpoint,
    load_checkpoint,
)
from ObyG.core.editor_state import append_edit_items, renumber_edit_items
from ObyG.core.export import build_default_export_path, format_chapter_export_text
from ObyG.core.gemini_client import (
    FatalOcrError,
    _sanitize_error_message,
    build_thinking_config_kwargs,
    create_genai_client,
    is_fatal_api_error,
)
from ObyG.core.image_utils import (
    OCR_TARGET_SIZE,
    enlarge_small_crop,
    normalize_crop_box_to_box_2d,
    prepare_cropped_image_bytes,
    prepare_image_bytes,
)
from ObyG.core.furigana import strip_ruby
from ObyG.ui.notify import notify_if_away
from ObyG.core.set_of_mark import build_request, marks_supported, save_raw_response
from ObyG.core.text_boxes import refine_boxes_with_ink
from ObyG.core.prompts import (
    OcrBoxItem,
    REGION_RUBY_PROMPT,
    SAFETY_SETTINGS,
    get_ocr_prompt,
    parse_ocr_response_items,
    parse_ocr_response_texts,
)
from ObyG.ui.theme import BORDER, BTN_IDLE, BTN_HOVER, BTN_PRIMARY, TEXT_MAIN, TEXT_MUTED, menu_style


class OcrWorkflowMixin:
    """Mixin for batch OCR orchestration, Re-OCR/Region OCR workers, and draft/final export."""

    # ================================
    # LUỒNG XỬ LÝ OCR
    # ================================
    def start_ocr_thread(self):
        api_key = self.entry_api.get().strip()
        if not self._validate_api_key(api_key, "starting OCR"):
            return
        if not self.image_files:
            return messagebox.showerror("Error", "Please load images first.")

        total_images = len(self.image_files)
        if total_images > MAX_RECOMMENDED_BATCH_SIZE:
            proceed = messagebox.askyesno(
                "Cảnh báo lô lớn",
                f"Bạn đang chọn {total_images} ảnh (khuyến nghị tối đa {MAX_RECOMMENDED_BATCH_SIZE} ảnh/lô). "
                "Bạn có muốn tiếp tục chạy không?",
            )
            if not proceed:
                return

        self._clear_edit_histories()
        checkpoint_file = build_checkpoint_path(CHECKPOINTS_DIR, self.image_files[0].parent)
        self.active_checkpoint_file = checkpoint_file
        initial_completed_pages = None
        if checkpoint_file.exists():
            cp = load_checkpoint(checkpoint_file, on_error=self.log)
            matched_count = sum(1 for p in self.image_files if p.name in cp.pages)
            if matched_count > 0:
                choice = messagebox.askyesnocancel(
                    "Phát hiện tiến trình cũ",
                    f"Đã hoàn tất {matched_count}/{total_images} ảnh trước đó.\n\n"
                    "- Yes: Tiếp tục từ chỗ dừng\n"
                    "- No: Chạy lại từ đầu\n"
                    "- Cancel: Hủy",
                )
                if choice is None:
                    return
                if choice is True:
                    initial_completed_pages = {p.name: cp.pages[p.name] for p in self.image_files if p.name in cp.pages}
                else:
                    clear_checkpoint(checkpoint_file, on_error=self.log)

        self.save_settings()
        self.is_running = True
        self.is_paused = False
        self.batch_start_time = time.time()
        self.ocr_results.clear()
        self.original_ocr_results.clear()
        self.__dict__.pop("page_ruby", None)

        self.set_config_controls_state("disabled")
        self.btn_start.configure(state="disabled", text="Processing...", fg_color=BTN_IDLE, text_color=TEXT_MUTED)
        self.btn_pause.configure(state="normal", text="Pause", fg_color=BTN_IDLE, hover_color=BTN_HOVER)
        self._set_stop_button("normal")

        runtime_cfg = self._build_runtime_config()
        effective_threads = min(runtime_cfg.num_threads, total_images)
        self.canvas_frame.configure(border_color=BTN_PRIMARY)
        self.progress_bar.set(0)
        self.lbl_status_main.configure(
            text=format_progress_status(0, total_images, effective_threads, None),
            text_color=TEXT_MAIN,
        )

        try:
            self.batch_runner = OcrBatchRunner(
                image_files=self.image_files,
                output_file=self.output_file,
                initial_config=runtime_cfg,
                ocr_page_fn=self._ocr_single_page,
                on_log=self.log,
                on_progress_snapshot=self._on_runner_progress_snapshot,
                on_page_completed=self._on_runner_page_completed,
                on_page_started=self._on_runner_page_started,
                on_complete=self._on_runner_complete,
                on_fatal_error=self._on_runner_fatal_error,
                checkpoint_file=checkpoint_file,
                initial_completed_pages=initial_completed_pages,
                request_delay=REQUEST_DELAY,
                max_retry_delay=MAX_RETRY_DELAY,
                clear_on_complete=False,
            )
            self.batch_runner.start()
            if hasattr(self, "_sync_page_nav"):
                self._sync_page_nav()  # no page switching while the batch runs
        except Exception as e:
            self.log(f"FATAL ERROR: {e}")
            self.reset_ui_after_ocr_fail()
            messagebox.showerror("Error", str(e))

    @staticmethod
    def _build_edit_items_from_parsed(parsed_items: list[dict], image_path: Path | None = None) -> list[dict]:
        if image_path is not None:
            # Gemini reads well but places boxes loosely: snap them onto the text's real ink.
            parsed_items = refine_boxes_with_ink(image_path, parsed_items)
        items: list[dict] = []
        for idx, parsed in enumerate(parsed_items, start=1):
            entry: dict = {"id": idx, "text": parsed["text"]}
            if parsed.get("box_2d") is not None:
                entry["box_2d"] = list(parsed["box_2d"])
            items.append(entry)
        return items

    def _prepare_page_request(self, image_path: Path, cfg: RuntimeBatchConfig):
        """Return (contents, response_schema, parse) for a full-page call; parse(text) -> (items, has_invalid_box)."""
        if cfg.use_marks and marks_supported(cfg.prompt_mode):
            try:
                request = build_request(image_path, OCR_TARGET_SIZE, furigana=cfg.use_furigana)
            except Exception as exc:
                request = None
                if hasattr(self, "log"):
                    self.log(f"⚠️ {image_path.name}: không đánh số khung được ({exc}), dùng cách thường.")
            if request is not None:
                def _parse_marked(text: str):
                    save_raw_response(CHECKPOINTS_DIR.parent / "debug", image_path, text)
                    items, has_invalid_box = request.parse(text)
                    return self._build_edit_items_from_parsed(items), has_invalid_box

                return request.contents, request.schema, _parse_marked

        img_bytes, mime_type = prepare_image_bytes(image_path, OCR_TARGET_SIZE)
        image_part = types.Part.from_bytes(data=img_bytes, mime_type=mime_type)

        def _parse_plain(text: str):
            items, has_invalid_box = parse_ocr_response_items(text)
            return self._build_edit_items_from_parsed(items, image_path), has_invalid_box

        return [image_part, get_ocr_prompt(cfg.prompt_mode, is_region=False)], list[OcrBoxItem], _parse_plain

    def _ocr_single_page(self, image_path: Path, cfg: RuntimeBatchConfig):
        contents, schema, parse = self._prepare_page_request(image_path, cfg)
        client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)

        config_kwargs = {
            "temperature": 0.0,
            "response_mime_type": "application/json",
            "response_schema": schema,
            "safety_settings": SAFETY_SETTINGS,
        }
        thinking_kwargs = build_thinking_config_kwargs(cfg.thinking_level, cfg.supports_thinking)
        if thinking_kwargs:
            config_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)

        items: list[dict] = []
        for box_attempt in range(2):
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

            items, has_invalid_box = parse(response.text)
            if not items or not has_invalid_box:
                break
            if box_attempt == 0 and hasattr(self, "log"):
                self.log(f"⚠️ {image_path.name}: Thiếu/sai box_2d, thử OCR lại 1 lần...")

        return items

    def _on_runner_page_started(self, task) -> None:
        if hasattr(self, "_follow_processing"):
            self.after(0, lambda index=task.page_index: self._follow_processing(index))

    def _on_runner_page_completed(self, result: PageResult):
        runner = self.batch_runner

        def _store():
            if not self.is_running or self.batch_runner is not runner:
                return
            self.ocr_results[result.page_index] = result.items
            self.original_ocr_results[result.page_index] = copy.deepcopy(result.items)

        self.after(0, _store)

    def _on_runner_progress_snapshot(self, snap: ProgressSnapshot):
        def _update():
            if snap.total > 0:
                self.progress_bar.set(snap.completed_total / snap.total)
            if not self.is_paused and self.is_running:
                self.lbl_status_main.configure(
                    text=format_progress_status(
                        snap.completed_total,
                        snap.total,
                        snap.active_threads,
                        snap.eta_sec,
                    ),
                    text_color=TEXT_MAIN,
                )
        self.after(0, _update)

    def _on_runner_complete(self, results: dict[int, PageResult]):
        runner = self.batch_runner

        def _finish():
            if not self.is_running or self.batch_runner is not runner:
                return
            if isinstance(self, tk.Misc):
                notify_if_away(self)  # before anything of ours takes the focus
            for idx, res in results.items():
                self.ocr_results[idx] = res.items
                self.original_ocr_results[idx] = copy.deepcopy(res.items)
            self.enter_edit_mode()
            failed = [res.filename for _, res in sorted(results.items()) if res.failed]
            if failed:
                messagebox.showwarning(
                    "Có trang bị lỗi",
                    f"{len(failed)} trang chưa OCR được (đã thử lại {MAX_PAGE_RETRIES} lần):\n"
                    + ", ".join(failed)
                    + "\n\nMở từng trang và bấm Re-OCR để chạy lại.",
                )
        self.after(0, _finish)

    def _on_runner_fatal_error(self, _exc: Exception):
        self.after(0, self.reset_ui_after_ocr_fail)

    def reset_ui_after_ocr_fail(self):
        self.is_running = False
        self.is_paused = False
        self.batch_runner = None
        self.set_config_controls_state("normal")
        self.canvas_frame.configure(border_color=BORDER)
        self.btn_start.configure(state="normal", text="Start OCR", fg_color=BTN_PRIMARY, text_color=TEXT_MAIN)
        self.btn_pause.configure(state="disabled", text="Pause", fg_color=BTN_IDLE)
        self._set_stop_button("disabled")
        if hasattr(self, "_sync_page_nav"):
            self._sync_page_nav()

    def _set_stop_button(self, state: str) -> None:
        button = self.__dict__.get("btn_stop")
        if button is not None:
            button.configure(state=state)

    def stop_and_review(self) -> None:
        """Stop the running batch and open the finished pages in Edit Mode, keeping the checkpoint."""
        runner = self.batch_runner
        if not self.is_running or runner is None:
            return
        if not messagebox.askyesno(
            "Dừng OCR",
            "Dừng lô đang chạy và mở các trang đã xong?\n\n"
            "Tiến trình được giữ lại: lần sau bấm Start OCR rồi chọn Yes để chạy tiếp các trang còn lại.",
        ):
            return
        if self.batch_runner is not runner:
            return  # the batch ended while the question was open
        results = runner.stop()
        done = {idx: res for idx, res in results.items() if not res.failed}
        total = len(self.image_files)
        if not done:
            self.reset_ui_after_ocr_fail()
            self.lbl_status_main.configure(text="Đã dừng", text_color=TEXT_MAIN)
            self.log("⏹️ Đã dừng. Chưa có trang nào xong.")
            return
        for idx, res in done.items():
            self.ocr_results[idx] = res.items
            self.original_ocr_results[idx] = copy.deepcopy(res.items)
        self.active_checkpoint_file = None  # saving from Edit Mode must not delete the unfinished batch
        self._set_stop_button("disabled")
        self.enter_edit_mode()
        missing = [p.name for i, p in enumerate(self.image_files) if i not in done]
        self.log(f"⏹️ Đã dừng: {len(done)}/{total} trang xong. Chưa xong: {', '.join(missing) or 'không có'}")

    # ================================
    # CHUYỂN ĐỔI GIAO DIỆN EDIT
    # ================================
    def enter_edit_mode(self):
        self.is_running = False
        self.is_paused = False
        self.batch_runner = None
        self.set_config_controls_state("normal")
        self.is_edit_mode = True
        self.canvas_frame.configure(border_color=BORDER)

        self.frame_top_loader.pack_forget()
        self.frame_setup.pack_forget()
        self.frame_edit.pack(expand=True, fill="both")

        self.current_img_index = 0
        self.manual_zoom = False
        self.saved_output_path = None
        if hasattr(self, "_take_furigana"):
            for page in list(self.__dict__.get("ocr_results", {})):
                self.ocr_results[page] = self._take_furigana(page, self.ocr_results[page])
            originals = self.__dict__.get("original_ocr_results", {})
            for page in list(originals):
                originals[page] = [{**item, "text": strip_ruby(str(item.get("text", "")))} for item in originals[page]]
        if hasattr(self, "btn_crop_ocr"):
            self.btn_crop_ocr.configure(state="normal" if self.image_files else "disabled")
        if hasattr(self, "_sync_overlay_toggle_button"):
            self._sync_overlay_toggle_button()
        self.load_preview_image(0)
        self.populate_edit_table(0)

    # ================================
    # RE-OCR & KHOANH VÙNG OCR WORKER
    # ================================
    def show_reocr_options_menu(self, event=None) -> None:
        if not self.is_edit_mode or self.is_reocr_running:
            return
        style = menu_style(self)
        menu = tk.Menu(self, **style)
        main_model = self.combo_model.get()
        menu.add_command(
            label=f"Mặc định (theo cấu hình chính: {main_model})",
            command=lambda: self._set_reocr_overrides(None, None),
        )
        menu.add_separator()
        model_menu = tk.Menu(menu, **style)
        for m_name in self.model_options:
            prefix = "✓ " if self.reocr_model_override == m_name else "   "
            model_menu.add_command(
                label=f"{prefix}{m_name}",
                command=lambda n=m_name: self._set_reocr_overrides(n, self.reocr_thinking_override),
            )
        menu.add_cascade(label="Chọn Model tạm thời", menu=model_menu)

        active_model = self.reocr_model_override or main_model
        opt = self.model_options.get(active_model)
        if opt is None or opt.supports_thinking:
            think_menu = tk.Menu(menu, **style)
            for lvl in THINKING_OPTIONS:
                prefix = "✓ " if self.reocr_thinking_override == lvl else "   "
                think_menu.add_command(
                    label=f"{prefix}{lvl}",
                    command=lambda lv=lvl: self._set_reocr_overrides(self.reocr_model_override, lv),
                )
            menu.add_cascade(label="Chọn Thinking Level", menu=think_menu)

        try:
            if event is not None:
                menu.tk_popup(event.x_root, event.y_root)
            else:
                bx = self.btn_reocr_menu.winfo_rootx()
                by = self.btn_reocr_menu.winfo_rooty() + self.btn_reocr_menu.winfo_height()
                menu.tk_popup(bx, by)
        finally:
            menu.grab_release()

    def _set_reocr_overrides(self, model_name: str | None, thinking_level: str | None) -> None:
        self.reocr_model_override = model_name
        self.reocr_thinking_override = thinking_level

    def _set_reocr_busy(self, busy: bool) -> None:
        self.is_reocr_running = busy
        state = "disabled" if busy else "normal"
        if hasattr(self, "lbl_reocr_status"):
            self.lbl_reocr_status.configure(text="Đang OCR..." if busy else "")
        for attr in (
            "btn_move_up", "btn_move_down", "btn_add_box", "btn_del_box", "btn_reset",
            "btn_reocr", "btn_reocr_menu", "btn_save_draft", "btn_cancel_edit", "btn_done",
            "btn_crop_ocr", "btn_prev", "btn_next",
        ):
            widget = getattr(self, attr, None)
            if widget is not None:
                try:
                    widget.configure(state=state)
                except (tk.TclError, AttributeError):
                    pass
        if busy:
            for attr in ("btn_undo", "btn_redo"):
                widget = getattr(self, attr, None)
                if widget is not None:
                    widget.configure(state="disabled")
        else:
            self._update_undo_redo_buttons()
            idx = self.current_img_index
            if hasattr(self, "btn_prev"):
                self.btn_prev.configure(state="normal" if idx > 0 else "disabled")
            if hasattr(self, "btn_next"):
                self.btn_next.configure(state="normal" if idx < len(self.image_files) - 1 else "disabled")
        if hasattr(self, "_sync_overlay_toggle_button"):
            self._sync_overlay_toggle_button()
        for row in self.edit_rows:
            try:
                row["entry"].configure(state=state)
            except (tk.TclError, AttributeError):
                pass

    def trigger_reocr_current_page(self) -> None:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return
        self._run_single_page_ocr_worker(self.current_img_index, crop_box=None)

    def _run_single_page_ocr_worker(self, page_idx: int, crop_box: tuple[int, int, int, int] | None = None) -> None:
        api_key = self.entry_api.get().strip()
        if not self._validate_api_key(api_key, "Re-OCR"):
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        base_cfg = self._build_runtime_config()
        model_name = self.reocr_model_override or base_cfg.model
        opt = self.model_options.get(model_name)
        supports_thinking = opt.supports_thinking if opt is not None else True
        thinking = (
            THINKING_UNSUPPORTED_LABEL
            if not supports_thinking
            else (self.reocr_thinking_override or base_cfg.thinking_level)
        )
        cfg = RuntimeBatchConfig(
            api_key=base_cfg.api_key,
            model=model_name,
            thinking_level=thinking,
            num_threads=1,
            supports_thinking=supports_thinking,
            api_mode=base_cfg.api_mode,
            prompt_mode=base_cfg.prompt_mode,
            use_marks=base_cfg.use_marks,
            use_furigana=base_cfg.use_furigana,
        )
        img_path = self.image_files[page_idx]
        self._set_reocr_busy(True)

        def _worker() -> None:
            last_exc: Exception | None = None
            result_items: list[dict] | None = None
            try:
                if crop_box is not None:
                    img_bytes, mime_type = prepare_cropped_image_bytes(img_path, crop_box)
                    image_part = types.Part.from_bytes(data=enlarge_small_crop(img_bytes), mime_type=mime_type)
                    region_prompt = get_ocr_prompt(cfg.prompt_mode, is_region=True)
                    if cfg.use_furigana:
                        region_prompt += REGION_RUBY_PROMPT
                    contents = [image_part, region_prompt]
                    schema, parse = list[str], None
                else:
                    contents, schema, parse = self._prepare_page_request(img_path, cfg)
                client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)
                config_kwargs = {
                    "temperature": 0.0,
                    "response_mime_type": "application/json",
                    "response_schema": schema,
                    "safety_settings": SAFETY_SETTINGS,
                }
                thinking_kwargs = build_thinking_config_kwargs(cfg.thinking_level, cfg.supports_thinking)
                if thinking_kwargs:
                    config_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)

                box_retried = False
                for attempt in range(3):
                    try:
                        response = client.models.generate_content(
                            model=cfg.model,
                            contents=contents,
                            config=types.GenerateContentConfig(**config_kwargs),
                        )
                        if crop_box is not None:
                            raw_texts = parse_ocr_response_texts(response.text)
                            result_items = [{"id": i + 1, "text": t} for i, t in enumerate(raw_texts)]
                        else:
                            items, has_invalid_box = parse(response.text)
                            if items and has_invalid_box and not box_retried:
                                box_retried = True
                                continue
                            result_items = items
                        last_exc = None
                        break
                    except Exception as exc:
                        last_exc = exc
                        if is_fatal_api_error(exc) or attempt >= 2:
                            break
                        time.sleep(float(attempt + 1))
            except Exception as exc:
                last_exc = exc

            def _finish_on_ui() -> None:
                try:
                    if last_exc is not None or result_items is None:
                        safe_msg = _sanitize_error_message(str(last_exc or "Unknown error"), cfg.api_key)
                        messagebox.showerror("Lỗi OCR", f"Không thể OCR lại: {safe_msg}")
                        return
                    if not self.is_edit_mode or self.current_img_index != page_idx:
                        return
                    if hasattr(self, "_take_furigana"):
                        fresh = self._take_furigana(page_idx, result_items, replace=crop_box is None)
                    else:
                        fresh = result_items
                    if crop_box is not None:
                        texts = [it["text"] for it in fresh if str(it.get("text", "")).strip()]
                        if not texts:
                            messagebox.showinfo("Khoanh vùng OCR", "Không phát hiện chữ trong vùng đã chọn.")
                            return
                        meta = getattr(self, "preview_meta", {}) or {}
                        norm_box = normalize_crop_box_to_box_2d(crop_box, meta.get("orig_size", (0, 0)))
                        updated, first_new = append_edit_items(
                            self._get_live_edit_items(),
                            texts,
                            box_2d=norm_box,
                        )
                        self.ocr_results[page_idx] = updated
                        if first_new >= 0 and len(self.edit_rows) == first_new:
                            for new_i in range(first_new, len(updated)):
                                self.add_row_ui(new_i, updated[new_i])
                        else:
                            self.populate_edit_table(page_idx, select_default=False)
                        if first_new >= 0:
                            self.select_row(first_new, cursor_to_start=True)
                        self._record_structural_snapshot()
                    else:
                        self.ocr_results[page_idx] = renumber_edit_items(fresh)
                        self.populate_edit_table(page_idx)
                        self._record_structural_snapshot()
                finally:
                    if crop_box is not None:
                        self._exit_crop_mode()
                    self._set_reocr_busy(False)

            self.after(0, _finish_on_ui)

        threading.Thread(target=_worker, daemon=True).start()

    # ================================
    # LƯU NHÁP, XUẤT FILE & HỦY
    # ================================
    def save_draft_export(self, force_save_as: bool = False) -> bool:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return False
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        if force_save_as or self.saved_output_path is None:
            default_path = self.output_file or build_default_export_path(self.image_files)
            selected = filedialog.asksaveasfilename(
                title="Lưu kết quả OCR",
                initialdir=str(default_path.parent),
                initialfile=default_path.name,
                defaultextension=".txt",
                filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
            )
            if not selected:
                return False
            chosen = Path(selected)
        else:
            chosen = self.saved_output_path

        try:
            content = format_chapter_export_text(self.image_files, self._export_results() if hasattr(self, "_export_results") else self.ocr_results)
            chosen.write_text(content, encoding="utf-8")
            self.saved_output_path = chosen
            self.output_file = chosen
            if hasattr(self, "btn_save_draft"):
                self.btn_save_draft.configure(text="Saved ✓")
                self.after(1500, lambda: self.btn_save_draft.configure(text="Save") if hasattr(self, "btn_save_draft") else None)
            return True
        except Exception as exc:
            messagebox.showerror("Save Error", str(exc))
            return False

    def finish_editing(self):
        if self.is_reocr_running:
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        if self.saved_output_path is None:
            if not self.save_draft_export(force_save_as=True):
                return
        else:
            try:
                content = format_chapter_export_text(self.image_files, self._export_results() if hasattr(self, "_export_results") else self.ocr_results)
                self.saved_output_path.write_text(content, encoding="utf-8")
                self.output_file = self.saved_output_path
            except Exception as e:
                messagebox.showerror("Save Error", str(e))
                return

        if getattr(self, "active_checkpoint_file", None) is not None:
            clear_checkpoint(self.active_checkpoint_file, on_error=self.log)
            self.active_checkpoint_file = None

        messagebox.showinfo("Thành công", f"File saved: {self.output_file}")
        if self.output_file.parent.exists():
            os.startfile(self.output_file.parent)
        self.exit_edit_mode(cancelled=False)

    def cancel_editing(self) -> None:
        if self.is_reocr_running:
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        choice = messagebox.askyesnocancel(
            "Hủy xuất file",
            "Bạn muốn xử lý kết quả chỉnh sửa như thế nào?\n\n"
            "• Yes: Lưu & Thoát\n"
            "• No: Thoát không xuất\n"
            "• Cancel: Quay lại",
        )
        if choice is True:
            self.finish_editing()
        elif choice is False:
            self.exit_edit_mode(cancelled=True)

    def exit_edit_mode(self, cancelled: bool = False):
        self.is_edit_mode = False
        self._exit_crop_mode()
        if hasattr(self, "_hide_ruby_view"):
            self._hide_ruby_view()
        self._clear_edit_histories()
        self.saved_output_path = None
        if hasattr(self, "btn_crop_ocr"):
            self.btn_crop_ocr.configure(state="disabled")
        if hasattr(self, "_sync_overlay_toggle_button"):
            self._sync_overlay_toggle_button()

        self.frame_top_loader.pack(fill="x", padx=15, pady=(12, 0), before=self.frame_controls)
        self.frame_edit.pack_forget()
        self.frame_setup.pack(expand=True, fill="both")

        self.lbl_status_main.configure(text="Ready" if cancelled else "Complete", text_color=TEXT_MAIN)
        self.progress_bar.set(0.0 if cancelled else 1.0)
        self.btn_start.configure(state="normal", text="Start OCR", fg_color=BTN_PRIMARY, text_color=TEXT_MAIN)
        self.btn_pause.configure(state="disabled", text="Pause", fg_color=BTN_IDLE)
        self._set_stop_button("disabled")
        self.load_preview_image(self.current_img_index)
