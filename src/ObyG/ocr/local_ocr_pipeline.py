"""Two-image (clean + numbered ONNX boxes) OCR request builder and response parser."""

from __future__ import annotations

import io
import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, NamedTuple, Sequence

from PIL import Image, ImageDraw

from ObyG.ocr import furigana
from ObyG.workspace.config import (
    DEFAULT_READING_DIRECTION,
    SOURCE_LANG_JP,
    normalize_box_2d,
    normalize_reading_direction,
    normalize_source_language,
)
from ObyG.infra.image_utils import (
    _load_overlay_font,
    _open_rgb_with_orientation,
)
from ObyG.ocr.onnx_detector import (
    WEBTOON_ASPECT_THRESHOLD,
    DetectedBox,
    detect_page_boxes,
    onnx_detector_available,
    pad_box_for_furigana,
)
from ObyG.ocr.prompts import (
    CropOcrResponse,
    REGION_RUBY_PROMPT,
    _clean_ocr_text_value,
    build_crop_ocr_prompt,
    build_isolated_crops_ocr_prompt,
    build_plain_ocr_prompt,
    format_sfx_text,
    strip_sfx_prefix,
)


CLEAN_IMAGE_MIN_SIDE = 1024
CLEAN_IMAGE_DENSE_MIN_SIDE = 1440
CLEAN_JPEG_QUALITY = 88
MARKED_IMAGE_MAX_SIDE = 1280
MARKED_JPEG_QUALITY = 80
WEBTOON_GEMINI_BAND_HEIGHT_RATIO = 2.2
CROP_ISOLATION_BOX_THRESHOLD = 8
CROP_ISOLATION_PROXIMITY_RATIO = 0.35
CROP_ISOLATION_OVERVIEW_MAX_SIDE = 1280
CROP_ISOLATION_MAX_PER_REQUEST = 16
CROP_ISOLATION_MIN_SIDE = 160
CROP_ISOLATION_MAX_SIDE = 768


def supports_part_media_resolution(model_name: str) -> bool:
    """Return True when the Gemini model supports per-Part media_resolution (Gemini 3+/4+)."""
    clean = str(model_name or "").strip().lower()
    if clean.startswith("models/"):
        clean = clean[len("models/") :]
    return clean.startswith("gemini-3") or clean.startswith("gemini-4")

_BOX_COLOR_PALETTE: tuple[tuple[int, int, int], ...] = (
    (22, 163, 74),   # emerald
    (37, 99, 235),   # blue
    (220, 38, 38),   # red
    (217, 119, 6),   # amber
    (147, 51, 234),  # purple
    (8, 145, 178),   # cyan
)


@dataclass(frozen=True)
class LocalOcrRequest:
    """Prepared Gemini request and parser for ONNX-detected numbered boxes."""

    contents: list[Any]
    schema: Any
    parse: Callable[[str], tuple[list[dict[str, Any]], bool]]
    boxes: list[DetectedBox]
    mode: str = "som"
    build_box_crop_part: Callable[[int], Any] | None = None
    single_box_prompt: str = ""
    box_2d_list: tuple[list[int], ...] = ()


