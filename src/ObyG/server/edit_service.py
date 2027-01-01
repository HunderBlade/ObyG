"""Edit Mode page state, Undo/Redo history, chapter export, and checkpoint management service."""

from __future__ import annotations

import copy
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ObyG.editor.export import (
    build_default_export_path,
    derive_bilingual_export_paths,
    derive_interleaved_export_path,
    folder_export_path,
    format_chapter_export_text,
    format_chapter_interleaved_export_text,
    has_any_translation,
)
from ObyG.infra.image_utils import (
    build_page_checkpoint_keys,
    collect_image_files,
    common_image_root,
)
from ObyG.workspace.checkpoints import (
    BatchCheckpoint,
    CheckpointSummary,
    build_checkpoint_path,
)
from ObyG.workspace.config import (
    CHECKPOINT_STORAGE_OCR_FOLDER,
    write_text_atomic,
)
from ObyG.workspace.state import JobKind, JobSnapshot

if TYPE_CHECKING:
    from ObyG.server.state import ServerAppState


def open_folder_in_file_manager(folder: Path) -> bool:
    """Open *folder* in the OS file manager without blocking."""
    try:
        if sys.platform == "win32":
            os.startfile(str(folder))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
        return True
    except OSError:
        return False


class EditService:
    """Manages Edit Mode page operations, export formatting, and checkpoint lifecycle."""

    def __init__(self, state: ServerAppState) -> None:
        self._state = state

    def enter_edit_mode(self, index: int | None = None) -> dict[str, Any]:
        s = self._state
        with s._lock:
            if not s.doc.image_files:
                raise ValueError("Chưa có ảnh để chỉnh sửa.")
            has_results = bool(s.doc.ocr_results)
            has_images = any(s.doc.has_page_images)
            root_dir = common_image_root(s.doc.image_files) if has_images else None
            can_reopen = bool(root_dir is not None and s._checkpoint_store.can_reopen(root_dir))

        if not has_results and can_reopen and root_dir is not None:
            primary, _ = s._checkpoint_store.resolve_existing(root_dir)
            if primary is not None:
                return self.open_checkpoint(str(primary))

        with s._lock:
            s._workspace.enter_edit()
            if index is not None and 0 <= index < len(s.doc.image_files):
                s.doc.current_page = index
            if s.doc.image_files:
                s.doc.ensure_page_history(s.doc.current_page)
            s.saved_output_path = None
            s.saved_export_paths.clear()
            s._last_translation_settings.clear()
        snap = s.get_snapshot()
        s.publish("state", snap)
        return snap

    def exit_edit_mode(self) -> dict[str, Any]:
        s = self._state
        export_dir: Path | None = None
        with s._lock:
            if s._config.open_folder_on_close:
                target = Path(s.saved_export_paths[0]) if s.saved_export_paths else s.saved_output_path
                if target is not None and target.parent.is_dir():
                    export_dir = target.parent
            s._workspace.exit_edit()
            s.saved_output_path = None
            s.saved_export_paths.clear()
            s._last_translation_settings.clear()
        self.persist_checkpoint()
        if export_dir is not None:
            open_folder_in_file_manager(export_dir)
        snap = s.get_snapshot()
        s.publish("state", snap)
        return snap

    def get_edit_page(self, index: int) -> dict[str, Any]:
        s = self._state
        with s._lock:
            if not (0 <= index < len(s.doc.image_files)):
                raise IndexError("Page index out of range")
            s.doc.current_page = index
            items = s.doc.attach_ruby_field(index, s.doc.ocr_results.get(index, []))
            hist = s.doc.ensure_page_history(index)
            return {
                "index": index,
                "items": items,
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def update_edit_page(
        self,
        index: int,
        items: list[dict[str, Any]],
        record_history: bool = True,
        selected_row: int = 0,
        cursor_pos: int = 0,
    ) -> dict[str, Any]:
        s = self._state
        with s._lock:
            cleaned, hist = s.doc.update_page_items(
                index,
                items,
                record_history=record_history,
                selected_row=selected_row,
                cursor_pos=cursor_pos,
            )
            res = {
                "index": index,
                "items": s.doc.attach_ruby_field(index, cleaned),
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }
        s.publish("page_updated", {"index": index, "line_count": len(cleaned)})
        return res

    def undo_page(self, index: int) -> dict[str, Any]:
        s = self._state
        with s._lock:
            items, snap, hist = s.doc.undo(index)
            return {
                "index": index,
                "items": s.doc.attach_ruby_field(index, items),
                "selected_row": snap.selected_row if snap else 0,
                "cursor_pos": snap.cursor_pos if snap else 0,
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def redo_page(self, index: int) -> dict[str, Any]:
        s = self._state
        with s._lock:
            items, snap, hist = s.doc.redo(index)
            return {
                "index": index,
                "items": s.doc.attach_ruby_field(index, items),
                "selected_row": snap.selected_row if snap else 0,
                "cursor_pos": snap.cursor_pos if snap else 0,
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def reset_page(self, index: int) -> dict[str, Any]:
        s = self._state
        with s._lock:
            orig, hist = s.doc.reset_page(index)
            return {
                "index": index,
                "items": s.doc.attach_ruby_field(index, orig),
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def persist_checkpoint(self) -> None:
        s = self._state
        with s._lock:
            if not s.image_files:
                return
            has_images = any(s.has_page_images)
            work_dir = common_image_root(s.image_files) if has_images else (s.active_work_dir or s.image_files[0].parent)
            if s.active_checkpoint_file is not None:
                cp_file = s.active_checkpoint_file
                backup_file = s.active_backup_checkpoint_file
                if backup_file is None and s._config.checkpoint_storage_mode == CHECKPOINT_STORAGE_OCR_FOLDER:
                    cand_backup = build_checkpoint_path(s._checkpoints_dir, work_dir)
                    if cand_backup.resolve() != cp_file.resolve():
                        backup_file = cand_backup
                        s.active_backup_checkpoint_file = backup_file
            else:
                cp_file, backup_file = s._checkpoint_store.storage_paths(
                    work_dir, s._config.checkpoint_storage_mode
                )
                s.active_checkpoint_file = cp_file
                s.active_backup_checkpoint_file = backup_file

            page_keys = build_page_checkpoint_keys(s.image_files)
            pages_payload: dict[str, list[dict[str, Any]]] = {}
            for idx in sorted(s.ocr_results.keys()):
                if 0 <= idx < len(page_keys):
                    pages_payload[page_keys[idx]] = s.doc.with_furigana(
                        idx, copy.deepcopy(s.ocr_results[idx])
                    )
            source_dir = str(work_dir)
            pending_chapter_name = s._pending_chapter_name
            exported = (
                list(s.saved_export_paths)
                if s.saved_export_paths
                else ([str(s.saved_output_path)] if s.saved_output_path else None)
            )
        if s._checkpoint_store.save(
            cp_file,
            pages_payload,
            backup_file=backup_file,
            source_dir=source_dir,
            chapter_name=pending_chapter_name,
            exported_paths=exported,
        ):
            with s._lock:
                if s._pending_chapter_name == pending_chapter_name:
                    s._pending_chapter_name = None

    def export_to_path(self, dest: Path) -> list[str]:
        s = self._state
        with s._lock:
            files = list(s.image_files)
            export_furi = bool(s._config.export_furigana)
            source_lang = s._config.source_language
            target_lang = s._config.target_language
            include_source = bool(s._config.export_include_source)
            include_vi = bool(s._config.export_include_vi)
            include_bilingual = bool(s._config.export_include_bilingual)
            if not (include_source or include_vi or include_bilingual):
                include_source = include_vi = include_bilingual = True
            jp_prefix = s._config.export_jp_prefix
            vi_prefix = s._config.export_vi_prefix
            pair_sep = s._config.export_pair_separator
            include_nums = bool(s._config.export_include_line_numbers)
            results = {
                idx: (
                    s.doc.with_furigana(idx, copy.deepcopy(items))
                    if export_furi
                    else copy.deepcopy(items)
                )
                for idx, items in s.ocr_results.items()
            }
        has_trans = has_any_translation(results)
        jp_text = format_chapter_export_text(files, results, field="text")
        src_path, vi_path = derive_bilingual_export_paths(
            dest,
            source_language=source_lang,
            target_language=target_lang,
        )
        written: list[str] = []
        if has_trans:
            if include_source:
                write_text_atomic(src_path, jp_text)
                written.append(str(src_path))
            if include_vi and (not include_source or vi_path != src_path):
                vi_text = format_chapter_export_text(files, results, field="vi_text")
                write_text_atomic(vi_path, vi_text)
                written.append(str(vi_path))
            if include_bilingual:
                bi_path = derive_interleaved_export_path(dest)
                bi_text = format_chapter_interleaved_export_text(
                    files,
                    results,
                    jp_prefix=jp_prefix,
                    vi_prefix=vi_prefix,
                    pair_separator=pair_sep,
                    include_line_numbers=include_nums,
                )
                write_text_atomic(bi_path, bi_text)
                written.append(str(bi_path))
        else:
            write_text_atomic(src_path, jp_text)
            written = [str(src_path)]
        with s._lock:
            s.saved_output_path = Path(written[0])
            s.saved_export_paths = list(written)
        self.persist_checkpoint()
        return written

    def save_draft_export(self) -> dict[str, Any]:
        s = self._state
        self.persist_checkpoint()
        dest = s.saved_output_path or s.folder_output_path or s.output_file
        if dest is None:
            raise ValueError("Chưa có đường dẫn xuất file.")
        written = self.export_to_path(dest)
        names = ", ".join(Path(p).name for p in written)
        s.log(f"💾 Saved draft: {names}" if s.is_en else f"💾 Đã lưu nháp: {names}")
        return {"paths": written}

    def export_chapter(self, dest_path: str | None = None) -> dict[str, Any]:
        s = self._state
        dest = Path(dest_path) if dest_path else (s.saved_output_path or s.folder_output_path or s.output_file)
        if dest is None:
            raise ValueError("Chưa có đường dẫn xuất file.")
        written = self.export_to_path(dest)
        names = ", ".join(Path(p).name for p in written)
        s.log(f"✅ Exported: {names}" if s.is_en else f"✅ Đã xuất file: {names}")
        return {"paths": written}

    @staticmethod
    def _serialize_checkpoint_summary(item: CheckpointSummary) -> dict[str, Any]:
        return {
            "checkpoint_file": str(item.checkpoint_file),
            "chapter_name": item.chapter_name,
            "source_dir": item.source_dir,
            "source_exists": item.source_exists,
            "page_count": item.page_count,
            "updated_at": item.updated_at,
            "has_translation": item.has_translation,
            "exported_paths": list(item.exported_paths),
            "storage_kind": item.storage_kind,
            "backup_file": str(item.backup_file) if item.backup_file else None,
            "folder": item.folder,
        }

    def list_checkpoints(self) -> list[dict[str, Any]]:
        return [
            self._serialize_checkpoint_summary(item)
            for item in self._state._checkpoint_store.list()
        ]

    def list_checkpoint_folders(self) -> list[str]:
        return self._state._checkpoint_store.list_folders()

    def set_checkpoint_folder(self, checkpoint_path: str, folder: str) -> dict[str, Any]:
        s = self._state
        with s._lock:
            updated, folders = s._checkpoint_store.set_folder(checkpoint_path, folder)
            return {"item": self._serialize_checkpoint_summary(updated), "folders": folders}

    def create_checkpoint_folder(self, name: str) -> list[str]:
        s = self._state
        with s._lock:
            return s._checkpoint_store.create_folder(name)

    def rename_checkpoint_folder(self, old_name: str, new_name: str) -> dict[str, Any]:
        s = self._state
        with s._lock:
            folders, items = s._checkpoint_store.rename_folder(old_name, new_name)
            return {
                "folders": folders,
                "items": [self._serialize_checkpoint_summary(it) for it in items],
            }

    def delete_checkpoint_folder(self, name: str) -> dict[str, Any]:
        s = self._state
        with s._lock:
            folders, items = s._checkpoint_store.delete_folder(name)
            return {
                "folders": folders,
                "items": [self._serialize_checkpoint_summary(it) for it in items],
            }

    def rename_checkpoint(self, checkpoint_path: str, new_name: str) -> dict[str, Any]:
        s = self._state
        with s._lock:
            updated = s._checkpoint_store.rename(checkpoint_path, new_name)
            return self._serialize_checkpoint_summary(updated)

    def _load_checkpoint_into_state(
        self,
        cp: BatchCheckpoint,
        *,
        work_dir: Path,
        cp_file: Path | None,
        backup_file: Path | None,
        status_message: str,
    ) -> dict[str, Any]:
        s = self._state
        files: list[Path] = []
        has_images: list[bool] = []
        resolved_root: Path | None = None

        # 1. Prefer images in current working folder (supports copied/moved folders)
        if work_dir.is_dir():
            cand = collect_image_files([str(work_dir)])
            if cand:
                files = cand
                has_images = [True] * len(cand)
                resolved_root = work_dir

        # 2. Fallback to cp.source_dir if it exists and contains images
        if not files and cp.source_dir and Path(cp.source_dir).is_dir():
            cand = collect_image_files([cp.source_dir])
            if cand:
                files = cand
                has_images = [True] * len(cand)
                resolved_root = Path(cp.source_dir)

        # 3. Text-only mode: synthesize virtual paths from checkpoint page keys
        if not files:
            page_labels = list(cp.pages.keys())
            files = [work_dir / label for label in page_labels]
            has_images = [False] * len(files)

        page_keys = build_page_checkpoint_keys(files) if all(has_images) else list(cp.pages.keys())
        local_exported = [
            p for p in cp.exported_paths if Path(p).parent.exists()
        ]
        default_export = build_default_export_path([work_dir / p.name for p in files]) if not all(has_images) else build_default_export_path(files)

        pages_items: dict[int, list[dict[str, Any]]] = {}
        for idx, key in enumerate(page_keys):
            raw_items = cp.pages.get(key) or cp.pages.get(files[idx].name)
            if raw_items is not None:
                pages_items[idx] = raw_items

        with s._lock:
            s._workspace.open_checkpoint()
            s.doc.load_from_checkpoint(files, has_images, pages_items)
            s._media.clear()
            s.active_checkpoint_file = cp_file
            s.active_backup_checkpoint_file = backup_file
            s.active_work_dir = resolved_root or work_dir
            s._pending_chapter_name = cp.chapter_name or None
            s._last_translation_settings.clear()
            s.output_file = default_export
            s.folder_output_path = (
                folder_export_path([str(resolved_root)], files)
                if resolved_root is not None
                else default_export
            )
            s.saved_output_path = Path(local_exported[0]) if local_exported else None
            s.saved_export_paths = list(local_exported)
            s._workspace.has_ocr_results = bool(s.doc.ocr_results)
            s._job_meta = JobSnapshot(kind=JobKind.IDLE)
            s.status_text = status_message.format(count=len(s.doc.ocr_results))
        snap = s.get_snapshot()
        s.publish("state", snap)
        return snap

    def open_checkpoint(self, checkpoint_path: str) -> dict[str, Any]:
        s = self._state
        opened = s._checkpoint_store.open_checkpoint(
            checkpoint_path,
            storage_mode=s._config.checkpoint_storage_mode,
        )
        return self._load_checkpoint_into_state(
            opened.checkpoint,
            work_dir=opened.work_dir,
            cp_file=opened.primary_file,
            backup_file=opened.backup_file,
            status_message="Reopened Edit Mode ({count} pages)" if s.is_en else "Đã mở lại Edit Mode ({count} trang)",
        )

    def reopen_exported_txt(self, txt_path: str) -> dict[str, Any]:
        s = self._state
        cfg = s._config
        opened = s._checkpoint_store.open_txt(
            txt_path,
            storage_mode=cfg.checkpoint_storage_mode,
            jp_prefix=cfg.export_jp_prefix,
            vi_prefix=cfg.export_vi_prefix,
            pair_separator=cfg.export_pair_separator,
            include_line_numbers=bool(cfg.export_include_line_numbers),
        )
        if s.is_en:
            status_message = (
                "Rebuilt Saved Chapter from .txt ({count} pages)"
                if opened.reconstructed
                else "Reopened Edit Mode from .txt + checkpoint ({count} pages)"
            )
        else:
            status_message = (
                "Đã dựng Chương đã lưu từ file .txt ({count} trang)"
                if opened.reconstructed
                else "Đã mở lại Edit Mode từ .txt + checkpoint ({count} trang)"
            )
        snap = self._load_checkpoint_into_state(
            opened.checkpoint,
            work_dir=opened.work_dir,
            cp_file=opened.primary_file,
            backup_file=opened.backup_file,
            status_message=status_message,
        )
        if opened.reconstructed:
            self.persist_checkpoint()
        elif opened.warnings:
            for w in opened.warnings:
                s.log(f"⚠️ {w}")
            with s._lock:
                s.status_text = (
                    f"Reopened ({len(s.ocr_results)} pages) — {opened.warnings[0]}"
                    if s.is_en
                    else f"Đã mở lại ({len(s.ocr_results)} trang) — {opened.warnings[0]}"
                )
            snap = s.get_snapshot()
            s.publish("state", snap)
        return snap

    def attach_image_folder(self, folder_path: str) -> dict[str, Any]:
        s = self._state
        folder = Path(folder_path)
        if not folder.is_dir():
            raise ValueError("Thư mục ảnh không tồn tại.")
        new_images = collect_image_files([str(folder)])
        if not new_images:
            raise ValueError("Không tìm thấy ảnh hợp lệ trong thư mục đã chọn.")

        with s._lock:
            has_img_count, total_count = s.doc.attach_image_folder(new_images)
            s._media.clear()
            s.active_work_dir = folder
            s.output_file = build_default_export_path(new_images)
            s.folder_output_path = folder_export_path([str(folder)], new_images)
            s.status_text = (
                f"Attached image folder ({has_img_count}/{total_count} pages have images)"
                if s.is_en
                else f"Đã gắn thư mục ảnh ({has_img_count}/{total_count} trang có ảnh)"
            )

        self.persist_checkpoint()
        snap = s.get_snapshot()
        s.publish("state", snap)
        return snap

    def delete_checkpoint(self, checkpoint_path: str) -> bool:
        return self._state._checkpoint_store.delete(checkpoint_path)

    def clear_all_checkpoints(self) -> int:
        return self._state._checkpoint_store.clear_all()
