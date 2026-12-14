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
from ObyG.editor.txt_import import (
    _find_bilingual_pair_files,
    parse_exported_txt,
    sync_checkpoint_with_txt,
)
from ObyG.infra.image_utils import (
    build_page_checkpoint_keys,
    collect_image_files,
    common_image_root,
)
from ObyG.ocr.furigana import strip_ruby
from ObyG.translation.policy import resolve_translation_policy
from ObyG.workspace.checkpoints import (
    BatchCheckpoint,
    CheckpointSummary,
    build_checkpoint_path,
    clear_all_checkpoints,
    clear_checkpoint,
    find_portable_checkpoint_for_txt,
    is_app_copy_newer,
    list_saved_checkpoints,
    load_checkpoint,
    load_checkpoint_summary,
    rename_checkpoint,
    save_checkpoint_with_backup,
)
from ObyG.workspace.config import (
    CHECKPOINT_STORAGE_OCR_FOLDER,
    normalize_bilingual_export_mode,
    write_text_atomic,
)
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
            has_results = bool(s.ocr_results)
            can_reopen = s._can_reopen_checkpoint()
            root_dir = common_image_root(s.image_files) if any(s.has_page_images) else None

        if not has_results and can_reopen and root_dir is not None:
            primary, _ = s._resolve_existing_checkpoint(root_dir)
            if primary is not None:
                return self.open_checkpoint(str(primary))

        with s._lock:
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
                cp_file, backup_file = s._compute_storage_paths(work_dir)
                s.active_checkpoint_file = cp_file
                s.active_backup_checkpoint_file = backup_file

            page_keys = build_page_checkpoint_keys(s.image_files)
            pages_payload: dict[str, list[dict[str, Any]]] = {}
            for idx in sorted(s.ocr_results.keys()):
                if 0 <= idx < len(page_keys):
                    pages_payload[page_keys[idx]] = s._with_furigana(
                        idx, copy.deepcopy(s.ocr_results[idx])
                    )
            source_dir = str(work_dir)
            pending_chapter_name = s._pending_chapter_name
            exported = (
                list(s.saved_export_paths)
                if s.saved_export_paths
                else ([str(s.saved_output_path)] if s.saved_output_path else None)
            )
        if save_checkpoint_with_backup(
            cp_file,
            pages_payload,
            backup_file=backup_file,
            source_dir=source_dir,
            chapter_name=pending_chapter_name,
            exported_paths=exported,
        ):
            s._register_external_checkpoint(cp_file)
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
            "storage_kind": item.storage_kind,
            "backup_file": str(item.backup_file) if item.backup_file else None,
        }

    def list_checkpoints(self) -> list[dict[str, Any]]:
        return [
            self._serialize_checkpoint_summary(item)
            for item in list_saved_checkpoints(
                self._state._checkpoints_dir,
                external_registry_file=self._state._external_registry_file,
            )
        ]

    def rename_checkpoint(self, checkpoint_path: str, new_name: str) -> dict[str, Any]:
        s = self._state
        with s._lock:
            cp_file = Path(checkpoint_path).resolve()
            is_in_app = cp_file.is_relative_to(s._checkpoints_dir.resolve())
            summaries = list_saved_checkpoints(
                s._checkpoints_dir,
                external_registry_file=s._external_registry_file,
            )
            matched = next(
                (it for it in summaries if it.checkpoint_file.resolve() == cp_file),
                None,
            )
            if not is_in_app and matched is None:
                raise ValueError("Đường dẫn checkpoint không hợp lệ.")
            updated = rename_checkpoint(
                cp_file,
                new_name,
                backup_file=matched.backup_file if matched is not None else None,
            )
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

        with s._lock:
            s._workspace.open_checkpoint()
            s.image_files = files
            s.has_page_images = has_images
            s.current_img_index = 0
            s.ocr_results.clear()
            s.original_ocr_results.clear()
            s.page_ruby.clear()
            s.edit_histories.clear()
            s._media.clear()
            s.media_revision += 1
            s.active_checkpoint_file = cp_file
            s.active_backup_checkpoint_file = backup_file
            s.active_work_dir = resolved_root or work_dir
            s._pending_chapter_name = cp.chapter_name or None
            s.output_file = default_export
            s.folder_output_path = (
                folder_export_path([str(resolved_root)], files)
                if resolved_root is not None
                else default_export
            )
            s.saved_output_path = Path(local_exported[0]) if local_exported else None
            s.saved_export_paths = list(local_exported)
            for idx, key in enumerate(page_keys):
                raw_items = cp.pages.get(key) or cp.pages.get(files[idx].name)
                if raw_items is not None:
                    cleaned = s._take_furigana(idx, copy.deepcopy(raw_items))
                    s.ocr_results[idx] = cleaned
                    s.original_ocr_results[idx] = copy.deepcopy(cleaned)
            s._workspace.has_ocr_results = bool(s.ocr_results)
            s._job_meta = JobSnapshot(kind=JobKind.IDLE)
            s.status_text = status_message.format(count=len(s.ocr_results))
        snap = s.get_snapshot()
        s.publish("state", snap)
        return snap

    def open_checkpoint(self, checkpoint_path: str) -> dict[str, Any]:
        s = self._state
        cp_file = Path(checkpoint_path).resolve()
        if cp_file.suffix.lower() != ".json" or not cp_file.is_file():
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")
        cp = load_checkpoint(cp_file)
        if not cp.pages:
            raise ValueError("Checkpoint rỗng hoặc không hợp lệ.")

        is_external = not cp_file.is_relative_to(s._checkpoints_dir.resolve())
        work_dir = cp_file.parent if is_external else (Path(cp.source_dir) if cp.source_dir else cp_file.parent)
        backup_file: Path | None = None
        if is_external:
            s._register_external_checkpoint(cp_file)
            cand_backup = build_checkpoint_path(s._checkpoints_dir, work_dir)
            if cand_backup.exists() or s._config.checkpoint_storage_mode == CHECKPOINT_STORAGE_OCR_FOLDER:
                backup_file = cand_backup
            # If paired app copy is newer (by updated_at or mtime), load the newer copy
            if cand_backup.exists():
                backup_sum = load_checkpoint_summary(cand_backup)
                primary_sum = load_checkpoint_summary(cp_file)
                if backup_sum is not None and primary_sum is not None:
                    if is_app_copy_newer(
                        cp_file,
                        primary_sum.updated_at,
                        cand_backup,
                        backup_sum.updated_at,
                    ):
                        cp = load_checkpoint(cand_backup)

        return self._load_checkpoint_into_state(
            cp,
            work_dir=work_dir,
            cp_file=cp_file,
            backup_file=backup_file,
            status_message="Đã mở lại Edit Mode ({count} trang)",
        )

    def _parse_txt_with_config(self, target: Path):
        cfg = self._state._config
        return parse_exported_txt(
            target,
            jp_prefix=cfg.export_jp_prefix,
            vi_prefix=cfg.export_vi_prefix,
            pair_separator=cfg.export_pair_separator,
            include_line_numbers=bool(cfg.export_include_line_numbers),
        )

    def reopen_exported_txt(self, txt_path: str) -> dict[str, Any]:
        s = self._state
        target = Path(txt_path)
        if target.suffix.lower() == ".json":
            return self.open_checkpoint(str(target))
        if not target.is_file():
            raise ValueError("Không tìm thấy file .txt đã chọn.")

        cp_file = find_portable_checkpoint_for_txt(s._checkpoints_dir, target)
        if cp_file is not None and cp_file.is_file():
            cp = load_checkpoint(cp_file)
            if cp.pages:
                is_external = not cp_file.resolve().is_relative_to(s._checkpoints_dir.resolve())
                work_dir = target.parent if target.parent.is_dir() else cp_file.parent
                backup_file = build_checkpoint_path(s._checkpoints_dir, work_dir) if is_external else None
                pair = _find_bilingual_pair_files(target)
                txt_candidates = list(pair) if pair is not None else [target]
                try:
                    max_txt_mtime = max(p.stat().st_mtime for p in txt_candidates if p.exists())
                    txt_newer = max_txt_mtime > cp_file.stat().st_mtime + 1.0
                except OSError:
                    txt_newer = False
                warnings: list[str] = []
                if txt_newer:
                    try:
                        parsed = self._parse_txt_with_config(target)
                        merged_pages, warnings = sync_checkpoint_with_txt(cp, parsed)
                        cp = BatchCheckpoint(
                            version=cp.version,
                            pages=merged_pages,
                            source_dir=cp.source_dir,
                            chapter_name=cp.chapter_name,
                            exported_paths=cp.exported_paths,
                            updated_at=cp.updated_at,
                            has_translation=cp.has_translation or parsed.has_translation,
                        )
                    except ValueError as exc:
                        warnings.append(str(exc))
                if is_external:
                    s._register_external_checkpoint(cp_file)
                snap = self._load_checkpoint_into_state(
                    cp,
                    work_dir=work_dir,
                    cp_file=cp_file,
                    backup_file=backup_file,
                    status_message="Đã mở lại Edit Mode từ .txt + checkpoint ({count} trang)",
                )
                if warnings:
                    for w in warnings:
                        s.log(f"⚠️ {w}")
                    with s._lock:
                        s.status_text = f"Đã mở lại ({len(s.ocr_results)} trang) — {warnings[0]}"
                    snap = s.get_snapshot()
                    s.publish("state", snap)
                return snap

        # No checkpoint found: reconstruct directly from .txt and persist
        parsed = self._parse_txt_with_config(target)
        new_cp = BatchCheckpoint(
            pages=parsed.pages,
            source_dir=str(target.parent),
            chapter_name=target.parent.name or target.stem,
            exported_paths=tuple(str(p) for p in parsed.source_txt_paths),
            has_translation=parsed.has_translation,
        )
        new_cp_file, new_backup = s._compute_storage_paths(target.parent)
        snap = self._load_checkpoint_into_state(
            new_cp,
            work_dir=target.parent,
            cp_file=new_cp_file,
            backup_file=new_backup,
            status_message="Đã dựng Chương đã lưu từ file .txt ({count} trang)",
        )
        self.persist_checkpoint()
        return snap

    def attach_image_folder(self, folder_path: str) -> dict[str, Any]:
        s = self._state
        folder = Path(folder_path)
        if not folder.is_dir():
            raise ValueError("Thư mục ảnh không tồn tại.")
        new_images = collect_image_files([str(folder)])
        if not new_images:
            raise ValueError("Không tìm thấy ảnh hợp lệ trong thư mục đã chọn.")

        new_keys = build_page_checkpoint_keys(new_images)
        new_by_key = {k: (i, p) for i, (k, p) in enumerate(zip(new_keys, new_images))}
        new_by_name: dict[str, tuple[int, Path]] = {}
        for i, p in enumerate(new_images):
            new_by_name.setdefault(p.name, (i, p))

        with s._lock:
            old_files = list(s.image_files)
            old_keys = build_page_checkpoint_keys(old_files) if old_files else []
            old_results = copy.deepcopy(s.ocr_results)
            old_orig = copy.deepcopy(s.original_ocr_results)
            old_ruby = dict(s.page_ruby)
            old_hist = dict(s.edit_histories)

            # Check if any page matches by relative key or filename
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
            final_ruby: dict[int, Any] = {}
            final_hist: dict[int, EditPageHistory] = {}

            if len(matched_indices) == len(old_files) and len(new_images) == len(old_files):
                # 1-to-1 binding in new image order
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
                # Partial match: bind matched pages to their images, keep unmatched pages text-only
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

            s.image_files = final_files
            s.has_page_images = final_has_img
            s.ocr_results = final_results
            s.original_ocr_results = final_orig
            s.page_ruby = final_ruby
            s.edit_histories = final_hist
            s._media.clear()
            s.media_revision += 1
            s.active_work_dir = folder
            s.output_file = build_default_export_path(new_images)
            s.folder_output_path = folder_export_path([str(folder)], new_images)
            s.status_text = f"Đã gắn thư mục ảnh ({sum(final_has_img)}/{len(final_files)} trang có ảnh)"

        self.persist_checkpoint()
        snap = s.get_snapshot()
        s.publish("state", snap)
        return snap

    def delete_checkpoint(self, checkpoint_path: str) -> bool:
        s = self._state
        cp_dir = s._checkpoints_dir.resolve()
        cp_file = Path(checkpoint_path).resolve()
        if cp_file.suffix.lower() != ".json":
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")
        is_in_app = cp_file.is_relative_to(cp_dir)
        summaries = list_saved_checkpoints(
            s._checkpoints_dir,
            external_registry_file=s._external_registry_file,
        )
        matched_summary = next(
            (it for it in summaries if it.checkpoint_file.resolve() == cp_file),
            None,
        )
        if not is_in_app and matched_summary is None:
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")

        ok = clear_checkpoint(cp_file)
        if matched_summary is not None and matched_summary.backup_file is not None:
            clear_checkpoint(matched_summary.backup_file)
            s._unregister_external_checkpoint(matched_summary.backup_file)
        s._unregister_external_checkpoint(cp_file)
        return ok

    def clear_all_checkpoints(self) -> int:
        s = self._state
        removed = clear_all_checkpoints(s._checkpoints_dir)
        for item in list_saved_checkpoints(
            s._checkpoints_dir,
            external_registry_file=s._external_registry_file,
        ):
            if clear_checkpoint(item.checkpoint_file):
                removed += 1
            s._unregister_external_checkpoint(item.checkpoint_file)
        return removed
