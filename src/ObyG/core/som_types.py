"""Shared dataclasses, constants, regexes, and pure geometry/text helpers for Set-of-Mark OCR."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ObyG.core import text_boxes as tb

SPIKE_BLACKNESS = 0.1         # an oversized mark paler than this in true black is a burst, not a character
MARKED_IMAGE_SIDE = 1200      # shortest side of the numbered copy sent to the model
DISPLAY_GLYPH_RATIO = 0.06    # a mark this thick (vs page height) is title lettering the detector only partly sees

_LEAKED_NUMBER = re.compile(r"(?<=[！？!?…。])\s*[0-9０-９]{1,3}$")
_ENDS_WITH_DOTS = re.compile(r"(…|‥|\.\.|・・)\s*$")
_PLACE_SIGN = re.compile(r"(図書館|学園|学校|病院|書店|会館|公園|駅)\s*$")
_ENDS_WITH_BANG = re.compile(r"[！!？?]\s*$")
_HAS_DOTS = re.compile(r"…|‥|\.\.|・・")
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
_SCRAWLED_SYMBOLS = re.compile(r"^\s*(OX|XO|[○〇◯×ロ□]{2}|[○〇◯]×|×[○〇◯])")  # stand-in writing on drawn books
_POLITE_END = re.compile(r"(ます|ました|です|でした)[よね]?[！!。…\s]*$")
_PUNCT_END = re.compile(r"[、。？?！!]\s*$")
_RUNS_ON = re.compile(r"、$")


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
class _Block:
    """One utterance on its way to becoming an OCR item."""

    text: str
    guess: tuple | None
    rects: list                              # candidate columns (pixel rects)
    columns: list                            # [(text, [rect indices])] as the model listed them
    box_2d: list[int] | None = None          # set when the box is already final
    keep_guess: bool = False                 # the guess covers text the marks cannot
    ruby: list[tuple[str, str]] = field(default_factory=list)


def strip_leaked_mark_number(text: str) -> str:
    """Remove a mark number the model sometimes appends after closing punctuation (寂しかった！！３)."""
    return _LEAKED_NUMBER.sub("", text)


def _px(box_2d: list[int], W: int, H: int) -> tuple[float, float, float, float]:
    y1, x1, y2, x2 = box_2d
    return (x1 / 1000 * W, y1 / 1000 * H, x2 / 1000 * W, y2 / 1000 * H)


def _area(r: tuple[float, float, float, float]) -> float:
    return max(1.0, (r[2] - r[0]) * (r[3] - r[1]))


def _union_all(rects: list) -> tuple:
    box = rects[0]
    for r in rects[1:]:
        box = tb._union(box, r)
    return box


def _near(a: tuple, b: tuple, reach: float) -> bool:
    return tb._rect_gap(a, b) <= reach


def _iou(a: tuple, b: tuple) -> float:
    inter = tb._inter(a, b)
    return inter / max(1.0, _area(a) + _area(b) - inter)


def _char_capacity(rects: list) -> float:
    """Characters the columns can hold: length of each column in units of its own width."""
    return sum(max(r[2] - r[0], r[3] - r[1]) / max(1.0, min(r[2] - r[0], r[3] - r[1])) for r in rects)


def _blackness(rect: tuple, page: _Page) -> float:
    """Share of truly black pixels: printed characters have plenty, the grey streaks of a burst almost none."""
    crop = page.gray[int(rect[1]):int(rect[3]), int(rect[0]):int(rect[2])]
    return float((crop < 100).mean()) if crop.size else 0.0


def _is_latin_block(text: str) -> bool:
    """True when the block is mostly ASCII Latin letters (English multi-line dialogue)."""
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.isascii() for c in letters) >= 0.7 * len(letters)


def _is_display_block(block: _Block, page: _Page) -> bool:
    """Title-sized lettering, judged from how much page Gemini's box spends per character."""
    if block.guess is None:
        return False
    return (_area(block.guess) / max(1, tb._text_len(block.text))) ** 0.5 >= 3.0 * page.ch


def _join_wrapped(parts: Any) -> str:
    """Join the pieces of a wrapped block: Japanese runs on directly, Latin words keep a space."""
    joined = ""
    for part in parts:
        if joined and part and re.match(r"[A-Za-z0-9,.!?)\]'\"]", joined[-1]) and re.match(r"[A-Za-z0-9(\['\"]", part[0]):
            joined += " "
        joined += part
    return joined


def collapse_letter_spacing(text: str) -> str:
    """'M a o - s a m a ,  R e' -> 'Mao-sama, Re' (widely tracked Latin titles)."""
    tokens = text.split()
    if len(tokens) < 6 or sum(1 for t in tokens if len(t) == 1) < 0.8 * len(tokens) or not re.search(r"[A-Za-z]", text):
        return text
    words = [w.replace(" ", "") for w in re.split(r"\s{2,}", text.strip())]
    return " ".join(words) if len(words) > 1 else text