def local_detector_supported(
    prompt_mode: str = "",
    source_language: str | None = None,
) -> bool:
    """Return True for all supported source languages when ONNX Runtime is available."""
    _ = (prompt_mode, source_language)
    return onnx_detector_available()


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
    other_boxes: Sequence[tuple[int, int, int, int]] = (),
) -> tuple[int, int, int, int]:
    """Pick a non-overlapping badge rect around (x1, y1, x2, y2), avoiding placed badges and adjacent boxes."""
    max_x = max(0, img_w - 1)
    max_y = max(0, img_h - 1)
    raw_candidates = [
        (x1, y1 - badge_h),                  # top-left outside
        (x2 - badge_w, y1 - badge_h),        # top-right outside
        (x1, y2),                            # bottom-left outside
        (x2 - badge_w, y2),                  # bottom-right outside
        (x1 - badge_w, y1),                  # left-top outside
        (x2, y1),                            # right-top outside
        (x1, y1),                            # top-left inside
        (x2 - badge_w, y1),                  # top-right inside
    ]
    candidates: list[tuple[int, int, int, int]] = []
    for cx, cy in raw_candidates:
        bx1 = max(0, min(max_x - badge_w, cx))
        by1 = max(0, min(max_y - badge_h, cy))
        bx2 = min(max_x, bx1 + badge_w)
        by2 = min(max_y, by1 + badge_h)
        candidates.append((bx1, by1, bx2, by2))

    obstacles = tuple(placed) + tuple(other_boxes)
    best = candidates[0]
    best_overlap: int | None = None
    for cand in candidates:
        overlap = sum(_rect_intersection_area(cand, p) for p in obstacles)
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
    *,
    pad_furigana: bool = True,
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

    scaled_rects: list[tuple[int, int, int, int]] = []
    for i, det in enumerate(boxes):
        if pad_furigana:
            neighbor_boxes = [b.rect for j, b in enumerate(boxes) if j != i]
            px1, py1, px2, py2 = pad_box_for_furigana(
                det.rect,
                orig_w,
                orig_h,
                bubble_box=det.bubble_box,
                neighbor_boxes=neighbor_boxes,
                kind=det.kind,
            )
        else:
            px1, py1, px2, py2 = det.rect
        x1 = max(0, min(w - 1, int(round(px1 * scale))))
        y1 = max(0, min(h - 1, int(round(py1 * scale))))
        x2 = max(x1, min(w - 1, int(round(px2 * scale))))
        y2 = max(y1, min(h - 1, int(round(py2 * scale))))
        scaled_rects.append((x1, y1, x2, y2))

    for idx, (x1, y1, x2, y2) in enumerate(scaled_rects, start=1):
        color = _BOX_COLOR_PALETTE[(idx - 1) % len(_BOX_COLOR_PALETTE)]
        draw.rectangle((x1, y1, x2, y2), outline=color, width=stroke_w)

        label = str(idx)
        tb = draw.textbbox((0, 0), label, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        pad_x, pad_y = 3, 2
        badge_w = tw + pad_x * 2
        badge_h = th + pad_y * 2
        other_boxes = [r for j, r in enumerate(scaled_rects) if j != (idx - 1)]
        bx1, by1, bx2, by2 = _place_label_rect(
            x1,
            y1,
            x2,
            y2,
            badge_w,
            badge_h,
            w,
            h,
            placed_badges,
            other_boxes=other_boxes,
        )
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


def _boxes_overlap_high(a: list[int], b: list[int], threshold: float = 0.5) -> bool:
    """Return True when IoU or IoS (intersection / smaller box area) >= threshold."""
    ay1, ax1, ay2, ax2 = a
    by1, bx1, by2, bx2 = b
    iy1 = max(ay1, by1)
    ix1 = max(ax1, bx1)
    iy2 = min(ay2, by2)
    ix2 = min(ax2, bx2)
    if iy2 <= iy1 or ix2 <= ix1:
        return False
    inter = float((iy2 - iy1) * (ix2 - ix1))
    area_a = float(max(1, (ay2 - ay1) * (ax2 - ax1)))
    area_b = float(max(1, (by2 - by1) * (bx2 - bx1)))
    union = area_a + area_b - inter
    iou = inter / union if union > 0.0 else 0.0
    ios = inter / min(area_a, area_b)
    return iou >= threshold or ios >= threshold


def _remap_band_box_2d(
    box: list[int],
    band_y1: int,
    band_y2: int,
    full_height: int,
) -> list[int]:
    if full_height <= 0 or (band_y1 == 0 and band_y2 == full_height):
        return box
    band_h = max(1, band_y2 - band_y1)
    ymin = max(0, min(1000, round((band_y1 + (box[0] / 1000.0) * band_h) / full_height * 1000)))
    ymax = max(0, min(1000, round((band_y1 + (box[2] / 1000.0) * band_h) / full_height * 1000)))
    if ymin >= ymax:
        ymax = min(1000, ymin + 1)
    return [ymin, box[1], ymax, box[3]]


def _box_reading_sort_key(box: list[int], reading_direction: str) -> tuple[int, int]:
    """Coarse reading-order key (row band, horizontal primary) from [ymin, xmin, ymax, xmax]."""
    ymin, xmin, ymax, xmax = box
    y_center = (ymin + ymax) // 2
    row_band = y_center // 150
    horiz = -xmax if reading_direction != "ltr" else xmin
    return (row_band, horiz)


class _StagedCropItem(NamedTuple):
    is_rescued: bool
    clean_key: str
    payload: dict[str, Any]


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        nl = text.find("\n")
        if nl != -1:
            text = text[nl + 1 :]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
    return text


def deduplicate_band_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop duplicate items produced across overlapping Webtoon pad_y bands."""
    kept: list[dict[str, Any]] = []
    for item in items:
        clean_t = strip_sfx_prefix(str(item.get("text", ""))).strip()
        box = item.get("box_2d")
        is_dup = False
        if clean_t and isinstance(box, list) and len(box) == 4:
            for existing in kept:
                ex_t = strip_sfx_prefix(str(existing.get("text", ""))).strip()
                ex_box = existing.get("box_2d")
                if ex_t == clean_t and isinstance(ex_box, list) and len(ex_box) == 4:
                    if _boxes_overlap_high(box, ex_box, threshold=0.35):
                        is_dup = True
                        break
        if not is_dup:
            kept.append(item)
    return kept


def _is_reading_order_inverted(order: Sequence[int]) -> bool:
    """Return True when a sequence of box IDs is globally inverted (>65% inverted pairs)."""
    n = len(order)
    if n < 4:
        return False
    total = n * (n - 1) // 2
    inversions = 0
    for i in range(n):
        oi = order[i]
        for j in range(i + 1, n):
            if oi > order[j]:
                inversions += 1
    return (inversions / float(total)) > 0.65


def _parse_crop_response(
    raw_text: str,
    boxes: list[DetectedBox],
    width: int,
    height: int,
    furigana_enabled: bool,
    include_sfx: bool,
    *,
    band_y1: int = 0,
    band_y2: int | None = None,
    reading_direction: str = DEFAULT_READING_DIRECTION,
    trust_model_reading_order: bool = True,
) -> tuple[list[dict[str, Any]], bool]:
    try:
        parsed = json.loads(_strip_json_fences(raw_text))
    except json.JSONDecodeError:
        return [], True

    raw_reading_order: list[Any] = []
    raw_rescued: list[Any] = []
    is_decoupled_dict = isinstance(parsed, dict)
    if is_decoupled_dict:
        raw_boxes = parsed.get("boxes")
        if not isinstance(raw_boxes, list):
            return [], True
        ro_val = parsed.get("reading_order")
        if isinstance(ro_val, list):
            raw_reading_order = ro_val
        rs_val = parsed.get("rescued_sfx")
        if isinstance(rs_val, list):
            raw_rescued = rs_val
    elif isinstance(parsed, list):
        raw_boxes = parsed
    else:
        return [], True

    eff_band_y2 = height if band_y2 is None else band_y2
    staged: list[_StagedCropItem] = []
    boxed_by_id: dict[int, dict[str, Any]] = {}
    seen_ids: set[int] = set()
    boxed_texts: set[str] = set()
    boxed_coords: list[list[int]] = []

    for entry in raw_boxes:
        if not isinstance(entry, dict):
            continue
        crop_id = entry.get("id")
        if isinstance(crop_id, bool):
            continue
        is_sfx = bool(entry.get("is_sfx"))

        if crop_id == 0:
            if not (include_sfx and is_sfx):
                continue
            norm_box = normalize_box_2d(entry.get("box_2d"))
            if norm_box is None:
                continue
            text = _clean_ocr_text_value(entry.get("text", ""))
            clean_key = strip_sfx_prefix(text).strip()
            if not clean_key:
                continue
            full_box = _remap_band_box_2d(norm_box, band_y1, eff_band_y2, height)
            staged.append(_StagedCropItem(True, clean_key, {"text": format_sfx_text(clean_key), "box_2d": full_box}))
            continue

        if not isinstance(crop_id, int) or not (1 <= crop_id <= len(boxes)) or crop_id in seen_ids:
            continue
        seen_ids.add(crop_id)
        det = boxes[crop_id - 1]
        if is_sfx and not include_sfx and det.bubble_box is None:
            continue
        text = _clean_ocr_text_value(entry.get("text", ""))
        if not text:
            continue
        clean_key = strip_sfx_prefix(text).strip()
        if furigana_enabled:
            pairs = _extract_ruby_pairs(entry.get("ruby"))
            if pairs:
                text = furigana.annotate(text, pairs)
        if include_sfx and is_sfx:
            text = format_sfx_text(text)
        box_2d = _to_box_2d(det, width, height)
        payload = {"text": text, "box_2d": box_2d}
        boxed_texts.add(clean_key)
        boxed_coords.append(box_2d)
        boxed_by_id[crop_id] = payload
        staged.append(_StagedCropItem(False, clean_key, payload))

    if include_sfx:
        for entry in raw_rescued:
            if not isinstance(entry, dict):
                continue
            norm_box = normalize_box_2d(entry.get("box_2d"))
            if norm_box is None:
                continue
            text = _clean_ocr_text_value(entry.get("text", ""))
            clean_key = strip_sfx_prefix(text).strip()
            if not clean_key:
                continue
            full_box = _remap_band_box_2d(norm_box, band_y1, eff_band_y2, height)
            staged.append(_StagedCropItem(True, clean_key, {"text": format_sfx_text(clean_key), "box_2d": full_box}))

    rescued_items: list[dict[str, Any]] = []
    seen_rescued_texts: set[str] = set()
    seen_rescued_boxes: list[list[int]] = []
    legacy_boxed_items: list[dict[str, Any]] = []
    for item in staged:
        if item.is_rescued:
            if item.clean_key in boxed_texts or item.clean_key in seen_rescued_texts:
                continue
            cand_box = item.payload["box_2d"]
            if any(_boxes_overlap_high(cand_box, b) for b in boxed_coords):
                continue
            if any(_boxes_overlap_high(cand_box, b) for b in seen_rescued_boxes):
                continue
            seen_rescued_texts.add(item.clean_key)
            seen_rescued_boxes.append(cand_box)
            rescued_items.append(item.payload)
        else:
            legacy_boxed_items.append(item.payload)

    if is_decoupled_dict:
        if not trust_model_reading_order:
            boxed_items = [boxed_by_id[crop_id] for crop_id in sorted(boxed_by_id)]
        else:
            valid_order: list[int] = []
            used_order: set[int] = set()
            for raw_id in raw_reading_order:
                if isinstance(raw_id, bool) or not isinstance(raw_id, int):
                    continue
                if raw_id in used_order or raw_id not in boxed_by_id:
                    continue
                used_order.add(raw_id)
                valid_order.append(raw_id)
            if _is_reading_order_inverted(valid_order):
                boxed_items = [boxed_by_id[crop_id] for crop_id in sorted(boxed_by_id)]
            else:
                ordered_boxed = [boxed_by_id[crop_id] for crop_id in valid_order]
                for crop_id in sorted(boxed_by_id):
                    if crop_id not in used_order:
                        ordered_boxed.append(boxed_by_id[crop_id])
                boxed_items = ordered_boxed
    else:
        boxed_items = legacy_boxed_items

    if not rescued_items:
        return boxed_items, False

    items = list(boxed_items)
    for r_item in rescued_items:
        if not items:
            items.append(r_item)
            continue
        if is_decoupled_dict:
            rb = r_item["box_2d"]
            rcy = (rb[0] + rb[2]) / 2.0
            rcx = (rb[1] + rb[3]) / 2.0
            r_key = _box_reading_sort_key(rb, reading_direction)
            anchor_idx = min(
                range(len(items)),
                key=lambda i: (
                    ((items[i]["box_2d"][0] + items[i]["box_2d"][2]) / 2.0 - rcy) ** 2
                    + ((items[i]["box_2d"][1] + items[i]["box_2d"][3]) / 2.0 - rcx) ** 2
                ),
            )
            anchor_key = _box_reading_sort_key(items[anchor_idx]["box_2d"], reading_direction)
            insert_at = anchor_idx if r_key < anchor_key else anchor_idx + 1
            items.insert(insert_at, r_item)
        else:
            r_key = _box_reading_sort_key(r_item["box_2d"], reading_direction)
            insert_at = len(items)
            for idx, existing in enumerate(items):
                if _box_reading_sort_key(existing["box_2d"], reading_direction) > r_key:
                    insert_at = idx
                    break
            items.insert(insert_at, r_item)
    return items, False


def partition_boxes_into_webtoon_bands(
    boxes: list[DetectedBox],
    width: int,
    height: int,
) -> list[tuple[int, int, list[int]]]:
    """Group boxes into non-splitting vertical (y1, y2, indices) bands for tall Webtoon strips."""
    if not boxes:
        return []
    if width <= 0 or height <= 0 or height <= width * WEBTOON_ASPECT_THRESHOLD:
        return [(0, max(0, height), list(range(len(boxes))))]

    max_band_h = max(64, int(round(width * WEBTOON_GEMINI_BAND_HEIGHT_RATIO)))
    pad_y = max(24, int(round(width * 0.06)))
    sorted_indices = sorted(range(len(boxes)), key=lambda i: (boxes[i].y1, boxes[i].x1))

    bands: list[tuple[int, int, list[int]]] = []
    cur_group: list[int] = [sorted_indices[0]]
    cur_min_y = boxes[sorted_indices[0]].y1
    cur_max_y = boxes[sorted_indices[0]].y2

    for idx in sorted_indices[1:]:
        det = boxes[idx]
        cand_min = min(cur_min_y, det.y1)
        cand_max = max(cur_max_y, det.y2)
        if (cand_max - cand_min) <= max_band_h:
            cur_group.append(idx)
            cur_min_y = cand_min
            cur_max_y = cand_max
        else:
            by1 = max(0, int(math.floor(cur_min_y)) - pad_y)
            by2 = min(height, int(math.ceil(cur_max_y)) + pad_y)
            bands.append((by1, by2, sorted(cur_group)))
            cur_group = [idx]
            cur_min_y = det.y1
            cur_max_y = det.y2

    by1 = max(0, int(math.floor(cur_min_y)) - pad_y)
    by2 = min(height, int(math.ceil(cur_max_y)) + pad_y)
    bands.append((by1, by2, sorted(cur_group)))
    return bands


def _shift_box_y(det: DetectedBox, dy: float) -> DetectedBox:
    bubble = (
        (det.bubble_box[0], det.bubble_box[1] + dy, det.bubble_box[2], det.bubble_box[3] + dy)
        if det.bubble_box is not None
        else None
    )
    return DetectedBox(
        det.x1,
        det.y1 + dy,
        det.x2,
        det.y2 + dy,
        det.score,
        det.kind,
        bubble_box=bubble,
    )


def should_use_crop_isolation(boxes: Sequence[DetectedBox]) -> bool:
    """Return True when dense or tightly adjacent boxes should use isolated multi-part crops."""
    n = len(boxes)
    if n <= 1:
        return False
    if n >= CROP_ISOLATION_BOX_THRESHOLD:
        return True
    for i in range(n):
        a = boxes[i]
        wi = max(1.0, a.x2 - a.x1)
        hi = max(1.0, a.y2 - a.y1)
        for j in range(i + 1, n):
            b = boxes[j]
            wj = max(1.0, b.x2 - b.x1)
            hj = max(1.0, b.y2 - b.y1)
            v_overlap = min(a.y2, b.y2) - max(a.y1, b.y1)
            h_overlap = min(a.x2, b.x2) - max(a.x1, b.x1)
            if v_overlap > 0.0 and h_overlap > 0.0:
                return True
            if v_overlap >= 0.35 * min(hi, hj):
                h_gap = max(a.x1 - b.x2, b.x1 - a.x2)
                if h_gap <= CROP_ISOLATION_PROXIMITY_RATIO * min(wi, wj):
                    return True
            if h_overlap >= 0.35 * min(wi, wj):
                v_gap = max(a.y1 - b.y2, b.y1 - a.y2)
                if v_gap <= CROP_ISOLATION_PROXIMITY_RATIO * min(hi, hj):
                    return True
    return False


def _crop_box_jpeg(
    band_img: Image.Image,
    box: DetectedBox,
    neighbor_boxes: Sequence[tuple[float, float, float, float]],
    *,
    pad_furigana: bool,
) -> bytes:
    """Crop a single DetectedBox from band_img with neighbor-safe padding and JPEG-encode."""
    w, h = band_img.size
    if pad_furigana:
        px1, py1, px2, py2 = pad_box_for_furigana(
            box.rect,
            w,
            h,
            bubble_box=box.bubble_box,
            neighbor_boxes=neighbor_boxes,
            kind=box.kind,
        )
    else:
        margin = 3.0
        px1 = max(0.0, box.x1 - margin)
        py1 = max(0.0, box.y1 - margin)
        px2 = min(float(w), box.x2 + margin)
        py2 = min(float(h), box.y2 + margin)
        for nb in neighbor_boxes:
            nbx1, nby1, nbx2, nby2 = nb
            if min(box.x2, nbx2) > max(box.x1, nbx1) and min(box.y2, nby2) > max(box.y1, nby1):
                continue
            if min(box.y2, nby2) > max(box.y1, nby1):
                if nbx2 <= box.x1:
                    px1 = max(px1, nbx2 + 1.0)
                elif nbx1 >= box.x2:
                    px2 = min(px2, nbx1 - 1.0)
            if min(box.x2, nbx2) > max(box.x1, nbx1):
                if nby2 <= box.y1:
                    py1 = max(py1, nby2 + 1.0)
                elif nby1 >= box.y2:
                    py2 = min(py2, nby1 - 1.0)

    x1 = max(0, min(w - 1, int(math.floor(min(box.x1, px1)))))
    y1 = max(0, min(h - 1, int(math.floor(min(box.y1, py1)))))
    x2 = max(x1 + 1, min(w, int(math.ceil(max(box.x2, px2)))))
    y2 = max(y1 + 1, min(h, int(math.ceil(max(box.y2, py2)))))
    cropped = band_img.crop((x1, y1, x2, y2))

    cw, ch = cropped.size
    if min(cw, ch) < CROP_ISOLATION_MIN_SIDE and min(cw, ch) > 0:
        scale = min(2.5, CROP_ISOLATION_MIN_SIDE / float(min(cw, ch)))
        cropped = cropped.resize(
            (max(1, int(round(cw * scale))), max(1, int(round(ch * scale)))),
            Image.Resampling.LANCZOS,
        )
    elif max(cw, ch) > CROP_ISOLATION_MAX_SIDE:
        scale = CROP_ISOLATION_MAX_SIDE / float(max(cw, ch))
        cropped = cropped.resize(
            (max(1, int(round(cw * scale))), max(1, int(round(ch * scale)))),
            Image.Resampling.LANCZOS,
        )

    buf = io.BytesIO()
    cropped.save(buf, format="JPEG", quality=90, subsampling=0, optimize=True)
    return buf.getvalue()


def find_missing_or_anomalous_box_ids(
    raw_text: str,
    boxes: Sequence[DetectedBox],
    *,
    check_duplicates: bool = False,
) -> list[int]:
    """Return sorted 1-based text_bubble IDs missing from raw_text or duplicated when check_duplicates is True."""
    if not boxes:
        return []
    try:
        parsed = json.loads(_strip_json_fences(raw_text))
    except json.JSONDecodeError:
        return []

    if isinstance(parsed, dict):
        raw_boxes = parsed.get("boxes")
        if not isinstance(raw_boxes, list):
            return []
    elif isinstance(parsed, list):
        raw_boxes = parsed
    else:
        return []

    emitted_ids: set[int] = set()
    bubble_texts: dict[int, str] = {}
    flagged: set[int] = set()
    for entry in raw_boxes:
        if not isinstance(entry, dict):
            continue
        crop_id = entry.get("id")
        if isinstance(crop_id, bool) or not isinstance(crop_id, int):
            continue
        if not (1 <= crop_id <= len(boxes)):
            continue
        emitted_ids.add(crop_id)
        det = boxes[crop_id - 1]
        if det.kind == "text_bubble" or det.bubble_box is not None:
            cleaned = strip_sfx_prefix(_clean_ocr_text_value(entry.get("text", ""))).strip()
            if cleaned:
                bubble_texts[crop_id] = cleaned
            elif det.bubble_box is not None and bool(entry.get("is_sfx")):
                flagged.add(crop_id)

    for crop_id, det in enumerate(boxes, start=1):
        is_bubble = det.kind == "text_bubble" or det.bubble_box is not None
        if is_bubble and crop_id not in emitted_ids:
            flagged.add(crop_id)

    if check_duplicates:
        by_text: dict[str, list[int]] = {}
        for crop_id, text in bubble_texts.items():
            if len(text) >= 6:
                by_text.setdefault(text, []).append(crop_id)
        for ids in by_text.values():
            if len(ids) > 1:
                flagged.update(ids)

    return sorted(flagged)


def build_local_ocr_requests(
    image_path: Path,
    target_size: int,
    *,
    source_language: str = SOURCE_LANG_JP,
    reading_direction: str = DEFAULT_READING_DIRECTION,
    include_sfx: bool = False,
    furigana: bool | None = None,
    model: str = "",
) -> list[LocalOcrRequest]:
    """Run local ONNX detection and build adaptive SoM or isolated-crop Gemini requests."""
    lang = normalize_source_language(source_language)
    rdir = normalize_reading_direction(reading_direction, fallback_lang=lang)
    use_furigana = (lang == SOURCE_LANG_JP) if furigana is None else (bool(furigana) and lang == SOURCE_LANG_JP)

    rgb_image, _ = _open_rgb_with_orientation(image_path)
    boxes = detect_page_boxes(rgb_image, reading_direction=rdir, include_sfx=include_sfx)
    if not boxes:
        return []

    from google.genai import types

    width, height = rgb_image.size
    bands = partition_boxes_into_webtoon_bands(boxes, width, height)
    prompt = build_crop_ocr_prompt(
        source_language=lang,
        reading_direction=rdir,
        include_sfx=include_sfx,
    )
    single_box_prompt = build_plain_ocr_prompt(
        lang,
        rdir,
        include_sfx,
        is_region=True,
    )
    if use_furigana:
        single_box_prompt += REGION_RUBY_PROMPT
    use_media_res = supports_part_media_resolution(model)

    def _make_parser(
        expected_boxes: list[DetectedBox],
        cur_y1: int,
        cur_y2: int,
        *,
        trust_model_reading_order: bool = True,
    ) -> Callable[[str], tuple[list[dict[str, Any]], bool]]:
        def _parse(raw_text: str) -> tuple[list[dict[str, Any]], bool]:
            return _parse_crop_response(
                raw_text,
                expected_boxes,
                width,
                height,
                use_furigana,
                include_sfx,
                band_y1=cur_y1,
                band_y2=cur_y2,
                reading_direction=rdir,
                trust_model_reading_order=trust_model_reading_order,
            )

        return _parse

    def _make_crop_part_builder(
        cur_band_img: Image.Image,
        cur_draw_boxes: list[DetectedBox],
    ) -> Callable[[int], Any]:
        def _build_part(box_idx: int) -> Any:
            det = cur_draw_boxes[box_idx]
            neighbor_boxes = [b.rect for j, b in enumerate(cur_draw_boxes) if j != box_idx]
            crop_bytes = _crop_box_jpeg(
                cur_band_img,
                det,
                neighbor_boxes,
                pad_furigana=use_furigana,
            )
            if use_media_res:
                return types.Part.from_bytes(
                    data=crop_bytes,
                    mime_type="image/jpeg",
                    media_resolution=types.PartMediaResolutionLevel.MEDIA_RESOLUTION_MEDIUM,
                )
            return types.Part.from_bytes(data=crop_bytes, mime_type="image/jpeg")

        return _build_part

    requests: list[LocalOcrRequest] = []
    for by1, by2, band_indices in bands:
        orig_band_boxes = [boxes[i] for i in band_indices]
        if by1 == 0 and by2 == height:
            band_img = rgb_image
            draw_boxes = orig_band_boxes
        else:
            band_img = rgb_image.crop((0, by1, width, by2))
            draw_boxes = [_shift_box_y(b, -float(by1)) for b in orig_band_boxes]

        if not should_use_crop_isolation(orig_band_boxes):
            clean_min_side = max(
                target_size,
                CLEAN_IMAGE_DENSE_MIN_SIDE if (use_furigana or len(orig_band_boxes) >= 12) else CLEAN_IMAGE_MIN_SIDE,
            )
            clean_bytes = _encode_clean_jpeg(band_img, clean_min_side)
            marked_image = _draw_numbered_boxes(
                band_img,
                draw_boxes,
                MARKED_IMAGE_MAX_SIDE,
                pad_furigana=use_furigana,
            )
            marked_bytes = _encode_marked_image_bytes(marked_image)

            if use_media_res:
                img1_part = types.Part.from_bytes(
                    data=clean_bytes,
                    mime_type="image/jpeg",
                    media_resolution=types.PartMediaResolutionLevel.MEDIA_RESOLUTION_HIGH,
                )
                img2_part = types.Part.from_bytes(
                    data=marked_bytes,
                    mime_type="image/jpeg",
                    media_resolution=types.PartMediaResolutionLevel.MEDIA_RESOLUTION_MEDIUM,
                )
            else:
                img1_part = types.Part.from_bytes(data=clean_bytes, mime_type="image/jpeg")
                img2_part = types.Part.from_bytes(data=marked_bytes, mime_type="image/jpeg")

            contents: list[Any] = [
                "Image 1 (clean original page):",
                img1_part,
                "Image 2 (numbered boxes 1..N):",
                img2_part,
                prompt,
            ]
            requests.append(
                LocalOcrRequest(
                    contents=contents,
                    schema=CropOcrResponse,
                    parse=_make_parser(orig_band_boxes, by1, by2),
                    boxes=orig_band_boxes,
                    mode="som",
                    build_box_crop_part=_make_crop_part_builder(band_img, draw_boxes),
                    single_box_prompt=single_box_prompt,
                    box_2d_list=tuple(_to_box_2d(b, width, height) for b in orig_band_boxes),
                )
            )
            continue

        for start in range(0, len(orig_band_boxes), CROP_ISOLATION_MAX_PER_REQUEST):
            end = start + CROP_ISOLATION_MAX_PER_REQUEST
            chunk_orig_boxes = orig_band_boxes[start:end]
            chunk_draw_boxes = draw_boxes[start:end]
            build_part = _make_crop_part_builder(band_img, chunk_draw_boxes)

            contents = []
            for idx in range(len(chunk_orig_boxes)):
                contents.extend([f"BOX {idx + 1}:", build_part(idx)])

            if include_sfx:
                overview_image = _draw_numbered_boxes(
                    band_img,
                    chunk_draw_boxes,
                    CROP_ISOLATION_OVERVIEW_MAX_SIDE,
                    pad_furigana=use_furigana,
                )
                overview_bytes = _encode_marked_image_bytes(overview_image)
                if use_media_res:
                    overview_part = types.Part.from_bytes(
                        data=overview_bytes,
                        mime_type="image/jpeg",
                        media_resolution=types.PartMediaResolutionLevel.MEDIA_RESOLUTION_HIGH,
                    )
                else:
                    overview_part = types.Part.from_bytes(data=overview_bytes, mime_type="image/jpeg")
                contents.extend(
                    [
                        "OVERVIEW (numbered boxes 1..N for unboxed SFX rescue):",
                        overview_part,
                    ]
                )

            chunk_prompt = build_isolated_crops_ocr_prompt(
                source_language=lang,
                reading_direction=rdir,
                include_sfx=include_sfx,
                box_count=len(chunk_orig_boxes),
                include_overview=include_sfx,
            )
            contents.append(chunk_prompt)
            requests.append(
                LocalOcrRequest(
                    contents=contents,
                    schema=CropOcrResponse,
                    parse=_make_parser(chunk_orig_boxes, by1, by2, trust_model_reading_order=False),
                    boxes=chunk_orig_boxes,
                    mode="isolated_crops",
                    build_box_crop_part=build_part,
                    single_box_prompt=single_box_prompt,
                    box_2d_list=tuple(_to_box_2d(b, width, height) for b in chunk_orig_boxes),
                )
            )
    return requests
