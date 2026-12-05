"""Set-of-Mark OCR: classic image processing finds candidate text columns, draws numbered rectangles
on a copy of the page, and Gemini reads the clean page while naming the marks of each text block.

Box positions then come from real ink instead of coordinates guessed by the model.
"""

from __future__ import annotations

import io
import json
import os
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from ObyG.core import furigana
from ObyG.core import reading_layout as layout
from ObyG.core import text_boxes as tb
from ObyG.core.config import PROMPT_MODE_MANGA_JP_EN, normalize_prompt_mode
from ObyG.core.image_utils import _load_overlay_font, get_mime_type
from ObyG.core.prompts import (
    RUBY_PROMPT,
    SOM_PROMPT,
    SomOcrItem,
    SomRubyOcrItem,
    _clean_ocr_text_value,
    parse_ocr_response_items,
)

SPIKE_BLACKNESS = 0.1         # an oversized mark paler than this in true black is a burst, not a character
MARKED_IMAGE_SIDE = 1200      # shortest side of the numbered copy sent to the model
DISPLAY_GLYPH_RATIO = 0.06    # a mark this thick (vs page height) is title lettering the detector only partly sees


@dataclass
class _Page:
    gray: Any
    rects: list[tuple[float, float, float, float]]
    stats: Any
    ch: float
    small: list[int]
    chains: dict[int, int]        # index in rects -> number of dots, for candidates that are dotted lines
    glued: set[int] = field(default_factory=set)  # candidates cut off a stepped one that still hold 2+ columns
    wide_chains: list | None = None


@dataclass
class OcrRequest:
    """One page prepared for a Set-of-Mark call."""

    contents: list[Any]
    schema: Any
    page: _Page

    def parse(self, raw_text: str) -> tuple[list[dict[str, Any]], bool]:
        """Return (items with box_2d, has_invalid_box) from the model's JSON answer."""
        return resolve_response(raw_text, self.page)


def marks_supported(prompt_mode: str) -> bool:
    """Marks are built for Japanese vertical lettering; other prompt modes keep the plain request."""
    return tb.ink_refine_available() and normalize_prompt_mode(prompt_mode) == PROMPT_MODE_MANGA_JP_EN


def _wide_dot_chains(page: _Page) -> list:
    """Cached dot-chain detection at 2*ch scale (used across multiple blocks per page)."""
    if page.wide_chains is None:
        page.wide_chains = find_dot_chains(page.gray, 2 * page.ch)
    return page.wide_chains


# ---------------------------------------------------------------------------
# Candidate columns
# ---------------------------------------------------------------------------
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


def build_request(image_path: Any, target_size: int, furigana: bool = False) -> OcrRequest | None:
    """Prepare the two-image request for a page, or None when no candidate column was found."""
    from google.genai import types

    with Image.open(image_path) as raw:
        img = ImageOps.exif_transpose(raw)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            img = Image.alpha_composite(bg, rgba)
        rgb_img = img.convert("RGB")

    w, h = rgb_img.size
    gray_img = rgb_img.convert("L")
    if w * h > tb.MAX_WORK_PIXELS:
        scale = (tb.MAX_WORK_PIXELS / float(w * h)) ** 0.5
        gray_img = gray_img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.BILINEAR)
    gray = tb.np.asarray(gray_img, dtype=tb.np.uint8)

    page = find_columns(gray)
    if not page.rects:
        return None

    marked_src = rgb_img
    if marked_src.size != (page.gray.shape[1], page.gray.shape[0]):
        marked_src = marked_src.resize((page.gray.shape[1], page.gray.shape[0]), Image.Resampling.BILINEAR)
    marked_buf = io.BytesIO()
    draw_marks(marked_src, page.rects).save(marked_buf, format="JPEG", quality=90, subsampling=0, optimize=True)

    if min(w, h) <= target_size:
        with open(image_path, "rb") as f:
            clean = f.read()
        mime = get_mime_type(Path(image_path))
    else:
        c_scale = target_size / float(min(w, h))
        clean_img = rgb_img.resize(
            (max(1, int(round(w * c_scale))), max(1, int(round(h * c_scale)))),
            Image.Resampling.LANCZOS,
        )
        clean_buf = io.BytesIO()
        clean_img.save(clean_buf, format="JPEG", quality=92, subsampling=0, optimize=True)
        clean, mime = clean_buf.getvalue(), "image/jpeg"

    contents = [
        "IMAGE 1 (clean page):",
        types.Part.from_bytes(data=clean, mime_type=mime),
        "IMAGE 2 (marked page):",
        types.Part.from_bytes(data=marked_buf.getvalue(), mime_type="image/jpeg"),
        SOM_PROMPT + (RUBY_PROMPT if furigana else ""),
    ]
    return OcrRequest(contents, list[SomRubyOcrItem] if furigana else list[SomOcrItem], page)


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


# ---------------------------------------------------------------------------
# Answer -> boxes
# ---------------------------------------------------------------------------
_LEAKED_NUMBER = re.compile(r"(?<=[！？!?…。])\s*[0-9０-９]{1,3}$")


def strip_leaked_mark_number(text: str) -> str:
    """Remove a mark number the model sometimes appends after closing punctuation (寂しかった！！３)."""
    return _LEAKED_NUMBER.sub("", text)


def _px(box_2d: list[int], W: int, H: int) -> tuple[float, float, float, float]:
    y1, x1, y2, x2 = box_2d
    return (x1 / 1000 * W, y1 / 1000 * H, x2 / 1000 * W, y2 / 1000 * H)


def _area(r: tuple[float, float, float, float]) -> float:
    return max(1.0, (r[2] - r[0]) * (r[3] - r[1]))


def _is_partial(union: tuple, text: str, guess: tuple, page: _Page) -> bool:
    """The chosen marks hold only part of the text while Gemini's own box contains them."""
    if tb._inter(union, guess) / _area(union) < 0.85 or _area(union) > 0.65 * _area(guess):
        return False
    ch, stats = page.ch, page.stats
    inside = [
        i for i in range(1, len(stats))
        if stats[i][2] <= ch * 12 and stats[i][3] <= ch * 12 and stats[i][4] >= 20
        and tb._inter(tb._comp_rect(stats, i), union) >= 0.9 * _area(tb._comp_rect(stats, i))
    ]
    return tb._capacity(union, tb._local_ch(stats, inside, ch)) < max(1, tb._text_len(text))


def _unexplained_ink(box: tuple, guess: tuple, page: _Page) -> list:
    """Letter-like ink lying wholly inside Gemini's box but outside ours. Bubble outlines and speed lines
    are rejected by size and shape, so an empty bubble around the text adds nothing."""
    ch = page.ch
    found = [page.rects[i] for i in page.chains if tb._inter(page.rects[i], guess) >= 0.9 * _area(page.rects[i])]
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        w, h, a = c[2] - c[0], c[3] - c[1], int(page.stats[i][4])
        if not (0.3 * ch <= max(w, h) <= 12 * ch) or max(w, h) > 5 * max(1, min(w, h)):
            continue
        if a < 0.2 * w * h or tb._inter(c, guess) < 0.9 * _area(c) or tb._inter(c, box) >= 0.5 * _area(c):
            continue
        found.append(c)
    return found


def _is_display_lettering(selected: list, union: tuple, guess: tuple, H: int, W: int) -> bool:
    """Huge title lettering: the model boxes it well, the detector only sees some of the glyphs."""
    ref = min(H, 1.45 * W)
    thickest = max(min(r[2] - r[0], r[3] - r[1]) for r in selected)
    return thickest >= DISPLAY_GLYPH_RATIO * ref and tb._inter(union, guess) / _area(union) >= 0.6


def _extend_line(union: tuple, guess: tuple, page: _Page) -> tuple:
    """Widely spaced horizontal lines: take in trailing ink (a lone '!') inside Gemini's box."""
    x1, y1, x2, y2 = union
    lh = y2 - y1
    if x2 - x1 < 3 * lh:
        return union
    grew = True
    while grew:
        grew = False
        for i in range(1, len(page.stats)):
            c = tb._comp_rect(page.stats, i)
            if c[3] - c[1] > 1.2 * lh or c[2] - c[0] > 1.5 * lh or page.stats[i][4] < 6:
                continue
            if c[1] < y1 - 0.2 * lh or c[3] > y2 + 0.2 * lh or c[0] < guess[0] - 4 or c[2] > guess[2] + 4:
                continue
            gap = max(c[0] - x2, x1 - c[2])
            if 0 < gap <= 2 * lh:
                x1, x2, grew = min(x1, c[0]), max(x2, c[2]), True
    return (x1, y1, x2, y2)


def _union_all(rects: list) -> tuple:
    box = rects[0]
    for r in rects[1:]:
        box = tb._union(box, r)
    return box


def _with_marks_absorbed(rects: list, page: _Page) -> tuple:
    """Union of columns, each first extended over dotted lines that continue it. Only verified dot chains
    are absorbed: loose small marks would drag screentone and sparkles into the box."""
    grown = []
    for r in rects:
        box = r
        vertical = r[3] - r[1] >= r[2] - r[0]
        lch = max(page.ch, min(1.5 * page.ch, (r[2] - r[0]) * 0.8)) if vertical else max(page.ch, r[3] - r[1])
        for i in page.chains:
            dots = page.rects[i]
            siblings = sum(
                1 for j in page.chains
                if j != i and tb._rect_gap(page.rects[j], dots) <= 3.0 * (dots[2] - dots[0])
            )
            if siblings >= 2:  # a lattice of "chains" is screentone, not an ellipsis
                continue
            if vertical:
                cx = (dots[0] + dots[2]) / 2
                aligned = box[0] - 0.3 * lch <= cx <= box[2] + 0.3 * lch
                gap = max(box[1] - dots[3], dots[1] - box[3], 0.0)
                if aligned and gap <= 0.9 * lch:
                    box = tb._union(box, dots)
        grown.append(box)
    return _union_all(grown)


def _box_from_marks(selected: list, text: str, guess: tuple, page: _Page) -> tuple:
    H, W = page.gray.shape
    gw, gh = guess[2] - guess[0], guess[3] - guess[1]
    if gw > 5 * gh:  # a single horizontal line: drop marks sitting on a neighbouring block
        on_line = [r for r in selected if guess[1] - 0.15 * gh <= (r[1] + r[3]) / 2 <= guess[3] + 0.15 * gh]
        selected = on_line or selected
    union = _union_all(selected)
    box = _extend_line(_with_marks_absorbed(selected, page), guess, page)
    if _is_display_lettering(selected, union, guess, H, W) and (_area(guess) / max(1, tb._text_len(text))) ** 0.5 >= 2.5 * page.ch:
        box = tb._union(box, guess)
    elif _is_partial(union, text, guess, page):
        found, grew = _unexplained_ink(box, guess, page), True
        if len(selected) >= tb._text_len(text) or _char_capacity(selected) >= 0.65 * tb._text_len(text):
            found = [r for r in found if r[0] >= union[0] - 0.3 * page.ch and r[2] <= union[2] + 0.3 * page.ch]
        while grew:
            grew = False
            for r in list(found):
                if tb._rect_gap(r, box) <= max(2.5 * page.ch, 0.8 * min(box[2] - box[0], box[3] - box[1])):
                    box, grew = tb._union(box, r), True
                    found.remove(r)
    return box


# ---------------------------------------------------------------------------
# Final touches on a box
# ---------------------------------------------------------------------------
def _absorb_tail(box: tuple, page: _Page) -> tuple:
    """Take in the points of a closing ？ ！ … 。 sitting at the foot of the box: too small to count as
    characters, they are left outside the column they end."""
    ch = page.ch
    smallest = max(6.0, 0.015 * ch * ch)
    x, y, w, h, a = (page.stats[:, k] for k in range(5))
    dot = (a >= smallest) & (tb.np.maximum(w, h) <= 0.6 * ch) & (tb.np.maximum(w, h) <= 1.8 * tb.np.minimum(w, h)) & (a >= 0.5 * w * h)
    dot[0] = False
    ids = tb.np.nonzero(dot)[0]
    cx, cy = x[ids] + w[ids] / 2.0, y[ids] + h[ids] / 2.0
    for _ in range(4):
        below = (cx >= box[0]) & (cx <= box[2]) & (y[ids] + h[ids] > box[3]) & (y[ids] - box[3] <= 0.4 * ch) & (y[ids] - box[3] >= -0.5 * ch)
        grown = box
        for k in tb.np.nonzero(below)[0]:
            crowd = int(((abs(cx - cx[k]) <= ch) & (abs(cy - cy[k]) <= ch)).sum())
            if crowd <= 5:  # many points packed together are screentone, not punctuation
                i = ids[k]
                grown = (grown[0], grown[1], grown[2], max(grown[3], float(y[i] + h[i])))
        if grown == box:
            break
        box = grown
    return box


_ENDS_WITH_DOTS = re.compile(r"(…|‥|\.\.|・・)\s*$")


