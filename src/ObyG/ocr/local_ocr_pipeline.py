"""Two-image (clean + numbered ONNX boxes) OCR request builder and response parser."""

from __future__ import annotations

import io
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw

from ObyG.ocr import furigana
from ObyG.workspace.config import (
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_JP_SFX,
    normalize_prompt_mode,
)
from ObyG.infra.image_utils import (
    _load_overlay_font,
    _open_rgb_with_orientation,
)
from ObyG.ocr.onnx_detector import (
    DetectedBox,
    detect_page_boxes,
    onnx_detector_available,
    pad_box_for_furigana,
)
from ObyG.ocr.prompts import (
    CROP_OCR_NO_SFX_ADDON,
    CROP_OCR_PROMPT,
    CROP_OCR_SFX_ADDON,
    CropOcrItem,
    _clean_ocr_text_value,
    format_sfx_text,
)


CLEAN_IMAGE_MIN_SIDE = 1024
CLEAN_JPEG_QUALITY = 88
MARKED_IMAGE_MAX_SIDE = 768
MARKED_JPEG_QUALITY = 80


@dataclass(frozen=True)
class LocalOcrRequest:
    """Prepared Gemini request and parser for ONNX-detected numbered boxes."""

    contents: list[Any]
    schema: Any
    parse: Callable[[str], tuple[list[dict[str, Any]], bool]]
    boxes: list[DetectedBox]


def local_detector_supported(prompt_mode: str) -> bool:
    """Return True for Japanese manga modes when ONNX Runtime is available."""
    return onnx_detector_available() and normalize_prompt_mode(prompt_mode) in (
        PROMPT_MODE_MANGA_JP_EN,
        PROMPT_MODE_MANGA_JP_SFX,
    )


def save_raw_response(debug_dir: Path, image_path: Path, raw_text: str) -> None:
    """Persist raw Gemini OCR response when OBYG_DEBUG_SOM is enabled."""
    if not os.environ.get("OBYG_DEBUG_SOM"):
        return
    try:
        debug_dir.mkdir(parents=True, exist_ok=True)
        (debug_dir / f"{image_path.stem}.raw.json").write_text(raw_text, encoding="utf-8")
    except OSError:
        pass


