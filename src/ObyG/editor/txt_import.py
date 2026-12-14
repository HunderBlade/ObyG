"""Reverse parser for ObyG exported .txt files and checkpoint text sync."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from ObyG.editor.export import _strip_bilingual_suffix
from ObyG.workspace.checkpoints import BatchCheckpoint
from ObyG.workspace.config import (
    DEFAULT_EXPORT_JP_PREFIX,
    DEFAULT_EXPORT_PAIR_SEPARATOR,
    DEFAULT_EXPORT_VI_PREFIX,
    EXPORT_SOURCE_SUFFIX_BY_LANG,
)

_PAGE_HEADER_RE = re.compile(r"^/([^\s/].*)$")
_LINE_NUMBER_RE = re.compile(r"^(\d+)\.\s+(.*)$")
_SOURCE_LANG_SUFFIXES = tuple(
    dict.fromkeys([*(s for s in EXPORT_SOURCE_SUFFIX_BY_LANG.values() if s != "_vi"), "_src"])
)


@dataclass(frozen=True)
class ParsedTxtChapter:
    """Structured chapter data reconstructed from exported .txt file(s)."""

    pages: dict[str, list[dict[str, Any]]]
    has_translation: bool
    source_txt_paths: tuple[Path, ...]


def _split_page_blocks(raw_text: str) -> list[tuple[str, list[str]]]:
    """Split exported .txt content into [(page_label, raw_lines), ...]."""
    normalized = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks: list[tuple[str, list[str]]] = []
    current_label: str | None = None
    current_lines: list[str] = []

    for line in normalized.split("\n"):
        if not line.startswith("//"):
            match = _PAGE_HEADER_RE.match(line)
            if match:
                if current_label is not None:
                    blocks.append((current_label, current_lines))
                current_label = match.group(1).strip()
                current_lines = []
                continue
        if current_label is not None:
            current_lines.append(line)

    if current_label is not None:
        blocks.append((current_label, current_lines))
    return blocks


def _trim_outer_blank_lines(lines: list[str]) -> list[str]:
    start = 0
    end = len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def _strip_optional_line_num(line: str, include_line_numbers: bool) -> str:
    if not include_line_numbers:
        return line
    match = _LINE_NUMBER_RE.match(line)
    return match.group(2) if match else line


def _parse_interleaved_block(
    lines: list[str],
    *,
    jp_prefix: str,
    vi_prefix: str,
    pair_separator: str,
    include_line_numbers: bool,
) -> list[dict[str, Any]]:
    body = _trim_outer_blank_lines(lines)
    if not body:
        return []

    sep_token = pair_separator if pair_separator not in ("none", "blank", "") else None
    groups: list[list[str]] = []
    current_group: list[str] = []

    for raw in body:
        stripped = raw.strip()
        if sep_token is not None and stripped == sep_token:
            if current_group:
                groups.append(current_group)
                current_group = []
            continue
        if pair_separator == "blank" and not stripped:
            if current_group:
                groups.append(current_group)
                current_group = []
            continue
        if not stripped:
            continue
        if pair_separator in ("none", "") and jp_prefix and current_group:
            cand = _strip_optional_line_num(raw, include_line_numbers)
            if cand.startswith(jp_prefix):
                groups.append(current_group)
                current_group = []
        current_group.append(raw)

    if current_group:
        groups.append(current_group)

    items: list[dict[str, Any]] = []
    for idx, grp in enumerate(groups, start=1):
        jp_parts: list[str] = []
        vi_parts: list[str] = []
        for g_idx, raw in enumerate(grp):
            cand = _strip_optional_line_num(raw, include_line_numbers)
            if jp_prefix and cand.startswith(jp_prefix):
                jp_parts.append(cand[len(jp_prefix):].strip())
            elif vi_prefix and cand.startswith(vi_prefix):
                vi_parts.append(cand[len(vi_prefix):].strip())
            elif g_idx == 0 and not jp_prefix and not vi_parts:
                jp_parts.append(cand.strip())
            else:
                vi_parts.append(cand.strip())

        entry: dict[str, Any] = {"id": idx, "text": "\n".join(p for p in jp_parts if p)}
        vi_joined = "\n".join(p for p in vi_parts if p)
        if vi_joined:
            entry["vi_text"] = vi_joined
        if entry["text"] or vi_joined:
            items.append(entry)
    return items


def _parse_monolingual_block(lines: list[str]) -> list[str]:
    return [line.strip() for line in _trim_outer_blank_lines(lines) if line.strip()]


def _looks_interleaved(
    blocks: list[tuple[str, list[str]]],
    txt_file: Path,
    jp_prefix: str,
    include_line_numbers: bool,
) -> bool:
    if txt_file.stem.lower().endswith("_bilingual"):
        return True
    if not jp_prefix:
        return False
    for _, lines in blocks:
        for line in lines:
            if not line.strip():
                continue
            cand = _strip_optional_line_num(line, include_line_numbers)
            if cand.startswith(jp_prefix):
                return True
    return False


def find_bilingual_pair_files(txt_file: Path) -> tuple[Path, Path] | None:
    stem = txt_file.stem
    lower_stem = stem.lower()
    suffix = txt_file.suffix or ".txt"
    base = _strip_bilingual_suffix(stem)
    if base == stem:
        return None

    if lower_stem.endswith("_vi"):
        for src_suf in _SOURCE_LANG_SUFFIXES:
            cand = txt_file.with_name(f"{base}{src_suf}{suffix}")
            if cand.is_file():
                return cand, txt_file
        return None

    for src_suf in _SOURCE_LANG_SUFFIXES:
        if lower_stem.endswith(src_suf):
            vi_cand = txt_file.with_name(f"{base}_vi{suffix}")
            if vi_cand.is_file():
                return txt_file, vi_cand
            return None
    return None


_find_bilingual_pair_files = find_bilingual_pair_files


def parse_exported_txt(
    txt_path: str | Path,
    *,
    jp_prefix: str = DEFAULT_EXPORT_JP_PREFIX,
    vi_prefix: str = DEFAULT_EXPORT_VI_PREFIX,
    pair_separator: str = DEFAULT_EXPORT_PAIR_SEPARATOR,
    include_line_numbers: bool = False,
) -> ParsedTxtChapter:
    """Parse ObyG-exported .txt (monolingual, interleaved, or paired bilingual) into pages."""
    target = Path(txt_path)
    if not target.is_file():
        raise FileNotFoundError(f"Không tìm thấy file .txt: {target}")

    pair = find_bilingual_pair_files(target)
    if pair is not None:
        jp_file, vi_file = pair
        jp_blocks = _split_page_blocks(jp_file.read_text(encoding="utf-8"))
        vi_blocks = _split_page_blocks(vi_file.read_text(encoding="utf-8"))
        if jp_blocks and vi_blocks:
            vi_by_label = {label: _parse_monolingual_block(lines) for label, lines in vi_blocks}
            pages: dict[str, list[dict[str, Any]]] = {}
            has_trans = False
            for label, jp_raw_lines in jp_blocks:
                jp_lines = _parse_monolingual_block(jp_raw_lines)
                vi_lines = vi_by_label.get(label, [])
                count = max(len(jp_lines), len(vi_lines))
                items: list[dict[str, Any]] = []
                for idx in range(count):
                    jp_val = jp_lines[idx] if idx < len(jp_lines) else ""
                    vi_val = vi_lines[idx] if idx < len(vi_lines) else ""
                    entry: dict[str, Any] = {"id": idx + 1, "text": jp_val}
                    if vi_val:
                        entry["vi_text"] = vi_val
                        has_trans = True
                    items.append(entry)
                pages[label] = items
            return ParsedTxtChapter(
                pages=pages,
                has_translation=has_trans,
                source_txt_paths=(jp_file, vi_file),
            )

    raw_text = target.read_text(encoding="utf-8")
    blocks = _split_page_blocks(raw_text)
    if not blocks:
        raise ValueError("File .txt không đúng định dạng ObyG (thiếu tiêu đề trang /<tên_ảnh>).")

    if _looks_interleaved(blocks, target, jp_prefix, include_line_numbers):
        pages = {}
        has_trans = False
        for label, lines in blocks:
            items = _parse_interleaved_block(
                lines,
                jp_prefix=jp_prefix,
                vi_prefix=vi_prefix,
                pair_separator=pair_separator,
                include_line_numbers=include_line_numbers,
            )
            if any(it.get("vi_text") for it in items):
                has_trans = True
            pages[label] = items
        return ParsedTxtChapter(
            pages=pages,
            has_translation=has_trans,
            source_txt_paths=(target,),
        )

    is_vi_only = target.stem.lower().endswith("_vi")
    pages = {}
    for label, lines in blocks:
        text_lines = _parse_monolingual_block(lines)
        if is_vi_only:
            pages[label] = [
                {"id": idx + 1, "text": "", "vi_text": line}
                for idx, line in enumerate(text_lines)
            ]
        else:
            pages[label] = [
                {"id": idx + 1, "text": line}
                for idx, line in enumerate(text_lines)
            ]
    return ParsedTxtChapter(
        pages=pages,
        has_translation=is_vi_only,
        source_txt_paths=(target,),
    )


def sync_checkpoint_with_txt(
    checkpoint: BatchCheckpoint,
    parsed: ParsedTxtChapter,
) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    """Merge parsed .txt edits onto checkpoint pages when line counts match, preserving box_2d."""
    merged: dict[str, list[dict[str, Any]]] = {}
    warnings: list[str] = []
    parsed_by_name = {Path(k).name: v for k, v in parsed.pages.items()}

    for page_key, old_items in checkpoint.pages.items():
        new_items = parsed.pages.get(page_key)
        if new_items is None:
            new_items = parsed_by_name.get(Path(page_key).name)
        if new_items is None:
            merged[page_key] = [dict(it) for it in old_items]
            continue

        if len(new_items) != len(old_items):
            warnings.append(
                f"Trang {page_key}: số dòng trong .txt ({len(new_items)}) "
                f"khác checkpoint ({len(old_items)}), giữ nguyên bản checkpoint."
            )
            merged[page_key] = [dict(it) for it in old_items]
            continue

        updated_page: list[dict[str, Any]] = []
        for old_it, new_it in zip(old_items, new_items):
            merged_it = dict(old_it)
            new_text = str(new_it.get("text", "")).strip()
            if new_text or not parsed.has_translation:
                merged_it["text"] = new_text
            if "vi_text" in new_it:
                vi_val = str(new_it.get("vi_text", "")).strip()
                if vi_val:
                    merged_it["vi_text"] = vi_val
                else:
                    merged_it.pop("vi_text", None)
            elif parsed.has_translation:
                merged_it.pop("vi_text", None)
            updated_page.append(merged_it)
        merged[page_key] = updated_page

    return merged, warnings
