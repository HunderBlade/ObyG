"""Page layout from pixels: recursive XY-cut panel reading order."""

from __future__ import annotations

from typing import Any

GUTTER_CLEAN = 0.96           # share of a row/column that must be pure white (or black) to be a gutter
FRAME_SHARE = 0.5             # share of the line next to a gutter that a panel edge covers
BLACK_GUTTER_BOTH_SIDES = 0.25
BLACK_GUTTER_CONTENT_SHARE = 0.25


def _gutter_runs(
    clean: Any,
    other: Any,
    min_len: int,
    *,
    two_sided: bool = False,
) -> list[tuple[int, int]]:
    """Interior runs of clean lines (start, end) at least min_len long that border a frame edge:
    with two_sided=False, at least one side has >= FRAME_SHARE opposite tone; with two_sided=True,
    both sides must reach FRAME_SHARE so dark interior shadows are not misclassified as gutters."""
    runs, start = [], None
    edge_win = 6 if two_sided else 4
    for i, value in enumerate(clean.tolist() + [False]):
        if value and start is None:
            start = i
        elif not value and start is not None:
            if start > 0 and i < len(clean) and i - start >= min_len:
                left = range(max(0, start - edge_win), start)
                right = range(i, min(len(clean), i + edge_win))
                if two_sided:
                    l_edge = max((float(other[k]) for k in left), default=0.0)
                    r_edge = max((float(other[k]) for k in right), default=0.0)
                    l_side = float(other[:start].max()) if start > 0 else 0.0
                    r_side = float(other[i:].max()) if i < len(clean) else 0.0
                    has_edge = max(l_edge, r_edge) >= FRAME_SHARE or (
                        l_edge >= BLACK_GUTTER_BOTH_SIDES and r_edge >= BLACK_GUTTER_BOTH_SIDES
                    )
                    ok = (
                        bool(left)
                        and bool(right)
                        and has_edge
                        and l_side >= BLACK_GUTTER_CONTENT_SHARE
                        and r_side >= BLACK_GUTTER_CONTENT_SHARE
                    )
                else:
                    outside = list(left) + list(right)
                    ok = max(float(other[k]) for k in outside) >= FRAME_SHARE
                if ok:
                    runs.append((start, i))
            start = None
    return runs


def panels_in_reading_order(
    gray: Any,
    reading_direction: str = "rtl",
) -> list[tuple[int, int, int, int]]:
    """Recursive XY-cut along clean gutters: rows top to bottom, columns RTL or LTR."""
    H, W = gray.shape
    white, black = gray > 215, gray < 45
    min_gutter = max(4, int(0.004 * min(H, 1.45 * W)))
    min_side = int(0.05 * W)
    col_iter = (lambda cols: cols) if str(reading_direction).strip().lower() == "ltr" else reversed
    leaves: list[tuple[int, int, int, int]] = []

    def pieces(x1: int, y1: int, x2: int, y2: int, axis: int) -> list[tuple[int, int]]:
        w = white[y1:y2, x1:x2].mean(axis=axis)
        b = black[y1:y2, x1:x2].mean(axis=axis)
        white_runs = _gutter_runs(w >= GUTTER_CLEAN, 1.0 - w, min_gutter)
        black_runs = _gutter_runs(b >= GUTTER_CLEAN, 1.0 - b, min_gutter, two_sided=True)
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
                for a, b in col_iter(cols):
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
