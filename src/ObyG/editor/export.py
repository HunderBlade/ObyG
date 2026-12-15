"""Chapter export path resolution and text formatting helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from ObyG.infra.image_utils import build_page_checkpoint_keys, common_image_root
from ObyG.workspace.config import (
    DEFAULT_TARGET_LANGUAGE,
    EXPORT_SOURCE_SUFFIX_BY_LANG,
    EXPORT_TARGET_SUFFIX_BY_LANG,
    SOURCE_LANG_JP,
    normalize_source_language,
    normalize_target_language,
)


def has_any_translation(ocr_results: dict[int, list[dict[str, Any]]]) -> bool:
    """Return True if at least one item across any page has a non-empty vi_text."""
    for items in ocr_results.values():
        for item in items:
            if str(item.get("vi_text", "")).strip():
                return True
    return False


_BILINGUAL_SUFFIXES = ("_bilingual", "_jap", "_en", "_zh", "_ko", "_vi", "_src")


def _strip_bilingual_suffix(stem: str) -> str:
    lower_stem = stem.lower()
    for suffix in _BILINGUAL_SUFFIXES:
        if lower_stem.endswith(suffix):
            return stem[: -len(suffix)]
    return stem


def derive_bilingual_export_paths(
    base_path: Path,
    source_language: str = SOURCE_LANG_JP,
    target_language: str = DEFAULT_TARGET_LANGUAGE,
) -> tuple[Path, Path]:
    """Return (<stem>_<src_lang><suffix>, <stem>_<target_lang><suffix>), normalizing existing bilingual stems."""
    target = Path(base_path)
    stem = _strip_bilingual_suffix(target.stem)
    suffix = target.suffix or ".txt"
    lang = normalize_source_language(source_language)
    src_suffix = EXPORT_SOURCE_SUFFIX_BY_LANG.get(lang, "_jap")
    tgt_suffix = EXPORT_TARGET_SUFFIX_BY_LANG.get(normalize_target_language(target_language), "_vi")
    return (
        target.with_name(f"{stem}{src_suffix}{suffix}"),
        target.with_name(f"{stem}{tgt_suffix}{suffix}"),
    )


def derive_interleaved_export_path(base_path: Path) -> Path:
    """Return <stem>_bilingual<suffix>, normalizing existing _jap/_vi/_bilingual stems."""
    target = Path(base_path)
    stem = _strip_bilingual_suffix(target.stem)
    suffix = target.suffix or ".txt"
    return target.with_name(f"{stem}_bilingual{suffix}")


def format_page_export_lines(items: list[dict[str, Any]], field: str = "text") -> list[str]:
    """Return non-empty trimmed text lines for final chapter export."""
    lines: list[str] = []
    for item in items:
        clean_line = str(item.get(field, "")).strip()
        if clean_line:
            lines.append(clean_line)
    return lines


def build_default_export_path(image_files: list[Path]) -> Path:
    """Return default <folder_name>.txt inside the chapter root (fallback chapter_ocr.txt)."""
    if not image_files:
        return Path("chapter_ocr.txt")
    parent = common_image_root(image_files)
    folder_name = parent.name.strip()
    if folder_name:
        return parent / f"{folder_name}.txt"
    return parent / "chapter_ocr.txt"


def folder_export_path(opened: Sequence[Any], image_files: list[Path]) -> Path | None:
    """The file an opened folder saves to without asking; None for loose images or several folders."""
    if len(opened) != 1 or not image_files or not Path(opened[0]).is_dir():
        return None
    return build_default_export_path(image_files)


def format_chapter_export_text(
    image_files: list[Path],
    ocr_results: dict[int, list[dict[str, Any]]],
    field: str = "text",
) -> str:
    """Format full chapter export text with 2 blank lines (\\n\\n\\n) separating pages."""
    if not image_files:
        return ""
    keys = build_page_checkpoint_keys(image_files)
    blocks: list[str] = []
    for i, label in enumerate(keys):
        lines = format_page_export_lines(ocr_results.get(i, []), field=field)
        if lines:
            blocks.append(f"/{label}\n" + "\n".join(lines))
        else:
            blocks.append(f"/{label}")
    return "\n\n\n".join(blocks) + "\n"


def format_interleaved_page_blocks(
    items: list[dict[str, Any]],
    *,
    jp_prefix: str = "// ",
    vi_prefix: str = "",
    pair_separator: str = "blank",
    include_line_numbers: bool = False,
) -> str:
    """Format one page of JP/VI pairs with customizable prefixes and separator for typesetting."""
    pairs: list[str] = []
    num = 0
    for item in items:
        jp_text = str(item.get("text", "")).strip()
        vi_text = str(item.get("vi_text", "")).strip()
        if not jp_text and not vi_text:
            continue
        num += 1
        num_prefix = f"{num}. " if include_line_numbers else ""
        pair_lines: list[str] = []
        if jp_text:
            pair_lines.append(f"{num_prefix}{jp_prefix}{jp_text}")
        if vi_text:
            vi_num = num_prefix if not jp_text else ""
            pair_lines.append(f"{vi_num}{vi_prefix}{vi_text}")
        pairs.append("\n".join(pair_lines))

    if not pairs:
        return ""
    if pair_separator in ("none", ""):
        joiner = "\n"
    elif pair_separator == "blank":
        joiner = "\n\n"
    else:
        joiner = f"\n{pair_separator}\n"
    return joiner.join(pairs)


def format_chapter_interleaved_export_text(
    image_files: list[Path],
    ocr_results: dict[int, list[dict[str, Any]]],
    *,
    jp_prefix: str = "// ",
    vi_prefix: str = "",
    pair_separator: str = "blank",
    include_line_numbers: bool = False,
) -> str:
    """Format full chapter interleaved JP/VI export text with /<page_label> headers."""
    if not image_files:
        return ""
    keys = build_page_checkpoint_keys(image_files)
    blocks: list[str] = []
    for i, label in enumerate(keys):
        body = format_interleaved_page_blocks(
            ocr_results.get(i, []),
            jp_prefix=jp_prefix,
            vi_prefix=vi_prefix,
            pair_separator=pair_separator,
            include_line_numbers=include_line_numbers,
        )
        if body:
            blocks.append(f"/{label}\n{body}")
        else:
            blocks.append(f"/{label}")
    return "\n\n\n".join(blocks) + "\n"
