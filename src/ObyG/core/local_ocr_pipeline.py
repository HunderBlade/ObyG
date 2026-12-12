"""Two-image (clean + numbered ONNX boxes) OCR request builder and response parser."""

from __future__ import annotations

import io
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw

from ObyG.core import furigana
from ObyG.core.config import (
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_JP_SFX,
    normalize_prompt_mode,
)
from ObyG.core.image_utils import (
    _encode_clean_image_bytes,
    _load_overlay_font,
    _open_rgb_with_orientation,
)
from ObyG.core.onnx_detector import (
    DetectedBox,
    detect_page_boxes,
    onnx_detector_available,
    pad_box_for_furigana,
)
from ObyG.core.prompts import (
    CROP_OCR_NO_SFX_ADDON,
    CROP_OCR_PROMPT,
    CROP_OCR_SFX_ADDON,
    CropOcrItem,
    _clean_ocr_text_value,
    format_sfx_text,
)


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


def _draw_numbered_boxes(rgb_image: Image.Image, boxes: list[DetectedBox]) -> Image.Image:
    """Draw crisp numbered rectangles (1..N) onto a copy of rgb_image for Gemini reference."""
    annotated = rgb_image.copy()
    draw = ImageDraw.Draw(annotated)
    w, h = annotated.size
    font_size = max(14, min(28, round(min(w, h) * 0.022)))
    font = _load_overlay_font(font_size)
    stroke_w = max(2, round(min(w, h) * 0.0025))

    for idx, det in enumerate(boxes, start=1):
        px1, py1, px2, py2 = pad_box_for_furigana(det.rect, w, h, bubble_box=det.bubble_box)
        x1, y1 = max(0, int(round(px1))), max(0, int(round(py1)))
        x2, y2 = min(w - 1, int(round(px2))), min(h - 1, int(round(py2)))
        color = (22, 163, 74) if det.bubble_box is not None else (37, 99, 235)
        draw.rectangle((x1, y1, x2, y2), outline=color, width=stroke_w)

        label = str(idx)
        tb = draw.textbbox((0, 0), label, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        pad_x, pad_y = 4, 2
        bx1 = x1
        by1 = max(0, y1 - th - pad_y * 2)
        bx2 = min(w - 1, bx1 + tw + pad_x * 2)
        by2 = by1 + th + pad_y * 2
        draw.rectangle((bx1, by1, bx2, by2), fill=color)
        draw.text((bx1 + pad_x - tb[0], by1 + pad_y - tb[1]), label, fill=(255, 255, 255), font=font)

    return annotated


def _encode_marked_image_bytes(annotated: Image.Image, target_size: int) -> bytes:
    """Downscale annotated image if larger than target_size and encode as PNG."""
    w, h = annotated.size
    short_side = min(w, h)
    if short_side > target_size > 0:
        scale = target_size / short_side
        annotated = annotated.resize(
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            Image.Resampling.BILINEAR,
        )
    buf = io.BytesIO()
    annotated.save(buf, format="PNG")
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
    rgb_image, orientation = _open_rgb_with_orientation(image_path)
    boxes = detect_page_boxes(rgb_image)
    if not boxes:
        return None

    from google.genai import types

    width, height = rgb_image.size
    clean_bytes, clean_mime = _encode_clean_image_bytes(rgb_image, image_path, orientation, target_size)
    marked_image = _draw_numbered_boxes(rgb_image, boxes)
    marked_bytes = _encode_marked_image_bytes(marked_image, target_size)

    prompt = CROP_OCR_PROMPT + (CROP_OCR_SFX_ADDON if include_sfx else CROP_OCR_NO_SFX_ADDON)
    contents: list[Any] = [
        "Image 1 (clean original page):",
        types.Part.from_bytes(data=clean_bytes, mime_type=clean_mime),
        "Image 2 (numbered boxes 1..N):",
        types.Part.from_bytes(data=marked_bytes, mime_type="image/png"),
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
