"""Stage 3 of Set-of-Mark OCR: pixel-level box construction and visual repair passes."""

from __future__ import annotations

import re
from typing import Any

from ObyG.core import reading_layout as layout
from ObyG.core import text_boxes as tb
from ObyG.core.som_candidates import _wide_dot_chains
from ObyG.core.som_types import (
    DISPLAY_GLYPH_RATIO,
    _ENDS_WITH_BANG,
    _ENDS_WITH_DOTS,
    _HAS_DOTS,
    _LEADING_DOTS,
    _PLACE_SIGN,
    _TRAILING_DOTS,
    _Block,
    _Page,
    _area,
    _char_capacity,
    _is_display_block,
    _is_latin_block,
    _union_all,
)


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


def _absorb_tail(box: tuple, page: _Page) -> tuple:
    """Take in the points of a closing ？ ！ … 。 sitting at the foot of the box: too small to count as
    characters, they are left outside the column they end."""
    if (box[2] - box[0]) > 3.5 * (box[3] - box[1]):
        return box
    ch = page.ch
    smallest = max(6.0, 0.015 * ch * ch)
    x, y, w, h, a = (page.stats[:, k] for k in range(5))
    dot = (a >= smallest) & (tb.np.maximum(w, h) <= 0.7 * ch) & (tb.np.maximum(w, h) <= 1.8 * tb.np.minimum(w, h)) & (a >= 0.5 * w * h)
    dot[0] = False
    ids = tb.np.nonzero(dot)[0]
    cx, cy = x[ids] + w[ids] / 2.0, y[ids] + h[ids] / 2.0
    for _ in range(4):
        below = (cx >= box[0]) & (cx <= box[2]) & (y[ids] + h[ids] > box[3]) & (y[ids] - box[3] <= 0.75 * ch) & (y[ids] - box[3] >= -0.5 * ch)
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


def _absorb_ellipsis_below(box: tuple, text: str, page: _Page) -> tuple:
    """A sentence or gasp ending in …: step down the small dots hanging under the leftmost column, however they slant."""
    if not _ENDS_WITH_DOTS.search(text):
        return box
    ch = page.ch
    x, y, w, h, a = (page.stats[:, k] for k in range(5))
    dot = (a >= 6) & (tb.np.maximum(w, h) <= 0.35 * ch) & (tb.np.maximum(w, h) <= 1.8 * tb.np.minimum(w, h)) & (a >= 0.5 * w * h)
    dot[0] = False
    ids = tb.np.nonzero(dot)[0]
    cx, cy = x[ids] + w[ids] / 2.0, y[ids] + h[ids] / 2.0
    left = box[0]
    right = min(box[2], box[0] + 2.2 * ch) if box[2] - box[0] > 2.4 * ch else box[2]
    taken: list = []
    bottom = box[3]
    for k in tb.np.argsort(cy):
        i = ids[k]
        if not (left <= cx[k] <= right) or not (-0.2 * ch <= y[i] - bottom <= 1.1 * ch):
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


def _absorb_bang(box: tuple, text: str, page: _Page) -> tuple:
    """A separate ！ under a vertical column (or leftmost column of a multi-column bubble)."""
    w, h = box[2] - box[0], box[3] - box[1]
    if not _ENDS_WITH_BANG.search(text) or h < 0.8 * w or w > 3.5 * h:
        return box
    ch = page.ch
    x, y, cw, chh, a = (page.stats[:, k] for k in range(5))
    if w > 2.4 * ch:
        left, right, reach = box[0] - 2, min(box[2] + 2, box[0] + 2.4 * ch), ch
    else:
        left, right, reach = box[0] - 2, box[2] + 2, max(ch, 0.8 * w)
    ok = (x >= left) & (x + cw <= right) & (y >= box[3] - 3) & (y - box[3] <= 0.9 * reach) \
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


def _fit_to_guess(box: tuple, block: _Block, page: _Page) -> tuple:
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


def _ink_extent(area: tuple, page: _Page) -> tuple:
    """Bounding box of character-sized ink inside area (the area itself when there is none)."""
    found = []
    for i in range(1, len(page.stats)):
        c = tb._comp_rect(page.stats, i)
        cx, cy = (c[0] + c[2]) / 2, (c[1] + c[3]) / 2
        if area[0] <= cx <= area[2] and area[1] <= cy <= area[3] and max(c[2] - c[0], c[3] - c[1]) <= 2.2 * page.ch and page.stats[i][4] >= 12:
            found.append(c)
    return _union_all(found) if found else area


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
    if not _HAS_DOTS.search(text):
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


def _trim_art_sides(box: tuple, block: _Block, page: _Page) -> tuple:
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
    short = guess is not None and single and 3 <= letters <= 14 and h < 0.88 * letters * w
    mark = re.search(r"[、。？?！!」』]\s*$", text)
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


