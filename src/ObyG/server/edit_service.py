"""Edit Mode page state, Undo/Redo history, chapter export, and checkpoint management service."""

from __future__ import annotations

import copy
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
from ObyG.editor.state import EditPageHistory, EditSnapshot, renumber_edit_items
from ObyG.infra.image_utils import (
    build_page_checkpoint_keys,
    collect_image_files,
    common_image_root,
)
from ObyG.ocr.furigana import strip_ruby
from ObyG.translation.policy import resolve_translation_policy
from ObyG.workspace.checkpoints import (
    CheckpointSummary,
    build_checkpoint_path,
    clear_all_checkpoints,
    clear_checkpoint,
    find_checkpoint_by_exported_path,
    list_saved_checkpoints,
    load_checkpoint,
    rename_checkpoint,
    save_checkpoint,
)
from ObyG.workspace.config import normalize_bilingual_export_mode, write_text_atomic
from ObyG.workspace.state import JobKind, JobSnapshot

if TYPE_CHECKING:
    from ObyG.server.state import ServerAppState


class EditService:
    """Manages Edit Mode page operations, export formatting, and checkpoint lifecycle."""

    def __init__(self, state: ServerAppState) -> None:
        self._state = state

    def ensure_page_history(self, index: int) -> EditPageHistory:
        s = self._state
        hist = s.edit_histories.get(index)
        if hist is None:
            hist = EditPageHistory()
            items = copy.deepcopy(s.ocr_results.get(index, []))
            hist.reset(EditSnapshot.from_items(items, selected_row=0 if items else -1, cursor_pos=0))
            s.edit_histories[index] = hist
        return hist

    def enter_edit_mode(self, index: int | None = None) -> dict[str, Any]:
        s = self._state
        with s._lock:
            if not s.image_files:
                raise ValueError("Chưa có ảnh để chỉnh sửa.")
            policy = resolve_translation_policy(s._config.translation_mode, s._config.prompt_mode)
            s._editor_session.current_page = s.current_img_index
            s._editor_session.histories = s.edit_histories
            s.current_img_index = s._editor_session.enter(
                s.ocr_results,
                len(s.image_files),
                index=index,
                translation_enabled=policy.enabled,
            )
            s.saved_output_path = None
            s.saved_export_paths.clear()
        snap = s.get_snapshot()
        s.publish("state", snap)
        return snap

    def exit_edit_mode(self) -> dict[str, Any]:
        s = self._state
        with s._lock:
            s._editor_session.exit(clear_histories=False)
            s.saved_output_path = None
            s.saved_export_paths.clear()
        self.persist_checkpoint()
        snap = s.get_snapshot()
        s.publish("state", snap)
        return snap

    def get_edit_page(self, index: int) -> dict[str, Any]:
        s = self._state
        with s._lock:
            if not (0 <= index < len(s.image_files)):
                raise IndexError("Page index out of range")
            s.current_img_index = index
            items = s._attach_ruby_field(index, s.ocr_results.get(index, []))
            hist = self.ensure_page_history(index)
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
            if not (0 <= index < len(s.image_files)):
                raise IndexError("Page index out of range")
            plain_in = [{**it, "text": strip_ruby(str(it.get("text", "")))} for it in items]
            cleaned = renumber_edit_items(plain_in)
            s.ocr_results[index] = cleaned
            hist = self.ensure_page_history(index)
            if record_history:
                hist.push(EditSnapshot.from_items(cleaned, selected_row=selected_row, cursor_pos=cursor_pos))
            res = {
                "index": index,
                "items": s._attach_ruby_field(index, cleaned),
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }
        s.publish("page_updated", {"index": index, "line_count": len(cleaned)})
        return res

    def undo_page(self, index: int) -> dict[str, Any]:
        s = self._state
        with s._lock:
            hist = self.ensure_page_history(index)
            snap = hist.undo()
            if snap is not None:
                items = snap.to_items()
                s.ocr_results[index] = items
            else:
                items = copy.deepcopy(s.ocr_results.get(index, []))
            return {
                "index": index,
                "items": s._attach_ruby_field(index, items),
                "selected_row": snap.selected_row if snap else 0,
                "cursor_pos": snap.cursor_pos if snap else 0,
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def redo_page(self, index: int) -> dict[str, Any]:
        s = self._state
        with s._lock:
            hist = self.ensure_page_history(index)
            snap = hist.redo()
            if snap is not None:
                items = snap.to_items()
                s.ocr_results[index] = items
            else:
                items = copy.deepcopy(s.ocr_results.get(index, []))
            return {
                "index": index,
                "items": s._attach_ruby_field(index, items),
                "selected_row": snap.selected_row if snap else 0,
                "cursor_pos": snap.cursor_pos if snap else 0,
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def reset_page(self, index: int) -> dict[str, Any]:
        s = self._state
        with s._lock:
            orig = copy.deepcopy(s.original_ocr_results.get(index, []))
            s.ocr_results[index] = orig
            hist = self.ensure_page_history(index)
            hist.push(EditSnapshot.from_items(orig, selected_row=0 if orig else -1, cursor_pos=0))
            return {
                "index": index,
                "items": s._attach_ruby_field(index, orig),
                "can_undo": hist.can_undo,
                "can_redo": hist.can_redo,
            }

    def persist_checkpoint(self) -> None:
        s = self._state
        with s._lock:
            if not s.image_files:
                return
            cp_file = s.active_checkpoint_file or build_checkpoint_path(
                s._checkpoints_dir, common_image_root(s.image_files)
            )
            s.active_checkpoint_file = cp_file
            page_keys = build_page_checkpoint_keys(s.image_files)
            pages_payload: dict[str, list[dict[str, Any]]] = {}
            for idx in sorted(s.ocr_results.keys()):
                if 0 <= idx < len(page_keys):
                    pages_payload[page_keys[idx]] = s._with_furigana(
                        idx, copy.deepcopy(s.ocr_results[idx])
                    )
            source_dir = str(common_image_root(s.image_files))
            pending_chapter_name = s._pending_chapter_name
            exported = (
                list(s.saved_export_paths)
                if s.saved_export_paths
                else ([str(s.saved_output_path)] if s.saved_output_path else None)
            )
        if save_checkpoint(
            cp_file,
            pages_payload,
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
            bilingual_mode = normalize_bilingual_export_mode(s._config.bilingual_export_mode)
            jp_prefix = s._config.export_jp_prefix
            vi_prefix = s._config.export_vi_prefix
            pair_sep = s._config.export_pair_separator
            include_nums = bool(s._config.export_include_line_numbers)
            results = {
                idx: (
                    s._with_furigana(idx, copy.deepcopy(items))
                    if export_furi
                    else copy.deepcopy(items)
                )
                for idx, items in s.ocr_results.items()
            }
        has_trans = has_any_translation(results)
        jp_text = format_chapter_export_text(files, results, field="text")
        written: list[str] = []
        if has_trans:
            if bilingual_mode in ("separate", "all"):
                jp_path, vi_path = derive_bilingual_export_paths(dest, source_language=source_lang)
                vi_text = format_chapter_export_text(files, results, field="vi_text")
                write_text_atomic(jp_path, jp_text)
                write_text_atomic(vi_path, vi_text)
                written.extend([str(jp_path), str(vi_path)])
            if bilingual_mode in ("interleaved", "all"):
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
            write_text_atomic(dest, jp_text)
            written = [str(dest)]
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
        s.log(f"💾 Đã lưu nháp: {', '.join(Path(p).name for p in written)}")
        return {"paths": written}

    def export_chapter(self, dest_path: str | None = None) -> dict[str, Any]:
        s = self._state
        dest = Path(dest_path) if dest_path else (s.saved_output_path or s.folder_output_path or s.output_file)
        if dest is None:
            raise ValueError("Chưa có đường dẫn xuất file.")
        written = self.export_to_path(dest)
        s.log(f"✅ Đã xuất file: {', '.join(Path(p).name for p in written)}")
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
        }

    def list_checkpoints(self) -> list[dict[str, Any]]:
        return [
            self._serialize_checkpoint_summary(item)
            for item in list_saved_checkpoints(self._state._checkpoints_dir)
        ]

    def rename_checkpoint(self, checkpoint_path: str, new_name: str) -> dict[str, Any]:
        with self._state._lock:
            updated = rename_checkpoint(
                Path(checkpoint_path),
                new_name,
                checkpoints_dir=self._state._checkpoints_dir,
            )
            return self._serialize_checkpoint_summary(updated)

    def open_checkpoint(self, checkpoint_path: str) -> dict[str, Any]:
        s = self._state
        cp_dir = s._checkpoints_dir.resolve()
        cp_file = Path(checkpoint_path).resolve()
        if not cp_file.is_relative_to(cp_dir) or cp_file.suffix.lower() != ".json":
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")
        cp = load_checkpoint(cp_file)
        if not cp.pages:
            raise ValueError("Checkpoint rỗng hoặc không hợp lệ.")
        if not cp.source_dir or not Path(cp.source_dir).exists():
            raise ValueError("Thư mục ảnh gốc của checkpoint không còn tồn tại.")
        files = collect_image_files([cp.source_dir])
        if not files:
            raise ValueError("Không tìm thấy ảnh trong thư mục gốc của checkpoint.")
        page_keys = build_page_checkpoint_keys(files)
        with s._lock:
            s._workspace.open_checkpoint()
            s.image_files = files
            s.current_img_index = 0
            s.ocr_results.clear()
            s.original_ocr_results.clear()
            s.page_ruby.clear()
            s.edit_histories.clear()
            s._media.clear()
            s.media_revision += 1
            s.active_checkpoint_file = cp_file
            s.output_file = build_default_export_path(files)
            s.folder_output_path = folder_export_path([cp.source_dir], files)
            s.saved_output_path = Path(cp.exported_paths[0]) if cp.exported_paths else None
            s.saved_export_paths = list(cp.exported_paths)
            for idx, key in enumerate(page_keys):
                raw_items = cp.pages.get(key) or cp.pages.get(files[idx].name)
                if raw_items is not None:
                    cleaned = s._take_furigana(idx, copy.deepcopy(raw_items))
                    s.ocr_results[idx] = cleaned
                    s.original_ocr_results[idx] = copy.deepcopy(cleaned)
            s._workspace.has_ocr_results = bool(s.ocr_results)
            s._job_meta = JobSnapshot(kind=JobKind.IDLE)
            s.status_text = f"Đã mở lại Edit Mode ({len(s.ocr_results)} trang)"
        snap = s.get_snapshot()
        s.publish("state", snap)
        return snap

    def reopen_exported_txt(self, txt_path: str) -> dict[str, Any]:
        cp_file = find_checkpoint_by_exported_path(self._state._checkpoints_dir, txt_path)
        if cp_file is None or not cp_file.exists():
            raise ValueError(
                "Không tìm thấy checkpoint local tương ứng với file .txt này. "
                "Hãy chọn lại thư mục ảnh gốc hoặc mở từ danh sách chương đã lưu."
            )
        return self.open_checkpoint(str(cp_file))

    def delete_checkpoint(self, checkpoint_path: str) -> bool:
        cp_dir = self._state._checkpoints_dir.resolve()
        cp_file = Path(checkpoint_path).resolve()
        if not cp_file.is_relative_to(cp_dir) or cp_file.suffix.lower() != ".json":
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")
        return clear_checkpoint(cp_file)

    def clear_all_checkpoints(self) -> int:
        return clear_all_checkpoints(self._state._checkpoints_dir)
