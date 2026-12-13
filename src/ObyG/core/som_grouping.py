"""Stage 2 of Set-of-Mark OCR: mark filtering, column recovery, utterance split/merge, and JSON extras."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from difflib import SequenceMatcher
from typing import Any

from ObyG.core import furigana
from ObyG.core import reading_layout as layout
from ObyG.core import text_boxes as tb
from ObyG.core.prompts import _clean_ocr_text_value
from ObyG.core.som_candidates import _holds_big_glyphs, _physical_columns, _wide_dot_chains
from ObyG.core.som_types import (
    SPIKE_BLACKNESS,
    _DOTS_ONLY,
    _ENDS_WITH_DOTS,
    _HAS_DOTS,
    _LATIN_PREFIX,
    _LEADING_DOTS,
    _RUNS_ON,
    _SENTENCE_CLOSE,
    _SPOKEN,
    _TRAILING_DOTS,
    _Block,
    _Page,
    _area,
    _blackness,
    _char_capacity,
    _iou,
    _is_display_block,
    _is_latin_block,
    _join_wrapped,
    _near,
    _union_all,
)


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


def _between_ink_wall(a: tuple, b: tuple, page: _Page) -> bool:
    """True if a continuous bubble/panel stroke separates two rects horizontally or vertically."""
    if a[2] < b[0]:
        return layout.has_ink_wall(page.gray, a, b)
    if b[2] < a[0]:
        return layout.has_ink_wall(page.gray, b, a)
    if a[3] < b[1]:
        return layout.has_horizontal_ink_wall(page.gray, a, b)
    if b[3] < a[1]:
        return layout.has_horizontal_ink_wall(page.gray, b, a)
    return False


def _supplement_marks_in_box(selected: list[int], text: str, guess: tuple | None, page: _Page, claimed: set[int]) -> list[int]:
    """When selected marks lack capacity for the text, pull in unclaimed marks inside guess with no wall."""
    if guess is None or not selected:
        return []
    if _char_capacity([page.rects[i] for i in selected]) >= 0.65 * max(1, tb._text_len(text)):
        return []
    ch = page.ch
    body = _union_all([page.rects[i] for i in selected])
    found = []
    for i, r in enumerate(page.rects):
        if i in selected or i in claimed:
            continue
        if r[3] - r[1] < 0.55 * ch or r[2] - r[0] < 0.35 * ch:
            continue
        if tb._inter(r, guess) < 0.75 * _area(r) or _area(r) > 1.5 * _area(guess):
            continue
        if _between_ink_wall(r, body, page):
            continue
        found.append(i)
    return found


def _covered_columns(selected: list[int], guess: tuple | None, page: _Page, claimed: set[int]) -> list[int]:
    """Unnamed vertical columns (or horizontal lines) lying inside Gemini's box next to the named ones."""
    if guess is None or not selected:
        return []
    ch = page.ch
    body = _union_all([page.rects[i] for i in selected])
    sel_rects = [page.rects[i] for i in selected if i not in page.chains]
    horizontal_body = bool(sel_rects) and (
        sum(r[2] - r[0] >= 1.3 * (r[3] - r[1]) for r in sel_rects)
        > sum(r[3] - r[1] > r[2] - r[0] for r in sel_rects)
    )
    widths = sorted(page.rects[i][2] - page.rects[i][0] for i in selected)
    usual = widths[len(widths) // 2]
    found = []
    for i, r in enumerate(page.rects):
        w, h = r[2] - r[0], r[3] - r[1]
        if i in claimed or i in selected or i in page.chains:
            continue
        if tb._inter(r, guess) < 0.75 * _area(r) or _between_ink_wall(r, body, page):
            continue
        if horizontal_body:
            if w >= 1.2 * h and tb._overlap_ratio(r[0], r[2], body[0], body[2]) >= 0.4 \
                    and max(r[1] - body[3], body[1] - r[3]) <= 1.2 * ch:
                found.append(i)
            continue
        if h >= 1.2 * w and 0.5 * usual <= w <= 1.6 * usual \
                and tb._overlap_ratio(r[1], r[3], body[1], body[3]) >= 0.3 \
                and max(r[0] - body[2], body[0] - r[2]) <= 2.2 * ch:
            found.append(i)
    return found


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
            # one reading per printed occurrence: 勉強 in both halves leaves the second reading for the second
            if text.count(pair[0]) > sum(base == pair[0] for base, _ in part_ruby):
                part_ruby.append(pair)
                remaining.remove(pair)
        out.append(_Block(text, None, rects, [], ruby=part_ruby))
    return out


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
                    not _HAS_DOTS.search(text)  # a pause inside a burst: there the big shapes are its spikes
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

    def width(i: int) -> float:
        return rects[i][2] - rects[i][0]

    def height(i: int) -> float:
        return rects[i][3] - rects[i][1]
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
        if i in page.chains and not _HAS_DOTS.search(text):  # kept when it is the "……" column beside the first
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
        def near(j: int) -> bool:
            return tb._rect_gap(page.rects[j], guess) <= page.ch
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


def _is_art_reading(selected: list[int], text: str, guess: tuple | None, page: _Page) -> bool:
    """Short "words" the model read off a drawing: a kana with dots on a large doodle, or a two-sign
    exclamation made of two small shapes standing side by side (eyes and mouth)."""
    if guess is None or not selected or any(i in page.chains for i in selected):
        return False
    ch, rects = page.ch, [page.rects[i] for i in selected]
    letters = len(re.sub(r"[\s…‥・.!?！？、。]", "", text))
    gw, gh = guess[2] - guess[0], guess[3] - guess[1]
    if letters == 1 and _HAS_DOTS.search(text) and max(gw, gh) <= 5.0 * ch:
        return any(r[2] - r[0] >= 3.0 * ch and r[3] - r[1] >= 3.0 * ch for r in rects)
    if letters == 1 and len(text.strip()) == 2 and len(rects) >= 2 and gw < gh:
        return all(max(r[2] - r[0], r[3] - r[1]) <= 1.6 * ch for r in rects) and all(
            tb._overlap_ratio(a[1], a[3], b[1], b[3]) >= 0.5 for a in rects for b in rects
        )
    return False


def _join_repeated(blocks: list, page: _Page) -> list:
    """The model sometimes reads the last column of a block again at the start of the next one: the two
    are one utterance, and the repeated words are written once."""
    result: list = []
    for block in blocks:
        prev = result[-1] if result else None
        if prev is not None and not prev.is_sfx and not block.is_sfx and prev.rects and block.rects and prev.box_2d is None and block.box_2d is None:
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


def _keep_column_tails(before: list[int], after: list[int], columns: list, page: _Page) -> list[int]:
    """よくな / !!: what the model listed in a column, standing right under a part of it that was kept while
    that part is too short for the column's text, is the rest of the column even outside the model's box."""
    restore: set[int] = set()
    for text, marks in columns:
        kept = [page.rects[i] for i in marks if i in after and i not in page.chains]
        if not kept or _char_capacity(kept) >= tb._text_len(text):
            continue
        for i in marks:
            if i not in before or i in after or i in page.chains:
                continue
            r = page.rects[i]
            if any(
                min(r[2], k[2]) - max(r[0], k[0]) >= 0.5 * (r[2] - r[0]) and r[2] - r[0] <= 1.2 * (k[2] - k[0])
                and 0 <= r[1] - k[3] <= 3.0 * page.ch
                for k in kept
            ):
                restore.add(i)
    return [i for i in before if i in after or i in restore]


def _own_numbers(named: list[int], others: set[int], text: str, guess: tuple, page: _Page) -> list[int]:
    """The model's box has slid sideways, onto a neighbouring item or onto blank paper: the numbers only
    this item names, level with that box, close to it and big enough for its text, are the better witness."""
    mine = [
        i for i in named if i not in others and i not in page.chains
        and min(page.rects[i][3], guess[3]) - max(page.rects[i][1], guess[1]) >= 0.5 * (page.rects[i][3] - page.rects[i][1])
    ]
    under = [j for j, r in enumerate(page.rects) if tb._inter(r, guess) >= 0.5 * _area(r)]
    slid = not under or any(j in others and tb._inter(page.rects[j], guess) >= 0.6 * _area(page.rects[j]) for j in under)
    if not mine or not slid or any(tb._rect_gap(page.rects[i], guess) > 4.0 * page.ch for i in mine):
        return []
    return mine if _char_capacity([page.rects[i] for i in mine]) >= 0.7 * tb._text_len(text) else []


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


def _drop_faint_columns(block: _Block, page: _Page) -> None:
    """A thin drawn stroke named along with the text shows up as one ink column too many and spoils the
    pairing. It goes only when, without the faint candidates, the ink still shows every column the model read."""
    if len(block.columns) < 2 or len(_ink_columns(block, page)) <= len(block.columns):
        return
    chains = {page.rects[i] for i in page.chains}
    shades = sorted(_blackness(r, page) for r in block.rects if r not in chains)
    if not shades:
        return
    limit = min(SPIKE_BLACKNESS, 0.6 * shades[len(shades) // 2])  # faint beside the block's own lettering
    solid = [r for r in block.rects if r in chains or _blackness(r, page) >= limit]
    if len(solid) < len(block.rects) and len(_ink_columns(replace(block, rects=solid), page)) >= len(block.columns):
        block.rects = solid


def _split_block(block: _Block, page: _Page) -> list[_Block]:
    if _HAS_DOTS.search(block.text) and len(re.sub(r"[…‥・.\s!?！？]", "", block.text)) == 1:
        return [block]  # a long pause and a single syllable
    if _is_horizontal(block):
        return [block]
    block.columns = _join_stacked_entries(block.columns, page)
    _drop_faint_columns(block, page)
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
    groups = layout.split_columns([(text, box) for text, box, _ in columns], page.ch, gray=page.gray, guess=block.guess)
    if len(groups) < 2:
        return [block]
    parts = [
        (_join_wrapped(columns[k][0] for k in group), [r for k in group for r in columns[k][2]])
        for group in groups
    ]
    return _with_loose_dots(block, _run_on(parts, page), page)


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


def _horizontal_pair_mergeable(first: _Block, second: _Block, page: _Page) -> bool:
    """Conservatively merge two stacked horizontal lines in the same bubble when there is no wall."""
    a, b = _union_all(first.rects), _union_all(second.rects)
    marks_horizontal = (
        all(r[2] - r[0] >= 1.2 * (r[3] - r[1]) for r in first.rects)
        and all(r[2] - r[0] >= 1.2 * (r[3] - r[1]) for r in second.rects)
    )
    if not (marks_horizontal or (_is_latin_block(first.text) and _is_latin_block(second.text))):
        return False
    top_text, top_box, bot_box = (first.text, a, b) if (a[1] + a[3]) <= (b[1] + b[3]) else (second.text, b, a)
    if layout._SENTENCE_END.search(top_text.strip()):
        return False
    if _is_latin_block(top_text) and top_text.strip().endswith("."):
        return False
    top_h, bot_h = top_box[3] - top_box[1], bot_box[3] - bot_box[1]
    if max(top_h, bot_h) / max(1.0, min(top_h, bot_h)) > 1.6:
        return False
    if tb._overlap_ratio(top_box[0], top_box[2], bot_box[0], bot_box[2]) < 0.5:
        return False
    gap = bot_box[1] - top_box[3]
    if not (-0.1 * min(top_h, bot_h) <= gap <= 1.05 * min(top_h, bot_h)):
        return False
    return not layout.has_horizontal_ink_wall(page.gray, top_box, bot_box)


def _mergeable(first: _Block, second: _Block, panels: list, page: _Page) -> bool:
    if not first.rects or not second.rects or first.box_2d or second.box_2d:
        return False
    if _DOTS_ONLY.match(first.text) or _DOTS_ONLY.match(second.text):
        return False
    if layout.panel_index(panels, _union_all(first.rects)) != layout.panel_index(panels, _union_all(second.rects)):
        return False
    if _horizontal_pair_mergeable(first, second, page):
        return True
    if _is_latin_block(first.text) or _is_latin_block(second.text):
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
                if first.is_sfx or second.is_sfx or not _mergeable(first, second, panels, page):
                    continue
                a, b = _union_all(first.rects), _union_all(second.rects)
                horiz = _horizontal_pair_mergeable(first, second, page)
                title = _is_display_block(first, page) and _is_display_block(second, page)
                if horiz:
                    if (b[1] + b[3]) < (a[1] + a[3]):
                        first, second = second, first
                elif not title and b[0] + b[2] > a[0] + a[2] and tb._overlap_ratio(a[1], a[3], b[1], b[3]) >= 0.5:
                    first, second = second, first
                guess = None
                if first.guess is not None and second.guess is not None:
                    guess = tb._union(first.guess, second.guess)
                display = _is_display_block(first, page) and _is_display_block(second, page)
                sep = " " if (horiz and _is_latin_block(first.text) and _is_latin_block(second.text)) else ""
                blocks[i] = _Block(
                    first.text + sep + second.text, guess, first.rects + second.rects, [],
                    keep_guess=display or first.keep_guess or second.keep_guess,
                    ruby=first.ruby + second.ruby,
                )
                del blocks[j]
                changed = True
                break
            if changed:
                break
    return blocks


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
    def squash(value: str) -> str:
        return re.sub(r"\s+", "", value)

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
    def squash(value: str) -> str:
        return re.sub(r"\s+", "", value)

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


def _absorb_echoes(blocks: list, page: _Page) -> list:
    """A column read twice (once inside its sentence, once on its own) is one column: keep the sentence
    and give it the column's ink."""
    kept: list = []
    for block in blocks:
        host = next(
            (
                other for other in kept
                if block.is_sfx == other.is_sfx
                and 4 <= tb._text_len(block.text) < tb._text_len(other.text) and other.text.endswith(block.text)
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
        if not block.is_sfx and block.text.startswith("・") and result and not result[-1].is_sfx and _DOTS_ONLY.match(result[-1].text):
            pause = result.pop()
            block.text = pause.text + block.text.lstrip("・")
        result.append(block)
    return result


def _read_extras(
    raw_text: str,
    include_sfx: bool = False,
) -> list[tuple[list[int], bool, list[tuple[list[int], str]], list[tuple[str, str]], bool]]:
    """(marks, dropped, columns, ruby, is_sfx) for every element that parse_ocr_response_items keeps, in the same order."""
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
        is_sfx = elem.get("sfx") is True
        dropped = (is_sfx and not include_sfx) or (elem.get("incidental") is True and not spoken)
        extras.append((marks, dropped, columns, ruby, is_sfx))
    return extras
