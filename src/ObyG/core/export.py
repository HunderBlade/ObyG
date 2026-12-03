"""Chapter export path resolution and text formatting helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def format_page_export_lines(items: list[dict[str, Any]]) -> list[str]:
    """Return non-empty trimmed text lines for final chapter_ocr.txt export."""
    lines: list[str] = []
    for item in items:
        clean_line = str(item.get("text", "")).strip()
        if clean_line:
            lines.append(clean_line)
    return lines


def build_default_export_path(image_files: list[Path]) -> Path:
    """Return default <folder_name>.txt inside the chapter folder (fallback chapter_ocr.txt)."""
    if not image_files:
        return Path("chapter_ocr.txt")
    parent = Path(image_files[0]).parent
    folder_name = parent.name.strip()
    if folder_name:
        return parent / f"{folder_name}.txt"
    return parent / "chapter_ocr.txt"


def format_chapter_export_text(
    image_files: list[Path],
    ocr_results: dict[int, list[dict[str, Any]]],
) -> str:
    """Format full chapter export text with 2 blank lines (\\n\\n\\n) separating pages."""
    if not image_files:
        return ""
    blocks: list[str] = []
    for i, img_path in enumerate(image_files):
        filename = Path(img_path).name
        lines = format_page_export_lines(ocr_results.get(i, []))
        if lines:
            blocks.append(f"/{filename}\n" + "\n".join(lines))
        else:
            blocks.append(f"/{filename}")
    return "\n\n\n".join(blocks) + "\n"
