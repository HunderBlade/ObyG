"""Local ONNX text & speech-bubble detector combining ogkalu/comic-text-and-bubble-detector
(RT-DETR-v2) and lordtrilink/manga-text-detector-v0 (YOLO11s).
"""

from __future__ import annotations

import heapq
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image

from ObyG.ocr import reading_layout as layout
from ObyG.workspace.config import resolve_data_dir

RTDETR_REPO_ID = "ogkalu/comic-text-and-bubble-detector"
RTDETR_FILENAME = "detector.onnx"
RTDETR_REVISION = "16e8a622f91fabc6b5b65c96d32d1183f8843546"
YOLO_REPO_ID = "lordtrilink/manga-text-detector-v0"
YOLO_FILENAME = "best-1024-fp32.onnx"
YOLO_REVISION = "ba686d01c556d4e7c6f382e5d685c7fe75f5dd49"

RTDETR_INPUT_SIZE = 640
YOLO_INPUT_SIZE = 1024

DEFAULT_RTDETR_CONF = 0.40
DEFAULT_YOLO_CONF = 0.35
SFX_RTDETR_FREE_CONF = 0.22
SFX_YOLO_CONF = 0.22
DEFAULT_NMS_IOU = 0.45
WBF_CONTAINMENT_THRESHOLD = 0.70

RTDETR_FUSION_WEIGHT = 1.0
YOLO_FUSION_WEIGHT = 1.2
AGREEMENT_SCORE_BOOST = 0.20
SINGLE_MODEL_MIN_NORM_SCORE = 0.30
YOLO_RESCUE_MIN_NORM_SCORE = 0.08
SMALL_BOX_AREA_RATIO = 0.008
SMALL_BOX_MIN_SIDE_RATIO = 0.05

WEBTOON_ASPECT_THRESHOLD = 2.5
WEBTOON_TILE_HEIGHT_RATIO = 1.5
WEBTOON_TILE_OVERLAP_RATIO = 0.20

SPREAD_ASPECT_THRESHOLD = 1.2
SPREAD_TILE_OVERLAP_RATIO = 0.12

_SESSION_LOCK = threading.Lock()
_SESSIONS: dict[str, Any] = {}
_INFER_EXECUTOR: ThreadPoolExecutor | None = None


@dataclass(frozen=True)
class DetectedBox:
    """Single detected text region in original page pixel coordinates."""

    x1: float
    y1: float
    x2: float
    y2: float
    score: float
    kind: str
    bubble_box: tuple[float, float, float, float] | None = None

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return (self.x1, self.y1, self.x2, self.y2)


def onnx_detector_available() -> bool:
    """Return True when onnxruntime and huggingface_hub are importable."""
    try:
        import huggingface_hub  # noqa: F401
        import onnxruntime  # noqa: F401

        return True
    except ImportError:
        return False


def _models_cache_dir(
    is_frozen: bool | None = None,
    local_appdata: str | None = None,
) -> Path:
    custom = os.environ.get("OBYG_MODELS_DIR", "").strip()
    if custom:
        return Path(custom)
    return resolve_data_dir(is_frozen=is_frozen, local_appdata=local_appdata) / "models"


