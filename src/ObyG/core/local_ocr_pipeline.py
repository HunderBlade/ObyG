"""Crop-based OCR request builder and response parser backed by the local ONNX detector."""

from __future__ import annotations

import io
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from ObyG.core import furigana
from ObyG.core.config import (
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_JP_SFX,
    normalize_prompt_mode,
)
from ObyG.core.image_utils import _open_rgb_with_orientation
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
    """Prepared Gemini request and parser for ONNX-detected page crops."""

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


def _encode_crop_png(rgb_image: Image.Image, box: tuple[float, float, float, float]) -> bytes:
    x1 = max(0, int(box[0]))
    y1 = max(0, int(box[1]))
    x2 = min(rgb_image.width, int(round(box[2])))
    y2 = min(rgb_image.height, int(round(box[3])))
    crop = rgb_image.crop((x1, y1, max(x1 + 1, x2), max(y1 + 1, y2)))
    buf = io.BytesIO()
    crop.save(buf, format="PNG")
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
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        crop_id = entry.get("id")
        if not isinstance(crop_id, int) or not (1 <= crop_id <= len(boxes)):
            continue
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
    """Run local ONNX detection on image_path and build a numbered-crop Gemini request."""
    del target_size  # crop resolution comes directly from the oriented page image
    rgb_image, _ = _open_rgb_with_orientation(image_path)
    boxes = detect_page_boxes(rgb_image)
    if not boxes:
        return None

    from google.genai import types

    width, height = rgb_image.size
    contents: list[Any] = []
    for idx, det in enumerate(boxes, start=1):
        padded = pad_box_for_furigana(det.rect, width, height, bubble_box=det.bubble_box)
        png_bytes = _encode_crop_png(rgb_image, padded)
        kind_hint = "speech bubble" if det.bubble_box is not None else "free text"
        contents.append(f"[Crop #{idx} ({kind_hint})]")
        contents.append(types.Part.from_bytes(data=png_bytes, mime_type="image/png"))

    prompt = CROP_OCR_PROMPT + (CROP_OCR_SFX_ADDON if include_sfx else CROP_OCR_NO_SFX_ADDON)
    contents.append(prompt)

    def _parse(raw_text: str) -> tuple[list[dict[str, Any]], bool]:
        return _parse_crop_response(raw_text, boxes, width, height, furigana, include_sfx)

    return LocalOcrRequest(
        contents=contents,
        schema=list[CropOcrItem],
        parse=_parse,
        boxes=boxes,
    )
