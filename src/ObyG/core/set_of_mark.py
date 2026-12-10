"""Set-of-Mark OCR: classic image processing finds candidate text columns, draws numbered rectangles
on a copy of the page, and Gemini reads the clean page while naming the marks of each text block.

Box positions then come from real ink instead of coordinates guessed by the model.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from typing import Any

from PIL import Image

from ObyG.core import furigana
from ObyG.core import reading_layout as layout
from ObyG.core import text_boxes as tb
from ObyG.core.image_utils import _encode_clean_image_bytes, _open_rgb_with_orientation
from ObyG.core.prompts import (
    RUBY_PROMPT,
    SOM_PROMPT,
    SOM_PROMPT_SFX,
    BatchSomPage,
    BatchSomRubyPage,
    SomOcrItem,
    SomRubyOcrItem,
    build_multi_page_som_prompt,
    format_sfx_text,
    parse_ocr_response_items,
)
from ObyG.core.som_box_repair import (
    _absorb_bang,
    _absorb_ellipsis_below,
    _absorb_right_furigana,
    _absorb_tail,
    _below_avatar,
    _beside_portrait,
    _box_from_marks,
    _column_tail,
    _dots_in_box,
    _fit_to_guess,
    _follow_dot_tail,
    _framed_label,
    _halo_lettering,
    _ink_extent,
    _light_ink_in_box,
    _plate_row,
    _repair_box,
    _sign_box,
    _touching_ink,
    _trim_art_sides,
    _trim_overlapping_titles,
    _under_icon,
    _whole_dot_lines,
    _widen_line,
)
from ObyG.core.som_candidates import (
    _grow_halo_chain,
    _holds_big_glyphs,
    _physical_columns,
    _stepped_parts,
    _wide_dot_chains,
    draw_marks,
    find_columns,
    find_dot_chains,
    join_dotted_columns,
    marks_supported,
    save_raw_response,
)
from ObyG.core.som_grouping import (
    _absorb_echoes,
    _choose_text,
    _columns_in_text_order,
    _covered_columns,
    _dot_columns,
    _dots_read_off_art,
    _drop_above_leading_dots,
    _drop_below_closing_dots,
    _drop_beyond_wall,
    _drop_outliers,
    _drop_slivers_above,
    _forgotten_columns,
    _in_reading_order,
    _is_art_reading,
    _join_repeated,
    _join_split_pauses,
    _keep_column_tails,
    _keep_marks,
    _keep_named_columns,
    _marks_in_box,
    _own_numbers,
    _merge_blocks,
    _missing_ellipses,
    _read_extras,
    _side_dots,
    _split_block,
    _supplement_marks_in_box,
    _swallowed_art,
)
from ObyG.core.som_types import (
    DISPLAY_GLYPH_RATIO,
    MARKED_IMAGE_SIDE,
    SPIKE_BLACKNESS,
    _DIGITS_ONLY,
    _DOTS_ONLY,
    _HAS_DOTS,
    _LATIN_PREFIX,
    _LONE_KANA,
    _LONE_SMALL_KANA,
    _POLITE_END,
    _SCRAWLED_SYMBOLS,
    _SCRIBBLE,
    _Block,
    _Page,
    _area,
    _iou,
    _is_display_block,
    _is_latin_block,
    _px,
    _union_all,
    collapse_letter_spacing,
    strip_leaked_mark_number,
)


@dataclass
class OcrRequest:
    """One page prepared for a Set-of-Mark call."""

    contents: list[Any]
    schema: Any
    page: _Page
    include_sfx: bool = False

    def parse(self, raw_text: str) -> tuple[list[dict[str, Any]], bool]:
        """Return (items with box_2d, has_invalid_box) from the model's JSON answer."""
        return resolve_response(raw_text, self.page, include_sfx=self.include_sfx)


def build_request(
    image_path: Any,
    target_size: int,
    furigana: bool = False,
    include_sfx: bool = False,
) -> OcrRequest | None:
    """Prepare the two-image request for a page, or None when no candidate column was found."""
    from google.genai import types

    rgb_img, orientation = _open_rgb_with_orientation(image_path)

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

    clean, mime = _encode_clean_image_bytes(rgb_img, image_path, orientation, target_size=target_size)

    prompt_body = SOM_PROMPT_SFX if include_sfx else SOM_PROMPT
    contents = [
        "IMAGE 1 (clean page):",
        types.Part.from_bytes(data=clean, mime_type=mime),
        "IMAGE 2 (marked page):",
        types.Part.from_bytes(data=marked_buf.getvalue(), mime_type="image/jpeg"),
        prompt_body + (RUBY_PROMPT if furigana else ""),
    ]
    return OcrRequest(
        contents,
        list[SomRubyOcrItem] if furigana else list[SomOcrItem],
        page,
        include_sfx=include_sfx,
    )