def _absorb_ellipsis_below(box: tuple, text: str, page: _Page) -> tuple:
    """A gasp such as はっ… drawn large: step down the small dots hanging under it, however they slant."""
    if not _ENDS_WITH_DOTS.search(text) or tb._text_len(text) > 6:
        return box
    ch = page.ch
    x, y, w, h, a = (page.stats[:, k] for k in range(5))
    dot = (a >= 6) & (tb.np.maximum(w, h) <= 0.35 * ch) & (tb.np.maximum(w, h) <= 1.8 * tb.np.minimum(w, h)) & (a >= 0.5 * w * h)
    dot[0] = False
    ids = tb.np.nonzero(dot)[0]
    cx, cy = x[ids] + w[ids] / 2.0, y[ids] + h[ids] / 2.0
    left, right = box[0], box[2]
    taken: list = []
    bottom = box[3]
    for k in tb.np.argsort(cy):
        i = ids[k]
        if not (left <= cx[k] <= right) or not (-0.2 * ch <= y[i] - bottom <= 0.8 * ch):
            continue
        if int(((abs(cx - cx[k]) <= ch) & (abs(cy - cy[k]) <= ch)).sum()) > 6:
            continue
        taken.append((float(x[i]), float(y[i]), float(x[i] + w[i]), float(y[i] + h[i])))
        bottom = max(bottom, float(y[i] + h[i]))
    return _union_all([box] + taken) if len(taken) >= 2 else box


def _sign_glyphs(box: tuple, height: float, page: _Page) -> int:
    """Number of small dark glyph-like shapes inside a box (for lettering of the given line height)."""
    x1, y1, x2, y2 = (int(v) for v in box)
    crop = (page.gray[y1:y2, x1:x2] < 110).astype(tb.np.uint8)
    if crop.size == 0:
        return 0
    n, _, stats, _ = tb.cv2.connectedComponentsWithStats(crop, connectivity=8)
    return sum(
        1 for i in range(1, n)
        if 0.2 * height <= stats[i][3] <= 0.9 * height and stats[i][2] <= 1.2 * height
        and stats[i][4] >= 12 and stats[i][4] >= 0.2 * stats[i][2] * stats[i][3]
    )


_PLACE_SIGN = re.compile(r"(図書館|学園|学校|病院|書店|会館|公園|駅)\s*$")


def _sign_in_region(guess: tuple, text: str, page: _Page) -> tuple | None:
    """Look for a horizontal line of small glyphs around the box, trying a few lettering heights."""
    length = tb._text_len(text)
    W = page.gray.shape[1]
    best = None
    for size in (0.55, 0.8, 1.1, 1.5):
        height = size * page.ch / 0.7
        width = min(length * 0.75 * height, 0.4 * W)
        cx, cy = (guess[0] + guess[2]) / 2, (guess[1] + guess[3]) / 2
        rows = max(1, int((guess[3] - guess[1]) / height))
        for k in range(rows):
            y = cy - rows * height / 2 + k * height if rows > 1 else cy - height / 2
            probe = (cx - width / 2, y, cx + width / 2, y + height)
            line = _find_sign_line(probe, text, page)
            if line:
                glyphs = _sign_glyphs(line, height, page)
                density = glyphs / max(1.0, (line[2] - line[0]) / height)
                score = min(glyphs, 1.5 * length) + 3 * density - abs((line[2] - line[0]) - width) / width * 4
                if best is None or score > best[0]:
                    best = (score, line)
    return best[1] if best else None


def _solid_discs(box: tuple, page: _Page) -> list:
    """Round solid badges on the row of a box (letters set in black circles that touch the artwork)."""
    cv2, np = tb.cv2, tb.np
    h = box[3] - box[1]
    x1, x2 = int(max(0, box[0] - 4 * h)), int(min(page.gray.shape[1], box[2] + 4 * h))
    y1, y2 = int(max(0, box[1] - 0.2 * h)), int(min(page.gray.shape[0], box[3] + 0.2 * h))
    ink = (page.gray[y1:y2, x1:x2] < tb.INK_THRESHOLD).astype(np.uint8)
    if ink.size == 0 or h < 20:
        return []
    contours, _ = cv2.findContours(ink, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    filled = ink.copy()
    for contour in contours:  # fill the white lettering inside each badge
        if cv2.contourArea(contour) < 0.15 * h * h:
            cv2.drawContours(filled, [contour], -1, 1, thickness=-1)
    k = max(5, int(0.4 * h))
    opened = cv2.morphologyEx(filled, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(opened, connectivity=8)
    found = []
    for i in range(1, n):
        x, y, w, hh, a = (int(v) for v in stats[i])
        if 0.55 * h <= hh <= 1.05 * h and 0.75 <= w / max(1, hh) <= 1.3 and a >= 0.6 * w * hh:
            found.append((float(x1 + x), float(y1 + y), float(x1 + x + w), float(y1 + y + hh)))
    return found


def _widen_line(box: tuple, text: str, page: _Page) -> tuple:
    """A horizontal line whose box holds only some of its letters (a name set in solid circles, which are
    not recognised as characters): carry on along the line over shapes of the same height."""
    w, h = box[2] - box[0], box[3] - box[1]
    length = tb._text_len(text)
    if not (4 <= length <= 14) or w < 1.4 * h or w >= 0.75 * length * 0.75 * h:
        return box
    shapes = [tb._comp_rect(page.stats, i) for i in range(1, len(page.stats))]
    shapes = [
        c for c in shapes
        if 0.4 * h <= c[3] - c[1] <= 1.05 * h and 0.5 <= (c[2] - c[0]) / max(1.0, c[3] - c[1]) <= 1.5
        and box[1] <= (c[1] + c[3]) / 2 <= box[3]
    ]
    discs = _solid_discs(box, page)
    shapes += discs
    original = box
    grew = True
    while grew and box[2] - box[0] < length * h:
        grew = False
        for c in shapes:
            if 0 < max(c[0] - box[2], box[0] - c[2]) <= 0.45 * h:
                box, grew = (min(box[0], c[0]), box[1], max(box[2], c[2]), box[3]), True
    if discs and box != original:  # badges are evenly spaced: take further dark slots on either side
        pitch = h
        for step in (-1, 1):
            while box[2] - box[0] + pitch <= length * pitch * 1.05:
                left = box[0] - pitch if step < 0 else box[2]
                slot = page.gray[int(box[1]):int(box[3]), int(max(0, left)):int(left + pitch)]
                if slot.size == 0 or float((slot < tb.INK_THRESHOLD).mean()) < 0.4:
                    break
                box = (left, box[1], box[2], box[3]) if step < 0 else (box[0], box[1], left + pitch, box[3])
    return box


def _sign_box(box: tuple, block_text: str, guess: tuple | None, page: _Page) -> tuple:
    """Replace a box that holds hardly any lettering by the line of small glyphs found near Gemini's box."""
    if guess is None:
        return box
    gw, gh = guess[2] - guess[0], guess[3] - guess[1]
    length = tb._text_len(block_text)
    if _PLACE_SIGN.search(block_text) and gw > gh:  # lettering on a building: boxes tend to take the building
        found = _sign_in_region(guess, block_text, page)
        if found:
            return found
    if gw < 2.2 * gh or gh > 2.5 * page.ch or length < 6 or _sign_glyphs(box, gh, page) >= max(4, 0.5 * length):
        return box
    return _find_sign_line(guess, block_text, page) or box


def _find_sign_line(guess: tuple, text: str, page: _Page) -> tuple | None:
    """Small tilted lettering on a drawn sign, which the model places a line or so off: look around its box
    for a run of small dark glyphs of about the same width."""
    np, cv2 = tb.np, tb.cv2
    gw, gh = guess[2] - guess[0], guess[3] - guess[1]
    H, W = page.gray.shape
    x1, x2 = int(max(0, guess[0] - 0.6 * gw)), int(min(W, guess[2] + 0.3 * gw))
    y1, y2 = int(max(0, guess[1] - 2.5 * gh)), int(min(H, guess[3] + 1.5 * gh))
    crop = (page.gray[y1:y2, x1:x2] < 110).astype(np.uint8)
    if crop.size == 0:
        return None
    n, labels, stats, _ = cv2.connectedComponentsWithStats(crop, connectivity=8)
    small = np.zeros(n, dtype=bool)
    for i in range(1, n):
        w, h, a = int(stats[i][2]), int(stats[i][3]), int(stats[i][4])
        small[i] = 0.2 * gh <= h <= 0.9 * gh and w <= 1.2 * gh and a >= 12 and a >= 0.2 * w * h
    mask = small[labels].astype(np.uint8)
    join = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, int(0.9 * gh)), 3)))
    m, runs, _, _ = cv2.connectedComponentsWithStats(join, connectivity=8)
    best = None
    for r in range(1, m):
        ys, xs = np.nonzero((runs == r) & (mask == 1))
        if xs.size == 0:
            continue
        box = (x1 + xs.min(), y1 + ys.min(), x1 + xs.max() + 1, y1 + ys.max() + 1)
        glyphs = len(np.unique(labels[ys, xs]))
        width = box[2] - box[0]
        if glyphs < max(4, 0.5 * tb._text_len(text)) or not 0.55 * gw <= width <= 1.6 * gw or box[3] - box[1] > 0.6 * width:
            continue
        score = glyphs - abs((box[1] + box[3]) - (guess[1] + guess[3])) / (2.0 * gh) - abs(width - gw) / gw * 5
        if best is None or score > best[0]:
            best = (score, tuple(float(v) for v in box))
    return best[1] if best else None


_ENDS_WITH_BANG = re.compile(r"[！!？?]\s*$")
_HAS_DOTS = re.compile(r"…|‥|\.\.|・・")


def _absorb_bang(box: tuple, text: str, page: _Page) -> tuple:
    """A separate ！ under a column: its stroke is too thin to count as a character."""
    w, h = box[2] - box[0], box[3] - box[1]
    if not _ENDS_WITH_BANG.search(text) or h < 2.8 * w:  # single columns only
        return box
    ch = page.ch
    x, y, cw, chh, a = (page.stats[:, k] for k in range(5))
    reach = max(ch, 0.8 * w)
    ok = (x >= box[0] - 2) & (x + cw <= box[2] + 2) & (y >= box[3] - 3) & (y - box[3] <= 0.9 * reach) \
        & (chh <= 2.2 * reach) & (cw <= 0.8 * reach) & (a >= 12) & (a >= 0.35 * cw * chh)
    ok[0] = False
    ids = tb.np.nonzero(ok)[0]
    if ids.size == 0 or ids.size > 8:
        return box
    return (box[0], box[1], box[2], max(float(y[i] + chh[i]) for i in ids))


def _bare_dot_line(guess: tuple, page: _Page) -> list:
    """Six or more equal round points in one vertical line inside the box, whatever stands beside them."""
    ch = page.ch
    dots = []
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        w, h = c[2] - c[0], c[3] - c[1]
        if 0.3 * ch <= min(w, h) and max(w, h) <= 1.2 * ch and max(w, h) <= 1.4 * min(w, h) \
                and page.stats[i][4] >= 0.6 * w * h and tb._inter(c, guess) >= 0.9 * _area(c):
            dots.append(c)
    for first in dots:
        size = first[2] - first[0]
        line = [d for d in dots if abs((d[0] + d[2]) - (first[0] + first[2])) <= size and 0.75 * size <= d[2] - d[0] <= 1.33 * size]
        line.sort(key=lambda d: d[1])
        runs = [[line[0]]]
        for d in line[1:]:  # the point of a closing ？ further down is not part of the pause
            if d[1] - runs[-1][-1][3] > 2.0 * size:
                runs.append([d])
            else:
                runs[-1].append(d)
        longest = max(runs, key=len)
        if len(longest) >= 6:
            return [_union_all(longest)]
    return []


def _lined_up_below(dots: tuple, page: _Page) -> tuple:
    """The dotted line and the letters standing directly under it, one after the other."""
    ch, cx, box = page.ch, (dots[0] + dots[2]) / 2, dots
    comps = [
        c for i, c in ((i, tb._comp_rect(page.stats, i)) for i in range(1, len(page.stats)))
        if page.stats[i][4] >= max(12, 0.25 * _area(c)) and abs((c[0] + c[2]) / 2 - cx) <= 0.7 * ch and c[1] >= dots[3] - 0.3 * ch
        and c[2] - c[0] <= 2.2 * ch and c[3] - c[1] <= 2.5 * ch and max(c[2] - c[0], c[3] - c[1]) >= 0.3 * ch
    ]
    for c in sorted(comps, key=lambda r: r[1]):
        if c[1] - box[3] <= 0.8 * ch:
            box = tb._union(box, c)
    return box


