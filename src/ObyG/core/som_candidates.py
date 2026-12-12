"""Stage 1 of Set-of-Mark OCR: candidate column detection, mark drawing, and debug persistence."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from ObyG.core import text_boxes as tb
from ObyG.core.config import (
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_JP_SFX,
    normalize_prompt_mode,
)
from ObyG.core.image_utils import _load_overlay_font
from ObyG.core.som_types import MARKED_IMAGE_SIDE, _Page, _area, _union_all


def marks_supported(prompt_mode: str) -> bool:
    """Marks are built for Japanese vertical lettering; other prompt modes keep the plain request."""
    return tb.ink_refine_available() and normalize_prompt_mode(prompt_mode) in (
        PROMPT_MODE_MANGA_JP_EN,
        PROMPT_MODE_MANGA_JP_SFX,
    )


def find_dot_chains(gray: Any, ch: float) -> list[tuple[float, float, float, float, int]]:
    """Vertical lines of evenly spaced round dots (……), which are too small to count as characters.
    Both sides of a chain must be nearly blank, which rejects screentone and hatching."""
    cv2, np = tb.cv2, tb.np
    ink = (gray < tb.INK_THRESHOLD).astype(np.uint8)
    n, _, stats, centers = cv2.connectedComponentsWithStats(ink, connectivity=8)
    biggest = max(6.0, 0.55 * ch)
    dots = []
    for i in range(1, n):
        x, y, w, h, a = (int(v) for v in stats[i])
        if 3 <= w <= biggest and 3 <= h <= biggest and max(w, h) <= 1.6 * min(w, h) and a >= 0.55 * w * h:
            dots.append((float(centers[i][0]), float(centers[i][1]), (w + h) / 2.0, x, y, x + w, y + h))
    dots.sort(key=lambda d: d[1])
    used = [False] * len(dots)
    chains = []
    for i, first in enumerate(dots):
        if used[i]:
            continue
        chain, last, step = [i], first, None
        size = first[2]
        for j in range(i + 1, len(dots)):
            e = dots[j]
            dy = e[1] - last[1]
            if dy > 4.5 * size:
                break
            if used[j] or dy < 0.8 * size or abs(e[0] - last[0]) > 0.45 * size or not 0.65 <= e[2] / size <= 1.55:
                continue
            if step is not None and dy > 1.9 * step:
                continue
            chain.append(j)
            step = dy if step is None else min(step, dy)
            last = e
        if len(chain) < 3:
            continue
        points = [dots[k] for k in chain]
        x1, y1 = min(p[3] for p in points), min(p[4] for p in points)
        x2, y2 = max(p[5] for p in points), max(p[6] for p in points)
        pad = int(round(1.8 * size))
        sides = (ink[y1:y2, max(0, x1 - pad):max(0, x1 - 1)], ink[y1:y2, x2 + 1:x2 + pad])
        if max((float(s.mean()) for s in sides if s.size), default=0.0) > 0.06:
            continue
        for k in chain:
            used[k] = True
        chains.append((float(x1), float(y1), float(x2), float(y2), len(chain)))
    return chains


def _wide_dot_chains(page: _Page) -> list:
    """Cached dot-chain detection at 2*ch scale (used across multiple blocks per page)."""
    if page.wide_chains is None:
        page.wide_chains = find_dot_chains(page.gray, 2 * page.ch)
    return page.wide_chains


def join_dotted_columns(rects: list, stats: Any, ch: float, small: list[int]) -> list:
    """Merge pieces of one vertical column separated by small dots (く……っ!!)."""
    grown = []
    for r in rects:
        if r[2] - r[0] <= 1.6 * ch:
            g = tb._absorb_marks(r, ch, stats, small)
            grown.append((g, g[3] - g[1] > r[3] - r[1] + 0.3 * ch, [r]))
        else:
            grown.append((r, False, [r]))
    changed = True
    while changed:
        changed = False
        for i in range(len(grown)):
            for j in range(len(grown)):
                if i == j:
                    continue
                (a, da, oa), (b, db, ob) = grown[i], grown[j]
                if not (da or db) or max(a[2] - a[0], b[2] - b[0]) > 1.6 * ch:
                    continue
                if tb._overlap_ratio(a[0], a[2], b[0], b[2]) >= 0.5 and max(a[1], b[1]) - min(a[3], b[3]) <= 0.6 * ch:
                    grown[i] = (tb._union(a, b), True, oa + ob)
                    del grown[j]
                    changed = True
                    break
            if changed:
                break
    # a grown shape only survives when it actually joined two pieces
    return [g if len(orig) > 1 else orig[0] for g, _, orig in grown]


def _holds_big_glyphs(rect: tuple, page: _Page) -> bool:
    """Display lettering: solid shapes several characters tall and wide fill a good part of the candidate."""
    ch, area = page.ch, 0.0
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        w, h = c[2] - c[0], c[3] - c[1]
        if min(w, h) > 2.2 * ch and max(w, h) <= 12 * ch and page.stats[i][4] >= 0.25 * w * h and tb._inter(c, rect) >= 0.95 * _area(c):
            area += _area(c)
    return area >= 0.25 * _area(rect)


def _physical_columns(rect: tuple, page: _Page) -> list[tuple]:
    """The vertical columns actually inside a candidate. Strokes of artwork can glue neighbouring columns
    into one candidate, so only character-sized ink is used to find them."""
    if rect[2] - rect[0] < 1.8 * page.ch:
        return [rect]
    comps = []
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        cx, cy = (c[0] + c[2]) / 2, (c[1] + c[3]) / 2
        if rect[0] <= cx <= rect[2] and rect[1] <= cy <= rect[3] and max(c[2] - c[0], c[3] - c[1]) <= 2.2 * page.ch and page.stats[i][4] >= 12:
            comps.append(c)
    columns: list = []
    for c in sorted(comps, key=lambda r: r[0]):
        if columns and c[0] <= columns[-1][2] + 1:
            columns[-1] = tb._union(columns[-1], c)
        else:
            columns.append(c)
    if not columns:
        return [rect]
    widest = max(col[2] - col[0] for col in columns)
    merged: list = []
    for col in columns:  # left to right; a narrow strip just right of a column is its furigana
        if merged and col[2] - col[0] < 0.6 * widest and col[0] - merged[-1][2] < 0.4 * page.ch:
            merged[-1] = tb._union(merged[-1], col)
        else:
            merged.append(col)
    return merged[::-1]


def _stepped_parts(rect: tuple, page: _Page) -> list[tuple]:
    """Two groups of text columns starting at clearly different heights, glued into one candidate by a
    stray stroke: return them separately (leftmost first), or [] when the candidate is one block."""
    ch = page.ch
    if not 3.0 * ch <= rect[2] - rect[0] <= 12.0 * ch:
        return []
    columns = _physical_columns(rect, page)
    if not 2 <= len(columns) <= 6 or any(not 0.8 * ch <= col[2] - col[0] <= 2.4 * ch or col[3] - col[1] < 3.0 * ch for col in columns):
        return []
    groups = [[columns[0]]]
    for col in columns[1:]:
        if abs(col[1] - groups[-1][-1][1]) > 2.5 * ch:
            groups.append([col])
        else:
            groups[-1].append(col)
    if len(groups) < 2:
        return []
    parts = [_union_all(group) for group in groups]
    if sum(_area(p) for p in parts) < 0.55 * _area(rect):
        return []  # much of the candidate is not in these columns: it is artwork, leave it alone
    return sorted(parts, key=lambda r: r[0])


def _grow_halo_chain(rect: tuple, count: int, gray: Any) -> tuple:
    """Follow a dotted line past the dots the detector verified: dots ringed in white on a black ground
    have no blank sides, so look for a dark core with light on both sides at the next regular step."""
    x1, y1, x2, y2 = rect
    size = x2 - x1
    pitch = (y2 - y1 - size) / max(1, count - 1)
    if size < 3 or pitch < size:
        return rect
    H, W = gray.shape
    cx, core, ring = int(round((x1 + x2) / 2)), max(1, int(size * 0.2)), int(round(size * 0.95))
    if cx - ring < 0 or cx + ring >= W:
        return rect

    def dot_near(expected: float, previous: float) -> float | None:
        slack = int(0.25 * pitch)
        hits = [
            y for y in range(int(expected) - slack, int(expected) + slack + 1)
            if core <= y < H - core and gray[y - core:y + core + 1, cx - core:cx + core + 1].mean() < 90
            and gray[y, cx - ring] > 180 and gray[y, cx + ring] > 180
            and gray[int((y + previous) / 2), cx] > 150  # a gap between dots, not a drawn line
        ]
        return sum(hits) / len(hits) if hits else None

    ends = [y1 + size / 2, y2 - size / 2]
    for side, step in ((0, -pitch), (1, pitch)):
        for _ in range(count):
            found = dot_near(ends[side] + step, ends[side])
            if found is None:
                break
            ends[side] = found
    return (x1, min(y1, ends[0] - size / 2), x2, max(y2, ends[1] + size / 2))


def find_columns(gray: Any) -> _Page:
    """Split ink clusters into candidate text columns (vertical text) or lines (horizontal text)."""
    clusters, stats, ch, small = tb.find_text_clusters(gray)
    rects: list = []
    for c in clusters:
        comps = sorted((tb._comp_rect(stats, i) for i in c.comps), key=lambda r: r[0])
        if c.x2 - c.x1 > 1.8 * (c.y2 - c.y1):
            rects.append(c.rect)
            continue
        cols: list = []
        for r in comps:
            if cols and r[0] <= cols[-1][2] + 1:  # x ranges touch: same column
                cols[-1] = tb._union(cols[-1], r)
            else:
                cols.append(r)
        widest = max(col[2] - col[0] for col in cols)
        merged: list = []
        for col in cols:  # left to right; a narrow column right of a wide one is its furigana
            if merged and (col[2] - col[0]) < 0.55 * widest and col[0] - merged[-1][2] < 0.35 * ch:
                merged[-1] = tb._union(merged[-1], col)
            else:
                merged.append(col)
        rects.extend(merged)
    rects = join_dotted_columns([tuple(r) for r in rects], stats, ch, small)
    rects = [r for r in rects if (r[2] - r[0]) * (r[3] - r[1]) >= 0.8 * ch * ch]
    dotted: dict[tuple, int] = {}
    for x1, y1, x2, y2, count in find_dot_chains(gray, ch):
        chain = (x1, y1, x2, y2)
        if not any(tb._inter(chain, r) >= 0.5 * _area(chain) for r in rects):  # not already inside a column
            rects.append(chain)
            dotted[chain] = count
    rects.sort(key=lambda r: (r[1] // (ch * 6), -r[2]))
    page = _Page(gray, rects, stats, ch, small, {i: dotted[r] for i, r in enumerate(rects) if r in dotted})
    extra: list = []
    several: list = []
    for k in range(len(rects)):  # numbers are settled by now: changes below keep every earlier number
        if k in page.chains:
            rects[k] = _grow_halo_chain(rects[k], page.chains[k], gray)
            continue
        parts = _stepped_parts(rects[k], page)
        if parts:
            rects[k] = parts[0]
            for part in parts[1:]:
                if len(_physical_columns(part, page)) > 1:
                    several.append(len(extra))
                extra.append(part)
    page.glued.update(len(rects) + n for n in several)
    rects.extend(extra)
    return page


def draw_marks(img: Image.Image, rects: list, side: int = MARKED_IMAGE_SIDE) -> Image.Image:
    """Draw numbered rectangles; each label sits above its box unless that would hide ink."""
    np = tb.np
    scale = min(1.0, side / min(img.size))
    out = img.resize((round(img.width * scale), round(img.height * scale)), Image.Resampling.LANCZOS).convert("RGB")
    ink = np.asarray(out.convert("L")) < 128
    taken = np.zeros_like(ink)
    scaled = [tuple(v * scale for v in r) for r in rects]
    for x1, y1, x2, y2 in scaled:
        taken[max(0, int(y1)):int(y2) + 1, max(0, int(x1)):int(x2) + 1] = True
    draw = ImageDraw.Draw(out)
    font = _load_overlay_font(15)
    places = []
    for n, (x1, y1, x2, y2) in enumerate(scaled, 1):
        w, h = int(draw.textlength(str(n), font=font)) + 4, 17
        mid = (x1 + x2) / 2 - w / 2
        options = [(mid, y1 - h - 3), (mid, y2 + 3), (x2 + 3, y1), (x1 - w - 3, y1), (x2 + 3, y2 - h), (x1 - w - 3, y2 - h)]
        best = None
        for rank, (lx, ly) in enumerate(options):
            lx, ly = int(max(0, min(out.width - w, lx))), int(max(0, min(out.height - h, ly)))
            cost = 4 * ink[ly:ly + h, lx:lx + w].sum() + 2 * taken[ly:ly + h, lx:lx + w].sum() + 150 * rank
            if best is None or cost < best[0]:
                best = (cost, lx, ly)
        _, lx, ly = best
        taken[ly:ly + h, lx:lx + w] = True
        places.append((n, lx, ly, w, h))
    for x1, y1, x2, y2 in scaled:
        draw.rectangle([x1 - 2, y1 - 2, x2 + 2, y2 + 2], outline=(230, 0, 0), width=2)
    for n, lx, ly, w, h in places:
        draw.rectangle([lx, ly, lx + w, ly + h], fill=(230, 0, 0))
        draw.text((lx + 2, ly), str(n), fill="white", font=font)
    return out


def save_raw_response(debug_dir: Any, image_path: Any, raw_text: str, *, force: bool = False) -> None:
    """Keep the model's raw answer per page when OBYG_DEBUG=1 is set (or force=True)."""
    if not force and os.environ.get("OBYG_DEBUG", "").strip().lower() not in ("1", "true", "yes"):
        return
    try:
        folder = Path(debug_dir) / Path(image_path).parent.name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{Path(image_path).name}.json").write_text(raw_text or "", encoding="utf-8")
    except OSError:
        pass