@dataclass
class MultiPageSomRequest:
    """Multiple pages combined into one Set-of-Mark request."""

    contents: list[Any]
    schema: Any
    slot_requests: dict[int, OcrRequest]
    plain_slots: list[int]


def build_multi_page_request(
    image_paths: list[Any],
    target_size: int,
    furigana: bool = False,
    include_sfx: bool = False,
) -> MultiPageSomRequest | None:
    """Prepare a multi-page Set-of-Mark request when >= 2 pages have detected columns."""
    slot_requests: dict[int, OcrRequest] = {}
    plain_slots: list[int] = []
    contents: list[Any] = []

    for slot_idx, image_path in enumerate(image_paths):
        try:
            req = build_request(image_path, target_size, furigana=furigana, include_sfx=include_sfx)
        except Exception:
            req = None
        if req is None:
            plain_slots.append(slot_idx)
            continue
        slot_requests[slot_idx] = req
        contents.extend(
            [
                f"PAGE {slot_idx} — IMAGE 1 (clean page):",
                req.contents[1],
                f"PAGE {slot_idx} — IMAGE 2 (marked page):",
                req.contents[3],
            ]
        )

    if len(slot_requests) < 2:
        return None

    prompt_body = (SOM_PROMPT_SFX if include_sfx else SOM_PROMPT) + (RUBY_PROMPT if furigana else "")
    contents.append(build_multi_page_som_prompt(prompt_body, len(image_paths)))
    schema = list[BatchSomRubyPage] if furigana else list[BatchSomPage]
    return MultiPageSomRequest(
        contents=contents,
        schema=schema,
        slot_requests=slot_requests,
        plain_slots=plain_slots,
    )


