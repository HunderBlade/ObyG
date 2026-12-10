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

from ObyG.core.batch_runner import (
    OcrBatchRunner,
    PageResult,
    ProgressSnapshot,
    format_progress_status,
    is_non_retryable,
    retry_delay_sec,
)
from ObyG.core.config import (
    CHECKPOINTS_DIR,
    DEFAULT_MAX_RETRY_DELAY_SEC,
    DEFAULT_REQUEST_DELAY_SEC,
    MAX_PAGE_RETRIES,
    MAX_RECOMMENDED_BATCH_SIZE,
    RuntimeBatchConfig,
    THINKING_OPTIONS,
    is_sfx_prompt_mode,
    THINKING_UNSUPPORTED_LABEL,
    build_checkpoint_path,
    clear_checkpoint,
    load_checkpoint,
    write_text_atomic,
)
from ObyG.core.editor_state import append_edit_items, renumber_edit_items
from ObyG.core.export import (
    build_default_export_path,
    derive_bilingual_export_paths,
    format_chapter_export_text,
    has_any_translation,
)
from ObyG.core.rate_limiter import RateLimiter
from ObyG.core.gemini_client import (
    FatalOcrError,
    _sanitize_error_message,
    build_thinking_config_kwargs,
    create_genai_client,
    format_friendly_api_error,
    is_fatal_api_error,
)
from ObyG.core.image_utils import (
    OCR_TARGET_SIZE,
    build_page_checkpoint_keys,
    common_image_root,
    enlarge_small_crop,
    normalize_crop_box_to_box_2d,
    prepare_cropped_image_bytes,
    prepare_image_bytes,
)
from ObyG.ui.notify import notify_if_away
from ObyG.core.set_of_mark import build_multi_page_request, build_request, marks_supported, save_raw_response
from ObyG.core.furigana import parse_segments
from ObyG.core.text_boxes import refine_boxes_with_ink
from ObyG.core.prompts import (
    BatchOcrPage,
    MultiRegionCropEntry,
    OcrBoxItem,
    REGION_RUBY_PROMPT,
    SAFETY_SETTINGS,
    build_multi_page_plain_prompt,
    build_multi_region_crop_prompt,
    get_ocr_prompt,
    parse_multi_page_raw_sections,
    parse_multi_region_response,
    parse_ocr_response_items,
    parse_ocr_response_texts,
)
from ObyG.ui.dialogs import ask_choice
from ObyG.ui.dropdown import MenuAction, MenuDrilldown, MenuSection, MenuSeparator, ModernPopupMenu
from ObyG.ui.theme import BORDER, BTN_IDLE, BTN_HOVER, BTN_PRIMARY, TEXT_MAIN, TEXT_MUTED, TEXT_ON_ACCENT

REOCR_MAX_RETRY_DELAY = 10.0


def _count_ruby_items(items: list[dict]) -> int:
    return sum(
        1 for it in items
        if any(reading is not None for _, reading in parse_segments(str(it.get("text", ""))))
    )