def _get_session(repo_id: str, filename: str, *, revision: str | None = None) -> Any:
    """Lazily download (if missing) and load an ONNX Runtime InferenceSession."""
    key = f"{repo_id}/{filename}"
    with _SESSION_LOCK:
        cached = _SESSIONS.get(key)
        if cached is not None:
            return cached

        import onnxruntime as ort
        from huggingface_hub import hf_hub_download

        cache_dir = _models_cache_dir()
        cache_dir.mkdir(parents=True, exist_ok=True)
        model_path = hf_hub_download(
            repo_id=repo_id,
            filename=filename,
            revision=revision,
            local_dir=str(cache_dir / repo_id.replace("/", "__")),
        )
        providers = ["CPUExecutionProvider"]
        available = ort.get_available_providers()
        if "DmlExecutionProvider" in available:
            providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
        elif "CUDAExecutionProvider" in available:
            providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]

        sess_options = ort.SessionOptions()
        if providers == ["CPUExecutionProvider"]:
            sess_options.intra_op_num_threads = max(1, (os.cpu_count() or 4) // 2)
            sess_options.inter_op_num_threads = 1
        session = ort.InferenceSession(model_path, sess_options=sess_options, providers=providers)
        _SESSIONS[key] = session
        return session


def _should_run_parallel() -> bool:
    """Run RT-DETR and YOLO11s concurrently on CPU; serialize on DirectML GPU for driver safety."""
    try:
        import onnxruntime as ort

        return "DmlExecutionProvider" not in ort.get_available_providers()
    except ImportError:
        return True


def _get_infer_executor() -> ThreadPoolExecutor:
    global _INFER_EXECUTOR
    with _SESSION_LOCK:
        if _INFER_EXECUTOR is None:
            _INFER_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="obyg-onnx")
        return _INFER_EXECUTOR


def letterbox_image(
    rgb_image: Image.Image,
    target_size: int = YOLO_INPUT_SIZE,
    fill_value: int = 114,
) -> tuple[np.ndarray, float, tuple[float, float]]:
    """Resize RGB image with aspect ratio preserved + padding into [1, 3, target, target] float32 [0,1]."""
    orig_w, orig_h = rgb_image.size
    ratio = min(target_size / max(1, orig_w), target_size / max(1, orig_h))
    new_w = max(1, int(round(orig_w * ratio)))
    new_h = max(1, int(round(orig_h * ratio)))
    resized = rgb_image.resize((new_w, new_h), Image.Resampling.BILINEAR)

    pad_w = (target_size - new_w) / 2.0
    pad_h = (target_size - new_h) / 2.0
    left = int(round(pad_w - 0.1))
    top = int(round(pad_h - 0.1))

    canvas = np.full((target_size, target_size, 3), fill_value, dtype=np.uint8)
    canvas[top : top + new_h, left : left + new_w] = np.asarray(resized, dtype=np.uint8)
    tensor = np.ascontiguousarray(canvas.transpose(2, 0, 1)[None], dtype=np.float32) / 255.0
    return tensor, ratio, (float(left), float(top))


def unletterbox_boxes(
    boxes: np.ndarray,
    ratio: float,
    pad: tuple[float, float],
    orig_size: tuple[int, int],
) -> np.ndarray:
    """Map [N, 4] xyxy boxes from letterboxed space back to clamped original pixel coordinates."""
    if boxes.size == 0:
        return boxes.reshape(0, 4)
    out = boxes.astype(np.float32).copy()
    px, py = pad
    out[:, [0, 2]] = (out[:, [0, 2]] - px) / max(ratio, 1e-6)
    out[:, [1, 3]] = (out[:, [1, 3]] - py) / max(ratio, 1e-6)
    orig_w, orig_h = orig_size
    out[:, [0, 2]] = np.clip(out[:, [0, 2]], 0.0, float(orig_w))
    out[:, [1, 3]] = np.clip(out[:, [1, 3]], 0.0, float(orig_h))
    return out


def nms_boxes(
    boxes: np.ndarray,
    scores: np.ndarray,
    iou_threshold: float = DEFAULT_NMS_IOU,
    containment_threshold: float = 0.70,
) -> list[int]:
    """Greedy Non-Maximum Suppression with optional containment (IoS) suppression."""
    if len(boxes) == 0:
        return []
    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 2]
    y2 = boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = scores.argsort()[::-1]

    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[i] + areas[rest] - inter
        iou = np.where(union > 0.0, inter / union, 0.0)
        min_area = np.minimum(areas[i], areas[rest])
        ios = np.where(min_area > 0.0, inter / min_area, 0.0)
        order = rest[(iou <= iou_threshold) & (ios < containment_threshold)]
    return keep