def _halo_lettering(guess: tuple, page: _Page) -> tuple | None:
    """Lettering printed over busy artwork keeps a white outline: collect the ink pieces ringed by white
    around the model's box, and keep the columns made of several of them."""
    cv2, np, ch = tb.cv2, tb.np, page.ch
    H, W = page.gray.shape
    x1, y1 = max(0, int(guess[0] - 2.5 * ch)), max(0, int(guess[1] - ch))
    x2, y2 = min(W, int(guess[2] + 3.0 * ch)), min(H, int(guess[3] + 1.5 * ch))
    count, labels, stats, _ = cv2.connectedComponentsWithStats((page.gray[y1:y2, x1:x2] < tb.INK_THRESHOLD).astype(np.uint8), connectivity=8)
    small = [i for i in range(1, count) if max(stats[i][2], stats[i][3]) <= 1.7 * ch]
    lettering = np.isin(labels, small)
    grey = page.gray[y1:y2, x1:x2] < 200
    pieces = []
    for i in small:
        x, y, w, h, a = (int(v) for v in stats[i])
        if max(w, h) < 5 or a < 10 or x < 4 or y < 4 or x + w > x2 - x1 - 4 or y + h > y2 - y1 - 4:
            continue
        window = (slice(y - 4, y + h + 4), slice(x - 4, x + w + 4))
        own = (labels[window] == i).astype(np.uint8)
        ring = (cv2.dilate(own, np.ones((7, 7), np.uint8)) == 1) & (cv2.dilate(own, np.ones((3, 3), np.uint8)) == 0)
        if ring.sum() and (grey[window] & ring & ~lettering[window]).sum() <= 0.08 * ring.sum():
            pieces.append((x1 + x, y1 + y, x1 + x + w, y1 + y + h))
    columns: list = []
    for p in sorted(pieces, key=lambda r: r[0]):
        if columns and p[0] <= columns[-1][0][2] + 0.4 * ch:
            columns[-1] = (tb._union(columns[-1][0], p), columns[-1][1] + 1)
        else:
            columns.append((p, 1))
    kept = [box for box, pieces_in in columns if pieces_in >= 4 and tb._inter(box, guess) > 0]
    return _union_all(kept) if kept else None


def _dots_in_box(box: tuple, text: str, guess: tuple | None, page: _Page) -> tuple:
    """Dotted lines of this block that lie inside Gemini's box in line with ours. A block that is mostly
    dots (…………え？) whose marks swallowed artwork is rebuilt from the dots and the letters under them."""
    if guess is None or not _HAS_DOTS.search(text):
        return box
    chains = [page.rects[i] for i in page.chains if tb._inter(page.rects[i], guess) >= 0.8 * _area(page.rects[i])]
    if not chains:  # shouted pauses are drawn with dots larger than ordinary characters' dots
        chains = [c[:4] for c in _wide_dot_chains(page) if tb._inter(c[:4], guess) >= 0.8 * _area(c[:4])]
    letters = len(re.sub(r"[…‥・.\s]", "", text))
    if chains and 1 <= letters <= 3 and _LEADING_DOTS.search(text):
        dots = max(chains, key=lambda r: r[3] - r[1])
        under = _lined_up_below(dots, page)
        if under != dots and dots[3] - dots[1] >= 2.0 * page.ch and box[2] - box[0] > 2.0 * (under[2] - under[0]):
            return under
    if not chains and letters <= 3:
        chains = _bare_dot_line((guess[0], guess[1] - 3 * page.ch, guess[2], guess[3] + 3 * page.ch), page)
    if not chains:
        return box
    longest = max(chains, key=lambda r: r[3] - r[1])
    if letters <= 3 and longest[3] - longest[1] >= 5 * page.ch and box[2] - box[0] > 4 * page.ch:
        cx = (longest[0] + longest[2]) / 2
        under = [
            c for c in (tb._comp_rect(page.stats, i) for i in range(1, len(page.stats)))
            if abs((c[0] + c[2]) / 2 - cx) <= 2.0 * page.ch and 0 <= c[1] - longest[3] <= 7 * page.ch
            and c[2] - c[0] <= 4 * page.ch and 0.5 * page.ch <= c[3] - c[1] <= 4 * page.ch and tb._inter(c, guess) > 0
        ]
        return _union_all([longest] + under)
    aligned = [r for r in chains if tb._overlap_ratio(r[0], r[2], box[0], box[2]) >= 0.8 and tb._rect_gap(r, box) <= 2.0 * page.ch]
    return _union_all([box] + aligned)


def _fit_to_guess(box: tuple, block: "_Block", page: _Page) -> tuple:
    """Where Gemini's own box is the better witness: wide horizontal lettering the detector sees only in
    part, and handwriting whose ink cluster ran on into the artwork."""
    guess = block.guess
    if guess is None:
        return box
    gw, gh = guess[2] - guess[0], guess[3] - guess[1]
    upright = sum(1 for r in block.rects if r[3] - r[1] >= 1.5 * (r[2] - r[0]))
    stretched = upright >= 2 and _area(guess) > 3.0 * _area(box)  # a model box run across several panels
    if gw > 2.0 * gh and not stretched and tb._inter(box, guess) >= 0.7 * _area(box):
        return tb._union(box, guess)
    clumps = all(r[3] - r[1] < 2.0 * (r[2] - r[0]) for r in block.rects)
    if clumps and tb._inter(box, guess) >= 0.75 * _area(guess):
        reach = page.ch
        if guess[1] - box[1] > 2.5 * reach:  # the cluster climbs far above the lettering
            box = (box[0], guess[1] - 0.25 * reach, box[2], box[3])
    return box


def _touching_ink(box: tuple, text: str, guess: tuple, page: _Page) -> tuple:
    """When the marks are too small for the text (handwriting broken into pieces), grow the box over
    character-sized ink that touches it inside Gemini's box."""
    if _area(box) >= (0.75 * page.ch) ** 2 * max(1, tb._text_len(text)):
        return box
    candidates = []
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        long_side, short_side = max(c[2] - c[0], c[3] - c[1]), max(1, min(c[2] - c[0], c[3] - c[1]))
        if 0.15 * page.ch <= long_side <= 1.5 * page.ch and long_side <= 4 * short_side and tb._inter(c, guess) >= 0.6 * _area(c):
            candidates.append(c)
    grew = True
    while grew:
        grew = False
        for c in candidates:
            merged = tb._union(box, c)
            if merged != box and tb._rect_gap(box, c) <= 0.4 * page.ch:
                box, grew = merged, True
    return box


# ---------------------------------------------------------------------------
# Dotted lines, forgotten columns, separate groups
# ---------------------------------------------------------------------------
_DOTS_ONLY = re.compile(r"^[\s.…‥・･。．]+$")
_SPOKEN = re.compile(r"[ぁ-ん].*[。！？!?…]\s*$")  # reads like something said, not a label on an object
_SENTENCE_CLOSE = re.compile(r"(…|‥|\.\.|[。！？!?])\s*$")
_ANY_DOTS = re.compile(r"…|‥|\.\.|・・")
_LEADING_DOTS = re.compile(r"^\s*(…|‥|\.\.|・・)")
_TRAILING_DOTS = re.compile(r"(…|‥|\.\.|・・)[!?！？。」』\s]*$")
_LATIN_PREFIX = re.compile(r"^[A-Z]{2,5}\s*(?=[ぁ-んァ-ヶ一-龯])")
_SCRIBBLE = re.compile(r"^[うっッつツぅ]{2,4}$")  # unpunctuated っつう read off drawn motion marks
_LONE_KANA = re.compile(r"^[ぁ-んァ-ヶ]$")  # a single kana without punctuation is part of a drawn sound
_DIGITS_ONLY = re.compile(r"^[0-9０-９\s]+$")
_LONE_SMALL_KANA = re.compile(r"^[っッ][っッつツうぅ]{0,2}[!！?？…]*$")  # a gasp mark drawn into the art, not dialogue


@dataclass
class _Block:
    """One utterance on its way to becoming an OCR item."""

    text: str
    guess: tuple | None
    rects: list                              # candidate columns (pixel rects)
    columns: list                            # [(text, [rect indices])] as the model listed them
    box_2d: list[int] | None = None          # set when the box is already final
    keep_guess: bool = False                 # the guess covers text the marks cannot
    ruby: list[tuple[str, str]] = field(default_factory=list)


def _near(a: tuple, b: tuple, reach: float) -> bool:
    return tb._rect_gap(a, b) <= reach


def _dot_columns(selected: list[int], guess: tuple | None, page: _Page, used: set[int]) -> list[int]:
    """Dotted-line candidates belonging to a block that is nothing but dots, rightmost first."""
    areas = [page.rects[i] for i in selected] + ([guess] if guess is not None else [])
    if not areas:
        return []
    zone = _union_all(areas)
    found = [i for i in page.chains if i not in used and (i in selected or _near(page.rects[i], zone, page.ch))]
    return sorted(found, key=lambda i: -page.rects[i][0])


def _side_dots(selected: list[int], text: str, page: _Page, claimed: set[int]) -> list[int]:
    """A '……' column standing beside a sentence that starts (right side) or ends (left side) with dots."""
    box = _union_all([page.rects[i] for i in selected])
    extra = []
    for i in page.chains:
        if i in claimed or i in selected:
            continue
        r = page.rects[i]
        if tb._overlap_ratio(r[1], r[3], box[1], box[3]) < 0.5:
            continue
        right_gap, left_gap = r[0] - box[2], box[0] - r[2]
        if (_LEADING_DOTS.search(text) and 0 <= right_gap <= 1.8 * page.ch) or (
            _TRAILING_DOTS.search(text) and 0 <= left_gap <= 1.8 * page.ch
        ):
            extra.append(i)
    return extra


def _char_capacity(rects: list) -> float:
    """Characters the columns can hold: length of each column in units of its own width."""
    return sum(max(r[2] - r[0], r[3] - r[1]) / max(1.0, min(r[2] - r[0], r[3] - r[1])) for r in rects)