def _rect_intersection_area(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy


def _place_label_rect(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    badge_w: int,
    badge_h: int,
    img_w: int,
    img_h: int,
    placed: list[tuple[int, int, int, int]],
) -> tuple[int, int, int, int]:
    """Pick a non-overlapping badge rect around (x1, y1, x2, y2), clamping to image bounds."""
    max_x = max(0, img_w - 1)
    max_y = max(0, img_h - 1)
    raw_candidates = [
        (x1, y1 - badge_h),                  # top-left outside
        (x2 - badge_w, y1 - badge_h),        # top-right outside
        (x1, y2),                            # bottom-left outside
        (x2 - badge_w, y2),                  # bottom-right outside
        (x1, y1),                            # top-left inside
    ]
    candidates: list[tuple[int, int, int, int]] = []
    for cx, cy in raw_candidates:
        bx1 = max(0, min(max_x - badge_w, cx))
        by1 = max(0, min(max_y - badge_h, cy))
        bx2 = min(max_x, bx1 + badge_w)
        by2 = min(max_y, by1 + badge_h)
        candidates.append((bx1, by1, bx2, by2))

    best = candidates[0]
    best_overlap: int | None = None
    for cand in candidates:
        overlap = sum(_rect_intersection_area(cand, p) for p in placed)
        if overlap == 0:
            return cand
        if best_overlap is None or overlap < best_overlap:
            best_overlap = overlap
            best = cand
    return best


def _draw_numbered_boxes(
    rgb_image: Image.Image,
    boxes: list[DetectedBox],
    max_side: int = MARKED_IMAGE_MAX_SIDE,
) -> Image.Image:
    """Downscale to max_side first, then draw crisp numbered rectangles (1..N) onto a copy."""
    orig_w, orig_h = rgb_image.size
    scale = min(1.0, max_side / float(max(1, orig_w, orig_h)))
    if scale < 1.0:
        annotated = rgb_image.resize(
            (max(1, int(round(orig_w * scale))), max(1, int(round(orig_h * scale)))),
            Image.Resampling.LANCZOS,
        )
    else:
        annotated = rgb_image.copy()

    draw = ImageDraw.Draw(annotated)
    w, h = annotated.size
    font_size = max(12, min(20, round(min(w, h) * 0.026)))
    font = _load_overlay_font(font_size)
    stroke_w = max(2, round(min(w, h) * 0.003))
    placed_badges: list[tuple[int, int, int, int]] = []

    for idx, det in enumerate(boxes, start=1):
        px1, py1, px2, py2 = pad_box_for_furigana(det.rect, orig_w, orig_h, bubble_box=det.bubble_box)
        x1, y1 = max(0, int(round(px1 * scale))), max(0, int(round(py1 * scale)))
        x2, y2 = min(w - 1, int(round(px2 * scale))), min(h - 1, int(round(py2 * scale)))
        color = (22, 163, 74) if det.bubble_box is not None else (37, 99, 235)
        draw.rectangle((x1, y1, x2, y2), outline=color, width=stroke_w)

        label = str(idx)
        tb = draw.textbbox((0, 0), label, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        pad_x, pad_y = 3, 2
        badge_w = tw + pad_x * 2
        badge_h = th + pad_y * 2
        bx1, by1, bx2, by2 = _place_label_rect(x1, y1, x2, y2, badge_w, badge_h, w, h, placed_badges)
        placed_badges.append((bx1, by1, bx2, by2))
        draw.rectangle((bx1, by1, bx2, by2), fill=color)
        draw.text((bx1 + pad_x - tb[0], by1 + pad_y - tb[1]), label, fill=(255, 255, 255), font=font)

    return annotated


def _encode_clean_jpeg(rgb_image: Image.Image, target_min_side: int = CLEAN_IMAGE_MIN_SIDE) -> bytes:
    """Downscale shortest side to target_min_side if larger and JPEG-encode at q88 (4:4:4)."""
    w, h = rgb_image.size
    img = rgb_image
    if min(w, h) > target_min_side > 0:
        scale = target_min_side / float(min(w, h))
        img = rgb_image.resize(
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            Image.Resampling.LANCZOS,
        )
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=CLEAN_JPEG_QUALITY, subsampling=0, optimize=True)
    return buf.getvalue()


def _encode_marked_image_bytes(annotated: Image.Image) -> bytes:
    """JPEG-encode annotated overview image at q80 (4:4:4)."""
    buf = io.BytesIO()
    annotated.save(buf, format="JPEG", quality=MARKED_JPEG_QUALITY, subsampling=0, optimize=True)
    return buf.getvalue()


def _to_box_2d(box: DetectedBox, width: int, height: int) -> list[int]:
    return [
        max(0, min(1000, round(box.y1 / max(1, height) * 1000))),
        max(0, min(1000, round(box.x1 / max(1, width) * 1000))),
        max(0, min(1000, round(box.y2 / max(1, height) * 1000))),
        max(0, min(1000, round(box.x2 / max(1, width) * 1000))),
    ]


def _extract_ruby_pairs(raw_ruby: Any) -> list[tuple[str, str]]:
    if not isinstance(raw_ruby, list):
        return []
    pairs: list[tuple[str, str]] = []
    for entry in raw_ruby:
        if not isinstance(entry, dict):
            continue
        base = str(entry.get("base", "")).strip()
        reading = str(entry.get("reading", "")).strip()
        if base and reading:
            pairs.append((base, reading))
    return pairs


def _parse_crop_response(
    raw_text: str,
    boxes: list[DetectedBox],
    width: int,
    height: int,
    furigana_enabled: bool,
    include_sfx: bool,
) -> tuple[list[dict[str, Any]], bool]:
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        return [], True
    if not isinstance(parsed, list):
        return [], True

    items: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        crop_id = entry.get("id")
        if not isinstance(crop_id, int) or not (1 <= crop_id <= len(boxes)) or crop_id in seen_ids:
            continue
        seen_ids.add(crop_id)
        det = boxes[crop_id - 1]
        is_sfx = bool(entry.get("is_sfx"))
        if is_sfx and not include_sfx and det.bubble_box is None:
            continue
        text = _clean_ocr_text_value(entry.get("text", ""))
        if not text:
            continue
        if furigana_enabled:
            pairs = _extract_ruby_pairs(entry.get("ruby"))
            if pairs:
                text = furigana.annotate(text, pairs)
        if include_sfx and is_sfx:
            text = format_sfx_text(text)
        items.append({"text": text, "box_2d": _to_box_2d(det, width, height)})

    return items, False


def build_local_ocr_request(
    image_path: Path,
    target_size: int,
    *,
    furigana: bool = True,
    include_sfx: bool = False,
) -> LocalOcrRequest | None:
    """Run local ONNX detection on image_path and build a 2-image (clean + numbered) Gemini request."""
    rgb_image, _ = _open_rgb_with_orientation(image_path)
    boxes = detect_page_boxes(rgb_image)
    if not boxes:
        return None

    from google.genai import types

    width, height = rgb_image.size
    clean_bytes = _encode_clean_jpeg(rgb_image, max(target_size, CLEAN_IMAGE_MIN_SIDE))
    marked_image = _draw_numbered_boxes(rgb_image, boxes, MARKED_IMAGE_MAX_SIDE)
    marked_bytes = _encode_marked_image_bytes(marked_image)

    prompt = CROP_OCR_PROMPT + (CROP_OCR_SFX_ADDON if include_sfx else CROP_OCR_NO_SFX_ADDON)
    contents: list[Any] = [
        "Image 1 (clean original page):",
        types.Part.from_bytes(data=clean_bytes, mime_type="image/jpeg"),
        "Image 2 (numbered boxes 1..N):",
        types.Part.from_bytes(data=marked_bytes, mime_type="image/jpeg"),
        prompt,
    ]

    def _parse(raw_text: str) -> tuple[list[dict[str, Any]], bool]:
        return _parse_crop_response(raw_text, boxes, width, height, furigana, include_sfx)

    return LocalOcrRequest(
        contents=contents,
        schema=list[CropOcrItem],
        parse=_parse,
        boxes=boxes,
    )