def postprocess_rtdetr(
    labels: np.ndarray,
    boxes: np.ndarray,
    scores: np.ndarray,
    conf_threshold: float = DEFAULT_RTDETR_CONF,
    free_text_conf_threshold: float | None = None,
) -> tuple[list[tuple[float, float, float, float, float]], list[DetectedBox]]:
    """Split ogkalu RT-DETR outputs into bubbles (class 0) and text boxes (class 1=text_bubble, 2=text_free)."""
    lbl = labels[0] if labels.ndim == 2 else labels
    bxs = boxes[0] if boxes.ndim == 3 else boxes
    scs = scores[0] if scores.ndim == 2 else scores

    free_thresh = conf_threshold if free_text_conf_threshold is None else float(free_text_conf_threshold)
    bubbles: list[tuple[float, float, float, float, float]] = []
    texts: list[DetectedBox] = []
    for label_id, box, score in zip(lbl, bxs, scs):
        conf = float(score)
        cls_id = int(label_id)
        min_conf = free_thresh if cls_id == 2 else conf_threshold
        if conf < min_conf:
            continue
        x1, y1, x2, y2 = (float(v) for v in box)
        if x2 <= x1 or y2 <= y1:
            continue
        if cls_id == 0:
            bubbles.append((x1, y1, x2, y2, conf))
        elif cls_id == 1:
            texts.append(DetectedBox(x1, y1, x2, y2, conf, "text_bubble"))
        elif cls_id == 2:
            texts.append(DetectedBox(x1, y1, x2, y2, conf, "text_free"))
    return bubbles, texts


def postprocess_yolo11(
    output: np.ndarray,
    ratio: float,
    pad: tuple[float, float],
    orig_size: tuple[int, int],
    conf_threshold: float = DEFAULT_YOLO_CONF,
    iou_threshold: float = DEFAULT_NMS_IOU,
) -> list[DetectedBox]:
    """Parse Ultralytics YOLO11 [1, 4+C, N] output into unletterboxed, NMS-filtered DetectedBox list."""
    preds = output[0] if output.ndim == 3 else output
    if preds.shape[0] >= 5 and (preds.shape[1] < 5 or preds.shape[0] < preds.shape[1]):
        preds = preds.T  # [N, 4+C]
    if preds.shape[0] == 0 or preds.shape[1] < 5:
        return []

    class_scores = preds[:, 4:]
    scores = class_scores.max(axis=1) if class_scores.shape[1] > 1 else class_scores[:, 0]
    mask = scores >= conf_threshold
    if not np.any(mask):
        return []

    filtered = preds[mask]
    fscores = scores[mask].astype(np.float32)
    xc, yc, w, h = filtered[:, 0], filtered[:, 1], filtered[:, 2], filtered[:, 3]
    xyxy = np.stack([xc - w / 2.0, yc - h / 2.0, xc + w / 2.0, yc + h / 2.0], axis=1)
    xyxy = unletterbox_boxes(xyxy, ratio, pad, orig_size)
    keep = nms_boxes(xyxy, fscores, iou_threshold=iou_threshold)

    results: list[DetectedBox] = []
    for idx in keep:
        x1, y1, x2, y2 = (float(v) for v in xyxy[idx])
        if x2 > x1 and y2 > y1:
            results.append(DetectedBox(x1, y1, x2, y2, float(fscores[idx]), "text_yolo"))
    return results


def _rect_center_inside(rect: tuple[float, float, float, float], outer: tuple[float, float, float, float]) -> bool:
    cx = (rect[0] + rect[2]) / 2.0
    cy = (rect[1] + rect[3]) / 2.0
    return outer[0] <= cx <= outer[2] and outer[1] <= cy <= outer[3]


def _normalize_score(score: float, min_conf: float) -> float:
    """Linearly map [min_conf, 1.0] -> [0.0, 1.0], clamped."""
    denom = max(1e-6, 1.0 - float(min_conf))
    return max(0.0, min(1.0, (float(score) - float(min_conf)) / denom))