def _forgotten_columns(selected: list[int], text: str, page: _Page, claimed: set[int]) -> list[int]:
    """The model sometimes names only some columns of a block: while the text is clearly longer than the
    named columns can hold, take the neighbouring vertical column nobody claimed."""
    chosen = list(selected)
    need = tb._text_len(text)
    while _char_capacity([page.rects[i] for i in chosen]) < 0.8 * need:
        box = _union_all([page.rects[i] for i in chosen])
        width = sorted(page.rects[i][2] - page.rects[i][0] for i in chosen)[len(chosen) // 2]
        near = []
        for i, r in enumerate(page.rects):
            if i in chosen or i in claimed or r[3] - r[1] < 2 * (r[2] - r[0]):
                continue
            gap = max(r[0] - box[2], box[0] - r[2], 0.0)
            level = i in page.glued and any(abs(r[1] - page.rects[j][1]) <= page.ch for j in chosen if j not in page.chains)
            flush = any(abs(r[1] - page.rects[j][1]) <= 0.5 * page.ch for j in chosen if j not in page.chains)
            narrowest = (0.5 if flush else 0.6) * width
            if gap <= 1.0 * page.ch and (level or narrowest <= r[2] - r[0] <= 1.6 * width) and tb._overlap_ratio(r[1], r[3], box[1], box[3]) >= 0.6:
                near.append((gap, i))
        if not near:
            break
        chosen.append(min(near)[1])
    return chosen[len(selected):]


def _covered_columns(selected: list[int], guess: tuple | None, page: _Page, claimed: set[int]) -> list[int]:
    """Unnamed vertical columns lying inside Gemini's box next to the named ones."""
    if guess is None or not selected:
        return []
    body = _union_all([page.rects[i] for i in selected])
    widths = sorted(page.rects[i][2] - page.rects[i][0] for i in selected)
    usual = widths[len(widths) // 2]
    found = []
    for i, r in enumerate(page.rects):
        w, h = r[2] - r[0], r[3] - r[1]
        if i in claimed or i in selected or i in page.chains or h < 2 * w or not 0.65 * usual <= w <= 1.5 * usual:
            continue
        if tb._inter(r, guess) >= 0.7 * _area(r) and tb._overlap_ratio(r[1], r[3], body[1], body[3]) >= 0.6 \
                and max(r[0] - body[2], body[0] - r[2]) <= 1.5 * page.ch:
            found.append(i)
    return found


def _ink_extent(area: tuple, page: _Page) -> tuple:
    """Bounding box of character-sized ink inside area (the area itself when there is none)."""
    found = []
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        cx, cy = (c[0] + c[2]) / 2, (c[1] + c[3]) / 2
        if area[0] <= cx <= area[2] and area[1] <= cy <= area[3] and max(c[2] - c[0], c[3] - c[1]) <= 2.2 * page.ch and page.stats[i][4] >= 12:
            found.append(c)
    return _union_all(found) if found else area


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


def _ink_columns(block: _Block, page: _Page) -> list[tuple]:
    """Every physical column of a block's candidates (dotted lines aside), rightmost first. Pieces of one
    column stacked above each other are joined, and a narrow furigana strip joins the column it glosses."""
    chains = {page.rects[i] for i in page.chains}
    found = [
        col for r in block.rects if r not in chains
        for col in ([r] if r[2] - r[0] >= 1.8 * page.ch and _holds_big_glyphs(r, page) else _physical_columns(r, page))
    ]
    found.sort(key=lambda r: -(r[0] + r[2]))
    stacked: list = []
    for col in found:
        for k, other in enumerate(stacked):
            narrow = min(col[2] - col[0], other[2] - other[0])
            if min(col[2], other[2]) - max(col[0], other[0]) >= 0.5 * narrow:
                stacked[k] = tb._union(other, col)
                break
        else:
            stacked.append(col)
    if len(stacked) < 2:
        return stacked
    widths = sorted(c[2] - c[0] for c in stacked)
    usual = widths[len(widths) // 2]
    result: list = []
    for col in sorted(stacked, key=lambda r: -(r[0] + r[2])):
        if result and col[2] - col[0] < 0.55 * usual and result[-1][0] - col[2] < 0.4 * page.ch:
            result[-1] = tb._union(result[-1], col)  # furigana left of the previous column's base text
        elif result and result[-1][2] - result[-1][0] < 0.55 * usual and col[0] < result[-1][0] and result[-1][0] - col[2] < 0.4 * page.ch:
            result[-1] = tb._union(result[-1], col)  # the previous strip was this column's furigana
        else:
            result.append(col)
    return result


def _split_by_length(block: _Block, page: _Page) -> list[tuple[str, list]]:
    """When the model's columns do not pair one to one with the ink: group the ink columns by distance,
    then cut the text at the model's column boundary that best matches each group's share of ink length."""
    texts = [text for text, _ in block.columns]
    boxes = _ink_columns(block, page)
    if len(texts) < 2 or len(boxes) < 2 or any(not text for text in texts):
        return []
    if any(box[2] - box[0] > 1.8 * (box[3] - box[1]) for box in boxes):
        return []
    groups = layout.split_columns([("..", box) for box in boxes], page.ch)
    if len(groups) < 2:
        return []
    ends = []
    for text in texts:
        ends.append((ends[-1] if ends else 0) + len(re.sub(r"\s+", "", text)))
    total_ink = sum(box[3] - box[1] for box in boxes)
    cuts, done = [0], 0.0
    for group in groups[:-1]:
        done += sum(boxes[k][3] - boxes[k][1] for k in group)
        wanted = done / total_ink * ends[-1]
        best = min(range(len(texts) - 1), key=lambda i: abs(ends[i] - wanted))
        if abs(ends[best] - wanted) > max(2.5, 0.1 * ends[-1]) or best + 1 <= cuts[-1]:
            return []
        cuts.append(best + 1)
    cuts.append(len(texts))
    parts = [(_join_wrapped(texts[a:b]), [boxes[k] for k in group]) for a, b, group in zip(cuts[:-1], cuts[1:], groups)]
    if any(_char_capacity(rects) < 0.5 * tb._text_len(text) for text, rects in parts):
        return []  # a part whose ink cannot hold its text: geometry unreliable
    return parts


def _column_boxes(block: _Block, page: _Page) -> list[tuple[str, tuple, list]]:
    """[(text, box, rects)] for every column of a block, rightmost first, or [] when the geometry cannot
    be trusted. When the ink shows exactly as many columns as the model read, they are paired in order;
    otherwise the model's own mark assignment is used."""
    texts = [text for text, _ in block.columns]
    if len(texts) < 2 or any(not text for text in texts):
        return []
    chains = {page.rects[i] for i in page.chains}
    found = _ink_columns(block, page)
    if len(found) != len(texts):
        found += [r for r in block.rects if r in chains and all(tb._overlap_ratio(r[0], r[2], f[0], f[2]) < 0.5 for f in found)]
    if len(found) == len(texts):
        found.sort(key=lambda r: -(r[0] + r[2]))
        result = [(text, box, [box]) for text, box in zip(texts, found)]
    else:
        result = []
        seen: set[int] = set()
        for text, marks in block.columns:
            marks = [i for i in marks if page.rects[i] in block.rects]
            if not marks or seen.intersection(marks):
                return []
            seen.update(marks)
            rects = [page.rects[i] for i in marks]
            result.append((text, _union_all(rects), rects))
    if sum(_char_capacity(rects) < 0.5 * tb._text_len(text) for text, _, rects in result) > len(result) // 4:
        return []  # columns that cannot hold their text: geometry unreliable
    return result


def _with_loose_dots(block: _Block, parts: list[tuple[str, list]], page: _Page) -> list[_Block]:
    """Blocks for the parts of a split utterance; dotted lines go to the part they stand next to."""
    chains = {page.rects[i] for i in page.chains}
    owned = [r for _, rects in parts for r in rects]
    for loose in (r for r in block.rects if r not in owned):
        if loose not in chains and any(tb._inter(loose, o) >= 0.5 * min(_area(loose), _area(o)) for o in owned):
            continue
        nearest = min(range(len(parts)), key=lambda n: tb._rect_gap(loose, _union_all(parts[n][1])))
        if loose in chains or tb._rect_gap(loose, _union_all(parts[nearest][1])) <= 3.0 * page.ch:
            parts[nearest][1].append(loose)
    remaining = list(block.ruby)
    out: list[_Block] = []
    for text, rects in parts:
        part_ruby: list[tuple[str, str]] = []
        for pair in list(remaining):
            if pair[0] in text:
                part_ruby.append(pair)
                remaining.remove(pair)
        out.append(_Block(text, None, rects, [], ruby=part_ruby))
    return out


def _iou(a: tuple, b: tuple) -> float:
    inter = tb._inter(a, b)
    return inter / max(1.0, _area(a) + _area(b) - inter)


def _blackness(rect: tuple, page: _Page) -> float:
    """Share of truly black pixels: printed characters have plenty, the grey streaks of a burst almost none."""
    crop = page.gray[int(rect[1]):int(rect[3]), int(rect[0]):int(rect[2])]
    return float((crop < 100).mean()) if crop.size else 0.0


def _keep_marks(selected: list[int], text: str, guess: tuple | None, page: _Page, columns: list) -> list[int]:
    """Decide which named marks belong to the block. The numbers the model names are far more reliable than
    its own box, which is often shifted or covers only part of the block, so a text-like mark is never
    dropped merely for lying outside that box. Only art is removed: slivers, burst spikes, and marks that
    stand apart from the rest."""
    ch, rects = page.ch, page.rects
    ink = [i for i in selected if i not in page.chains]
    if not ink:
        return selected
    if len(ink) > 1 and tb._text_len(text) <= 8:  # spikes of a burst bubble: huge next to what the text needs
        usual = max(1, tb._text_len(text)) * ch ** 2
        art = [
            i for i in ink if _area(rects[i]) > 3.5 * usual and (
                guess is None or (_iou(rects[i], guess) < 0.65 and not (
                    not _ANY_DOTS.search(text)  # a pause inside a burst: there the big shapes are its spikes
                    and tb._inter(rects[i], guess) >= 0.85 * _area(rects[i]) and _area(rects[i]) <= 0.7 * _area(guess)))
            )
        ]
        art = [i for i in art if _blackness(rects[i], page) < SPIKE_BLACKNESS]  # large lettering is solid black
        if art and len(art) < len(ink):
            ink = [i for i in ink if i not in art]
            dotted = [
                rects[i] for i in page.chains
                if i in selected or (guess is not None and tb._inter(rects[i], guess) >= 0.8 * _area(rects[i]))
            ]
            if dotted:  # inside a burst, letters line up with the dotted pause; other strokes are spikes
                lined = [i for i in ink if any(max(rects[i][0] - d[2], d[0] - rects[i][2]) <= ch for d in dotted)]
                ink = lined or ink

    def inside(i: int, share: float) -> bool:
        return guess is not None and tb._inter(rects[i], guess) >= share * _area(rects[i])

    width = lambda i: rects[i][2] - rects[i][0]
    height = lambda i: rects[i][3] - rects[i][1]
    solid = [i for i in ink if height(i) >= 0.55 * ch and width(i) >= 0.35 * ch]
    if solid:
        main = max(solid, key=lambda i: _area(rects[i]))
        if height(main) >= 1.3 * width(main):  # vertical writing: flat strokes are speed lines
            solid = [
                i for i in solid
                if width(i) <= 1.4 * height(i) or (height(i) >= 1.4 * ch and width(i) <= 2.2 * height(i)) or inside(i, 0.7)
            ]
    small = [i for i in ink if i not in solid and inside(i, 0.5)]
    if guess is None:
        kept = set(solid + small)
    else:
        zone = (guess[0] - 0.5 * ch, guess[1] - 0.5 * ch, guess[2] + 0.5 * ch, guess[3] + 0.5 * ch)
        anchors = [i for i in solid if tb._inter(rects[i], zone) > 0] \
            or [i for i in solid if tb._rect_gap(rects[i], guess) <= 1.5 * ch]
        if not anchors:
            roomy = _area(guess) >= 0.5 * tb._text_len(text) * ch ** 2  # a box that could really hold the text
            if tb._text_len(text) <= 4 or (len(solid) <= 1 and roomy):  # entirely wrong numbers
                return [i for i in selected if i in page.chains or i in small]
            anchors = solid
        kept = set(anchors)
        usual = sorted(width(i) for i in anchors)[(len(anchors) - 1) // 2]

        def neighbours(i: int, j: int) -> bool:
            a, b = rects[i], rects[j]
            gap_x = max(a[0] - b[2], b[0] - a[2], 0.0)
            gap_y = max(a[1] - b[3], b[1] - a[3], 0.0)
            reach = max(2.0 * ch, 1.2 * min(max(width(i), width(j)), 3.0 * ch))
            beside = tb._overlap_ratio(a[1], a[3], b[1], b[3]) >= 0.25 and gap_x <= reach
            stacked = tb._overlap_ratio(a[0], a[2], b[0], b[2]) >= 0.5 and gap_y <= max(1.5 * ch, 0.9 * min(max(width(i), width(j)), 3.0 * ch))
            return beside or stacked

        grew = True
        while grew:
            grew = False
            for i in solid:
                if i not in kept and any(
                    neighbours(i, j) and (
                        width(i) >= 0.55 * usual or tb._rect_gap(rects[i], rects[j]) <= 0.4 * ch
                        or (  # a closing 。 under its column, narrow as punctuation is
                            rects[j][0] <= (rects[i][0] + rects[i][2]) / 2 <= rects[j][2] + 0.5 * ch
                            and width(i) <= width(j) and 0 <= rects[i][1] - rects[j][3] <= ch
                        )
                    )
                    for j in kept
                ):
                    kept.add(i)
                    grew = True
        for column_text, marks in columns:  # a column of its own set a little apart (あら)
            own = [i for i in marks if i in solid]
            dots = [i for i in marks if i in page.chains and i not in own]
            if own and not kept.intersection(own) and _char_capacity([rects[i] for i in own + dots]) < 0.65 * tb._text_len(column_text):
                own += [
                    j for j in solid if j not in kept and j not in own and not inside(j, 0.01)
                    and any(tb._rect_gap(rects[j], rects[i]) <= 1.6 * ch and tb._overlap_ratio(rects[j][1], rects[j][3], rects[i][1], rects[i][3]) >= 0.5 for i in own)
                ]
            if own and not kept.intersection(own) and _char_capacity([rects[i] for i in own + dots]) >= 0.65 * tb._text_len(column_text) \
                    and min(tb._rect_gap(rects[i], rects[j]) for i in own for j in kept) <= 4.0 * ch:
                kept.update(own)
        for _, marks in columns:  # one column given several marks: its furigana strip stands in for missed kanji
            for i in marks:
                if i in solid and i not in kept and any(
                        j in kept and tb._rect_gap(rects[i], rects[j]) <= 3.0 * ch
                        and tb._overlap_ratio(rects[i][1], rects[i][3], rects[j][1], rects[j][3]) >= 0.5 for j in marks):
                    kept.add(i)
        kept.update(small)
    return [i for i in selected if i in page.chains or i in kept]


def _drop_outliers(selected: list[int], text: str, guess: tuple | None, page: _Page, columns: list) -> list[int]:
    """A named mark that does not even touch the model's box is a wrong number when it is a dotted line
    for a text without dots, or when the other marks already fill the box and it starts at another height
    without the model giving it a column of its own."""
    if guess is None:
        return selected
    inside = [i for i in selected if tb._inter(page.rects[i], guess) > 0]
    if not inside or len(inside) == len(selected):
        return selected
    union = _union_all([page.rects[i] for i in inside])
    filled = tb._inter(union, guess) >= 0.85 * _area(guess) and tb._capacity(union, page.ch) >= tb._text_len(text)
    held = [i for i in inside if i not in page.chains]
    agreed = (  # the model's box and the marks inside it match, and those marks can carry the whole text
        _iou(union, guess) >= 0.7 and _area(guess) >= tb._text_len(text) * (1.1 * page.ch) ** 2
        and (any(page.rects[i][2] - page.rects[i][0] >= 2.5 * page.ch and sum(1 for _, marks in columns if i in marks) >= 2 for i in held)
             or _char_capacity([page.rects[i] for i in held]) >= 0.65 * tb._text_len(text))
    )

    def wrong(i: int) -> bool:
        if i in inside:
            return False
        r = page.rects[i]
        if i in page.chains and not _ANY_DOTS.search(text):  # kept when it is the "……" column beside the first
            return not (abs(r[1] - union[1]) <= 1.5 * page.ch and tb._rect_gap(r, union) <= 2.5 * page.ch)
        if any(  # the rest of a column the model's box stops short of: directly under a good mark
            tb._overlap_ratio(r[0], r[2], page.rects[j][0], page.rects[j][2]) >= 0.6
            and -0.5 * page.ch <= r[1] - page.rects[j][3] <= max(1.2 * page.ch, 0.9 * (page.rects[j][2] - page.rects[j][0]))
            for j in inside
        ):
            return False
        aside = max(guess[0] - r[2], r[0] - guess[2])  # a column of a block stands beside it or above/below it,
        beyond = max(guess[1] - r[3], r[1] - guess[3])  # never clear off a corner
        if aside >= page.ch and beyond >= page.ch:
            return True
        shared = any(i in marks and set(marks) & set(inside) for _, marks in columns)  # one column with a good mark
        if agreed and not shared and tb._rect_gap(r, guess) >= 1.2 * page.ch:
            return True
        near = lambda j: tb._rect_gap(page.rects[j], guess) <= page.ch
        if tb._rect_gap(r, guess) > 2.5 * page.ch and any(i in marks and any(near(j) for j in marks) for _, marks in columns):
            if not any(  # unless it continues a column the model placed wholly elsewhere
                tb._rect_gap(r, page.rects[j]) <= 1.6 * page.ch
                for _, marks in columns if i not in marks and not any(near(m) for m in marks) for j in marks
            ):
                return True
        apart = [j for _, marks in columns if not any(near(m) for m in marks) for j in marks]
        own_column = i in apart or any(tb._rect_gap(r, page.rects[j]) <= 1.6 * page.ch for j in apart)
        if own_column:
            return False
        if tb._rect_gap(r, guess) > 3.5 * page.ch:
            return True
        beside = tb._text_len(text) <= 4 and tb._overlap_ratio(r[1], r[3], union[1], union[3]) >= 0.5
        if beside and tb._capacity(union, page.ch) >= 2 * tb._text_len(text):
            return True
        return filled and abs(r[1] - union[1]) > 2.0 * page.ch

    return [i for i in selected if not wrong(i)]


def _drop_below_closing_dots(selected: list[int], columns: list, page: _Page) -> list[int]:
    """Nothing can be written under the dots that end a column: a large mark named there is artwork."""
    below: set[int] = set()
    for text, marks in columns:
        chains = [page.rects[i] for i in marks if i in page.chains]
        if not chains or not _ENDS_WITH_DOTS.search(text):
            continue
        end = max(chains, key=lambda r: r[3])
        below.update(
            i for i in marks if i not in page.chains and page.rects[i][1] >= end[3]
            and page.rects[i][2] - page.rects[i][0] >= 2.0 * page.ch
        )
    return [i for i in selected if i not in below]


def _dots_read_off_art(selected: list[int], guess: tuple | None, page: _Page) -> bool:
    """An item that is nothing but dots, with no dotted line anywhere in its box and only wide marks."""
    if guess is None or not selected or any(i in page.chains for i in selected):
        return False
    if not any(page.rects[i][2] - page.rects[i][0] > 1.2 * page.ch for i in selected):
        return False
    return not any(tb._inter(d[:4], guess) >= 0.8 * _area(d[:4]) for d in _wide_dot_chains(page))


def _follow_dot_tail(box: tuple, text: str, page: _Page) -> tuple:
    """Dots over artwork are not recognised as a dotted line: when three of them run past the end of the
    box at a regular step, follow that step to the last one."""
    directions = ([1] if _TRAILING_DOTS.search(text) else []) + ([-1] if _LEADING_DOTS.search(text) else [])
    if not directions:
        return box
    ch, np = page.ch, tb.np
    x, y, w, h, a = (page.stats[:, k] for k in range(5))
    round_dot = (
        (np.minimum(w, h) >= 3) & (np.maximum(w, h) <= 0.6 * ch)
        & (np.maximum(w, h) <= 1.5 * np.minimum(w, h)) & (a >= 0.55 * w * h)
    )
    round_dot[0] = False
    ids = np.nonzero(round_dot)[0]
    cx, cy, size = x[ids] + w[ids] / 2.0, y[ids] + h[ids] / 2.0, (w[ids] + h[ids]) / 2.0

    for sign in directions:
        def step_from(k: int, pitch: float | None) -> int | None:
            dy = (cy - cy[k]) * sign
            near = (
                (abs(cx - cx[k]) <= 0.4 * size[k]) & (dy >= 1.2 * size[k]) & (dy <= 3.0 * size[k])
                & (size >= 0.75 * size[k]) & (size <= 1.33 * size[k])
            )
            if pitch is not None:
                near &= abs(dy - pitch) <= 0.2 * pitch
            found = np.nonzero(near)[0]
            return int(found[np.argmin(dy[found])]) if len(found) else None

        edge = box[3] if sign > 0 else box[1]
        for first in np.nonzero((cx >= box[0]) & (cx <= box[2]) & (abs(cy - edge) <= ch))[0]:
            second = step_from(first, None)
            if second is None:
                continue
            pitch = abs(cy[second] - cy[first])
            last = step_from(second, pitch)
            if last is None:
                continue  # two points prove nothing
            for _ in range(3):
                more = step_from(last, pitch)
                if more is None:
                    break
                last = more
            reach = float(cy[last] + sign * size[last] / 2.0)
            box = (box[0], box[1], box[2], max(box[3], reach)) if sign > 0 else (box[0], min(box[1], reach), box[2], box[3])
    return box


def _whole_dot_lines(box: tuple, text: str, page: _Page) -> tuple:
    """A dotted line the box cuts through is taken in whole."""
    if not _ANY_DOTS.search(text):
        return box
    for i in page.chains:
        r = page.rects[i]
        if box[0] <= (r[0] + r[2]) / 2 <= box[2] and 0.25 * _area(r) <= tb._inter(r, box) < 0.98 * _area(r):
            box = tb._union(box, r)
    return box


def _plate_row(box: tuple, text: str, page: _Page) -> tuple:
    """Names set as one character per round black plate: when a row of equal plates matches the text
    character for character, that row is the box."""
    wanted = len(re.sub(r"\s", "", text))
    if not 3 <= wanted <= 12:
        return box
    ch, (H, W) = page.ch, page.gray.shape
    span = box[2] - box[0]
    reach = max(0.7 * span, 1.3 * wanted * min(box[3] - box[1], 10 * ch))  # the box may hold only a few plates
    left, right = max(0, int(box[0] - reach)), min(W, int(box[2] + reach))
    top, bottom = max(0, int(box[1] - 2 * ch)), min(H, int(box[3] + 2 * ch))
    ink = (page.gray[top:bottom, left:right] < tb.INK_THRESHOLD).astype(tb.np.uint8)
    kernel = int(0.55 * ch) | 1  # hair and outlines touching the plates are thinner than this
    ink = tb.cv2.morphologyEx(ink, tb.cv2.MORPH_OPEN, tb.cv2.getStructuringElement(tb.cv2.MORPH_ELLIPSE, (kernel, kernel)))
    n, _, stats, _ = tb.cv2.connectedComponentsWithStats(ink, connectivity=8)
    plates = []
    for k in range(1, n):
        x, y, w, h, a = (int(v) for v in stats[k])
        if 2.5 * ch <= w <= 10 * ch and 0.72 <= w / max(1, h) <= 1.25 and 0.4 <= a / (w * h) <= 0.82                 and box[1] <= top + y + h / 2 <= box[3]:
            plates.append((left + x, top + y, left + x + w, top + y + h))
    for first in plates:
        size = first[2] - first[0]
        same = sorted(p for p in plates if abs((p[2] - p[0]) - size) <= 0.15 * size and abs(p[1] - first[1]) <= 0.15 * size)
        if len(same) != wanted or sum(1 for p in same if tb._inter(p, box) > 0) < 2:
            continue
        if all(b[0] - a[2] <= 0.8 * size for a, b in zip(same, same[1:])):
            height = sorted(p[3] - p[1] for p in same)[len(same) // 2]
            return (same[0][0], min(p[1] for p in same), same[-1][2], min(p[1] for p in same) + height)
    return box


def _trim_art_sides(box: tuple, block: "_Block", page: _Page) -> tuple:
    """A single wide candidate may have swallowed thin artwork beside its columns: pull a side in when
    that strip holds nothing shaped like lettering."""
    ch = page.ch
    ink = [r for r in block.rects if all(r != page.rects[i] for i in page.chains)]
    if len(ink) != 1 or ink[0][2] - ink[0][0] < 3.0 * ch or ink[0][3] - ink[0][1] < 3.0 * ch or _is_display_block(block, page):
        return box
    rect = ink[0]
    letters, big = [], []
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        w, h, a = c[2] - c[0], c[3] - c[1], int(page.stats[i][4])
        if a < 12 or tb._inter(c, rect) < 0.9 * _area(c):
            continue
        if max(w, h) <= 2.2 * ch and a >= 0.12 * w * h:
            letters.append(c)
        elif a >= 0.25 * w * h:
            big.append(c)
    if not letters:
        return box
    extent = _union_all(letters + [page.rects[i] for i in page.chains if tb._inter(page.rects[i], rect) > 0])
    x1, y1, x2, y2 = box
    if extent[0] - x1 > ch and not any(c[0] < extent[0] - ch for c in big):
        x1 = extent[0]
    if x2 - extent[2] > ch and not any(c[2] > extent[2] + ch for c in big):
        x2 = extent[2]
    trimmed = (x1, y1, x2, y2)
    return trimmed if tb._capacity(trimmed, ch) >= tb._text_len(block.text) else box


_SCRAWLED_SYMBOLS = re.compile(r"^\s*(OX|XO|[○〇◯×ロ□]{2}|[○〇◯]×|×[○〇◯])")  # stand-in writing on drawn books
_POLITE_END = re.compile(r"(ます|ました|です|でした)[よね]?[！!。…\s]*$")
_PUNCT_END = re.compile(r"[、。？?！!]\s*$")


def _framed_label(guess: tuple | None, page: _Page) -> bool:
    """A name tag: one thin drawn outline, hardly larger than the model's box, goes all around it."""
    if guess is None:
        return False
    ch = page.ch
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        if (
            c[0] <= guess[0] + 0.6 * ch and c[1] <= guess[1] + 0.6 * ch and c[2] >= guess[2] - 0.6 * ch and c[3] >= guess[3] - 0.6 * ch
            and c[2] - c[0] <= guess[2] - guess[0] + 2.5 * ch and c[3] - c[1] <= guess[3] - guess[1] + 2.5 * ch
            and c[2] - c[0] >= 2.0 * ch and c[3] - c[1] >= 2.0 * ch and page.stats[i][4] <= 0.3 * _area(c)
            and page.stats[i][4] >= 1.6 * ((c[2] - c[0]) + (c[3] - c[1]))  # enough ink to close the outline
        ):
            return True
    return False


def _below_avatar(box: tuple, text: str, page: _Page) -> tuple:
    """A short name whose box reaches up into the round picture above it starts under the picture (a
    picture is much wider than the name; a big character of the name is not)."""
    if tb._text_len(text) > 4:
        return box
    ch, cx = page.ch, (box[0] + box[2]) / 2
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        w, h = c[2] - c[0], c[3] - c[1]
        if min(w, h) >= 4.0 * ch and 0.85 <= w / max(1, h) <= 1.18 and page.stats[i][4] >= 0.35 * w * h \
                and w >= 1.5 * (box[2] - box[0]) and abs((c[0] + c[2]) / 2 - cx) <= 0.35 * w \
                and box[1] < c[3] < (box[1] + box[3]) / 2:
            return (box[0], float(c[3]), box[2], box[3])
    return box


def _under_icon(guess: tuple | None, page: _Page) -> bool:
    """A name written under a round avatar picture."""
    if guess is None:
        return False
    ch, cx = page.ch, (guess[0] + guess[2]) / 2
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        w, h = c[2] - c[0], c[3] - c[1]
        if min(w, h) >= 4.0 * ch and 0.85 <= w / max(1, h) <= 1.18 and page.stats[i][4] >= 0.35 * w * h                 and abs((c[0] + c[2]) / 2 - cx) <= 0.35 * w and -0.5 * ch <= guess[1] - c[3] <= 1.5 * ch:
            return True
    return False


def _is_art_reading(selected: list[int], text: str, guess: tuple | None, page: _Page) -> bool:
    """Short "words" the model read off a drawing: a kana with dots on a large doodle, or a two-sign
    exclamation made of two small shapes standing side by side (eyes and mouth)."""
    if guess is None or not selected or any(i in page.chains for i in selected):
        return False
    ch, rects = page.ch, [page.rects[i] for i in selected]
    letters = len(re.sub(r"[\s…‥・.!?！？、。]", "", text))
    gw, gh = guess[2] - guess[0], guess[3] - guess[1]
    if letters == 1 and _ANY_DOTS.search(text) and max(gw, gh) <= 5.0 * ch:
        return any(r[2] - r[0] >= 3.0 * ch and r[3] - r[1] >= 3.0 * ch for r in rects)
    if letters == 1 and len(text.strip()) == 2 and len(rects) >= 2 and gw < gh:
        return all(max(r[2] - r[0], r[3] - r[1]) <= 1.6 * ch for r in rects) and all(
            tb._overlap_ratio(a[1], a[3], b[1], b[3]) >= 0.5 for a in rects for b in rects
        )
    return False


def _beside_portrait(box: tuple, text: str, page: _Page) -> tuple:
    """A short name under a round portrait icon: the box is the name alone."""
    if tb._text_len(text) > 4:
        return box
    ch = page.ch
    inside = [
        (c, int(page.stats[i][4])) for i, c in ((i, tb._comp_rect(page.stats, i)) for i in range(1, len(page.stats)))
        if tb._inter(c, box) >= 0.9 * _area(c)
    ]
    discs = [c for c, _ in inside if min(c[2] - c[0], c[3] - c[1]) >= 4.0 * ch and 0.8 <= (c[2] - c[0]) / max(1, c[3] - c[1]) <= 1.25]
    if not discs:
        return box
    letters = [
        c for c, a in inside if a >= 40 and max(c[2] - c[0], c[3] - c[1]) <= 2.5 * ch
        and not any(tb._inter(c, d) >= 0.5 * _area(c) for d in discs)
    ]
    if len(letters) < 2:
        return box
    disc = max(discs, key=_area)
    below = [c for c in letters if c[1] >= disc[3] - 0.5 * ch]
    name = _union_all(below or letters)
    under = name[1] >= disc[3] - 0.5 * ch and disc[3] - disc[1] >= 2.5 * max(c[3] - c[1] for c in letters) \
        and _area(name) >= 0.1 * _area(disc) and tb._capacity(name, ch) >= tb._text_len(text)
    return name if under else box


def _column_tail(box: tuple, text: str, guess: tuple | None, page: _Page) -> tuple:
    """Follow a vertical column below the box: a closing 、。？ or the last letters of a single column the
    detector cut short."""
    letters = len(re.sub(r"[\s…‥・.]", "", text))
    ch, w, h = page.ch, box[2] - box[0], box[3] - box[1]
    single = w <= 2.8 * ch and h >= 0.8 * w
    short = guess is not None and single and 3 <= letters <= 8 and h < 0.88 * letters * w
    mark = re.search(r"[、。？?]\s*$", text)
    if h < 0.8 * w or not (short or mark):
        return box
    comps = [
        (c, int(page.stats[i][4])) for i, c in ((i, tb._comp_rect(page.stats, i)) for i in range(1, len(page.stats)))
        if page.stats[i][4] >= 8 and box[0] <= (c[0] + c[2]) / 2 <= box[2] and c[3] > box[3] and c[1] >= box[3] - 0.8 * ch
    ]
    comps.sort(key=lambda item: item[0][1])
    bottom = box[3]
    if short:
        for c, _ in comps:
            if max(c[2] - c[0], c[3] - c[1]) <= 1.25 * w and c[1] - bottom <= 0.9 * w and c[3] <= guess[3] + 2.5 * ch:
                bottom = max(bottom, c[3])
    if mark:
        question = mark.group().strip() in "？?"
        for c, area in comps:
            cw, chh = c[2] - c[0], c[3] - c[1]
            small = max(cw, chh) <= (0.55 if question else 0.8) * ch and area >= 0.3 * cw * chh
            if small and c[1] - bottom <= (0.35 if question else 0.65) * ch and c[3] <= bottom + 1.6 * ch:
                bottom = max(bottom, c[3])
    return (box[0], box[1], box[2], bottom)


def _join_repeated(blocks: list, page: _Page) -> list:
    """The model sometimes reads the last column of a block again at the start of the next one: the two
    are one utterance, and the repeated words are written once."""
    result: list = []
    for block in blocks:
        prev = result[-1] if result else None
        if prev is not None and prev.rects and block.rects and prev.box_2d is None and block.box_2d is None:
            a, b = _union_all(prev.rects), _union_all(block.rects)
            same = next((k for k in range(min(len(prev.text), len(block.text) - 1), 2, -1) if prev.text.endswith(block.text[:k])), 0)
            if same and tb._rect_gap(a, b) <= 1.5 * page.ch and abs(a[1] - b[1]) <= page.ch:
                guess = tb._union(prev.guess, block.guess) if prev.guess and block.guess else None
                result[-1] = _Block(prev.text + block.text[same:], guess, prev.rects + block.rects, [], ruby=prev.ruby + block.ruby)
                continue
        result.append(block)
    return result


def _drop_slivers_above(selected: list[int], page: _Page) -> list[int]:
    ink = [i for i in selected if i not in page.chains]
    if len(ink) < 3:
        return selected
    bad = {
        i for i in ink if page.rects[i][2] - page.rects[i][0] < 0.75 * page.ch
        and all(page.rects[i][3] <= page.rects[j][1] for j in ink if j != i)
    }
    return [i for i in selected if i not in bad]


def _keep_named_columns(before: list[int], after: list[int], columns: list, guess: tuple | None, page: _Page) -> list[int]:
    """Safety net behind every filter: when all marks of a column the model read were thrown away although
    they lie in the model's own box, the filter took lettering for artwork (a large テ next to small ノ。)."""
    if guess is None:
        return after
    restore: set[int] = set()
    for text, marks in columns:
        named = [i for i in marks if i in before]
        if not named or not tb._text_len(text) or set(named) & set(after):
            continue
        restore.update(i for i in named if tb._inter(page.rects[i], guess) >= 0.6 * _area(page.rects[i]))
    return [i for i in before if i in after or i in restore]


def _drop_beyond_wall(selected: list[int], text: str, page: _Page) -> list[int]:
    """A short exclamation whose marks are separated by a bubble outline: the first (rightmost) column is
    the text, what lies past the outline is a sound effect drawn beside the bubble."""
    ink = [i for i in selected if i not in page.chains]
    if len(ink) != 2 or tb._text_len(text) > 4:
        return selected
    right, left = sorted(ink, key=lambda i: -page.rects[i][0])
    r, other = page.rects[right], page.rects[left]
    if r[3] - r[1] < 1.5 * (r[2] - r[0]) or r[0] - other[2] < 1.5 * page.ch or not layout.has_ink_wall(page.gray, other, r):
        return selected
    return [i for i in selected if i != left]


def _drop_above_leading_dots(selected: list[int], columns: list, page: _Page) -> list[int]:
    """Nothing is written above the dots that open a column: a mark named there is a doodle."""
    above: set[int] = set()
    for text, marks in columns:
        chains = [page.rects[i] for i in marks if i in page.chains]
        if not chains or not _LEADING_DOTS.search(text):
            continue
        first = min(chains, key=lambda r: r[1])
        above.update(i for i in marks if i not in page.chains and page.rects[i][3] <= first[1] + 0.3 * page.ch)
    return [i for i in selected if i not in above]


def _marks_in_box(text: str, guess: tuple, page: _Page, claimed: set[int]) -> list[int]:
    """The model named no usable mark: take unclaimed candidates lying inside its box, if they can hold the text."""
    ch = page.ch
    zone = (guess[0] - 0.4 * ch, guess[1] - 0.4 * ch, guess[2] + 0.4 * ch, guess[3] + 0.4 * ch)
    found = [
        i for i, r in enumerate(page.rects)
        if i not in claimed and r[3] - r[1] >= 0.55 * ch and r[2] - r[0] >= 0.35 * ch
        and tb._inter(r, zone) >= 0.75 * _area(r) and _area(r) <= 1.5 * _area(guess)
    ]
    if found and _char_capacity([page.rects[i] for i in found]) >= 0.7 * tb._text_len(text):
        return found
    return []


def _swallowed_art(rects: list, guess: tuple | None, page: _Page) -> bool:
    """A mark far wider than a column that sticks out of the model's upright box has run into artwork
    (shelves, hatching): its geometry says nothing, and the model's box is the better witness."""
    if guess is None or guess[2] - guess[0] > guess[3] - guess[1]:
        return False
    ch = page.ch
    return any(
        r[2] - r[0] > 4.0 * ch and (guess[0] - r[0] > 1.5 * ch or r[2] - guess[2] > 1.5 * ch)
        and r[3] - r[1] > 4.0 * ch
        for r in rects
    )


def _missing_ellipses(selected: list[int], dotted: list[int], page: _Page) -> tuple[str, str]:
    """(text to put before, text to put after) for dotted lines standing next to a block: right of it or
    above it they are read first, otherwise last."""
    solid = [page.rects[i] for i in selected if i not in page.chains]
    if not solid:
        return "", ""
    body = _union_all(solid)
    before = after = ""
    for i in dotted:
        r = page.rects[i]
        if tb._rect_gap(r, body) > 2.5 * page.ch:
            continue
        if any(
            j != i and j not in selected and j not in page.chains
            and tb._overlap_ratio(r[0], r[2], o[0], o[2]) >= 0.5 and tb._rect_gap(r, o) <= page.ch
            for j, o in enumerate(page.rects)
        ):
            continue  # these dots end (or start) the column right above or below them
        dots = "…" * max(1, round(page.chains[i] / 3))
        if r[0] >= body[2] - 0.2 * page.ch or r[3] <= body[1] + 0.2 * page.ch:
            before += dots
        else:
            after += dots
    return before, after


def _is_latin_block(text: str) -> bool:
    """True when the block is mostly ASCII Latin letters (English multi-line dialogue)."""
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.isascii() for c in letters) >= 0.7 * len(letters)


def _is_horizontal(block: _Block) -> bool:
    """Lettering the model boxed as a wide band, read a character at a time, or Latin horizontal lines."""
    if _is_latin_block(block.text):
        return True
    if block.guess is not None and block.guess[2] - block.guess[0] > 2.5 * (block.guess[3] - block.guess[1]):
        return True
    single = sum(1 for text, _ in block.columns if tb._text_len(text) <= 1)
    return bool(block.columns) and single * 2 >= len(block.columns)


def _join_stacked_entries(columns: list, page: _Page) -> list:
    """Merge consecutive column entries whose marks sit one under the other (お勉強会 + …とか、)."""
    result: list = []
    for text, marks in columns:
        if result and marks and result[-1][1]:
            upper = _union_all([page.rects[i] for i in result[-1][1]])
            lower = _union_all([page.rects[i] for i in marks])
            narrow = min(upper[2] - upper[0], lower[2] - lower[0])
            dotted = any(
                upper[3] - page.ch <= page.rects[i][1] <= lower[1]
                and min(page.rects[i][2], upper[2]) > max(page.rects[i][0], upper[0]) for i in page.chains
            )
            if (
                min(upper[2], lower[2]) - max(upper[0], lower[0]) >= 0.6 * narrow
                and -0.5 * page.ch <= lower[1] - upper[3] <= (2.6 if dotted else 1.5) * page.ch
                and max(upper[2] - upper[0], lower[2] - lower[0]) <= 3.0 * page.ch
            ):
                result[-1] = (result[-1][0] + text, result[-1][1] + [i for i in marks if i not in result[-1][1]])
                continue
        result.append((text, marks))
    return result


def _split_block(block: _Block, page: _Page) -> list[_Block]:
    if _ANY_DOTS.search(block.text) and len(re.sub(r"[…‥・.\s!?！？]", "", block.text)) == 1:
        return [block]  # a long pause and a single syllable
    if _is_horizontal(block):
        return [block]
    block.columns = _join_stacked_entries(block.columns, page)
    paired = len(_ink_columns(block, page)) == len(block.columns)
    if not paired:  # judge distances on the real ink columns first
        parts = _split_by_length(block, page)
        if parts:
            return _with_loose_dots(block, _run_on(parts, page), page)
    columns = _column_boxes(block, page)
    if not columns:
        return [block]
    if any(box[2] - box[0] > 1.8 * (box[3] - box[1]) for _, box, _ in columns):
        return [block]  # horizontal writing
    groups = layout.split_columns([(text, box) for text, box, _ in columns], page.ch)
    if len(groups) < 2:
        return [block]
    parts = [
        (_join_wrapped(columns[k][0] for k in group), [r for k in group for r in columns[k][2]])
        for group in groups
    ]
    return _with_loose_dots(block, _run_on(parts, page), page)


_RUNS_ON = re.compile(r"、$")


def _run_on(parts: list, page: _Page) -> list:
    """A part that stops at a comma takes the next one when that runs alongside it, close by."""
    result = [parts[0]]
    for text, rects in parts[1:]:
        before, held = result[-1]
        a, b = _union_all(held), _union_all(rects)
        if (
            _RUNS_ON.search(before) and a[3] - a[1] > 0 and tb._overlap_ratio(a[1], a[3], b[1], b[3]) >= 0.5
            and a[0] - b[2] <= 1.7 * page.ch
        ):
            result[-1] = (before + text, held + rects)
        else:
            result.append((text, rects))
    return result


def _is_display_block(block: _Block, page: _Page) -> bool:
    """Title-sized lettering, judged from how much page Gemini's box spends per character."""
    if block.guess is None:
        return False
    return (_area(block.guess) / max(1, tb._text_len(block.text))) ** 0.5 >= 3.0 * page.ch


def _facing(block: _Block, page: _Page) -> dict:
    """Text, box and typical column width (measured on the real ink columns, not on merged marks)."""
    columns = _ink_columns(block, page) or block.rects
    widths = sorted(r[2] - r[0] for r in columns)
    return {"text": block.text, "box": _union_all(block.rects), "width": widths[len(widths) // 2]}


def _same_spacing(first: _Block, second: _Block, page: _Page) -> bool:
    """The next block starts level with this one, one ordinary column gap to the left of it."""
    columns = _ink_columns(first, page)
    gaps = [a[0] - b[2] for a, b in zip(columns, columns[1:]) if a[0] - b[2] > 0]
    if not gaps or layout._SENTENCE_END.search(first.text):
        return False
    a, b = _union_all(first.rects), _union_all(second.rects)
    return (
        0 <= a[0] - b[2] <= 1.25 * max(gaps) and abs(a[1] - b[1]) <= 0.6 * page.ch
        and not layout.has_ink_wall(page.gray, b, a)
    )


def _after_comma(first: _Block, second: _Block, page: _Page) -> bool:
    """いや、| いい。: the next column starts level with one that stops at a comma, close beside it."""
    if not first.text.endswith("、"):
        return False
    a, b = _union_all(first.rects), _union_all(second.rects)
    return (
        a[3] - a[1] > a[2] - a[0] and 0 <= a[0] - b[2] <= 1.2 * page.ch and abs(a[1] - b[1]) <= 0.6 * page.ch
        and not layout.has_ink_wall(page.gray, b, a)
    )


def _mergeable(first: _Block, second: _Block, panels: list, page: _Page) -> bool:
    if not first.rects or not second.rects or first.box_2d or second.box_2d:
        return False
    if _is_latin_block(first.text) or _is_latin_block(second.text):
        return False
    if _DOTS_ONLY.match(first.text) or _DOTS_ONLY.match(second.text):
        return False
    if layout.panel_index(panels, _union_all(first.rects)) != layout.panel_index(panels, _union_all(second.rects)):
        return False
    broken = first.text.endswith("、") or min(tb._text_len(first.text), tb._text_len(second.text)) <= 3
    if broken and _is_display_block(first, page) and _is_display_block(second, page):  # a title broken into pieces
        return tb._inter(first.guess, second.guess) >= 0.08 * min(_area(first.guess), _area(second.guess))
    a, b = _facing(first, page), _facing(second, page)
    if any(f["box"][2] - f["box"][0] > 2.5 * (f["box"][3] - f["box"][1]) for f in (a, b)):
        return False  # horizontal lines
    return layout.same_utterance(a, b, page.ch, page.gray) or _same_spacing(first, second, page) or _after_comma(first, second, page)


def _merge_blocks(blocks: list[_Block], panels: list, page: _Page) -> list[_Block]:
    changed = True
    while changed:
        changed = False
        for i in range(len(blocks)):
            for j in range(i + 1, len(blocks)):
                first, second = blocks[i], blocks[j]
                if not _mergeable(first, second, panels, page):
                    continue
                a, b = _union_all(first.rects), _union_all(second.rects)
                title = _is_display_block(first, page) and _is_display_block(second, page)
                if not title and b[0] + b[2] > a[0] + a[2] and tb._overlap_ratio(a[1], a[3], b[1], b[3]) >= 0.5:
                    first, second = second, first
                guess = None
                if first.guess is not None and second.guess is not None:
                    guess = tb._union(first.guess, second.guess)
                display = _is_display_block(first, page) and _is_display_block(second, page)
                blocks[i] = _Block(
                    first.text + second.text, guess, first.rects + second.rects, [],
                    keep_guess=display or first.keep_guess or second.keep_guess,
                    ruby=first.ruby + second.ruby,
                )
                del blocks[j]
                changed = True
                break
            if changed:
                break
    return blocks


def _join_wrapped(parts: Any) -> str:
    """Join the pieces of a wrapped block: Japanese runs on directly, Latin words keep a space."""
    joined = ""
    for part in parts:
        if joined and part and re.match(r"[A-Za-z0-9,.!?)\]'\"]", joined[-1]) and re.match(r"[A-Za-z0-9(\['\"]", part[0]):
            joined += " "
        joined += part
    return joined


def _choose_text(text: str, columns: list) -> str:
    """The column-by-column reading when it only differs in detail: it is read more carefully."""
    joined = _join_wrapped(t for _, t in columns)
    if len(columns) > 1 and " ".join(t for _, t in columns) == text:
        return joined  # the spaces only mark where the columns wrap
    if columns and all(t for _, t in columns) and joined:
        a, b = re.sub(r"\s+", "", joined), re.sub(r"\s+", "", text)
        if a != b and 0.85 <= len(a) / max(1, len(b)) <= 1.15 and not re.search(r"[A-Za-z]", b)                 and SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.85:
            return joined
    return text


def _in_reading_order(text: str, columns: list, page: _Page) -> tuple[str, list]:
    """Put side-by-side vertical columns right to left when the model listed them out of order."""
    if _is_latin_block(text) or len(columns) < 2 or not all(marks for _, marks in columns):
        return text, columns
    boxes = [max((page.rects[i] for i in marks), key=_area) for _, marks in columns]
    if any(b[2] - b[0] < 0.5 * page.ch for b in boxes):
        return text, columns  # a sliver says nothing about where its column is
    if any(b[2] - b[0] >= b[3] - b[1] for b in boxes):
        return text, columns  # horizontal writing
    order = sorted(range(len(columns)), key=lambda k: -(boxes[k][0] + boxes[k][2]))
    side_by_side = all(tb._overlap_ratio(boxes[a][1], boxes[a][3], boxes[b][1], boxes[b][3]) >= 0.5 for a, b in zip(order, order[1:]))
    squash = lambda value: re.sub(r"\s+", "", value)
    if order == list(range(len(columns))) or not side_by_side or squash("".join(t for t, _ in columns)) != squash(text):
        return text, columns
    swapped = [columns[k] for k in order]
    top = [boxes[k][1] for k in order]
    first = swapped[0][0]
    leads = bool(_ENDS_WITH_DOTS.search(first)) and not _DOTS_ONLY.match(first) and abs(top[0] - top[1]) > 1.5 * page.ch  # 図書館…
    if not leads and (_SENTENCE_CLOSE.search(text) or not _SENTENCE_CLOSE.search(swapped[-1][0])):
        return text, columns
    return _join_wrapped(t for t, _ in swapped), swapped


def _columns_in_text_order(entry_columns: list, text: str, rects: list | None = None) -> list:
    """The model sometimes lists the columns back to front although the block text is right: when every
    column is found in the text, list them in the order the text has them."""
    squash = lambda value: re.sub(r"\s+", "", value)
    whole = squash(text)
    parts = [squash(t) for _, t in entry_columns]
    if len(parts) < 2 or any(not p or whole.count(p) != 1 for p in parts):
        return entry_columns
    covered = sum(map(len, parts))
    if not 0.85 * len(whole) <= covered <= len(whole) or (covered < len(whole) and re.search(r"[A-Za-z]", whole)):
        return entry_columns
    ordered = sorted(entry_columns, key=lambda column: whole.find(squash(column[1])))
    starts = [whole.find(squash(t)) for _, t in ordered]
    if any(a + len(squash(t)) > b for a, (_, t), b in zip(starts, ordered, starts[1:])):
        return entry_columns
    if covered < len(whole):  # give each column its slice of the full text, so nothing is lost
        cuts = [0] + starts[1:] + [len(whole)]
        ordered = [(marks, whole[a:b]) for (marks, _), a, b in zip(ordered, cuts, cuts[1:])]
    if rects is None:
        return ordered

    def left_to_right_steps(columns: list) -> int:  # steps against the right-to-left reading direction
        centers = []
        for marks, _ in columns:
            spans = [rects[m - 1] for m in marks if 1 <= m <= len(rects)]
            if spans:
                widest = max(spans, key=_area)
                centers.append((widest[0] + widest[2]) / 2)
        return sum(1 for a, b in zip(centers, centers[1:]) if b > a)

    return ordered if left_to_right_steps(ordered) <= left_to_right_steps(entry_columns) else entry_columns


def _absorb_echoes(blocks: list, page: "_Page") -> list:
    """A column read twice (once inside its sentence, once on its own) is one column: keep the sentence
    and give it the column's ink."""
    kept: list = []
    for block in blocks:
        host = next(
            (
                other for other in kept
                if 4 <= tb._text_len(block.text) < tb._text_len(other.text) and other.text.endswith(block.text)
                and block.rects and other.rects
                and tb._rect_gap(_union_all(block.rects), _union_all(other.rects)) <= 1.2 * page.ch
            ),
            None,
        )
        if host is None:
            kept.append(block)
            continue
        host.rects = host.rects + [r for r in block.rects if r not in host.rects]
        for pair in block.ruby:
            if pair not in host.ruby:
                host.ruby.append(pair)
        if host.guess is not None and block.guess is not None:
            host.guess = tb._union(host.guess, block.guess)
    return kept


def _join_split_pauses(blocks: list) -> list:
    """'…………' and '・え？' answered as two items are one column; the second one's ink holds both."""
    result: list = []
    for block in blocks:
        if block.text.startswith("・") and result and _DOTS_ONLY.match(result[-1].text):
            pause = result.pop()
            block.text = pause.text + block.text.lstrip("・")
        result.append(block)
    return result


def _repair_box(box: tuple, text: str, guess: tuple | None, page: "_Page", marks: list | None = None) -> tuple:
    """Three cases where Gemini's own box beats the ink: lettering on a dark ground (invisible to the
    detector), Latin lettering on drawn objects, and a box too small to hold its text."""
    if guess is None:
        return box
    x1, y1, x2, y2 = (int(max(0, v)) for v in guess)
    crop = page.gray[y1:y2, x1:x2]
    if crop.size and float(crop.mean()) < 105:
        return guess
    latin = sum(1 for c in text if c.isascii() and c.isalpha())
    if latin >= 0.6 * max(1, tb._text_len(text)) and _area(box) > 1.4 * _area(guess):
        return guess
    letters = len(re.sub(r"[\s.…‥・！？!?。、]", "", text))
    chains = [page.rects[i] for i in page.chains]
    solid = [r for r in marks or [] if r not in chains]
    dotted = [r for r in marks or [] if r in chains]
    if dotted and solid and 1 <= letters <= 4 and sum(_area(r) for r in solid) < 0.8 * letters * page.ch ** 2:
        return _union_all([guess] + dotted)  # e.g. white 少し on black: only its dots and a scrap were found
    little = bool(solid) and sum(_area(r) for r in solid) < 0.35 * _area(guess) and letters >= 6
    if little and all(max(r[2] - r[0], r[3] - r[1]) <= 2.5 * page.ch for r in solid):
        outlined = _halo_lettering(guess, page)
        if outlined is not None and _area(outlined) >= 0.5 * _area(guess) and tb._inter(outlined, guess) >= 0.65 * _area(outlined):
            return outlined
    if len(solid) == 1 and not dotted and letters >= 6 and _area(solid[0]) < 0.15 * _area(guess)             and tb._inter(box, guess) >= 0.5 * _area(box):
        return tb._union(box, guess)
    scraps = bool(marks) and len(marks) >= 3 and all(
        r[3] - r[1] < 2.0 * (r[2] - r[0]) and max(r[2] - r[0], r[3] - r[1]) <= 2.5 * page.ch for r in marks)
    if scraps and not dotted and sum(_area(r) for r in marks) < 0.3 * _area(guess)             and tb._inter(box, guess) >= 0.7 * _area(box):
        return tb._union(box, guess)  # handwriting broken into scraps
    short = tb._capacity(box, page.ch) < 0.55 * tb._text_len(text)
    if short and _area(guess) > 1.8 * _area(box) and tb._inter(box, guess) >= 0.6 * _area(box):
        return tb._union(box, guess)
    return box


def collapse_letter_spacing(text: str) -> str:
    """'M a o - s a m a ,  R e' -> 'Mao-sama, Re' (widely tracked Latin titles)."""
    tokens = text.split()
    if len(tokens) < 6 or sum(1 for t in tokens if len(t) == 1) < 0.8 * len(tokens) or not re.search(r"[A-Za-z]", text):
        return text
    words = [w.replace(" ", "") for w in re.split(r"\s{2,}", text.strip())]
    return " ".join(words) if len(words) > 1 else text


def _trim_overlapping_titles(items: list[dict[str, Any]]) -> None:
    """A tall block whose lower edge runs over a one-line caption stops where the caption starts."""
    for line in items:
        b = line["box_2d"]
        if not b or b[3] - b[1] < 6 * (b[2] - b[0]):
            continue
        for block in items:
            a = block["box_2d"]
            if block is line or not a or a[2] - a[0] <= 3 * (b[2] - b[0]):
                continue
            covered = min(a[3], b[3]) - max(a[1], b[1])
            if covered >= 0.8 * (b[3] - b[1]) and a[0] < b[0] < a[2] <= b[2] + 4:
                block["box_2d"] = [a[0], a[1], b[0], a[3]]


def resolve_response(raw_text: str, page: _Page) -> tuple[list[dict[str, Any]], bool]:
    """Turn the model's JSON into OCR items. Gemini supplies the text and which marks it lies on; code
    decides boxes, where utterances split or join (from column distance) and the panel reading order."""
    parsed, _ = parse_ocr_response_items(raw_text)
    extras = _read_extras(raw_text)
    extras += [([], False, [], [])] * (len(parsed) - len(extras))   # (marks, dropped, columns, ruby)
    H, W = page.gray.shape
    for k, (entry, (marks, dropped, columns, entry_ruby)) in enumerate(zip(parsed, extras)):
        text = entry["text"].strip()
        if dropped and (
            _POLITE_END.search(text)  # a handwritten remark flagged as incidental
            or (tb._text_len(text) <= 4 and entry["box_2d"] is not None
                and (_framed_label(_px(entry["box_2d"], W, H), page) or _under_icon(_px(entry["box_2d"], W, H), page)))
            or (tb._text_len(text) <= 4 and any(1 <= m <= len(page.rects) for m in marks)
                and _framed_label(_union_all([page.rects[m - 1] for m in marks if 1 <= m <= len(page.rects)]), page))
        ):
            extras[k] = (marks, False, columns, entry_ruby)
    claimed = {
        m - 1 for entry, (marks, dropped, _, _) in zip(parsed, extras)
        if not dropped and not _LONE_KANA.match(entry["text"].strip())
        for m in marks if 1 <= m <= len(page.rects)
        # a dotted line named for a text without dots stays free for the block it belongs to
        and (m - 1 not in page.chains or _ANY_DOTS.search(entry["text"]) or entry["box_2d"] is None
             or tb._inter(page.rects[m - 1], _px(entry["box_2d"], W, H)) > 0)
    }
    used_dots: set[int] = set()
    blocks: list[_Block] = []
    has_invalid = False

    def to_box_2d(r: tuple) -> list[int]:
        pad = max(1.0, round(page.ch * 0.12))
        x1, y1 = max(0.0, r[0] - pad), max(0.0, r[1] - pad)
        x2, y2 = min(float(W), r[2] + pad), min(float(H), r[3] + pad)
        return [round(y1 / H * 1000), round(x1 / W * 1000), round(y2 / H * 1000), round(x2 / W * 1000)]

    for entry, (marks, dropped, entry_columns, entry_ruby) in zip(parsed, extras):
        if dropped or _SCRAWLED_SYMBOLS.match(entry["text"]):  # sound effects, writing on drawn objects
            continue
        entry_columns = _columns_in_text_order(entry_columns, entry["text"], page.rects)
        text = strip_leaked_mark_number(collapse_letter_spacing(_choose_text(entry["text"], entry_columns)))
        if _LATIN_PREFIX.match(text) and len(re.sub(r"\s+", "", _LATIN_PREFIX.sub("", text))) >= 3:
            text = re.sub(r"\s+", "", _LATIN_PREFIX.sub("", text))
        guess = _px(entry["box_2d"], W, H) if entry["box_2d"] is not None else None
        is_margin_digits = _DIGITS_ONLY.match(text) and (guess is None or guess[1] < 0.06 * H or guess[3] > 0.94 * H)
        if _SCRIBBLE.match(text.strip()) or _LONE_KANA.match(text) or is_margin_digits or _LONE_SMALL_KANA.match(re.sub(r"\s+", "", text)):  # scores, page numbers and other figures drawn into the art
            continue
        selected = [m - 1 for m in marks if 1 <= m <= len(page.rects)]
        columns = [(t, [m - 1 for m in ms if 1 <= m <= len(page.rects)]) for ms, t in entry_columns]

        if _DOTS_ONLY.match(text):
            dots = _dot_columns(selected, guess, page, used_dots)
            # one item per dotted column; later items of the same bubble take the columns that are left
            if len(dots) > 1 and sum(1 for e in parsed if _DOTS_ONLY.match(e["text"])) == 1:
                for i in dots:
                    used_dots.add(i)
                    blocks.append(_Block("…" * max(1, round(page.chains[i] / 3)), None, [page.rects[i]], [], to_box_2d(page.rects[i])))
                continue
            if dots:
                own = [i for i in dots if i in selected] or dots
                used_dots.add(own[0])
                blocks.append(_Block(text, guess, [page.rects[own[0]]], [], to_box_2d(page.rects[own[0]])))
                continue

        if _DOTS_ONLY.match(text) and _dots_read_off_art(selected, guess, page):
            continue
        if _is_art_reading(selected, text, guess, page):
            continue
        selected = _drop_below_closing_dots(selected, columns, page)
        named = list(selected)
        selected = _keep_marks(selected, text, guess, page, columns) if selected else []
        if selected:
            selected = _keep_named_columns(named, selected, columns, guess, page)
        selected = _drop_outliers(selected, text, guess, page, columns)
        selected = _drop_slivers_above(selected, page)
        selected = _drop_above_leading_dots(selected, columns, page)
        kept = _drop_beyond_wall(selected, text, page)
        if len(kept) < len(selected) and guess is not None:
            guess = (max(guess[0], page.rects[kept[0]][0] - 0.5 * page.ch), guess[1], guess[2], guess[3])
        selected = kept
        if not selected and guess is not None:
            selected = _marks_in_box(text, guess, page, claimed)
            claimed.update(selected)
        if not selected:  # nothing usable: fall back to Gemini's own box
            has_invalid = has_invalid or guess is None
            blocks.append(_Block(text, guess, [], [], ruby=list(entry_ruby)))
            continue
        text, columns = _in_reading_order(text, [(t, [i for i in ms if i in selected]) for t, ms in columns], page) \
            if all(any(i in selected for i in ms) for _, ms in columns) else (text, columns)
        extra = _forgotten_columns(selected, text, page, claimed)
        extra += _covered_columns(selected + extra, guess, page, claimed | set(extra))
        extra += _side_dots(selected + extra, text, page, claimed | set(extra))
        claimed.update(extra)
        block = _Block(text, guess, [page.rects[i] for i in selected + extra], columns, ruby=list(entry_ruby))
        dotted = [i for i in selected if i in page.chains]
        if dotted and guess is not None and not any(tb._inter(page.rects[i], guess) for i in selected if i not in page.chains):
            # every non-dot mark misses Gemini's box: the lettering itself is invisible to the detector
            block.rects = [r for r in block.rects if any(r == page.rects[i] for i in dotted)]
            block.keep_guess, block.columns = True, []
        if dotted and not _ANY_DOTS.search(text):  # dotted lines were marked but left out of the text
            before, after = _missing_ellipses(selected, dotted, page)
            if before or after:
                block.text = before + text + after
                block.keep_guess = tb._text_len(text) <= 4
                block.columns = []
        blocks.extend(_split_block(block, page))

    panels = layout.panels_in_reading_order(page.gray)
    blocks = _merge_blocks(_join_repeated(_absorb_echoes(_join_split_pauses(blocks), page), page), panels, page)

    items: list[dict[str, Any]] = []
    where: list[int] = []
    unmarked: list[int] = []
    for block in blocks:
        item: dict[str, Any] = {"text": block.text, "box_2d": block.box_2d}
        if block.box_2d is None and block.rects:
            guess = block.guess if block.guess is not None else _union_all(block.rects)
            name = _beside_portrait(_union_all(block.rects), block.text, page)
            if name != _union_all(block.rects):  # the model tends to put its box on the picture
                item["box_2d"] = to_box_2d(name)
                items.append(item)
                continue
            box = _box_from_marks(block.rects, block.text, guess, page)
            if block.keep_guess:
                box = tb._union(box, guess)
            if block.guess is not None:
                box = _touching_ink(box, block.text, block.guess, page)
            box = _dots_in_box(box, block.text, block.guess, page)
            box = _sign_box(_fit_to_guess(box, block, page), block.text, block.guess, page)
            box = _widen_line(_absorb_bang(_repair_box(box, block.text, block.guess, page, block.rects), block.text, page), block.text, page)
            if not (_is_display_block(block, page) and tb._text_len(block.text) <= 6) and _swallowed_art(block.rects, block.guess, page):
                # the model's box, plus letter-sized ink just beside it (it tends to sit a little to the left)
                g = block.guess
                outlined = _halo_lettering(g, page)
                if outlined is not None and tb._capacity(outlined, page.ch) >= tb._text_len(block.text):
                    box = outlined
                else:
                    box = g if _is_display_block(block, page) else tb._union(  # loose box: it needs no help
                        g, _ink_extent((g[0], g[1], g[2] + 1.5 * page.ch, g[3] + 0.5 * page.ch), page))
            box = _whole_dot_lines(_absorb_ellipsis_below(box, block.text, page), block.text, page)
            box = _follow_dot_tail(box, block.text, page)
            box = box if _is_display_block(block, page) else _absorb_tail(_trim_art_sides(box, block, page), page)
            box = _column_tail(_below_avatar(_beside_portrait(box, block.text, page), block.text, page), block.text, block.guess, page)
            item["box_2d"] = to_box_2d(_plate_row(box, block.text, page))
        elif block.box_2d is None and block.guess is not None:
            item["box_2d"] = [round(block.guess[1] / H * 1000), round(block.guess[0] / W * 1000),
                              round(block.guess[3] / H * 1000), round(block.guess[2] / W * 1000)]
            unmarked.append(len(items))
        items.append(item)
    if unmarked:  # blocks without any mark: snap Gemini's guess onto nearby ink as before
        snapped = tb.refine_boxes_on_gray(page.gray, [items[i] for i in unmarked])
        for i, new in zip(unmarked, snapped):
            current = _px(new["box_2d"], W, H)
            asked = _px(items[i]["box_2d"], W, H)
            if _area(current) > 1.5 * _area(asked) or _iou(current, asked) < 0.35:  # ran into art or a neighbour
                current = asked
                new = {**new, "box_2d": items[i]["box_2d"]}
            better = _sign_box(current, new["text"], asked, page)
            if tb._text_len(new["text"]) >= 6 and asked[3] - asked[1] > asked[2] - asked[0]:
                outlined = _halo_lettering(asked, page)
                if outlined is not None and _area(outlined) >= 0.6 * _area(asked) and tb._inter(outlined, asked) >= 0.8 * _area(outlined):
                    better = outlined
            items[i] = {**new, "box_2d": to_box_2d(better)} if better != current else new
    for i in unmarked:  # blocks without marks get the same finishing touches
        if items[i]["box_2d"]:
            box = _px(items[i]["box_2d"], W, H)
            done = _absorb_tail(_absorb_ellipsis_below(_absorb_bang(box, items[i]["text"], page), items[i]["text"], page), page)
            done = _plate_row(done, items[i]["text"], page)
            if done != box:
                items[i] = {**items[i], "box_2d": to_box_2d(done)}
    _trim_overlapping_titles(items)
    for item in items:
        where.append(layout.panel_index(panels, _px(item["box_2d"], W, H)) if item["box_2d"] else (where[-1] if where else 0))
    order = sorted(range(len(items)), key=lambda i: where[i])  # stable: the model's order inside a panel
    boxes = {i: _px(items[i]["box_2d"], W, H) for i in order if items[i]["box_2d"]}

    def read_before(a: int, b: int) -> bool:
        """Inside one panel b clearly comes first when it stands wholly to the right and starts higher."""
        if a not in boxes or b not in boxes or where[a] != where[b]:
            return False
        ra, rb = boxes[a], boxes[b]
        panel = panels[where[a]]
        lower = rb[1] - ra[3]  # how far b starts below the end of a
        return rb[0] >= ra[2] - 0.2 * page.ch and lower < min(9.5 * page.ch, 0.45 * (panel[3] - panel[1]))

    for _ in range(len(order)):
        swapped = False
        for k in range(len(order) - 1):
            if read_before(order[k], order[k + 1]):
                order[k], order[k + 1] = order[k + 1], order[k]
                swapped = True
        if not swapped:
            break
    ordered = [items[i] for i in order]
    for idx, item in zip(order, ordered):
        pairs = blocks[idx].ruby if idx < len(blocks) else []
        if pairs:
            item["text"] = furigana.annotate(item["text"], list(pairs))
    return ordered, has_invalid


def _annotate_furigana(items: list[dict[str, Any]], raw_text: str) -> None:
    """Write the readings the model reported into the final texts (layout works on plain text, so this
    comes after any splitting, merging and reordering)."""
    cleaned = re.sub(r"^```json\s*|\s*```$", "", (raw_text or "").strip(), flags=re.MULTILINE).strip()
    try:
        data = json.loads(cleaned)
    except ValueError:
        return
    if not isinstance(data, list):
        return
    pairs = [p for e in data if isinstance(e, dict) for p in furigana.clean_pairs(e.get("ruby"))]
    for item in items:
        if pairs:
            item["text"] = furigana.annotate(item["text"], pairs)


def _read_extras(raw_text: str) -> list[tuple[list[int], bool, list[tuple[list[int], str]], list[tuple[str, str]]]]:
    """(marks, dropped, columns, ruby) for every element that parse_ocr_response_items keeps, in the same order."""
    cleaned = (raw_text or "").strip().replace("\x00", "")
    cleaned = re.sub(r"^```json\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
    try:
        data = json.loads(cleaned)
    except ValueError:
        return []
    if not isinstance(data, list):
        return []

    def ints(value: Any) -> list[int]:
        return [m for m in value if isinstance(m, int)] if isinstance(value, list) else []

    extras = []
    for elem in data:
        if not isinstance(elem, dict) or "text" not in elem:
            continue
        if not _clean_ocr_text_value(elem.get("text")):
            continue
        columns = [
            (ints(c.get("marks")), str(c.get("text", "")).strip())
            for c in (elem.get("columns") or []) if isinstance(c, dict)
        ]
        marks = ints(elem.get("marks"))
        marks += [m for c_marks, _ in columns for m in c_marks if m not in marks]
        value = str(elem.get("text", ""))
        rest = _LATIN_PREFIX.sub("", value)
        spoken = bool(_SPOKEN.search(value)) or (rest != value and len(rest.replace(" ", "")) >= 3)
        ruby = furigana.clean_pairs(elem.get("ruby"))
        extras.append((marks, elem.get("sfx") is True or (elem.get("incidental") is True and not spoken), columns, ruby))
    return extras
