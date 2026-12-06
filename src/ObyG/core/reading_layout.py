"""Page layout from pixels: panel reading order, and grouping of text columns into utterances by distance.

The model reads text well but decides inconsistently where one utterance ends. Column spacing is a much
steadier signal, so the grouping is decided here from geometry.
"""

from __future__ import annotations

import re
from typing import Any

from ObyG.core import text_boxes as tb

GUTTER_CLEAN = 0.998          # share of a row/column that must be pure white (or black) to be a gutter
FRAME_SHARE = 0.5             # share of the line next to a gutter that a panel edge covers
STEP_CHARS = 1.5              # a new cluster of columns starts this many characters lower/higher ...
WIDE_GAP_WIDTHS = 0.9         # ... after a gap this wide (in column widths)
WIDE_PITCH_RATIO = 1.4        # ... or a column pitch this much larger than the block's usual pitch
MERGE_GAP_CHARS = 1.15        # neighbouring blocks closer than this ...
MERGE_TOP_CHARS = 1.5         # ... whose tops differ less than this are one utterance

_SENTENCE_END = re.compile(r"(…|‥|\.{2,}|[。！？!?」』])\s*$")


# ---------------------------------------------------------------------------
# Panels
# ---------------------------------------------------------------------------
def _gutter_runs(clean: Any, other: Any, min_len: int) -> list[tuple[int, int]]:
    """Interior runs of clean lines (start, end) at least min_len long that border a frame edge: just
    outside the run, on one side at least, half of the line has the opposite tone. Blank space between
    two text columns has no such edge. `other` is that opposite-tone share for every line."""
    runs, start = [], None
    for i, value in enumerate(clean.tolist() + [False]):
        if value and start is None:
            start = i
        elif not value and start is not None:
            if start > 0 and i < len(clean) and i - start >= min_len:
                outside = list(range(max(0, start - 4), start)) + list(range(i, min(len(clean), i + 4)))
                if max(float(other[k]) for k in outside) >= FRAME_SHARE:
                    runs.append((start, i))
            start = None
    return runs


