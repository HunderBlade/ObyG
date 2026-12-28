"""Deep single-page and Vùng khoanh OCR execution module for ObyG.ocr.

Encapsulates Local-SoM-vs-plain-Gemini branching, single-pass ONNX fallback
on empty pages, Webtoon band looping, invalid-box_2d retry, ink refinement,
and multi-region Vùng khoanh crop batching behind a narrow Gemini adapter seam.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ObyG.infra.image_utils import (
    OCR_TARGET_SIZE,
    enlarge_small_crop,
    prepare_cropped_image_bytes,
    prepare_image_bytes,
)
from ObyG.ocr.local_ocr_pipeline import (
    build_local_ocr_requests,
    deduplicate_band_items,
    find_missing_or_anomalous_box_ids,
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
from ObyG.workspace.config import SOURCE_LANG_JP, RuntimeBatchConfig

GeminiGenerateFn = Callable[[Any, Any], str]


def box_2d_to_pixel_crop(
    box_2d: list[int],
    orig_w: int,
    orig_h: int,
) -> tuple[int, int, int, int]:
    """Convert normalized [ymin, xmin, ymax, xmax] (0..1000) into pixel (left, top, right, bottom)."""
    ymin, xmin, ymax, xmax = box_2d
    left = max(0, min(orig_w - 1, round(xmin / 1000.0 * orig_w)))
    top = max(0, min(orig_h - 1, round(ymin / 1000.0 * orig_h)))
    right = max(left + 1, min(orig_w, round(xmax / 1000.0 * orig_w)))
    bottom = max(top + 1, min(orig_h, round(ymax / 1000.0 * orig_h)))
    return (left, top, right, bottom)


def build_edit_items_from_parsed(
    parsed_items: list[dict[str, Any]],
    image_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Renumber parsed OCR items and optionally refine boxes against page ink."""
    if image_path is not None and parsed_items:
        parsed_items = refine_boxes_with_ink(image_path, parsed_items)
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(parsed_items, start=1):
        entry: dict[str, Any] = {"id": idx, "text": str(item.get("text", ""))}
        if item.get("box_2d") is not None:
            entry["box_2d"] = list(item["box_2d"])
        out.append(entry)
    return out


