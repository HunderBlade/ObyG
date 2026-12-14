"""Pure-Python deep chapter document model for ObyG.editor.

Owns the synchronized page list, image presence flags, Dòng thoại (``ocr_results``
and ``original_ocr_results``), furigana annotations (``PageRuby``), per-page
Undo/Redo history (``EditPageHistory``), and atomic image-folder remapping.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from ObyG.editor.state import EditPageHistory, EditSnapshot, renumber_edit_items
from ObyG.infra.image_utils import build_page_checkpoint_keys
from ObyG.ocr.furigana import PageRuby, strip_ruby


class ChapterDocument:
    """Single owner of a loaded chapter's pages, Dòng thoại, furigana, and edit history."""

    def __init__(self) -> None:
        self.image_files: list[Path] = []
        self.has_page_images: list[bool] = []
        self.current_page: int = 0
        self.media_revision: int = 0
        self.ocr_results: dict[int, list[dict[str, Any]]] = {}
        self.original_ocr_results: dict[int, list[dict[str, Any]]] = {}
        self.page_ruby: dict[int, PageRuby] = {}
        self.edit_histories: dict[int, EditPageHistory] = {}

    def reset_for_images(self, files: list[Path]) -> None:
        """Reset document state for a newly loaded batch of image files."""
        self.image_files = list(files)
        self.has_page_images = [True] * len(files)
        self.current_page = 0
        self.ocr_results.clear()
        self.original_ocr_results.clear()
        self.page_ruby.clear()
        self.edit_histories.clear()

    def reset_for_ocr(self) -> None:
        """Clear previous OCR/edit data while keeping the current page file list."""
        self.ocr_results.clear()
        self.original_ocr_results.clear()
        self.page_ruby.clear()
        self.edit_histories.clear()

    def load_from_checkpoint(
        self,
        files: list[Path],
        has_images: list[bool],
        pages_items: dict[int, list[dict[str, Any]]],
    ) -> None:
        """Populate document atomically from checkpoint page items, extracting furigana."""
        self.image_files = list(files)
        self.has_page_images = list(has_images)
        self.current_page = 0
        self.ocr_results.clear()
        self.original_ocr_results.clear()
        self.page_ruby.clear()
        self.edit_histories.clear()
        self.media_revision += 1
        for idx, raw_items in pages_items.items():
            cleaned = self.take_furigana(idx, copy.deepcopy(raw_items))
            self.ocr_results[idx] = cleaned
            self.original_ocr_results[idx] = copy.deepcopy(cleaned)

    def take_furigana(self, page_index: int, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Extract and store PageRuby annotations for page_index, returning plain-text items."""
        ruby = PageRuby()
        cleaned = ruby.take(items)
        self.page_ruby[page_index] = ruby
        return cleaned

    def with_furigana(self, page_index: int, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Restore stored furigana annotations onto items for export/checkpoint persistence."""
        ruby = self.page_ruby.get(page_index)
        return ruby.restore(items) if ruby is not None else items

    def attach_ruby_field(
        self,
        page_index: int,
        plain_items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Return copies of plain_items with ``ruby_text`` populated from stored PageRuby."""
        plain_copy = [
            {**it, "text": strip_ruby(str(it.get("text", "")))}
            for it in copy.deepcopy(plain_items)
        ]
        annotated = self.with_furigana(page_index, copy.deepcopy(plain_copy))
        out: list[dict[str, Any]] = []
        for plain_it, ann_it in zip(plain_copy, annotated):
            entry = dict(plain_it)
            entry["ruby_text"] = str(ann_it.get("text", plain_it["text"]))
            out.append(entry)
        return out

    def set_page_ocr_result(
        self,
        page_index: int,
        raw_items: list[dict[str, Any]],
        *,
        record_history: bool = False,
    ) -> list[dict[str, Any]]:
        """Store OCR items for page_index, stripping furigana and updating original snapshot."""
        cleaned = self.take_furigana(page_index, copy.deepcopy(raw_items))
        self.ocr_results[page_index] = cleaned
        self.original_ocr_results[page_index] = copy.deepcopy(cleaned)
        if record_history:
            hist = self.ensure_page_history(page_index)
            hist.push(
                EditSnapshot.from_items(cleaned, selected_row=0 if cleaned else -1, cursor_pos=0)
            )
        return cleaned

    def append_region_items(
        self,
        page_index: int,
        new_items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Append newly OCRed Vùng khoanh items to page_index, preserving furigana and history."""
        existing = list(self.ocr_results.get(page_index, []))
        ruby_obj = self.page_ruby.get(page_index)
        if ruby_obj is None:
            ruby_obj = PageRuby()
            self.page_ruby[page_index] = ruby_obj
        plain_new = ruby_obj.take(new_items)
        merged = renumber_edit_items(existing + plain_new)
        self.ocr_results[page_index] = merged
        hist = self.ensure_page_history(page_index)
        hist.push(
            EditSnapshot.from_items(
                merged,
                selected_row=max(0, len(merged) - 1),
                cursor_pos=0,
            )
        )
        return merged

    def ensure_page_history(self, page_index: int) -> EditPageHistory:
        """Return existing EditPageHistory for page_index or initialize from current items."""
        if not (0 <= page_index < len(self.image_files)):
            raise IndexError("Page index out of range")
        hist = self.edit_histories.get(page_index)
        if hist is None:
            hist = EditPageHistory()
            items = copy.deepcopy(self.ocr_results.get(page_index, []))
            hist.reset(
                EditSnapshot.from_items(items, selected_row=0 if items else -1, cursor_pos=0)
            )
            self.edit_histories[page_index] = hist
        return hist

    def update_page_items(
        self,
        page_index: int,
        items: list[dict[str, Any]],
        *,
        record_history: bool = True,
        selected_row: int = 0,
        cursor_pos: int = 0,
    ) -> tuple[list[dict[str, Any]], EditPageHistory]:
        """Update Dòng thoại on page_index (stripping inline ruby) and optionally push history."""
        if not (0 <= page_index < len(self.image_files)):
            raise IndexError("Page index out of range")
        plain_in = [{**it, "text": strip_ruby(str(it.get("text", "")))} for it in items]
        cleaned = renumber_edit_items(plain_in)
        hist = self.ensure_page_history(page_index)
        self.ocr_results[page_index] = cleaned
        if record_history:
            hist.push(
                EditSnapshot.from_items(
                    cleaned,
                    selected_row=selected_row,
                    cursor_pos=cursor_pos,
                )
            )
        return cleaned, hist

    def undo(self, page_index: int) -> tuple[list[dict[str, Any]], EditSnapshot | None, EditPageHistory]:
        """Step back one edit snapshot on page_index."""
        hist = self.ensure_page_history(page_index)
        snap = hist.undo()
        if snap is not None:
            items = snap.to_items()
            self.ocr_results[page_index] = items
        else:
            items = copy.deepcopy(self.ocr_results.get(page_index, []))
        return items, snap, hist

    def redo(self, page_index: int) -> tuple[list[dict[str, Any]], EditSnapshot | None, EditPageHistory]:
        """Step forward one edit snapshot on page_index."""
        hist = self.ensure_page_history(page_index)
        snap = hist.redo()
        if snap is not None:
            items = snap.to_items()
            self.ocr_results[page_index] = items
        else:
            items = copy.deepcopy(self.ocr_results.get(page_index, []))
        return items, snap, hist

    def reset_page(self, page_index: int) -> tuple[list[dict[str, Any]], EditPageHistory]:
        """Restore page_index to its original_ocr_results snapshot."""
        hist = self.ensure_page_history(page_index)
        orig = copy.deepcopy(self.original_ocr_results.get(page_index, []))
        self.ocr_results[page_index] = orig
        hist.push(EditSnapshot.from_items(orig, selected_row=0 if orig else -1, cursor_pos=0))
        return orig, hist

    def apply_page_translation(self, page_index: int, vi_lines: list[str]) -> None:
        """Merge translated Vietnamese lines onto page_index and drop stale history."""
        cur = self.ocr_results.get(page_index, [])
        for i, vi in enumerate(vi_lines):
            if i < len(cur):
                cur[i]["vi_text"] = vi
        self.edit_histories.pop(page_index, None)

    def attach_image_folder(self, new_images: list[Path]) -> tuple[int, int]:
        """Bind new_images to existing chapter pages atomically by key, filename, or 1-to-1 order."""
        new_keys = build_page_checkpoint_keys(new_images)
        new_by_key = {k: (i, p) for i, (k, p) in enumerate(zip(new_keys, new_images))}
        new_by_name: dict[str, tuple[int, Path]] = {}
        for i, p in enumerate(new_images):
            new_by_name.setdefault(p.name, (i, p))

        old_files = list(self.image_files)
        old_keys = build_page_checkpoint_keys(old_files) if old_files else []
        old_results = copy.deepcopy(self.ocr_results)
        old_orig = copy.deepcopy(self.original_ocr_results)
        old_ruby = dict(self.page_ruby)
        old_hist = dict(self.edit_histories)

        matched_indices: dict[int, int] = {}
        used_new: set[int] = set()
        for old_idx, old_k in enumerate(old_keys):
            hit = new_by_key.get(old_k) or new_by_name.get(old_files[old_idx].name)
            if hit is not None and hit[0] not in used_new:
                matched_indices[old_idx] = hit[0]
                used_new.add(hit[0])

        if not matched_indices and len(new_images) == len(old_files):
            for idx in range(len(old_files)):
                matched_indices[idx] = idx
                used_new.add(idx)

        final_files: list[Path] = []
        final_has_img: list[bool] = []
        final_results: dict[int, list[dict[str, Any]]] = {}
        final_orig: dict[int, list[dict[str, Any]]] = {}
        final_ruby: dict[int, PageRuby] = {}
        final_hist: dict[int, EditPageHistory] = {}

        if len(matched_indices) == len(old_files) and len(new_images) == len(old_files):
            inv_match = {new_idx: old_idx for old_idx, new_idx in matched_indices.items()}
            for new_idx, img_p in enumerate(new_images):
                final_files.append(img_p)
                final_has_img.append(True)
                old_idx = inv_match[new_idx]
                if old_idx in old_results:
                    final_results[new_idx] = old_results[old_idx]
                if old_idx in old_orig:
                    final_orig[new_idx] = old_orig[old_idx]
                if old_idx in old_ruby:
                    final_ruby[new_idx] = old_ruby[old_idx]
                if old_idx in old_hist:
                    final_hist[new_idx] = old_hist[old_idx]
        else:
            for old_idx, old_p in enumerate(old_files):
                if old_idx in matched_indices:
                    final_files.append(new_images[matched_indices[old_idx]])
                    final_has_img.append(True)
                else:
                    final_files.append(old_p)
                    final_has_img.append(False)
                if old_idx in old_results:
                    final_results[old_idx] = old_results[old_idx]
                if old_idx in old_orig:
                    final_orig[old_idx] = old_orig[old_idx]
                if old_idx in old_ruby:
                    final_ruby[old_idx] = old_ruby[old_idx]
                if old_idx in old_hist:
                    final_hist[old_idx] = old_hist[old_idx]

        self.image_files = final_files
        self.has_page_images = final_has_img
        self.ocr_results = final_results
        self.original_ocr_results = final_orig
        self.page_ruby = final_ruby
        self.edit_histories = final_hist
        self.media_revision += 1
        return sum(final_has_img), len(final_files)