def resolve_response(
    raw_text: str,
    page: _Page,
    include_sfx: bool = False,
) -> tuple[list[dict[str, Any]], bool]:
    """Turn the model's JSON into OCR items. Gemini supplies the text and which marks it lies on; code
    decides boxes, where utterances split or join (from column distance) and the panel reading order."""
    parsed, _ = parse_ocr_response_items(raw_text)
    extras = _read_extras(raw_text, include_sfx=include_sfx)
    extras += [([], False, [], [], False)] * (len(parsed) - len(extras))   # (marks, dropped, columns, ruby, is_sfx)
    H, W = page.gray.shape
    for k, (entry, (marks, dropped, columns, entry_ruby, is_sfx)) in enumerate(zip(parsed, extras)):
        text = entry["text"].strip()
        if dropped and not is_sfx and (
            _POLITE_END.search(text)  # a handwritten remark flagged as incidental
            or (tb._text_len(text) <= 4 and entry["box_2d"] is not None
                and (_framed_label(_px(entry["box_2d"], W, H), page) or _under_icon(_px(entry["box_2d"], W, H), page)))
            or (tb._text_len(text) <= 4 and any(1 <= m <= len(page.rects) for m in marks)
                and _framed_label(_union_all([page.rects[m - 1] for m in marks if 1 <= m <= len(page.rects)]), page))
        ):
            extras[k] = (marks, False, columns, entry_ruby, is_sfx)
    claimed = {
        m - 1 for entry, (marks, dropped, _, _, _) in zip(parsed, extras)
        if not dropped and not _LONE_KANA.match(entry["text"].strip())
        for m in marks if 1 <= m <= len(page.rects)
        # a dotted line named for a text without dots stays free for the block it belongs to
        and (m - 1 not in page.chains or _HAS_DOTS.search(entry["text"]) or entry["box_2d"] is None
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

    for index, (entry, (marks, dropped, entry_columns, entry_ruby, is_sfx)) in enumerate(zip(parsed, extras)):
        if dropped or (not is_sfx and _SCRAWLED_SYMBOLS.match(entry["text"])):  # sound effects (unless include_sfx), writing on drawn objects
            continue
        entry_columns = _columns_in_text_order(entry_columns, entry["text"], page.rects)
        text = strip_leaked_mark_number(collapse_letter_spacing(_choose_text(entry["text"], entry_columns)))
        if _LATIN_PREFIX.match(text) and len(re.sub(r"\s+", "", _LATIN_PREFIX.sub("", text))) >= 3:
            text = re.sub(r"\s+", "", _LATIN_PREFIX.sub("", text))
        guess = _px(entry["box_2d"], W, H) if entry["box_2d"] is not None else None
        is_margin_digits = _DIGITS_ONLY.match(text) and (guess is None or guess[1] < 0.06 * H or guess[3] > 0.94 * H)
        if not is_sfx and (_SCRIBBLE.match(text.strip()) or _LONE_KANA.match(text) or is_margin_digits or _LONE_SMALL_KANA.match(re.sub(r"\s+", "", text))):  # scores, page numbers and other figures drawn into the art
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

        if not is_sfx and _DOTS_ONLY.match(text) and _dots_read_off_art(selected, guess, page):
            continue
        if not is_sfx and _is_art_reading(selected, text, guess, page):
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
        selected = _keep_column_tails(named, kept, columns, page) if kept else kept
        if not selected and guess is not None and named:
            others = {
                m - 1 for k, (ms, gone, _, _, _) in enumerate(extras[:len(parsed)]) if k != index and not gone
                for m in ms if 1 <= m <= len(page.rects)
            }
            selected = _own_numbers(named, others, text, guess, page)
        if not selected and guess is not None:
            selected = _marks_in_box(text, guess, page, claimed)
            claimed.update(selected)
        elif selected and guess is not None:
            sup = _supplement_marks_in_box(selected, text, guess, page, claimed)
            if sup:
                selected = selected + sup
                claimed.update(sup)
        if not selected:  # nothing usable: fall back to Gemini's own box
            has_invalid = has_invalid or guess is None
            blocks.append(_Block(text, guess, [], [], ruby=list(entry_ruby), is_sfx=is_sfx))
            continue
        text, columns = _in_reading_order(text, [(t, [i for i in ms if i in selected]) for t, ms in columns], page) \
            if all(any(i in selected for i in ms) for _, ms in columns) else (text, columns)
        extra = _forgotten_columns(selected, text, page, claimed)
        extra += _covered_columns(selected + extra, guess, page, claimed | set(extra))
        extra += _side_dots(selected + extra, text, page, claimed | set(extra))
        claimed.update(extra)
        block = _Block(text, guess, [page.rects[i] for i in selected + extra], columns, ruby=list(entry_ruby), is_sfx=is_sfx)
        dotted = [i for i in selected if i in page.chains]
        if dotted and guess is not None and not any(tb._inter(page.rects[i], guess) for i in selected if i not in page.chains):
            # every non-dot mark misses Gemini's box: the lettering itself is invisible to the detector
            block.rects = [r for r in block.rects if any(r == page.rects[i] for i in dotted)]
            block.keep_guess, block.columns = True, []
        if dotted and not _HAS_DOTS.search(text):  # dotted lines were marked but left out of the text
            before, after = _missing_ellipses(selected, dotted, page)
            if before or after:
                block.text = before + text + after
                block.keep_guess = tb._text_len(text) <= 4
                block.columns = []
        if block.is_sfx:
            blocks.append(block)
        else:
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
            box = _absorb_right_furigana(box, block.text, page)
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
            gx1, gy1 = max(0, int(asked[0])), max(0, int(asked[1]))
            gx2, gy2 = min(W, int(round(asked[2]))), min(H, int(round(asked[3])))
            gcrop = page.gray[gy1:gy2, gx1:gx2]
            if gcrop.size and float(tb.np.median(gcrop)) < 155:
                light = _light_ink_in_box(asked, new["text"], page)
                if light is not None:
                    better = light
                elif float(gcrop.mean()) < 105 or _area(current) < 0.55 * _area(asked):
                    better = asked
            if tb._text_len(new["text"]) >= 6 and asked[3] - asked[1] > asked[2] - asked[0]:
                outlined = _halo_lettering(asked, page)
                if outlined is not None and _area(outlined) >= 0.6 * _area(asked) and tb._inter(outlined, asked) >= 0.8 * _area(outlined):
                    better = outlined
            items[i] = {**new, "box_2d": to_box_2d(better)} if better != current else new
    for i in unmarked:  # blocks without marks get the same finishing touches
        if items[i]["box_2d"]:
            box = _px(items[i]["box_2d"], W, H)
            done = _absorb_tail(_absorb_ellipsis_below(_absorb_bang(box, items[i]["text"], page), items[i]["text"], page), page)
            done = _absorb_right_furigana(done, items[i]["text"], page)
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
        if idx < len(blocks) and blocks[idx].is_sfx:
            item["text"] = format_sfx_text(item["text"])
    return ordered, has_invalid