def panels_in_reading_order(gray: Any) -> list[tuple[int, int, int, int]]:
    """Recursive XY-cut along clean gutters: rows top to bottom, panels in a row right to left."""
    H, W = gray.shape
    white, black = gray > 215, gray < 45
    min_gutter = max(4, int(0.004 * min(H, 1.45 * W)))
    min_side = int(0.05 * W)
    leaves: list[tuple[int, int, int, int]] = []

    def pieces(x1: int, y1: int, x2: int, y2: int, axis: int) -> list[tuple[int, int]]:
        w = white[y1:y2, x1:x2].mean(axis=axis)
        b = black[y1:y2, x1:x2].mean(axis=axis)
        white_runs = _gutter_runs(w >= GUTTER_CLEAN, 1.0 - w, min_gutter)
        black_runs = _gutter_runs(b >= GUTTER_CLEAN, 1.0 - b, min_gutter)
        runs = sorted(white_runs + black_runs)
        size = len(w)
        cuts = [0] + [(s + e) // 2 for s, e in runs] + [size]
        merged = [cuts[0]]
        for c in cuts[1:-1]:
            if c - merged[-1] >= min_side and size - c >= min_side:
                merged.append(c)
        merged.append(size)
        return list(zip(merged[:-1], merged[1:]))

    def cut(x1: int, y1: int, x2: int, y2: int, depth: int) -> None:
        if depth < 6:
            rows = pieces(x1, y1, x2, y2, axis=1)
            if len(rows) > 1:
                for a, b in rows:
                    cut(x1, y1 + a, x2, y1 + b, depth + 1)
                return
            cols = pieces(x1, y1, x2, y2, axis=0)
            if len(cols) > 1:
                for a, b in reversed(cols):
                    cut(x1 + a, y1, x1 + b, y2, depth + 1)
                return
        leaves.append((x1, y1, x2, y2))

    cut(0, 0, W, H, 0)
    return leaves


def panel_index(panels: list, rect: tuple) -> int:
    """Reading-order index of the panel holding the rect's centre (nearest panel if in a gutter)."""
    cx, cy = (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0

    def distance(p: tuple) -> float:
        return max(p[0] - cx, 0.0, cx - p[2]) + max(p[1] - cy, 0.0, cy - p[3])

    return min(range(len(panels)), key=lambda i: distance(panels[i]))


# ---------------------------------------------------------------------------
# Columns -> utterances
# ---------------------------------------------------------------------------
def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def split_columns(
    columns: list[tuple[str, tuple]],
    ch: float,
    gray: Any = None,
    guess: tuple | None = None,
) -> list[list[int]]:
    """Indices of consecutive vertical columns (rightmost first) forming one utterance each.
    A new utterance starts when a column does not run alongside the previous one, or starts clearly
    lower/higher after a wider than usual gap."""
    boxes = [box for _, box in columns]
    centers = [(b[0] + b[2]) / 2.0 for b in boxes]
    pitches = [centers[k - 1] - centers[k] for k in range(1, len(boxes))]
    groups = [[0]]
    for k in range(1, len(boxes)):
        prev, cur = boxes[k - 1], boxes[k]
        apart = tb._overlap_ratio(prev[1], prev[3], cur[1], cur[3]) < 0.2 and tb._overlap_ratio(prev[0], prev[2], cur[0], cur[2]) < 0.5
        others = sorted(p for n, p in enumerate(pitches) if n != k - 1)
        usual = others[(len(others) - 1) // 2] if others else 0.0
        width = max(prev[2] - prev[0], cur[2] - cur[0])
        wide = prev[0] - cur[2] > WIDE_GAP_WIDTHS * width or (usual > 0 and pitches[k - 1] > WIDE_PITCH_RATIO * usual)
        stepped = abs(cur[1] - prev[1]) > STEP_CHARS * ch and wide
        if stepped and gray is not None and guess is not None:
            both_in_guess = all(
                tb._inter(r, guess) >= 0.75 * max(1.0, (r[2] - r[0]) * (r[3] - r[1]))
                for r in (prev, cur)
            )
            if (
                both_in_guess
                and abs(cur[1] - prev[1]) <= 2.2 * ch
                and prev[0] - cur[2] <= 1.3 * width
                and not has_ink_wall(gray, cur, prev)
            ):
                stepped = False
        detached = prev[0] - cur[2] > 1.7 * width and (prev[3] - prev[1] < 0.5 * (cur[3] - cur[1]) or cur[3] - cur[1] < 0.5 * (prev[3] - prev[1]))
        interjection = len(_squash(columns[k - 1][0])) <= 3 and prev[0] - cur[2] > 1.1 * width and prev[3] - prev[1] < 0.7 * (cur[3] - cur[1])
        exclaimed = bool(re.search(r"[！？!?]$", columns[k - 1][0].strip())) and cur[1] - prev[1] > 0.8 * ch and prev[0] - cur[2] > 0.9 * width
        gaps = sorted(max(0.0, boxes[n - 1][0] - boxes[n][2]) for n in range(1, len(boxes)) if n != k)
        spacing = gaps[len(gaps) // 2] if len(gaps) >= 3 else 0.0
        gap = prev[0] - cur[2]
        clear = spacing > 0 and gap > 2.5 * spacing and gap > 1.2 * width and gap > 3.0 * ch  # a paragraph break
        if apart or stepped or detached or interjection or exclaimed or clear:
            groups.append([k])
        else:
            groups[-1].append(k)
    if len(groups) > 1 and any(len(_squash("".join(columns[k][0] for k in g))) < 2 for g in groups):
        return [list(range(len(columns)))]  # a lone character is furigana or a stray mark
    return groups


def has_ink_wall(gray: Any, left: tuple, right: tuple) -> bool:
    """True when one continuous stroke (bubble outline, panel frame) runs through the gap between two
    blocks. Only ink inside the gap counts, so screentone dots never add up to a wall."""
    cv2 = tb.cv2
    x1, x2 = int(left[2]) + 1, int(right[0])
    y1, y2 = int(max(left[1], right[1])), int(min(left[3], right[3]))
    if x2 - x1 < 3 or y2 - y1 < 8:
        return False
    strip = (gray[y1:y2, x1:x2] < tb.INK_THRESHOLD).astype(tb.np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(strip, connectivity=8)
    return any(int(stats[i][cv2.CC_STAT_HEIGHT]) >= 0.8 * (y2 - y1) for i in range(1, count))


def has_horizontal_ink_wall(gray: Any, top: tuple, bottom: tuple) -> bool:
    """True when one continuous horizontal stroke (bubble outline, panel frame) runs between two stacked lines."""
    cv2 = tb.cv2
    y1, y2 = int(top[3]) + 1, int(bottom[1])
    x1, x2 = int(max(top[0], bottom[0])), int(min(top[2], bottom[2]))
    if y2 - y1 < 3 or x2 - x1 < 8:
        return False
    strip = (gray[y1:y2, x1:x2] < tb.INK_THRESHOLD).astype(tb.np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(strip, connectivity=8)
    return any(int(stats[i][cv2.CC_STAT_WIDTH]) >= 0.8 * (x2 - x1) for i in range(1, count))


def same_utterance(first: dict, second: dict, ch: float, gray: Any) -> bool:
    """Whether two vertical blocks (first read before second, so to its right) belong together.
    Each dict has text, box (pixel rect) and width (typical column width)."""
    if _SENTENCE_END.search(first["text"]):
        return False
    right, left = first["box"], second["box"]
    gap = right[0] - left[2]
    unit = max(ch, 0.75 * min(first["width"], second["width"]))  # large lettering spaces its columns wider
    if not -0.5 * unit <= gap <= MERGE_GAP_CHARS * unit:
        return False
    if abs(right[1] - left[1]) > MERGE_TOP_CHARS * unit:
        return False
    if tb._overlap_ratio(right[1], right[3], left[1], left[3]) < 0.5:
        return False
    narrow, wide = sorted((max(1.0, first["width"]), max(1.0, second["width"])))
    if wide / narrow > 1.8:
        return False
    return not has_ink_wall(gray, left, right)
