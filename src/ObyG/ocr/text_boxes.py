"""Snap Gemini's rough box_2d onto the real ink of each text block with classic image processing.

Gemini reads text well but localizes it poorly on a whole page (boxes cover one column, or drift by
several percent of the page). Here we find clusters of character-like ink on a light background,
then give each OCR item the clusters its rough box points at. No trained model is involved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import threading
from typing import Any

from ObyG.workspace.config import normalize_box_2d
from ObyG.infra.image_utils import load_rgb_image

INK_THRESHOLD = 128        # gray value below which a pixel counts as ink
CLUTTER_MAX = 0.18         # max ink density around a component (excluding itself) for it to count as a character
MAX_WORK_PIXELS = 12_000_000
CLUSTER_GAP = 0.9          # dilation (in character sizes) that joins characters into one cluster

_CV_LOCK = threading.Lock()
_CV_LOADED = False
_cv2_mod: Any = None
_np_mod: Any = None


def _ensure_cv2_np() -> tuple[Any, Any]:
    global _CV_LOADED, _cv2_mod, _np_mod
    if _CV_LOADED:
        return _cv2_mod, _np_mod
    with _CV_LOCK:
        if _CV_LOADED:
            return _cv2_mod, _np_mod
        try:  # optional: without OpenCV the app keeps Gemini's boxes unchanged
            import cv2 as _cv2
            import numpy as _np
            _cv2_mod = _cv2
            _np_mod = _np
        except Exception:  # pragma: no cover - exercised only when the dependency is missing
            _cv2_mod = None
            _np_mod = None
        g = globals()
        g["cv2"] = _cv2_mod
        g["np"] = _np_mod
        _CV_LOADED = True
    return _cv2_mod, _np_mod


def __getattr__(name: str) -> Any:
    if name == "cv2":
        return _ensure_cv2_np()[0]
    if name == "np":
        return _ensure_cv2_np()[1]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def ink_refine_available() -> bool:
    """Return True when OpenCV/numpy are importable."""
    _cv2, _np = _ensure_cv2_np()
    return _cv2 is not None and _np is not None


@dataclass
class _Cluster:
    x1: int
    y1: int
    x2: int
    y2: int
    comps: list[int] = field(default_factory=list)

    @property
    def area(self) -> int:
        return max(1, (self.x2 - self.x1) * (self.y2 - self.y1))

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return (self.x1, self.y1, self.x2, self.y2)


def _inter(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _rect_gap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return max(dx, dy)


def _point_rect_dist(px: float, py: float, r: tuple[float, float, float, float]) -> float:
    dx = max(r[0] - px, 0.0, px - r[2])
    dy = max(r[1] - py, 0.0, py - r[3])
    return (dx * dx + dy * dy) ** 0.5


def find_text_clusters(gray: Any) -> tuple[list[_Cluster], Any, float, list[int]]:
    """Return (clusters, component stats, typical character size, small punctuation-like marks)."""
    cv2, np = _ensure_cv2_np()
    H, W = gray.shape
    ref = float(min(H, 1.45 * W))  # page-height scale that also works for long webtoon strips
    ink = (gray < INK_THRESHOLD).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    if n <= 1:
        return [], stats, ref * 0.015, []

    min_s, max_s = max(4.0, ref * 0.004), ref * 0.10
    keep = np.zeros(n, dtype=bool)
    tiny = np.zeros(n, dtype=bool)  # dots of … 、。 ゛ that are too small to seed a cluster
    for i in range(1, n):
        x, y, w, h, a = (int(v) for v in stats[i])
        big, small = max(w, h), min(w, h)
        if big < min_s:
            tiny[i] = big >= 2 and big / max(1, small) <= 3
            continue
        if big > max_s:
            continue
        if a / float(w * h) > 0.85 and small > 6:  # solid blob
            continue
        if big / max(1, small) > 8 and big > ref * 0.02:  # long thin line (speed lines, borders)
            continue
        keep[i] = True

    sizes = np.maximum(stats[1:, cv2.CC_STAT_WIDTH], stats[1:, cv2.CC_STAT_HEIGHT])[keep[1:]]
    ch = float(np.median(sizes)) if sizes.size else ref * 0.015

    # Characters sit on a light background; drop components buried in dense art (spiky bubbles, hatching).
    integ = cv2.integral(ink)
    pad = max(2, int(ch * 0.35))
    for i in np.nonzero(keep | tiny)[0]:
        x, y, w, h, a = (int(v) for v in stats[i])
        x1, y1 = max(0, x - pad), max(0, y - pad)
        x2, y2 = min(W, x + w + pad), min(H, y + h + pad)
        total = int(integ[y2, x2] - integ[y1, x2] - integ[y2, x1] + integ[y1, x1])
        ring = (x2 - x1) * (y2 - y1) - w * h
        if ring > 0 and (total - a) / ring > CLUTTER_MAX:
            keep[i] = False
            tiny[i] = False

    mask = keep[labels].astype(np.uint8)
    k = max(3, int(round(ch * CLUSTER_GAP)))
    dil = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    m, dlabels, dstats, _ = cv2.connectedComponentsWithStats(dil, connectivity=8)

    clusters: dict[int, _Cluster] = {}
    for i in np.nonzero(keep)[0]:
        x, y, w, h, _a = (int(v) for v in stats[i])
        cid = int(dlabels[y + h // 2, x + w // 2]) or int(dlabels[y, x])
        if cid <= 0:
            continue
        c = clusters.get(cid)
        if c is None:
            clusters[cid] = _Cluster(x, y, x + w, y + h, [int(i)])
        else:
            c.x1, c.y1, c.x2, c.y2 = min(c.x1, x), min(c.y1, y), max(c.x2, x + w), max(c.y2, y + h)
            c.comps.append(int(i))
    return list(clusters.values()), stats, ch, [int(i) for i in np.nonzero(tiny)[0]]


def _comp_rect(stats: Any, i: int) -> tuple[float, float, float, float]:
    x, y, w, h = (int(v) for v in stats[i][:4])
    return (x, y, x + w, y + h)


def _text_len(text: str) -> int:
    return len("".join(str(text).split()))


def _union(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _comps_box(stats: Any, comps: list[int]) -> tuple[float, float, float, float]:
    rects = [_comp_rect(stats, comp) for comp in comps]
    return (min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects))


def _local_ch(stats: Any, comps: list[int], ch: float) -> float:
    """Character size of one block: upper quartile of its component sizes (furigana pulls the median down)."""
    if not comps:
        return ch
    sizes = sorted(max(int(stats[c][2]), int(stats[c][3])) for c in comps)
    return max(ch, float(sizes[min(len(sizes) - 1, (3 * len(sizes)) // 4)]))


def _fits(rect: tuple[float, float, float, float], lch: float, need: int) -> bool:
    return 0.5 * need <= _capacity(rect, lch) <= 6 * need + 10


def _absorb_marks(
    box: tuple[float, float, float, float], lch: float, stats: Any, marks: list[int]
) -> tuple[float, float, float, float]:
    """Extend a block along its text direction over trailing small marks (…, 、, 。) lined up with it."""
    if not marks:
        return box
    _, np = _ensure_cv2_np()
    m = stats[marks]
    mx1, my1 = m[:, 0].astype(float), m[:, 1].astype(float)
    mx2, my2 = mx1 + m[:, 2], my1 + m[:, 3]
    cx, cy = (mx1 + mx2) / 2, (my1 + my2) / 2
    vertical = (box[3] - box[1]) >= (box[2] - box[0])
    limit = (box[0] - 2.5 * lch, box[1] - 2.5 * lch, box[2] + 2.5 * lch, box[3] + 2.5 * lch)  # screentone guard
    inside = (mx1 >= limit[0]) & (my1 >= limit[1]) & (mx2 <= limit[2]) & (my2 <= limit[3])
    for _ in range(40):
        if vertical:
            aligned = (cx >= box[0] - 0.3 * lch) & (cx <= box[2] + 0.3 * lch)
            gap = np.maximum(np.maximum(box[1] - my2, my1 - box[3]), 0.0)
        else:
            aligned = (cy >= box[1] - 0.3 * lch) & (cy <= box[3] + 0.3 * lch)
            gap = np.maximum(np.maximum(box[0] - mx2, mx1 - box[2]), 0.0)
        hit = inside & aligned & (gap > 0) & (gap <= 0.8 * lch)
        if not hit.any():
            break
        box = (
            min(box[0], float(mx1[hit].min())), min(box[1], float(my1[hit].min())),
            max(box[2], float(mx2[hit].max())), max(box[3], float(my2[hit].max())),
        )
    return box


def _overlap_ratio(a1: float, a2: float, b1: float, b2: float) -> float:
    inter = min(a2, b2) - max(a1, b1)
    return inter / max(1.0, min(a2 - a1, b2 - b1)) if inter > 0 else 0.0


def _continues(c: tuple[float, float, float, float], box: tuple[float, float, float, float], lch: float) -> bool:
    """True when cluster c continues the block: the next line beside it (sharing its span along the text,
    up to 1.6 characters away) or the same line carried on (sharing its span across, only a small gap)."""
    vertical = (box[3] - box[1]) >= (box[2] - box[0])
    dx = max(0.0, max(c[0], box[0]) - min(c[2], box[2]))
    dy = max(0.0, max(c[1], box[1]) - min(c[3], box[3]))
    ys = _overlap_ratio(c[1], c[3], box[1], box[3])
    xs = _overlap_ratio(c[0], c[2], box[0], box[2])
    if vertical:  # a vertical column rarely breaks; trailing … is handled by _absorb_marks
        return (ys >= 0.5 and dx <= 1.6 * lch and dy == 0) or (xs >= 0.5 and dy <= 0.35 * lch and dx == 0)
    return (xs >= 0.5 and dy <= 1.6 * lch and dx == 0) or (ys >= 0.5 and dx <= 0.8 * lch and dy == 0)


def _capacity(box: tuple[float, float, float, float], ch: float) -> float:
    """Rough number of characters a box can hold: char cells along the long side times lines across
    (a line plus its furigana takes about 1.25 character widths)."""
    w, h = max(1.0, box[2] - box[0]), max(1.0, box[3] - box[1])
    along, across = max(w, h), min(w, h)
    return (along / ch) * max(1.0, across / (1.25 * ch))


def refine_boxes_on_gray(gray: Any, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return copies of items whose box_2d is snapped onto ink clusters (items without a box are kept)."""
    out = [dict(item) for item in items]
    if not ink_refine_available() or gray is None or not out:
        return out
    H, W = gray.shape
    clusters, stats, ch, marks = find_text_clusters(gray)
    if not clusters:
        return out

    rough: dict[int, tuple[float, float, float, float]] = {}
    for idx, item in enumerate(out):
        box = normalize_box_2d(item.get("box_2d"))
        if box is not None:
            ymin, xmin, ymax, xmax = box
            rough[idx] = (xmin / 1000 * W, ymin / 1000 * H, xmax / 1000 * W, ymax / 1000 * H)
    if not rough:
        return out

    # 1) Strongest overlaps first: overlap / smaller area. A cluster is shared only when it overlaps
    #    every owner strongly (two bubbles whose text touches); weak overlaps never steal a cluster.
    pairs: list[tuple[float, int, int]] = []
    for ci, c in enumerate(clusters):
        cr = (c.x1, c.y1, c.x2, c.y2)
        for idx, r in rough.items():
            inter = _inter(cr, r)
            if inter > 0:
                r_area = max(1.0, (r[2] - r[0]) * (r[3] - r[1]))
                pairs.append((inter / min(c.area, r_area), idx, ci))
    pairs.sort(reverse=True)
    claims: dict[int, list[int]] = {}
    strength: dict[tuple[int, int], float] = {}
    item_has: dict[int, int] = {}
    for score, idx, ci in pairs:
        if score < 0.12:
            break
        if item_has.get(idx) and score < 0.3:
            continue
        owners = claims.get(ci)
        if owners is None:
            claims[ci] = [idx]
        elif score >= 0.5 and all(strength[(o, ci)] >= 0.5 for o in owners):
            owners.append(idx)
        else:
            continue
        strength[(idx, ci)] = score
        item_has[idx] = item_has.get(idx, 0) + 1

    # 2) Rough boxes that touch no cluster: take the closest free cluster near the box if its size fits the text.
    claimed_items = {idx for owners in claims.values() for idx in owners}
    for idx, r in rough.items():
        if idx in claimed_items:
            continue
        need = _text_len(out[idx].get("text", ""))
        reach = max(1.5 * ch, 0.5 * max(r[2] - r[0], r[3] - r[1]))
        best, best_gap = None, None
        for ci, c in enumerate(clusters):
            if ci in claims or not _fits(c.rect, _local_ch(stats, c.comps, ch), need):
                continue
            gap = _rect_gap(c.rect, r)
            if gap <= reach and (best_gap is None or gap < best_gap):
                best, best_gap = ci, gap
        if best is not None:
            claims[best] = [idx]

    # 3) Hand out components; a cluster claimed by several items is split by nearest rough box.
    owned: dict[int, list[int]] = {}
    sole: dict[int, list[int]] = {}  # item -> clusters it owns alone
    for ci, owners in claims.items():
        c = clusters[ci]
        if len(owners) == 1:
            owned.setdefault(owners[0], []).extend(c.comps)
            sole.setdefault(owners[0], []).append(ci)
            continue
        for comp in c.comps:
            x1, y1, x2, y2 = _comp_rect(stats, comp)
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            target = min(owners, key=lambda o: _point_rect_dist(cx, cy, rough[o]))
            owned.setdefault(target, []).append(comp)

    # 3b) An item that took several clusters keeps the main one plus pieces that sit right next to it or
    #     are text-sized; a small, detached piece is artwork that Gemini's loose box happened to touch.
    for idx, cis in sole.items():
        if len(cis) < 2:
            continue
        r = rough[idx]
        main = max(cis, key=lambda ci: _inter(clusters[ci].rect, r))
        main_lch = _local_ch(stats, clusters[main].comps, ch)

        def _odd(ci: int) -> bool:
            ratio = _local_ch(stats, clusters[ci].comps, ch) / main_lch
            return ratio > 1.6 or ratio < 1 / 1.6

        drop = {
            ci for ci in cis
            if ci != main and _odd(ci) and _rect_gap(clusters[ci].rect, clusters[main].rect) > 0.8 * main_lch
        }
        if drop:
            dropped = {comp for ci in drop for comp in clusters[ci].comps}
            owned[idx] = [comp for comp in owned[idx] if comp not in dropped]
            sole[idx] = [ci for ci in cis if ci not in drop]

    # 4) Grow blocks that are clearly too small for their text with adjacent unclaimed clusters.
    #    Sizes are measured in the block's own character size, so big title/shout lettering works too.
    free = [ci for ci in range(len(clusters)) if ci not in claims]
    for idx, comps in owned.items():
        need = _text_len(out[idx].get("text", ""))
        box = _comps_box(stats, comps)
        lch = _local_ch(stats, comps, ch)
        while free and _capacity(box, lch) < 1.0 * need:
            near = [ci for ci in free if _continues(clusters[ci].rect, box, lch)]
            if not near:
                break
            nearest = min(near, key=lambda ci: _rect_gap(clusters[ci].rect, box))
            c = clusters[nearest]
            free.remove(nearest)
            comps.extend(c.comps)
            box = _union(box, c.rect)

        # Still a fragment (e.g. Gemini's box sat on artwork next to the text): swap in the closest
        # free cluster near the rough box whose size fits the text.
        if _capacity(box, lch) < 0.5 * need and idx in rough:
            r = rough[idx]
            reach = max(2.0 * ch, 0.6 * max(r[2] - r[0], r[3] - r[1]))
            fits = [
                ci for ci in free
                if _fits(clusters[ci].rect, _local_ch(stats, clusters[ci].comps, ch), need)
                and _rect_gap(clusters[ci].rect, r) <= reach
            ]
            if fits:
                best = min(fits, key=lambda ci: _rect_gap(clusters[ci].rect, r))
                free.remove(best)
                comps[:] = list(clusters[best].comps)

    # 5) Write back, rejecting results that are implausibly large for the text (merged with artwork).
    for idx, comps in owned.items():
        if not comps:
            continue
        need = max(1, _text_len(out[idx].get("text", "")))
        box = _comps_box(stats, comps)
        lch = _local_ch(stats, comps, ch)
        if _capacity(box, lch) > 6 * need + 10:  # swallowed artwork: keep the single owned cluster that fits best
            fitting = [ci for ci in sole.get(idx, []) if _fits(clusters[ci].rect, _local_ch(stats, clusters[ci].comps, ch), need)]
            if not fitting:
                continue
            r = rough.get(idx, (0, 0, 0, 0))
            best = max(fitting, key=lambda ci: _inter(clusters[ci].rect, r))
            box, lch = clusters[best].rect, _local_ch(stats, clusters[best].comps, ch)
        if _capacity(box, lch) < 0.5 * need and idx in rough:  # only a fragment: Gemini's box is the better guess
            r = rough[idx]
            if (r[2] - r[0]) * (r[3] - r[1]) > (box[2] - box[0]) * (box[3] - box[1]):
                continue
        box = _absorb_marks(box, min(lch, 1.5 * ch), stats, marks)
        pad = max(1.0, round(ch * 0.12))
        x1, y1 = max(0.0, box[0] - pad), max(0.0, box[1] - pad)
        x2, y2 = min(float(W), box[2] + pad), min(float(H), box[3] + pad)
        snapped = normalize_box_2d([y1 / H * 1000, x1 / W * 1000, y2 / H * 1000, x2 / W * 1000])
        if snapped is not None:
            out[idx]["box_2d"] = snapped
    return out


def load_gray(image_path: Any) -> Any:
    """Load an image as a grayscale uint8 array (EXIF-rotated), downscaled if it is enormous."""
    _, np = _ensure_cv2_np()
    if np is None or not ink_refine_available():
        return None
    from PIL import Image

    img = load_rgb_image(image_path).convert("L")
    w, h = img.size
    if w * h > MAX_WORK_PIXELS:
        scale = (MAX_WORK_PIXELS / float(w * h)) ** 0.5
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.BILINEAR)
    return np.asarray(img, dtype=np.uint8)


def refine_boxes_with_ink(image_path: Any, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Snap items' box_2d onto ink in the image at image_path; returns items unchanged on any failure."""
    try:
        return refine_boxes_on_gray(load_gray(image_path), items)
    except Exception:
        return [dict(item) for item in items]
