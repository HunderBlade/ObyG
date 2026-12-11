"""Chapter export path resolution and text formatting helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from ObyG.core.image_utils import build_page_checkpoint_keys, common_image_root


def has_any_translation(ocr_results: dict[int, list[dict[str, Any]]]) -> bool:
    """Return True if at least one item across any page has a non-empty vi_text."""
    for items in ocr_results.values():
        for item in items:
            if str(item.get("vi_text", "")).strip():
                return True
    return False


def derive_bilingual_export_paths(base_path: Path) -> tuple[Path, Path]:
    """Return (<stem>_jap<suffix>, <stem>_vi<suffix>), normalizing existing _jap/_vi stems."""
    target = Path(base_path)
    stem = target.stem
    lower_stem = stem.lower()
    if lower_stem.endswith("_jap"):
        stem = stem[:-4]
    elif lower_stem.endswith("_vi"):
        stem = stem[:-3]
    suffix = target.suffix or ".txt"
    return (
        target.with_name(f"{stem}_jap{suffix}"),
        target.with_name(f"{stem}_vi{suffix}"),
    )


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
