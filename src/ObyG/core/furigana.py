"""Furigana kept inline in the text as Aozora-style ruby: 成績《せいせき》, or ｜base《reading》 when the
base is not simply the preceding run of kanji."""

from __future__ import annotations

import re
from typing import Any, Callable, Iterable

_KANJI = r"[\u3400-\u4dbf\u4e00-\u9fff々〆ヵヶ]"
_RUBY = re.compile(rf"[｜|]([^《》｜|]+)《([^《》]+)》|({_KANJI}+)《([^《》]+)》")


def parse_segments(text: str) -> list[tuple[str, str | None]]:
    """Split annotated text into (base, reading) pieces; plain text has reading None."""
    segments: list[tuple[str, str | None]] = []
    last = 0
    for match in _RUBY.finditer(text):
        if match.start() > last:
            segments.append((text[last:match.start()], None))
        base = match.group(1) or match.group(3)
        reading = match.group(2) or match.group(4)
        segments.append((base, reading))
        last = match.end()
    if last < len(text):
        segments.append((text[last:], None))
    return segments


def strip_ruby(text: str) -> str:
    """Return the text without furigana notation."""
    return "".join(base for base, _ in parse_segments(text))


def annotate(text: str, pairs: list[tuple[str, str]]) -> str:
    """Insert each (base, reading) at the next unannotated occurrence of base. Pairs that are used are
    removed from the list, so one list can be shared by all items of a page."""
    segments = parse_segments(text)
    for pair in list(pairs):
        base, reading = pair
        for k, (chunk, existing) in enumerate(segments):
            at = chunk.find(base) if existing is None else -1
            if at < 0:
                continue
            replacement = [(chunk[:at], None), (base, reading), (chunk[at + len(base):], None)]
            segments[k:k + 1] = [s for s in replacement if s[0]]
            pairs.remove(pair)
            break
    return join_segments(segments)


def join_segments(segments: Iterable[tuple[str, str | None]]) -> str:
    """Write (base, reading) pieces back as annotated text."""
    out = ""
    for base, reading in segments:
        if reading is None:
            out += base
            continue
        plain_kanji_run = re.fullmatch(f"{_KANJI}+", base) and not re.search(f"{_KANJI}$", out)
        out += f"{base}《{reading}》" if plain_kanji_run else f"｜{base}《{reading}》"
    return out


class PageRuby:
    """Furigana of one page, held apart from the text so that its lines are plain while being edited."""

    def __init__(self) -> None:
        self.lines: dict[str, str] = {}                    # plain line -> the same line annotated
        self.pairs: list[tuple[str, str]] = []             # every (base, reading), for lines edited since

    def take(self, items: list[dict]) -> list[dict]:
        """Return the items with plain text, remembering the furigana they carried."""
        plain_items = []
        for item in items:
            text = str(item.get("text", ""))
            found = [(base, reading) for base, reading in parse_segments(text) if reading is not None]
            if found:
                self.lines[strip_ruby(text)] = text
                self.pairs.extend(found)
                item = {**item, "text": strip_ruby(text)}
            plain_items.append(item)
        return plain_items

    def restore(self, items: list[dict]) -> list[dict]:
        """Return copies of the items with furigana written back into their text."""
        texts = [str(item.get("text", "")) for item in items]
        spare = list(self.pairs)
        for text in texts:
            for base, reading in parse_segments(self.lines.get(text, "")):
                if (base, reading) in spare:
                    spare.remove((base, reading))
        return [{**item, "text": self.lines.get(text) or annotate(text, spare)} for item, text in zip(items, texts)]


def clean_pairs(raw: Iterable[Any]) -> list[tuple[str, str]]:
    """Validate the model's ruby entries."""
    pairs = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        base, reading = str(entry.get("base", "")).strip(), str(entry.get("reading", "")).strip()
        printed = re.search(f"{_KANJI}|[0-9０-９A-Za-z]", base)  # kana never carries furigana here
        if base and reading and printed and base != reading and not re.search(r"[《》｜|]", base + reading):
            pairs.append((base, reading))
    return pairs


def layout_ruby(
    text: str,
    max_width: float,
    measure_base: Callable[[str], float],
    measure_ruby: Callable[[str], float],
) -> list[list[tuple[float, float, str, str | None]]]:
    """Wrap annotated text into lines of (x, width, base, reading). A base with a reading never breaks."""
    units: list[tuple[str, str | None]] = []
    for base, reading in parse_segments(text):
        units.extend([(base, reading)] if reading is not None else [(ch, None) for ch in base])
    lines: list[list[tuple[float, float, str, str | None]]] = [[]]
    x = 0.0
    for base, reading in units:
        width = max(measure_base(base), measure_ruby(reading) if reading else 0.0)
        if lines[-1] and x + width > max_width:
            lines.append([])
            x = 0.0
        lines[-1].append((x, width, base, reading))
        x += width
    return lines
