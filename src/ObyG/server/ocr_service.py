"""OCR batch execution, single-page/region Re-OCR, and furigana coordination service."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ObyG.editor.state import EditSnapshot, renumber_edit_items
from ObyG.infra.gemini_client import (
    FatalOcrError,
    _sanitize_error_message,
    build_thinking_config_kwargs,
    create_genai_client,
    is_fatal_api_error,
)
from ObyG.infra.image_utils import (
    OCR_TARGET_SIZE,
    build_page_checkpoint_keys,
    common_image_root,
    enlarge_small_crop,
    prepare_cropped_image_bytes,
    prepare_image_bytes,
)
from ObyG.ocr.batch_runner import (
    OcrBatchRunner,
    PageResult,
    ProgressSnapshot,
    format_progress_status,
)
from ObyG.ocr.furigana import PageRuby, strip_ruby
from ObyG.ocr.local_ocr_pipeline import (
    build_local_ocr_request,
    build_local_ocr_requests,
    local_detector_supported,
    save_raw_response,
)
from ObyG.ocr.prompts import (
    REGION_RUBY_PROMPT,
    build_multi_region_crop_prompt,
    build_plain_ocr_prompt,
    parse_multi_region_response,
    parse_ocr_response_items,
    parse_ocr_response_texts,
    strip_sfx_prefix,
)
from ObyG.ocr.text_boxes import refine_boxes_with_ink
from ObyG.translation.policy import resolve_translation_policy
from ObyG.workspace.checkpoints import (
    clear_checkpoint,
    load_checkpoint_summary,
)
from ObyG.workspace.config import (
    CHECKPOINT_STORAGE_OCR_FOLDER,
    SOURCE_LANG_JP,
    RuntimeBatchConfig,
    resolve_request_delay_sec,
)
from ObyG.workspace.state import JobKind, JobSnapshot, WorkspacePhase

if TYPE_CHECKING:
    from ObyG.server.state import ServerAppState


def _box_2d_to_pixel_crop(box_2d: list[int], orig_w: int, orig_h: int) -> tuple[int, int, int, int]:
    """Convert normalized [ymin, xmin, ymax, xmax] (0..1000) into pixel (left, top, right, bottom)."""
    ymin, xmin, ymax, xmax = box_2d
    left = max(0, min(orig_w - 1, round(xmin / 1000.0 * orig_w)))
    top = max(0, min(orig_h - 1, round(ymin / 1000.0 * orig_h)))
    right = max(left + 1, min(orig_w, round(xmax / 1000.0 * orig_w)))
    bottom = max(top + 1, min(orig_h, round(ymax / 1000.0 * orig_h)))
    return (left, top, right, bottom)


class OcrService:
    """Orchestrates batch OCR, Re-OCR, Gemini request building, and furigana stripping/restoring."""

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
        return RuntimeBatchConfig(
            api_key=cfg.api_key,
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

    def build_edit_items_from_parsed(
        self, parsed_items: list[dict], image_path: Path | None = None
    ) -> list[dict]:
        if image_path is not None and parsed_items:
            parsed_items = refine_boxes_with_ink(image_path, parsed_items)
        out: list[dict] = []
        for idx, item in enumerate(parsed_items, start=1):
            entry: dict[str, Any] = {"id": idx, "text": str(item.get("text", ""))}
            if item.get("box_2d") is not None:
                entry["box_2d"] = list(item["box_2d"])
            out.append(entry)
        return out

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

    def prepare_page_request(self, image_path: Path, cfg: RuntimeBatchConfig):
        from google.genai import types
        from ObyG.ocr.prompts import OcrBoxItem

        s = self._state
        if local_detector_supported(cfg.prompt_mode, cfg.source_language):
            request = build_local_ocr_request(
                image_path,
                OCR_TARGET_SIZE,
                source_language=cfg.source_language,
                reading_direction=cfg.reading_direction,
                include_sfx=cfg.include_sfx,
                furigana=(cfg.source_language == SOURCE_LANG_JP),
            )
            if request is not None:
                def _parse_local(text: str):
                    save_raw_response(s._checkpoints_dir.parent / "debug", image_path, text)
                    items, has_invalid = request.parse(text)
                    return self.build_edit_items_from_parsed(items), has_invalid

                return request.contents, request.schema, _parse_local

        img_bytes, mime_type = prepare_image_bytes(image_path, OCR_TARGET_SIZE)
        image_part = types.Part.from_bytes(data=img_bytes, mime_type=mime_type)

        def _parse_plain(text: str):
            items, has_invalid = parse_ocr_response_items(text)
            return self.build_edit_items_from_parsed(items, image_path), has_invalid

        plain_prompt = build_plain_ocr_prompt(
            cfg.source_language,
            cfg.reading_direction,
            cfg.include_sfx,
            is_region=False,
        )
        if cfg.source_language == SOURCE_LANG_JP:
            plain_prompt += REGION_RUBY_PROMPT
        return [image_part, plain_prompt], list[OcrBoxItem], _parse_plain

    def ocr_single_page(self, image_path: Path, cfg: RuntimeBatchConfig) -> list[dict[str, Any]]:
        from google import genai

        s = self._state
        client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)
        try:
            if local_detector_supported(cfg.prompt_mode, cfg.source_language):
                requests = build_local_ocr_requests(
                    image_path,
                    OCR_TARGET_SIZE,
                    source_language=cfg.source_language,
                    reading_direction=cfg.reading_direction,
                    include_sfx=cfg.include_sfx,
                    furigana=(cfg.source_language == SOURCE_LANG_JP),
                )
                if requests:
                    all_items: list[dict[str, Any]] = []
                    for req in requests:
                        band_items: list[dict[str, Any]] = []
                        for box_attempt in range(2):
                            raw_text = self.call_gemini(client, cfg, req.contents, req.schema)
                            save_raw_response(s._checkpoints_dir.parent / "debug", image_path, raw_text)
                            band_items, has_invalid = req.parse(raw_text)
                            if not band_items or not has_invalid:
                                break
                            if box_attempt == 0:
                                s.log(f"⚠️ {image_path.name}: Thiếu box_2d hợp lệ, thử OCR lại 1 lần...")
                        all_items.extend(band_items)
                    return self.build_edit_items_from_parsed(all_items)

            contents, schema, parse = self.prepare_page_request(image_path, cfg)
            items: list[dict] = []
            for box_attempt in range(2):
                raw_text = self.call_gemini(client, cfg, contents, schema)
                items, has_invalid = parse(raw_text)
                if not items or not has_invalid:
                    break
                if box_attempt == 0:
                    s.log(f"⚠️ {image_path.name}: Thiếu box_2d hợp lệ, thử OCR lại 1 lần...")
            return items
        finally:
            if hasattr(client, "close"):
                try:
                    client.close()
                except Exception:
                    pass

    def take_furigana(self, page_index: int, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ruby = PageRuby()
        cleaned = ruby.take(items)
        self._state.page_ruby[page_index] = ruby
        return cleaned

    def with_furigana(self, page_index: int, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ruby = self._state.page_ruby.get(page_index)
        return ruby.restore(items) if ruby is not None else items

    def attach_ruby_field(self, page_index: int, plain_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        plain_copy = [
            {**it, "text": strip_ruby(str(it.get("text", "")))}
            for it in copy.deepcopy(plain_items)
        ]
        annotated = self.with_furigana(page_index, copy.deepcopy(plain_copy))
        out: list[dict[str, Any]] = []
        for plain_it, ann_it in zip(plain_copy, annotated):
            entry = dict(plain_it)
            entry["ruby_text"] = str(ann_it.get("text", plain_it["text"]))
            out.append(entry)
        return out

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
            clear_checkpoint(cp_file)
            if backup_file is not None:
                clear_checkpoint(backup_file)
            s.active_checkpoint_file = cp_file
            s.active_backup_checkpoint_file = backup_file
            s.active_work_dir = root_dir
            if s._config.checkpoint_storage_mode == CHECKPOINT_STORAGE_OCR_FOLDER:
                s._checkpoint_store.register_external(cp_file)
            s._pending_chapter_name = preserved_chapter_name
            s.ocr_results.clear()
            s.original_ocr_results.clear()
            s.page_ruby.clear()
            s.edit_histories.clear()
            if s._workspace.phase == WorkspacePhase.EDITING:
                s._workspace.phase = WorkspacePhase.READY
            s.progress_ratio = 0.0
            s._job_meta = JobSnapshot(kind=JobKind.OCR_RUNNING, progress_ratio=0.0, total=len(files))
            s.status_text = f"Đang khởi tạo {len(files)} trang..."

        s.publish("state", s.get_snapshot())

        def _on_progress(snap: ProgressSnapshot) -> None:
            ratio = (snap.completed_total / snap.total) if snap.total > 0 else 1.0
            status = format_progress_status(snap.completed_total, snap.total, snap.active_threads, snap.eta_sec)
            with s._lock:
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
                if not s.is_paused and s.is_running:
                    s.current_img_index = task.page_index
            s.publish("page_started", {"index": task.page_index})

        def _on_page_completed(res: PageResult) -> None:
            if res.items is not None:
                items = copy.deepcopy(res.items)
                with s._lock:
                    s.ocr_results[res.page_index] = items
                    s.original_ocr_results[res.page_index] = copy.deepcopy(items)
                    s._workspace.has_ocr_results = True
                s.publish("page_updated", {"index": res.page_index, "line_count": len(items)})

        def _on_complete(results: dict[int, PageResult]) -> None:
            should_auto_translate = False
            with s._lock:
                s._runner = None
                s._active_key_pool = None
                for idx, res in results.items():
                    if res.items is not None:
                        cleaned = self.take_furigana(idx, copy.deepcopy(res.items))
                        s.ocr_results[idx] = cleaned
                        s.original_ocr_results[idx] = copy.deepcopy(cleaned)
                s._workspace.has_ocr_results = bool(s.ocr_results)
                s.progress_ratio = 1.0
                s._job_meta = JobSnapshot(
                    kind=JobKind.IDLE,
                    progress_ratio=1.0,
                    completed=len(s.ocr_results),
                    total=len(s.image_files),
                )
                s.status_text = f"Hoàn tất OCR ({len(s.ocr_results)}/{len(s.image_files)} trang)"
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
                ).auto_after_ocr
                s._workspace.finish_ocr(enter_edit=not should_auto_translate)
                if not should_auto_translate and s.image_files:
                    s.current_img_index = 0
                    s._ensure_page_history(0)
            s._persist_checkpoint()
            if should_auto_translate:
                s.start_translation(scope="chapter", enter_edit_after=True)
                s.publish("job_done", {"kind": "ocr_to_translate", "snapshot": s.get_snapshot()})
            else:
                s.publish("job_done", {"kind": "ocr", "snapshot": s.get_snapshot()})

        def _on_fatal(exc: Exception) -> None:
            s.log(f"❌ Lỗi nghiêm trọng: {exc}")
            with s._lock:
                s._workspace.finish_ocr(enter_edit=False)
                s._runner = None
                s._active_key_pool = None
                s._job_meta = JobSnapshot(
                    kind=JobKind.IDLE,
                    error_code="OCR_FATAL",
                    error_message=str(exc),
                )
                s.status_text = f"Dừng do lỗi: {exc}"
            s.publish("job_done", {"kind": "ocr_error", "error": str(exc), "snapshot": s.get_snapshot()})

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
        )
        with s._lock:
            s._runner = runner
        runner.start()
        return {"started": True}

    def pause_ocr(self) -> dict[str, Any]:
        s = self._state
        with s._lock:
            runner = s._runner
            changed = s._workspace.pause_ocr()
            if not changed:
                return {"paused": True}
            s.status_text = "Đang tạm dừng..."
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
            s.status_text = "Đang tiếp tục OCR..."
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
            s.status_text = "Đã hủy tác vụ OCR"
        if runner is not None:
            try:
                runner.stop()
            except Exception:
                pass
        s.publish("state", s.get_snapshot())
        return {"cancelled": True}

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
            if not cfg.api_key:
                raise ValueError("Chưa nhập API Key.")
            s._workspace.start_reocr()
            s._job_meta = JobSnapshot(kind=JobKind.REOCR_PAGE, target_page=index)
            img_path = s.image_files[index]
        s.publish("state", s.get_snapshot())

        try:
            if regions:
                from PIL import Image, ImageOps
                from google import genai
                from google.genai import types
                from ObyG.ocr.prompts import MultiRegionCropEntry

                with Image.open(img_path) as raw_img:
                    orig_w, orig_h = ImageOps.exif_transpose(raw_img).size

                region_prompt = build_plain_ocr_prompt(
                    cfg.source_language,
                    cfg.reading_direction,
                    cfg.include_sfx,
                    is_region=True,
                )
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
                        raw_txt = self.call_gemini(client, cfg, batch_contents, list[MultiRegionCropEntry])
                        parsed = parse_multi_region_response(raw_txt, len(regions))
                        for idx_b, box in enumerate(regions):
                            texts = parsed.get(idx_b)
                            if texts is None:
                                r_txt = self.call_gemini(client, cfg, [parts[idx_b], region_prompt], list[str])
                                texts = parse_ocr_response_texts(r_txt)
                            for t in texts:
                                cleaned_t = strip_sfx_prefix(t) if not cfg.include_sfx else t
                                if cleaned_t:
                                    new_items.append({"text": cleaned_t, "box_2d": list(box)})
                    else:
                        box = regions[0]
                        pixel_box = _box_2d_to_pixel_crop(box, orig_w, orig_h)
                        raw_b, mime = prepare_cropped_image_bytes(img_path, pixel_box)
                        part = types.Part.from_bytes(data=enlarge_small_crop(raw_b), mime_type=mime)
                        r_txt = self.call_gemini(client, cfg, [part, region_prompt], list[str])
                        for t in parse_ocr_response_texts(r_txt):
                            cleaned_t = strip_sfx_prefix(t) if not cfg.include_sfx else t
                            if cleaned_t:
                                new_items.append({"text": cleaned_t, "box_2d": list(box)})
                finally:
                    if hasattr(client, "close"):
                        client.close()

                if new_items:
                    new_items = s._translation.maybe_translate_region_items(index, new_items)

                with s._lock:
                    existing = list(s.ocr_results.get(index, []))
                    ruby_obj = s.page_ruby.get(index)
                    if ruby_obj is None:
                        ruby_obj = PageRuby()
                        s.page_ruby[index] = ruby_obj
                    plain_new = ruby_obj.take(new_items)
                    merged = renumber_edit_items(existing + plain_new)
                    s.ocr_results[index] = merged
                    hist = s._ensure_page_history(index)
                    hist.push(EditSnapshot.from_items(merged, selected_row=max(0, len(merged) - 1), cursor_pos=0))
                    res_items = self.attach_ruby_field(index, merged)
            else:
                full_items = self.ocr_single_page(img_path, cfg)
                with s._lock:
                    cleaned = self.take_furigana(index, copy.deepcopy(full_items))
                    s.ocr_results[index] = cleaned
                    s.original_ocr_results[index] = copy.deepcopy(cleaned)
                    hist = s._ensure_page_history(index)
                    hist.push(EditSnapshot.from_items(cleaned, selected_row=0 if cleaned else -1, cursor_pos=0))
                    res_items = self.attach_ruby_field(index, cleaned)
        finally:
            with s._lock:
                s._workspace.finish_reocr()
                s._workspace.has_ocr_results = bool(s.ocr_results)
                s._job_meta = JobSnapshot(kind=JobKind.IDLE)
            s._persist_checkpoint()
            s.publish("state", s.get_snapshot())

        return {"index": index, "items": res_items}