def ocr_page(
    image_path: Path,
    cfg: RuntimeBatchConfig,
    generate: GeminiGenerateFn,
    *,
    debug_dir: Path | None = None,
    log: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """OCR a full page using Local SoM (single ONNX pass) or plain Gemini fallback."""
    if local_detector_supported(cfg.prompt_mode, cfg.source_language):
        requests = build_local_ocr_requests(
            image_path,
            OCR_TARGET_SIZE,
            source_language=cfg.source_language,
            reading_direction=cfg.reading_direction,
            include_sfx=cfg.include_sfx,
            furigana=(cfg.source_language == SOURCE_LANG_JP),
            model=cfg.model,
        )
        if requests:
            all_items: list[dict[str, Any]] = []
            for req in requests:
                raw_text = ""
                band_items: list[dict[str, Any]] = []
                has_invalid = False
                for box_attempt in range(2):
                    raw_text = generate(req.contents, req.schema)
                    if debug_dir is not None:
                        save_raw_response(debug_dir, image_path, raw_text)
                    band_items, has_invalid = req.parse(raw_text)
                    if not has_invalid:
                        break
                    if box_attempt == 0 and log is not None:
                        log(f"⚠️ {image_path.name}: Thiếu box_2d hợp lệ, thử OCR lại 1 lần...")
                if has_invalid:
                    raise ValueError(f"{image_path.name}: Invalid JSON response from OCR model")
                crop_part_builder = getattr(req, "build_box_crop_part", None)
                single_box_prompt = getattr(req, "single_box_prompt", "")
                if crop_part_builder is not None and single_box_prompt:
                    req_boxes = getattr(req, "boxes", ())
                    req_mode = getattr(req, "mode", "som")
                    req_box_2d_list = getattr(req, "box_2d_list", ())
                    flagged_ids = find_missing_or_anomalous_box_ids(
                        raw_text,
                        req_boxes,
                        check_duplicates=(req_mode == "som"),
                    )
                    joiner = "" if cfg.source_language in ("jp", "zh") else " "
                    for crop_id in flagged_ids[:6]:
                        r_txt = generate([crop_part_builder(crop_id - 1), single_box_prompt], list[str])
                        lines = [t.strip() for t in parse_ocr_response_texts(r_txt) if t and t.strip()]
                        rescued_text = joiner.join(lines).strip()
                        if not rescued_text:
                            continue
                        if not cfg.include_sfx:
                            rescued_text = strip_sfx_prefix(rescued_text)
                        if not rescued_text:
                            continue
                        target_box_2d = (
                            list(req_box_2d_list[crop_id - 1])
                            if (crop_id - 1) < len(req_box_2d_list)
                            else None
                        )
                        if target_box_2d is None:
                            continue
                        replaced = False
                        for item in band_items:
                            if item.get("box_2d") == target_box_2d:
                                item["text"] = rescued_text
                                replaced = True
                                break
                        if not replaced:
                            insert_at = min(crop_id - 1, len(band_items))
                            band_items.insert(insert_at, {"text": rescued_text, "box_2d": target_box_2d})
                all_items.extend(band_items)
            if len(requests) > 1:
                all_items = deduplicate_band_items(all_items)
            return build_edit_items_from_parsed(all_items)

    from google.genai import types
    from ObyG.ocr.prompts import OcrBoxItem

    img_bytes, mime_type = prepare_image_bytes(image_path, OCR_TARGET_SIZE)
    image_part = types.Part.from_bytes(data=img_bytes, mime_type=mime_type)
    plain_prompt = build_plain_ocr_prompt(
        cfg.source_language,
        cfg.reading_direction,
        cfg.include_sfx,
        is_region=False,
    )
    if cfg.source_language == SOURCE_LANG_JP:
        plain_prompt += REGION_RUBY_PROMPT

    contents = [image_part, plain_prompt]
    schema = list[OcrBoxItem]
    items: list[dict[str, Any]] = []
    for box_attempt in range(2):
        raw_text = generate(contents, schema)
        parsed_items, has_invalid = parse_ocr_response_items(raw_text)
        items = build_edit_items_from_parsed(parsed_items, image_path)
        if not items or not has_invalid:
            break
        if box_attempt == 0 and log is not None:
            log(f"⚠️ {image_path.name}: Thiếu box_2d hợp lệ, thử OCR lại 1 lần...")
    return items


def ocr_regions(
    image_path: Path,
    regions: list[list[int]],
    cfg: RuntimeBatchConfig,
    generate: GeminiGenerateFn,
) -> list[dict[str, Any]]:
    """OCR one or more manually drawn Vùng khoanh boxes on image_path."""
    if not regions:
        return []

    from PIL import Image, ImageOps
    from google.genai import types
    from ObyG.ocr.prompts import MultiRegionCropEntry

    with Image.open(image_path) as raw_img:
        orig_w, orig_h = ImageOps.exif_transpose(raw_img).size

    region_prompt = build_plain_ocr_prompt(
        cfg.source_language,
        cfg.reading_direction,
        cfg.include_sfx,
        is_region=True,
    )
    new_items: list[dict[str, Any]] = []
    if len(regions) > 1:
        batch_contents: list[Any] = []
        parts: list[Any] = []
        for i, box in enumerate(regions, start=1):
            pixel_box = box_2d_to_pixel_crop(box, orig_w, orig_h)
            raw_b, mime = prepare_cropped_image_bytes(image_path, pixel_box)
            part = types.Part.from_bytes(data=enlarge_small_crop(raw_b), mime_type=mime)
            parts.append(part)
            batch_contents.extend([f"REGION {i}:", part])
        batch_contents.append(build_multi_region_crop_prompt(region_prompt, len(regions)))
        raw_txt = generate(batch_contents, list[MultiRegionCropEntry])
        parsed = parse_multi_region_response(raw_txt, len(regions))
        for idx_b, box in enumerate(regions):
            texts = parsed.get(idx_b)
            if texts is None:
                r_txt = generate([parts[idx_b], region_prompt], list[str])
                texts = parse_ocr_response_texts(r_txt)
            for t in texts:
                cleaned_t = strip_sfx_prefix(t) if not cfg.include_sfx else t
                if cleaned_t:
                    new_items.append({"text": cleaned_t, "box_2d": list(box)})
    else:
        box = regions[0]
        pixel_box = box_2d_to_pixel_crop(box, orig_w, orig_h)
        raw_b, mime = prepare_cropped_image_bytes(image_path, pixel_box)
        part = types.Part.from_bytes(data=enlarge_small_crop(raw_b), mime_type=mime)
        r_txt = generate([part, region_prompt], list[str])
        for t in parse_ocr_response_texts(r_txt):
            cleaned_t = strip_sfx_prefix(t) if not cfg.include_sfx else t
            if cleaned_t:
                new_items.append({"text": cleaned_t, "box_2d": list(box)})
    return new_items