def _light_ink_in_box(guess: tuple, text: str, page: _Page) -> tuple | None:
    """Scan bright glyph strokes inside a dark or colored guess box so white text tightens onto real ink."""
    cv2, np, ch = tb.cv2, tb.np, page.ch
    H, W = page.gray.shape
    x1, y1 = max(0, int(guess[0])), max(0, int(guess[1]))
    x2, y2 = min(W, int(round(guess[2]))), min(H, int(round(guess[3])))
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    crop = page.gray[y1:y2, x1:x2]
    med = float(np.median(crop))
    peak = float(np.max(crop))
    if med >= 155.0 or peak < max(165.0, med + 40.0):
        return None
    thresh = max(165, int(med + 45))
    bright = (crop > thresh).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(bright, connectivity=8)
    crop_w, crop_h = x2 - x1, y2 - y1
    comps, masses = [], []
    for i in range(1, n):
        cx, cy, cw, chh, ca = (int(v) for v in stats[i])
        if max(cw, chh) > 3.5 * ch:
            masses.append((float(x1 + cx), float(y1 + cy), float(x1 + cx + cw), float(y1 + cy + chh)))
        if not (0.15 * ch <= max(cw, chh) <= 3.5 * ch) or ca < max(8, int(0.12 * cw * chh)):
            continue
        if cw >= 0.92 * crop_w and chh >= 0.92 * crop_h:
            continue
        comps.append((float(x1 + cx), float(y1 + cy), float(x1 + cx + cw), float(y1 + cy + chh)))
    if not comps:
        return None
    light_box = _union_all(comps)
    need = max(1, tb._text_len(text))
    enough = (
        tb._capacity(light_box, ch) >= 0.45 * need
        or len(comps) >= max(2, int(0.4 * need))
    )
    # a few bright dots cannot hold the text; and when a big bright shape (halos run together) reaches well
    # past what was found, part of the lettering is inside that shape: neither says where the text is
    if tb._capacity(light_box, ch) < 0.3 * need or any(
            m[0] < light_box[0] - ch or m[2] > light_box[2] + ch or m[1] < light_box[1] - ch or m[3] > light_box[3] + ch
            for m in masses):
        return None
    if enough and light_box[2] - light_box[0] >= 0.4 * ch and light_box[3] - light_box[1] >= 0.4 * ch:
        return light_box
    return None


def _repair_box(box: tuple, text: str, guess: tuple | None, page: _Page, marks: list | None = None) -> tuple:
    """Three cases where Gemini's own box beats the ink: lettering on a dark ground (invisible to the
    detector), Latin lettering on drawn objects, and a box too small to hold its text."""
    if guess is None:
        return box
    x1, y1, x2, y2 = (int(max(0, v)) for v in guess)
    crop = page.gray[y1:y2, x1:x2]
    if crop.size and float(tb.np.median(crop)) < 155:
        light = _light_ink_in_box(guess, text, page)
        if light is not None:
            return light
        if float(crop.mean()) < 105 or _area(box) < 0.55 * _area(guess) or tb._capacity(box, page.ch) < 0.75 * max(1, tb._text_len(text)):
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


def _absorb_right_furigana(box: tuple, text: str, page: _Page) -> tuple:
    """Include small furigana glyphs sitting just right of a vertical column without crossing a wall or screentone."""
    ch = page.ch
    if _is_latin_block(text) or box[3] - box[1] < 1.2 * ch or (box[2] - box[0]) > 3.5 * (box[3] - box[1]):
        return box
    np = tb.np
    x, y, w, h, a = (page.stats[:, k] for k in range(5))
    long_side = np.maximum(w, h)
    short_side = np.maximum(1.0, np.minimum(w, h))
    small_mask = (long_side <= 0.72 * ch) & (a >= 6.0)
    small_mask[0] = False
    small_cx = x[small_mask] + w[small_mask] / 2.0
    small_cy = y[small_mask] + h[small_mask] / 2.0

    cand = (
        small_mask
        & (long_side >= 0.12 * ch)
        & (w <= 0.65 * ch)
        & (a >= np.maximum(6.0, 0.15 * w * h))
        & ~((long_side > 0.55 * ch) & (long_side > 3.5 * short_side))
        & (x >= box[2] - 0.15 * ch)
        & (x <= box[2] + 0.85 * ch)
        & (x + w <= box[2] + 0.95 * ch)
        & (y >= box[1] - 0.35 * ch)
        & (y + h <= box[3] + 0.35 * ch)
    )
    ids = np.nonzero(cand)[0]
    if ids.size == 0:
        return box

    kept = []
    for i in ids:
        c = tb._comp_rect(page.stats, int(i))
        cx, cy = (c[0] + c[2]) / 2.0, (c[1] + c[3]) / 2.0
        crowd = int(((abs(small_cx - cx) <= ch) & (abs(small_cy - cy) <= ch)).sum())
        if crowd > 8:
            continue
        if c[0] > box[2] + 3 and layout.has_ink_wall(
            page.gray, (box[0], min(box[1], c[1]), box[2], max(box[3], c[3])), c
        ):
            continue
        kept.append(c)

    # a reading has at least one kana-sized shape; lone specks and slivers do not widen the box
    anchors = [c for c in kept if max(c[2] - c[0], c[3] - c[1]) >= 0.3 * ch and min(c[2] - c[0], c[3] - c[1]) >= 0.22 * ch]
    near = 0.3 * ch
    kept = [c for c in kept if any(
        c[0] - a[2] <= near and a[0] - c[2] <= near and c[1] - a[3] <= near and a[1] - c[3] <= near for a in anchors)]
    if not kept:
        return box
    return (
        box[0],
        max(box[1] - 0.3 * ch, min(box[1], min(c[1] for c in kept))),
        min(box[2] + 0.95 * ch, max(box[2], max(c[2] for c in kept))),
        min(box[3] + 0.3 * ch, max(box[3], max(c[3] for c in kept))),
    )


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