def _call_gemini(client, cfg: RuntimeBatchConfig, contents, schema) -> str:
    """Execute one Gemini generate_content request, translating fatal errors and rejecting blank text."""
    config_kwargs = {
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
        page_keys = build_page_checkpoint_keys(self.image_files)
        checkpoint_file = build_checkpoint_path(CHECKPOINTS_DIR, common_image_root(self.image_files))
        self.active_checkpoint_file = checkpoint_file
        initial_completed_pages = None
        if checkpoint_file.exists():
            cp = load_checkpoint(checkpoint_file, on_error=self.log)
            matched_count = sum(1 for key in page_keys if key in cp.pages)
            if matched_count > 0:
                finished = matched_count == total_images
                choice = ask_choice(
                    self,
                    "Đã có kết quả cũ",
                    f"Chương này đã OCR xong {matched_count}/{total_images} ảnh ở lần chạy trước.",
                    [("Mở kết quả cũ" if finished else "Chạy tiếp phần còn lại", "resume"),
                     ("OCR lại từ đầu", "restart"), ("Quay lại", None)],
                )
                if choice is None:
                    return
                if choice == "resume":
                    initial_completed_pages = {key: cp.pages[key] for key in page_keys if key in cp.pages}
                else:
                    clear_checkpoint(checkpoint_file, on_error=self.log)

        self.save_settings()
        self.is_running = True
        self.is_paused = False
        self.ocr_results.clear()
        self.original_ocr_results.clear()
        self.__dict__.pop("page_ruby", None)

        self.set_config_controls_state("disabled")
        self.btn_start.configure(state="disabled", text="Đang xử lý...", fg_color=BTN_IDLE, text_color=TEXT_MUTED)
        self.btn_pause.configure(state="normal", text="Tạm dừng", fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN)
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
            limiter = self.__dict__.setdefault("_rate_limiter", RateLimiter())
            limiter.set_overrides(getattr(self, "rpm_overrides", {}))
            self.batch_runner = OcrBatchRunner(
                image_files=self.image_files,
                initial_config=runtime_cfg,
                ocr_page_fn=self._ocr_single_page,
                ocr_batch_fn=self._ocr_batch_pages,
                on_log=self.log,
                on_progress_snapshot=self._on_runner_progress_snapshot,
                on_page_completed=self._on_runner_page_completed,
                on_page_started=self._on_runner_page_started,
                on_complete=self._on_runner_complete,
                on_fatal_error=self._on_runner_fatal_error,
                checkpoint_file=checkpoint_file,
                initial_completed_pages=initial_completed_pages,
                request_delay=DEFAULT_REQUEST_DELAY_SEC,
                max_retry_delay=DEFAULT_MAX_RETRY_DELAY_SEC,
                clear_on_complete=False,
                page_keys=page_keys,
                rate_limiter=limiter,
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
        if marks_supported(cfg.prompt_mode):
            try:
                request = build_request(
                    image_path,
                    OCR_TARGET_SIZE,
                    furigana=True,
                    include_sfx=is_sfx_prompt_mode(cfg.prompt_mode),
                )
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

        plain_prompt = get_ocr_prompt(cfg.prompt_mode, is_region=False)
        if marks_supported(cfg.prompt_mode):
            plain_prompt += REGION_RUBY_PROMPT
        return [image_part, plain_prompt], list[OcrBoxItem], _parse_plain

    def _ocr_single_page(self, image_path: Path, cfg: RuntimeBatchConfig):
        contents, schema, parse = self._prepare_page_request(image_path, cfg)
        client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)

        try:
            items: list[dict] = []
            for box_attempt in range(2):
                raw_text = _call_gemini(client, cfg, contents, schema)
                items, has_invalid_box = parse(raw_text)
                if not items or not has_invalid_box:
                    break
                if box_attempt == 0 and hasattr(self, "log"):
                    self.log(f"⚠️ {image_path.name}: Thiếu/sai box_2d, thử OCR lại 1 lần...")

            return items
        finally:
            if hasattr(client, "close"):
                client.close()

    def _ocr_batch_pages(
        self,
        image_paths: list[Path],
        cfg: RuntimeBatchConfig,
    ) -> dict[int, tuple[list[dict], bool]]:
        """Run one multi-page OCR request and return {slot_idx: (items, needs_single_fallback)}."""
        if not image_paths:
            return {}
        if len(image_paths) == 1:
            return {0: (self._ocr_single_page(image_paths[0], cfg), False)}

        client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)
        try:
            if marks_supported(cfg.prompt_mode):
                som_req = build_multi_page_request(
                    image_paths,
                    OCR_TARGET_SIZE,
                    furigana=True,
                    include_sfx=is_sfx_prompt_mode(cfg.prompt_mode),
                )
                if som_req is not None:
                    raw_text = _call_gemini(client, cfg, som_req.contents, som_req.schema)
                    sections = parse_multi_page_raw_sections(raw_text, len(image_paths))
                    out: dict[int, tuple[list[dict], bool]] = {}
                    for slot_idx, req in som_req.slot_requests.items():
                        sec = sections.get(slot_idx)
                        if sec is None:
                            out[slot_idx] = ([], True)
                            continue
                        try:
                            items, has_invalid = req.parse(sec)
                            built = self._build_edit_items_from_parsed(items)
                            out[slot_idx] = (built, bool(built and has_invalid))
                        except Exception:
                            out[slot_idx] = ([], True)
                    for plain_idx in som_req.plain_slots:
                        out[plain_idx] = ([], True)
                    return out

            contents: list = []
            for slot_idx, img_path in enumerate(image_paths):
                img_bytes, mime_type = prepare_image_bytes(img_path, OCR_TARGET_SIZE)
                contents.append(f"PAGE {slot_idx}:")
                contents.append(types.Part.from_bytes(data=img_bytes, mime_type=mime_type))
            base_prompt = get_ocr_prompt(cfg.prompt_mode, is_region=False)
            if marks_supported(cfg.prompt_mode):
                base_prompt += REGION_RUBY_PROMPT
            contents.append(build_multi_page_plain_prompt(base_prompt, len(image_paths)))
            raw_text = _call_gemini(client, cfg, contents, list[BatchOcrPage])
            sections = parse_multi_page_raw_sections(raw_text, len(image_paths))
            out_plain: dict[int, tuple[list[dict], bool]] = {}
            for slot_idx, img_path in enumerate(image_paths):
                sec = sections.get(slot_idx)
                if sec is None:
                    out_plain[slot_idx] = ([], True)
                    continue
                try:
                    items, has_invalid = parse_ocr_response_items(sec)
                    built = self._build_edit_items_from_parsed(items, img_path)
                    out_plain[slot_idx] = (built, bool(built and has_invalid))
                except Exception:
                    out_plain[slot_idx] = ([], True)
            return out_plain
        finally:
            if hasattr(client, "close"):
                client.close()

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
            if not result.failed and result.items and hasattr(self, "log"):
                ruby_cnt = _count_ruby_items(result.items)
                self.log(f"📖 {result.filename}: {len(result.items)} dòng ({ruby_cnt} dòng có furigana)")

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
            failed = [res.filename for _, res in sorted(results.items()) if res.failed]
            if hasattr(self, "_maybe_prompt_and_translate") and self.__dict__.get("combo_prompt_mode") is not None:
                self._maybe_prompt_and_translate()
            else:
                self.enter_edit_mode()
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
        self.btn_start.configure(state="normal", text="Bắt đầu OCR", fg_color=BTN_PRIMARY, text_color=TEXT_ON_ACCENT)
        self.btn_pause.configure(state="disabled", text="Tạm dừng", fg_color=BTN_IDLE, text_color=TEXT_MAIN)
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
        if ask_choice(
            self, "Dừng OCR",
            "Dừng lô đang chạy và mở các trang đã xong?\n\n"
            "Tiến trình được giữ lại: lần sau bấm Start OCR rồi chọn \"Chạy tiếp phần còn lại\".",
            [("Dừng và xem", "stop"), ("Cứ chạy tiếp", None)],
        ) != "stop":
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
    def enter_edit_mode(self, just_translated: bool = False):
        self.is_running = False
        self.is_paused = False
        self.batch_runner = None
        self.set_config_controls_state("normal")
        self.is_edit_mode = True
        self.canvas_frame.configure(border_color=BORDER)
        if hasattr(self, "_apply_panel_split_layout"):
            self._apply_panel_split_layout()

        self.frame_top_loader.pack_forget()
        self.frame_setup.pack_forget()
        self.frame_edit.pack(expand=True, fill="both")

        self.current_img_index = 0
        self.manual_zoom = False
        self.saved_output_path = None
        if hasattr(self, "_take_furigana"):
            for page in list(self.__dict__.get("ocr_results", {})):
                self.ocr_results[page] = self._take_furigana(page, self.ocr_results[page])
        has_trans = just_translated or has_any_translation(self.__dict__.get("ocr_results", {}))
        trans_enabled = self._is_translation_ui_enabled() if hasattr(self, "_is_translation_ui_enabled") else True
        self.show_vi_in_toggle = bool(has_trans) if trans_enabled else False
        if hasattr(self, "_apply_translation_view_layout"):
            self._apply_translation_view_layout(repopulate=False)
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
        main_model = self.combo_model.get()
        active_model = self.reocr_model_override or main_model
        active_think = self.reocr_thinking_override or self.combo_thinking.get()
        is_default = self.reocr_model_override is None and self.reocr_thinking_override is None

        model_items = [
            MenuAction(
                label=m_name,
                checked=(self.reocr_model_override == m_name),
                command=lambda n=m_name: self._set_reocr_overrides(n, self.reocr_thinking_override),
            )
            for m_name in self.model_options
        ]
        entries: list = [
            MenuSection("CẤU HÌNH RE-OCR"),
            MenuAction(
                label=f"Mặc định ({main_model})",
                checked=is_default,
                command=lambda: self._set_reocr_overrides(None, None),
            ),
            MenuSeparator(),
            MenuDrilldown(
                label="Model tạm thời",
                value_hint=active_model,
                title="Chọn Model tạm thời",
                items=model_items,
            ),
        ]

        opt = self.model_options.get(active_model)
        if opt is None or opt.supports_thinking:
            think_items = [
                MenuAction(
                    label=lvl,
                    checked=(self.reocr_thinking_override == lvl),
                    command=lambda lv=lvl: self._set_reocr_overrides(self.reocr_model_override, lv),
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

        menu = ModernPopupMenu(self, entries, min_width=240, trigger_widget=getattr(self, "btn_reocr_menu", None))
        if event is not None:
            menu.show_at(event.x_root, event.y_root)
        else:
            menu.show_below(self.btn_reocr_menu)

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
            self._update_undo_redo_buttons()
            if hasattr(self, "_sync_ruby_view"):
                self._sync_ruby_view()
            idx = self.current_img_index
            if hasattr(self, "btn_prev"):
                self.btn_prev.configure(state="normal" if idx > 0 else "disabled")
            if hasattr(self, "btn_next"):
                self.btn_next.configure(state="normal" if idx < len(self.image_files) - 1 else "disabled")
        if hasattr(self, "_sync_overlay_toggle_button"):
            self._sync_overlay_toggle_button()
        for row in self.edit_rows:
            for key in ("entry", "jp_entry", "vi_entry"):
                w = row.get(key)
                if w is not None:
                    try:
                        w.configure(state=state)
                    except (tk.TclError, AttributeError):
                        pass

    def trigger_reocr_current_page(self) -> None:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return
        self._run_single_page_ocr_worker(self.current_img_index, crop_box=None)

    def _run_single_page_ocr_worker(
        self,
        page_idx: int,
        crop_box: tuple[int, int, int, int] | None = None,
        crop_boxes: list[tuple[int, int, int, int]] | None = None,
    ) -> None:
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
        )
        img_path = self.image_files[page_idx]
        active_boxes = list(crop_boxes) if crop_boxes else ([crop_box] if crop_box is not None else [])
        is_crop = bool(active_boxes)
        self._set_reocr_busy(True)

        def _worker() -> None:
            last_exc: Exception | None = None
            result_items: list[dict] | None = None
            box_results: list[tuple[tuple[int, int, int, int], list[dict]]] = []
            client = None
            retries_done = 0
            try:
                if is_crop:
                    region_prompt = get_ocr_prompt(cfg.prompt_mode, is_region=True)
                    if marks_supported(cfg.prompt_mode):
                        region_prompt += REGION_RUBY_PROMPT
                    client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)
                    total_boxes = len(active_boxes)
                    if total_boxes >= 2:
                        self.after(
                            0,
                            lambda tb=total_boxes: (
                                self.lbl_reocr_status.configure(text=f"Đang OCR gộp {tb} ô...")
                                if getattr(self, "is_edit_mode", False)
                                and getattr(self, "current_img_index", -1) == page_idx
                                and hasattr(self, "lbl_reocr_status")
                                else None
                            ),
                        )
                        batch_contents: list = []
                        region_parts: list = []
                        for region_num, box in enumerate(active_boxes, start=1):
                            img_bytes, mime_type = prepare_cropped_image_bytes(img_path, box)
                            part = types.Part.from_bytes(data=enlarge_small_crop(img_bytes), mime_type=mime_type)
                            region_parts.append(part)
                            batch_contents.append(f"REGION {region_num}:")
                            batch_contents.append(part)
                        batch_contents.append(build_multi_region_crop_prompt(region_prompt, total_boxes))

                        parsed_regions: dict[int, list[str]] = {}
                        for attempt in range(MAX_PAGE_RETRIES + 1):
                            try:
                                raw_text = _call_gemini(client, cfg, batch_contents, list[MultiRegionCropEntry])
                                parsed_regions = parse_multi_region_response(raw_text, total_boxes)
                                last_exc = None
                                break
                            except Exception as exc:
                                last_exc = exc
                                if is_non_retryable(exc) or attempt >= MAX_PAGE_RETRIES:
                                    break
                                retry_num = attempt + 1
                                retries_done = retry_num
                                wait_sec = retry_delay_sec(retry_num, REOCR_MAX_RETRY_DELAY)
                                self.after(
                                    0,
                                    lambda r=retry_num: (
                                        self.lbl_reocr_status.configure(text=f"Thử lại {r}/{MAX_PAGE_RETRIES}...")
                                        if getattr(self, "is_edit_mode", False)
                                        and getattr(self, "current_img_index", -1) == page_idx
                                        and hasattr(self, "lbl_reocr_status")
                                        else None
                                    ),
                                )
                                if hasattr(self, "log"):
                                    err_msg = format_friendly_api_error(exc, cfg.api_key)
                                    self.log(
                                        f"⚠️ {img_path.name}: Re-OCR lỗi — thử lại lần {retry_num}/{MAX_PAGE_RETRIES} "
                                        f"sau {int(wait_sec)}s ({err_msg})"
                                    )
                                time.sleep(wait_sec)

                        if last_exc is None:
                            for box_idx, box in enumerate(active_boxes):
                                if box_idx in parsed_regions:
                                    raw_texts = parsed_regions[box_idx]
                                    box_items = [{"id": i + 1, "text": t} for i, t in enumerate(raw_texts)]
                                    box_results.append((box, box_items))
                                    continue
                                contents = [region_parts[box_idx], region_prompt]
                                box_items = None
                                for attempt in range(MAX_PAGE_RETRIES + 1):
                                    try:
                                        raw_text = _call_gemini(client, cfg, contents, list[str])
                                        raw_texts = parse_ocr_response_texts(raw_text)
                                        box_items = [{"id": i + 1, "text": t} for i, t in enumerate(raw_texts)]
                                        last_exc = None
                                        break
                                    except Exception as exc:
                                        last_exc = exc
                                        if is_non_retryable(exc) or attempt >= MAX_PAGE_RETRIES:
                                            break
                                        retry_num = attempt + 1
                                        retries_done = retry_num
                                        wait_sec = retry_delay_sec(retry_num, REOCR_MAX_RETRY_DELAY)
                                        time.sleep(wait_sec)
                                if last_exc is not None or box_items is None:
                                    box_results = []
                                    break
                                box_results.append((box, box_items))
                    else:
                        for box_idx, box in enumerate(active_boxes, start=1):
                            img_bytes, mime_type = prepare_cropped_image_bytes(img_path, box)
                            image_part = types.Part.from_bytes(data=enlarge_small_crop(img_bytes), mime_type=mime_type)
                            contents = [image_part, region_prompt]
                            box_items = None
                            for attempt in range(MAX_PAGE_RETRIES + 1):
                                try:
                                    raw_text = _call_gemini(client, cfg, contents, list[str])
                                    raw_texts = parse_ocr_response_texts(raw_text)
                                    box_items = [{"id": i + 1, "text": t} for i, t in enumerate(raw_texts)]
                                    last_exc = None
                                    break
                                except Exception as exc:
                                    last_exc = exc
                                    if is_non_retryable(exc) or attempt >= MAX_PAGE_RETRIES:
                                        break
                                    retry_num = attempt + 1
                                    retries_done = retry_num
                                    wait_sec = retry_delay_sec(retry_num, REOCR_MAX_RETRY_DELAY)
                                    self.after(
                                        0,
                                        lambda r=retry_num: (
                                            self.lbl_reocr_status.configure(text=f"Thử lại {r}/{MAX_PAGE_RETRIES}...")
                                            if getattr(self, "is_edit_mode", False)
                                            and getattr(self, "current_img_index", -1) == page_idx
                                            and hasattr(self, "lbl_reocr_status")
                                            else None
                                        ),
                                    )
                                    if hasattr(self, "log"):
                                        err_msg = format_friendly_api_error(exc, cfg.api_key)
                                        self.log(
                                            f"⚠️ {img_path.name}: Re-OCR lỗi — thử lại lần {retry_num}/{MAX_PAGE_RETRIES} "
                                            f"sau {int(wait_sec)}s ({err_msg})"
                                        )
                                    time.sleep(wait_sec)
                            if last_exc is not None or box_items is None:
                                break
                            box_results.append((box, box_items))
                    if last_exc is None:
                        result_items = [it for _, b_items in box_results for it in b_items]
                else:
                    for attempt in range(MAX_PAGE_RETRIES + 1):
                        try:
                            result_items = self._ocr_single_page(img_path, cfg)
                            last_exc = None
                            break
                        except Exception as exc:
                            last_exc = exc
                            if is_non_retryable(exc) or attempt >= MAX_PAGE_RETRIES:
                                break
                            retry_num = attempt + 1
                            retries_done = retry_num
                            wait_sec = retry_delay_sec(retry_num, REOCR_MAX_RETRY_DELAY)
                            self.after(
                                0,
                                lambda r=retry_num: (
                                    self.lbl_reocr_status.configure(text=f"Thử lại {r}/{MAX_PAGE_RETRIES}...")
                                    if getattr(self, "is_edit_mode", False)
                                    and getattr(self, "current_img_index", -1) == page_idx
                                    and hasattr(self, "lbl_reocr_status")
                                    else None
                                ),
                            )
                            if hasattr(self, "log"):
                                err_msg = format_friendly_api_error(exc, cfg.api_key)
                                self.log(
                                    f"⚠️ {img_path.name}: Re-OCR lỗi — thử lại lần {retry_num}/{MAX_PAGE_RETRIES} "
                                    f"sau {int(wait_sec)}s ({err_msg})"
                                )
                            time.sleep(wait_sec)
            except Exception as exc:
                last_exc = exc
            finally:
                if client is not None and hasattr(client, "close"):
                    client.close()

            def _finish_on_ui() -> None:
                try:
                    if last_exc is not None or result_items is None:
                        safe_msg = _sanitize_error_message(str(last_exc or "Unknown error"), cfg.api_key)
                        prefix = f"Không thể OCR lại sau {retries_done} lần thử lại" if retries_done > 0 else "Không thể OCR lại"
                        messagebox.showerror("Lỗi OCR", f"{prefix}: {safe_msg}")
                        return
                    if not self.is_edit_mode or self.current_img_index != page_idx:
                        return
                    if hasattr(self, "log"):
                        ruby_cnt = _count_ruby_items(result_items)
                        self.log(f"📖 Re-OCR {img_path.name}: {len(result_items)} dòng ({ruby_cnt} dòng có furigana)")
                    if is_crop:
                        meta = getattr(self, "preview_meta", {}) or {}
                        orig_size = meta.get("orig_size", (0, 0))
                        updated = self._get_live_edit_items()
                        first_new_overall = -1
                        for box, b_items in box_results:
                            fresh_box = (
                                self._take_furigana(page_idx, b_items, replace=False)
                                if hasattr(self, "_take_furigana")
                                else b_items
                            )
                            texts = [it["text"] for it in fresh_box if str(it.get("text", "")).strip()]
                            if not texts:
                                continue
                            norm_box = normalize_crop_box_to_box_2d(box, orig_size)
                            updated, first_new = append_edit_items(updated, texts, box_2d=norm_box)
                            if first_new_overall < 0 and first_new >= 0:
                                first_new_overall = first_new
                        if first_new_overall < 0:
                            messagebox.showinfo("Khoanh vùng OCR", "Không phát hiện chữ trong vùng đã chọn.")
                            return
                        self.ocr_results[page_idx] = updated
                        if len(self.edit_rows) == first_new_overall:
                            for new_i in range(first_new_overall, len(updated)):
                                self.add_row_ui(new_i, updated[new_i])
                        else:
                            self.populate_edit_table(page_idx, select_default=False)
                        self.select_row(first_new_overall, cursor_to_start=True)
                        self._record_structural_snapshot()
                    else:
                        fresh = (
                            self._take_furigana(page_idx, result_items, replace=True)
                            if hasattr(self, "_take_furigana")
                            else result_items
                        )
                        self.ocr_results[page_idx] = renumber_edit_items(fresh)
                        self.populate_edit_table(page_idx)
                        self._record_structural_snapshot()
                finally:
                    if is_crop:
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
        chosen = None if force_save_as else self.saved_output_path or self._folder_target()
        if chosen is False:
            return False
        if chosen is None:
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

        if not self._write_export_file(chosen):
            return False
        if chosen != self.saved_output_path:
            exported = self.__dict__.get("last_exported_paths")
            if exported and len(exported) == 2:
                self.log(f"💾 Đã lưu: {exported[0]} và {exported[1]}")
            else:
                self.log(f"💾 Đã lưu: {chosen}")
        self.saved_output_path = chosen
        if hasattr(self, "btn_save_draft"):
            self.btn_save_draft.configure(text="Đã lưu ✓")
            self.after(1500, lambda: self.btn_save_draft.configure(text="Lưu") if hasattr(self, "btn_save_draft") else None)
        return True

    def _write_export_file(self, target: Path) -> bool:
        try:
            jap_results = self._export_results() if hasattr(self, "_export_results") else self.ocr_results
            if has_any_translation(self.ocr_results):
                jap_path, vi_path = derive_bilingual_export_paths(target)
                jap_content = format_chapter_export_text(self.image_files, jap_results, field="text")
                vi_content = format_chapter_export_text(self.image_files, self.ocr_results, field="vi_text")
                write_text_atomic(jap_path, jap_content)
                write_text_atomic(vi_path, vi_content)
                self.output_file = jap_path
                self.last_exported_paths = (jap_path, vi_path)
            else:
                content = format_chapter_export_text(self.image_files, jap_results, field="text")
                write_text_atomic(target, content)
                self.output_file = target
                self.last_exported_paths = (target,)
            return True
        except Exception as exc:
            messagebox.showerror("Lỗi lưu file", str(exc))
            return False

    def _folder_target(self) -> Path | bool | None:
        """The opened folder's own file; None to ask for a name instead, False to not save at all."""
        target = self.__dict__.get("folder_output_path")
        if target is None:
            return None
        if has_any_translation(self.__dict__.get("ocr_results", {})):
            jap_path, vi_path = derive_bilingual_export_paths(target)
            exists = jap_path.exists() or vi_path.exists()
            existing_desc = "\n".join(str(p) for p in (jap_path, vi_path) if p.exists())
        else:
            exists = target.exists()
            existing_desc = str(target)
        if not exists:
            return target
        choice = ask_choice(
            self, "File đã tồn tại", f"Đã có file:\n{existing_desc}",
            [("Ghi đè", "replace"), ("Chọn tên khác", "rename"), ("Quay lại", None)],
        )
        if choice is None:
            return False
        return target if choice == "replace" else None

    def finish_editing(self):
        if self.is_reocr_running or getattr(self, "is_translating", False):
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        if self.saved_output_path is None:
            if not self.save_draft_export():
                return
        elif not self._write_export_file(self.saved_output_path):
            return

        if getattr(self, "active_checkpoint_file", None) is not None:
            clear_checkpoint(self.active_checkpoint_file, on_error=self.log)
            self.active_checkpoint_file = None

        exported = self.__dict__.get("last_exported_paths")
        if exported and len(exported) == 2:
            messagebox.showinfo("Thành công", f"Đã lưu 2 file:\n{exported[0]}\n{exported[1]}")
        else:
            messagebox.showinfo("Thành công", f"Đã lưu file: {self.output_file}")
        if self.output_file.parent.exists():
            os.startfile(self.output_file.parent)
        self.exit_edit_mode(cancelled=False)

    def cancel_editing(self) -> None:
        if self.is_reocr_running or getattr(self, "is_translating", False):
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        choice = ask_choice(
            self, "Thoát chỉnh sửa", "Bạn muốn làm gì với kết quả đang sửa?",
            [("Lưu & Đóng", "save"), ("Đóng, không lưu", "discard"), ("Quay lại", None)],
        )
        if choice == "save":
            self.finish_editing()
        elif choice == "discard":
            self.exit_edit_mode(cancelled=True)

    def exit_edit_mode(self, cancelled: bool = False):
        self.is_edit_mode = False
        self._exit_crop_mode()
        if hasattr(self, "_hide_ruby_view"):
            self._hide_ruby_view()
        if hasattr(self, "_apply_panel_split_layout"):
            self._apply_panel_split_layout()
        elif hasattr(self, "grid_columnconfigure"):
            try:
                self.grid_columnconfigure(0, weight=54, minsize=520, uniform="panels")
                self.grid_columnconfigure(1, weight=0, minsize=16)
                self.grid_columnconfigure(2, weight=46, minsize=520, uniform="panels")
            except (tk.TclError, AttributeError):
                pass
        self._clear_edit_histories()
        self.saved_output_path = None
        if hasattr(self, "btn_crop_ocr"):
            self.btn_crop_ocr.configure(state="disabled")
        if hasattr(self, "_sync_overlay_toggle_button"):
            self._sync_overlay_toggle_button()

        self.frame_top_loader.pack(fill="x", padx=16, pady=(16, 0), before=self.frame_controls)
        self.frame_edit.pack_forget()
        self.frame_setup.pack(expand=True, fill="both")

        self.lbl_status_main.configure(text="Sẵn sàng" if cancelled else "Hoàn tất", text_color=TEXT_MAIN)
        self.progress_bar.set(0.0 if cancelled else 1.0)
        self.btn_start.configure(state="normal", text="Bắt đầu OCR", fg_color=BTN_PRIMARY, text_color=TEXT_ON_ACCENT)
        self.btn_pause.configure(state="disabled", text="Tạm dừng", fg_color=BTN_IDLE, text_color=TEXT_MAIN)
        self._set_stop_button("disabled")
        self.load_preview_image(self.current_img_index)