def _is_small_box(rect: tuple[float, float, float, float], page_w: int, page_h: int) -> bool:
    bw = max(0.0, rect[2] - rect[0])
    bh = max(0.0, rect[3] - rect[1])
    page_area = float(max(1, page_w) * max(1, page_h))
    if (bw * bh) / page_area <= SMALL_BOX_AREA_RATIO:
        return True
    return min(bw, bh) / float(max(1, page_w)) <= SMALL_BOX_MIN_SIDE_RATIO


def _box_overlap_metrics(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> tuple[float, float]:
    """Return (IoU, IoS) between two xyxy rectangles."""
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0, 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    iou = inter / union if union > 0.0 else 0.0
    min_area = min(area_a, area_b)
    ios = inter / min_area if min_area > 0.0 else 0.0
    return iou, ios


def merge_and_group_detections(
    bubbles: list[tuple[float, float, float, float, float]],
    rtdetr_texts: list[DetectedBox],
    yolo_texts: list[DetectedBox],
    page_w: int,
    page_h: int,
    iou_threshold: float = DEFAULT_NMS_IOU,
    *,
    include_sfx: bool = False,
) -> list[DetectedBox]:
    """Fuse RT-DETR and YOLO11s detections via WBF + agreement boost, filter FPs, and attach bubble_box."""
    if not rtdetr_texts and not yolo_texts:
        return []

    rtdetr_free_min = SFX_RTDETR_FREE_CONF if include_sfx else DEFAULT_RTDETR_CONF
    yolo_min = SFX_YOLO_CONF if include_sfx else DEFAULT_YOLO_CONF

    # (source, norm_score, weight, det)
    candidates: list[tuple[str, float, float, DetectedBox]] = []
    for det in rtdetr_texts:
        min_c = rtdetr_free_min if det.kind == "text_free" else DEFAULT_RTDETR_CONF
        candidates.append(("rtdetr", _normalize_score(det.score, min_c), RTDETR_FUSION_WEIGHT, det))
    for det in yolo_texts:
        candidates.append(("yolo", _normalize_score(det.score, yolo_min), YOLO_FUSION_WEIGHT, det))

    candidates.sort(key=lambda item: item[1] * item[2], reverse=True)

    # Each cluster: {"members": list[tuple[str, float, float, DetectedBox]], "rect": tuple[4], "sources": set[str]}
    clusters: list[dict[str, Any]] = []
    for source, norm_score, weight, det in candidates:
        best_idx = -1
        best_rank = (-1, -1.0)
        for idx, cl in enumerate(clusters):
            iou, ios = _box_overlap_metrics(det.rect, cl["rect"])
            if iou >= iou_threshold or ios >= WBF_CONTAINMENT_THRESHOLD:
                cross_model = 1 if source not in cl["sources"] else 0
                rank = (cross_model, iou)
                if rank > best_rank:
                    best_rank = rank
                    best_idx = idx

        if best_idx < 0:
            clusters.append(
                {
                    "members": [(source, norm_score, weight, det)],
                    "rect": det.rect,
                    "sources": {source},
                }
            )
            continue

        cl = clusters[best_idx]
        cl["members"].append((source, norm_score, weight, det))
        cl["sources"].add(source)
        total_w = 0.0
        sx1 = sy1 = sx2 = sy2 = 0.0
        for _src, m_norm, m_weight, m_det in cl["members"]:
            w = max(m_norm, 0.05) * m_weight
            total_w += w
            sx1 += m_det.x1 * w
            sy1 += m_det.y1 * w
            sx2 += m_det.x2 * w
            sy2 += m_det.y2 * w
        cl["rect"] = (sx1 / total_w, sy1 / total_w, sx2 / total_w, sy2 / total_w)

    bubble_rects = [(b[0], b[1], b[2], b[3]) for b in bubbles]
    fused: list[DetectedBox] = []
    for cl in clusters:
        rx1, ry1, rx2, ry2 = cl["rect"]
        x1 = max(0.0, min(float(page_w), rx1))
        y1 = max(0.0, min(float(page_h), ry1))
        x2 = max(0.0, min(float(page_w), rx2))
        y2 = max(0.0, min(float(page_h), ry2))
        if x2 <= x1 or y2 <= y1:
            continue

        clamped_rect = (x1, y1, x2, y2)
        enclosing = next((br for br in bubble_rects if _rect_center_inside(clamped_rect, br)), None)
        sources: set[str] = cl["sources"]
        members: list[tuple[str, float, float, DetectedBox]] = cl["members"]

        max_norm = max(m[1] for m in members)
        if len(sources) > 1:
            final_score = min(1.0, max_norm + AGREEMENT_SCORE_BOOST)
        else:
            only_source = next(iter(sources))
            if include_sfx and enclosing is None:
                floor = 0.0
            elif only_source == "yolo" and (enclosing is None or _is_small_box(clamped_rect, page_w, page_h)):
                floor = YOLO_RESCUE_MIN_NORM_SCORE
            else:
                floor = SINGLE_MODEL_MIN_NORM_SCORE
            if max_norm < floor:
                continue
            final_score = max_norm

        rtdetr_kinds = [m[3].kind for m in members if m[0] == "rtdetr"]
        if "text_bubble" in rtdetr_kinds:
            kind = "text_bubble"
        elif "text_free" in rtdetr_kinds:
            kind = "text_free"
        else:
            kind = members[0][3].kind

        fused.append(DetectedBox(x1, y1, x2, y2, final_score, kind, bubble_box=enclosing))

    if len(fused) <= 1:
        return fused

    arr = np.array([b.rect for b in fused], dtype=np.float32)
    scores = np.array([b.score for b in fused], dtype=np.float32)
    keep = nms_boxes(arr, scores, iou_threshold=iou_threshold, containment_threshold=WBF_CONTAINMENT_THRESHOLD)
    return [fused[i] for i in keep]


def pad_box_for_furigana(
    box: tuple[float, float, float, float],
    page_w: int,
    page_h: int,
    bubble_box: tuple[float, float, float, float] | None = None,
    width_pad_ratio: float = 0.20,
    height_pad_ratio: float = 0.12,
    neighbor_boxes: Sequence[tuple[float, float, float, float]] = (),
    kind: str = "",
) -> tuple[float, float, float, float]:
    """Expand a detected text box slightly so adjacent furigana strokes are preserved without bleeding into neighbors."""
    x1, y1, x2, y2 = box
    if bubble_box is None and kind == "text_yolo":
        eff_w_ratio = min(width_pad_ratio, 0.12)
        eff_h_ratio = min(height_pad_ratio, 0.08)
        floor_pad = 3.0
    elif bubble_box is None:
        eff_w_ratio = min(width_pad_ratio, 0.05)
        eff_h_ratio = min(height_pad_ratio, 0.05)
        floor_pad = 2.0
    else:
        eff_w_ratio = width_pad_ratio
        eff_h_ratio = height_pad_ratio
        floor_pad = 4.0

    dx = max(floor_pad, (x2 - x1) * eff_w_ratio)
    dy = max(floor_pad, (y2 - y1) * eff_h_ratio)
    nx1, ny1, nx2, ny2 = x1 - dx, y1 - dy, x2 + dx, y2 + dy

    min_x, min_y = 0.0, 0.0
    max_x, max_y = float(page_w), float(page_h)
    if bubble_box is not None:
        min_x = max(min_x, bubble_box[0])
        min_y = max(min_y, bubble_box[1])
        max_x = min(max_x, bubble_box[2])
        max_y = min(max_y, bubble_box[3])

    nx1 = max(min_x, nx1)
    ny1 = max(min_y, ny1)
    nx2 = min(max_x, nx2)
    ny2 = min(max_y, ny2)

    for nb in neighbor_boxes:
        nbx1, nby1, nbx2, nby2 = nb
        # Skip neighbors that already overlap the unpadded box.
        if min(x2, nbx2) > max(x1, nbx1) and min(y2, nby2) > max(y1, nby1):
            continue
        if min(y2, nby2) > max(y1, nby1):
            if nbx2 <= x1:
                nx1 = max(nx1, nbx2 + 1.0)
            elif nbx1 >= x2:
                nx2 = min(nx2, nbx1 - 1.0)
        if min(x2, nbx2) > max(x1, nbx1):
            if nby2 <= y1:
                ny1 = max(ny1, nby2 + 1.0)
            elif nby1 >= y2:
                ny2 = min(ny2, nby1 - 1.0)

    return (
        min(x1, nx1),
        min(y1, ny1),
        max(x2, nx2),
        max(y2, ny2),
    )


def _must_read_before(a: DetectedBox, b: DetectedBox) -> bool:
    """Return True if b must be read before a inside the same panel."""
    ra = a.bubble_box if a.bubble_box is not None else a.rect
    rb = b.bubble_box if b.bubble_box is not None else b.rect
    # b is strictly above a with horizontal overlap (same vertical column)
    if (
        rb[3] <= ra[1] + 8.0
        and rb[1] < ra[1]
        and rb[3] < ra[3]
        and min(ra[2], rb[2]) > max(ra[0], rb[0])
    ):
        return True
    # b is strictly above a by a clear vertical gap (upper row before lower row)
    row_h = max(ra[3] - ra[1], rb[3] - rb[1])
    return ra[1] >= rb[3] + 0.5 * row_h


def compute_spread_tile_slices(width: int, height: int) -> list[tuple[int, int]]:
    """Return 2 overlapping horizontal (x1, x2) halves for wide 2-page spreads, or [(0, width)]."""
    if width <= 0 or height <= 0 or width <= height * SPREAD_ASPECT_THRESHOLD:
        return [(0, max(0, width))]
    half = width // 2
    overlap = max(24, int(round(width * SPREAD_TILE_OVERLAP_RATIO * 0.5)))
    left_end = min(width, half + overlap)
    right_start = max(0, half - overlap)
    if right_start >= left_end:
        return [(0, width)]
    return [(0, left_end), (right_start, width)]


def compute_webtoon_tile_slices(width: int, height: int) -> list[tuple[int, int]]:
    """Return overlapping vertical (y1, y2) slices for tall Webtoon strips, or full [(0, height)]."""
    if width <= 0 or height <= 0 or height <= width * WEBTOON_ASPECT_THRESHOLD:
        return [(0, max(0, height))]
    tile_h = max(64, int(round(width * WEBTOON_TILE_HEIGHT_RATIO)))
    if tile_h >= height:
        return [(0, height)]
    step = max(32, int(round(tile_h * (1.0 - WEBTOON_TILE_OVERLAP_RATIO))))
    slices: list[tuple[int, int]] = []
    y = 0
    while y < height:
        y2 = min(height, y + tile_h)
        y1 = max(0, y2 - tile_h) if y2 == height else y
        if not slices or (y1, y2) != slices[-1]:
            slices.append((y1, y2))
        if y2 >= height:
            break
        y += step
    return slices


def _has_path(adj: list[list[int]], src: int, dst: int) -> bool:
    """Return True if there is a directed path from src to dst in adj."""
    stack = [src]
    seen: set[int] = set()
    while stack:
        u = stack.pop()
        if u == dst:
            return True
        if u in seen:
            continue
        seen.add(u)
        stack.extend(adj[u])
    return False


def sort_boxes_reading_order(
    boxes: list[DetectedBox],
    gray: np.ndarray,
    reading_direction: str = "rtl",
) -> list[DetectedBox]:
    """Order detected boxes by panel index, then topological RTL/LTR + TTB reading order."""
    if len(boxes) <= 1:
        return list(boxes)
    ltr = str(reading_direction).strip().lower() == "ltr"
    panels = layout.panels_in_reading_order(gray, reading_direction="ltr" if ltr else "rtl")

    by_panel: dict[int, list[DetectedBox]] = {}
    for det in boxes:
        p_idx = layout.panel_index(panels, det.rect)
        by_panel.setdefault(p_idx, []).append(det)

    def _reading_key(det: DetectedBox) -> tuple[float, float]:
        r = det.bubble_box or det.rect
        cx = (r[0] + r[2]) / 2.0
        return (cx if ltr else -cx, r[1])

    ordered: list[DetectedBox] = []
    for p_idx in sorted(by_panel):
        group = sorted(by_panel[p_idx], key=_reading_key)
        n = len(group)
        panel_x1 = min((b.bubble_box or b.rect)[0] for b in group)
        panel_x2 = max((b.bubble_box or b.rect)[2] for b in group)
        panel_w = max(1.0, panel_x2 - panel_x1)
        adj: list[list[int]] = [[] for _ in range(n)]
        in_degree = [0] * n
        for i in range(n):
            for j in range(n):
                if i == j:
                    continue
                if _must_read_before(group[j], group[i]):
                    adj[i].append(j)
                    in_degree[j] += 1
        for i in range(n):
            for j in range(n):
                if i == j or group[i].bubble_box is None or group[j].bubble_box is not None:
                    continue
                if j in adj[i]:
                    continue
                # Prefer dialogue bubbles over adjacent floating SFX in the same vertical band.
                ri = group[i].bubble_box or group[i].rect
                rj = group[j].rect
                hi = max(1.0, ri[3] - ri[1])
                hj = max(1.0, rj[3] - rj[1])
                v_overlap = min(ri[3], rj[3]) - max(ri[1], rj[1])
                if v_overlap >= 0.4 * min(hi, hj) and not _must_read_before(group[i], group[j]):
                    h_gap = max(0.0, max(ri[0] - rj[2], rj[0] - ri[2]))
                    max_w = max(ri[2] - ri[0], rj[2] - rj[0])
                    if h_gap <= max(0.18 * panel_w, 2.5 * max_w) and not _has_path(adj, j, i):
                        adj[i].append(j)
                        in_degree[j] += 1

        heap: list[tuple[tuple[float, float], int]] = []
        for i in range(n):
            if in_degree[i] == 0:
                heapq.heappush(heap, (_reading_key(group[i]), i))

        visited = [False] * n
        while heap:
            _, u = heapq.heappop(heap)
            visited[u] = True
            ordered.append(group[u])
            for v in adj[u]:
                in_degree[v] -= 1
                if in_degree[v] == 0:
                    heapq.heappush(heap, (_reading_key(group[v]), v))

        for i in range(n):
            if not visited[i]:
                ordered.append(group[i])
    return ordered


def _run_rtdetr(
    rgb_image: Image.Image,
    *,
    free_text_conf: float | None = None,
) -> tuple[list[tuple[float, float, float, float, float]], list[DetectedBox]]:
    session = _get_session(RTDETR_REPO_ID, RTDETR_FILENAME, revision=RTDETR_REVISION)
    orig_w, orig_h = rgb_image.size
    resized = rgb_image.resize((RTDETR_INPUT_SIZE, RTDETR_INPUT_SIZE), Image.Resampling.BILINEAR)
    arr = np.asarray(resized, dtype=np.float32) / 255.0
    images_tensor = np.ascontiguousarray(arr.transpose(2, 0, 1)[None], dtype=np.float32)
    orig_sizes = np.array([[orig_w, orig_h]], dtype=np.int64)

    input_names = [inp.name for inp in session.get_inputs()]
    feed: dict[str, Any] = {input_names[0]: images_tensor}
    if len(input_names) > 1:
        feed[input_names[1]] = orig_sizes

    outputs = session.run(None, feed)
    # RT-DETR outputs: labels [1, 300], boxes [1, 300, 4], scores [1, 300]
    labels, boxes, scores = outputs[0], outputs[1], outputs[2]
    return postprocess_rtdetr(labels, boxes, scores, free_text_conf_threshold=free_text_conf)


def _run_yolo11(
    rgb_image: Image.Image,
    *,
    conf_threshold: float = DEFAULT_YOLO_CONF,
) -> list[DetectedBox]:
    session = _get_session(YOLO_REPO_ID, YOLO_FILENAME, revision=YOLO_REVISION)
    tensor, ratio, pad = letterbox_image(rgb_image, target_size=YOLO_INPUT_SIZE)
    input_name = session.get_inputs()[0].name
    output = session.run(None, {input_name: tensor})[0]
    return postprocess_yolo11(output, ratio, pad, rgb_image.size, conf_threshold=conf_threshold)


def detect_page_boxes(
    rgb_image: Image.Image,
    reading_direction: str = "rtl",
    *,
    include_sfx: bool = False,
) -> list[DetectedBox]:
    """Detect text regions using both ONNX models (with Webtoon tiling when tall), merge, and sort."""
    def _infer_rtdetr(img: Image.Image):
        if include_sfx:
            return _run_rtdetr(img, free_text_conf=SFX_RTDETR_FREE_CONF)
        return _run_rtdetr(img)

    def _infer_yolo(img: Image.Image):
        if include_sfx:
            return _run_yolo11(img, conf_threshold=SFX_YOLO_CONF)
        return _run_yolo11(img)

    def _run_pair(img: Image.Image) -> tuple[list[tuple[float, float, float, float, float]], list[DetectedBox], list[DetectedBox]]:
        if _should_run_parallel():
            executor = _get_infer_executor()
            fut_rt = executor.submit(_infer_rtdetr, img)
            fut_yo = executor.submit(_infer_yolo, img)
            b_res, rt_res = fut_rt.result()
            yo_res = fut_yo.result()
            return b_res, rt_res, yo_res
        b_res, rt_res = _infer_rtdetr(img)
        yo_res = _infer_yolo(img)
        return b_res, rt_res, yo_res

    page_w, page_h = rgb_image.size
    y_slices = compute_webtoon_tile_slices(page_w, page_h)
    x_slices = compute_spread_tile_slices(page_w, page_h) if len(y_slices) <= 1 else [(0, page_w)]
    if len(y_slices) <= 1 and len(x_slices) <= 1:
        bubbles, rtdetr_texts, yolo_texts = _run_pair(rgb_image)
    elif len(y_slices) > 1:
        bubbles = []
        rtdetr_texts = []
        yolo_texts = []
        for y1, y2 in y_slices:
            tile = rgb_image.crop((0, y1, page_w, y2))
            t_bubbles, t_rtdetr, t_yolo = _run_pair(tile)
            offset = float(y1)
            for bx1, by1, bx2, by2, conf in t_bubbles:
                bubbles.append((bx1, by1 + offset, bx2, by2 + offset, conf))
            for det in t_rtdetr:
                rtdetr_texts.append(
                    DetectedBox(det.x1, det.y1 + offset, det.x2, det.y2 + offset, det.score, det.kind)
                )
            for det in t_yolo:
                yolo_texts.append(
                    DetectedBox(det.x1, det.y1 + offset, det.x2, det.y2 + offset, det.score, det.kind)
                )
    else:
        bubbles = []
        rtdetr_texts = []
        yolo_texts = []
        for x1, x2 in x_slices:
            tile = rgb_image.crop((x1, 0, x2, page_h))
            t_bubbles, t_rtdetr, t_yolo = _run_pair(tile)
            offset = float(x1)
            for bx1, by1, bx2, by2, conf in t_bubbles:
                bubbles.append((bx1 + offset, by1, bx2 + offset, by2, conf))
            for det in t_rtdetr:
                rtdetr_texts.append(
                    DetectedBox(det.x1 + offset, det.y1, det.x2 + offset, det.y2, det.score, det.kind)
                )
            for det in t_yolo:
                yolo_texts.append(
                    DetectedBox(det.x1 + offset, det.y1, det.x2 + offset, det.y2, det.score, det.kind)
                )
    merged = merge_and_group_detections(
        bubbles,
        rtdetr_texts,
        yolo_texts,
        page_w,
        page_h,
        include_sfx=include_sfx,
    )
    gray = np.asarray(rgb_image.convert("L"), dtype=np.uint8)
    return sort_boxes_reading_order(merged, gray, reading_direction=reading_direction)
