"""Atomic checkpoint persistence and metadata cache for ObyG."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Callable, Iterable

from ObyG.workspace.config import (
    CHECKPOINT_VERSION,
    FOLDER_CHECKPOINT_FILENAME,
    _emit_error,
    normalize_box_2d,
    write_text_atomic,
)

MAX_CHAPTER_NAME_LENGTH = 120


@dataclass(frozen=True)
class BatchCheckpoint:
    """Persisted per-folder progress checkpoint without secrets."""

    version: int = CHECKPOINT_VERSION
    pages: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    source_dir: str = ""
    chapter_name: str = ""
    exported_paths: tuple[str, ...] = ()
    updated_at: str = field(default="", compare=False)
    has_translation: bool = False


@dataclass(frozen=True)
class CheckpointSummary:
    """Lightweight metadata entry for listing locally saved chapter checkpoints."""

    checkpoint_file: Path
    chapter_name: str
    source_dir: str
    page_count: int
    updated_at: str
    has_translation: bool
    exported_paths: tuple[str, ...] = ()
    source_exists: bool = True
    storage_kind: str = "app"
    backup_file: Path | None = None


def load_checkpoint(
    checkpoint_file: Path,
    on_error: Callable[[str], None] | None = None,
) -> BatchCheckpoint:
    """Load BatchCheckpoint from JSON, reporting corrupt or incompatible files."""
    if not checkpoint_file.exists():
        return BatchCheckpoint()

    try:
        data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _emit_error(on_error, f"⚠️ Không thể đọc checkpoint {checkpoint_file.name}: {exc}")
        return BatchCheckpoint()

    if not isinstance(data, dict) or data.get("version") != CHECKPOINT_VERSION:
        _emit_error(on_error, f"⚠️ Checkpoint {checkpoint_file.name} không hợp lệ hoặc sai phiên bản.")
        return BatchCheckpoint()

    raw_pages = data.get("pages", {})
    if not isinstance(raw_pages, dict):
        _emit_error(on_error, f"⚠️ Dữ liệu trang trong {checkpoint_file.name} không hợp lệ.")
        return BatchCheckpoint()

    clean_pages: dict[str, list[dict[str, Any]]] = {}
    for filename, items in raw_pages.items():
        if not (isinstance(filename, str) and isinstance(items, list)):
            continue
        clean_items: list[dict[str, Any]] = []
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            try:
                item_id = int(raw_id) if raw_id is not None and not isinstance(raw_id, bool) else idx + 1
                if item_id <= 0:
                    item_id = idx + 1
            except (TypeError, ValueError):
                item_id = idx + 1
            clean_item: dict[str, Any] = {"id": item_id, "text": str(item.get("text", ""))}
            raw_vi = item.get("vi_text")
            if isinstance(raw_vi, str) and raw_vi != "":
                clean_item["vi_text"] = raw_vi
            norm_box = normalize_box_2d(item.get("box_2d"))
            if norm_box is not None:
                clean_item["box_2d"] = norm_box
            clean_items.append(clean_item)
        clean_pages[filename] = clean_items

    raw_meta = data.get("meta")
    meta = raw_meta if isinstance(raw_meta, dict) else {}
    source_dir = meta.get("source_dir", "")
    source_dir = source_dir.strip() if isinstance(source_dir, str) else ""
    chapter_name = meta.get("chapter_name", "")
    chapter_name = chapter_name.strip() if isinstance(chapter_name, str) else ""
    if not chapter_name and source_dir:
        chapter_name = Path(source_dir).name
    raw_exported = meta.get("exported_paths", ())
    exported_paths = (
        tuple(p.strip() for p in raw_exported if isinstance(p, str) and p.strip())
        if isinstance(raw_exported, (list, tuple))
        else ()
    )
    updated_at = meta.get("updated_at", "")
    updated_at = updated_at.strip() if isinstance(updated_at, str) else ""
    has_translation = meta.get("has_translation") is True or any(
        bool(item.get("vi_text"))
        for items in clean_pages.values()
        for item in items
    )
    return BatchCheckpoint(
        version=CHECKPOINT_VERSION,
        pages=clean_pages,
        source_dir=source_dir,
        chapter_name=chapter_name,
        exported_paths=exported_paths,
        updated_at=updated_at,
        has_translation=has_translation,
    )


def _normalize_match_path(path_value: str | Path) -> str:
    try:
        resolved = str(Path(path_value).resolve())
    except OSError:
        resolved = os.path.abspath(str(path_value))
    return os.path.normcase(os.path.normpath(resolved))


_checkpoint_meta_lock = threading.Lock()
_checkpoint_meta_cache: dict[Path, tuple[int, int, dict[str, Any]]] = {}


def _checkpoint_cache_key(checkpoint_file: Path) -> Path:
    try:
        return checkpoint_file.resolve()
    except OSError:
        return checkpoint_file


def _cache_checkpoint_meta(checkpoint_file: Path, meta: dict[str, Any]) -> None:
    key = _checkpoint_cache_key(checkpoint_file)
    try:
        st = checkpoint_file.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return
    with _checkpoint_meta_lock:
        _checkpoint_meta_cache[key] = (sig[0], sig[1], dict(meta))


def _get_cached_checkpoint_meta(checkpoint_file: Path) -> dict[str, Any] | None:
    key = _checkpoint_cache_key(checkpoint_file)
    try:
        st = checkpoint_file.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        with _checkpoint_meta_lock:
            _checkpoint_meta_cache.pop(key, None)
        return None
    with _checkpoint_meta_lock:
        hit = _checkpoint_meta_cache.get(key)
        if hit is None:
            return None
        if (hit[0], hit[1]) != sig:
            _checkpoint_meta_cache.pop(key, None)
            return None
        return dict(hit[2])


def _invalidate_checkpoint_meta(checkpoint_file: Path) -> None:
    key = _checkpoint_cache_key(checkpoint_file)
    with _checkpoint_meta_lock:
        _checkpoint_meta_cache.pop(key, None)


def save_checkpoint(
    checkpoint_file: Path,
    pages: dict[str, list[dict[str, Any]]],
    on_error: Callable[[str], None] | None = None,
    *,
    source_dir: str | Path | None = None,
    chapter_name: str | None = None,
    exported_paths: Iterable[str | Path] | None = None,
    updated_at: str | None = None,
) -> bool:
    """Atomically write checkpoint pages + metadata via temp file + os.replace."""
    existing_meta: dict[str, Any] = {}
    need_existing_meta = (
        source_dir is None
        or not isinstance(chapter_name, str)
        or not chapter_name.strip()
        or exported_paths is None
    )
    if need_existing_meta:
        cached_meta = _get_cached_checkpoint_meta(checkpoint_file)
        if cached_meta is not None:
            existing_meta = cached_meta
        elif checkpoint_file.exists():
            try:
                prev_data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
                if isinstance(prev_data, dict) and isinstance(prev_data.get("meta"), dict):
                    existing_meta = prev_data["meta"]
            except (OSError, json.JSONDecodeError):
                existing_meta = {}

    eff_source_dir = (
        str(source_dir).strip()
        if source_dir is not None and str(source_dir).strip()
        else str(existing_meta.get("source_dir", "") or "").strip()
    )
    eff_chapter = (
        chapter_name.strip()
        if isinstance(chapter_name, str) and chapter_name.strip()
        else str(existing_meta.get("chapter_name", "") or "").strip()
    )
    if not eff_chapter and eff_source_dir:
        eff_chapter = Path(eff_source_dir).name

    if exported_paths is not None:
        eff_exported = [str(p).strip() for p in exported_paths if str(p).strip()]
    else:
        raw_prev_exp = existing_meta.get("exported_paths", [])
        eff_exported = [p.strip() for p in raw_prev_exp if isinstance(p, str) and p.strip()] if isinstance(raw_prev_exp, list) else []

    eff_updated_at = (
        updated_at.strip()
        if isinstance(updated_at, str) and updated_at.strip()
        else datetime.now().isoformat(timespec="seconds")
    )
    has_trans = any(
        isinstance(item, dict) and isinstance(item.get("vi_text"), str) and item.get("vi_text", "").strip() != ""
        for items in pages.values()
        if isinstance(items, list)
        for item in items
    )

    payload = {
        "version": CHECKPOINT_VERSION,
        "pages": pages,
        "meta": {
            "source_dir": eff_source_dir,
            "chapter_name": eff_chapter,
            "exported_paths": eff_exported,
            "updated_at": eff_updated_at,
            "has_translation": has_trans,
        },
    }
    try:
        write_text_atomic(checkpoint_file, json.dumps(payload, ensure_ascii=False))
        _cache_checkpoint_meta(checkpoint_file, payload["meta"])
        return True
    except OSError as exc:
        _emit_error(on_error, f"⚠️ Không thể lưu checkpoint {checkpoint_file.name}: {exc}")
        return False


def save_checkpoint_with_backup(
    checkpoint_file: Path,
    pages: dict[str, list[dict[str, Any]]],
    on_error: Callable[[str], None] | None = None,
    *,
    backup_file: Path | None = None,
    source_dir: str | Path | None = None,
    chapter_name: str | None = None,
    exported_paths: Iterable[str | Path] | None = None,
    updated_at: str | None = None,
) -> bool:
    """Save primary checkpoint and, when configured, an identical-timestamp app backup."""
    eff_updated_at = (
        updated_at.strip()
        if isinstance(updated_at, str) and updated_at.strip()
        else datetime.now().isoformat(timespec="seconds")
    )
    ok = save_checkpoint(
        checkpoint_file,
        pages,
        on_error=on_error,
        source_dir=source_dir,
        chapter_name=chapter_name,
        exported_paths=exported_paths,
        updated_at=eff_updated_at,
    )
    if backup_file is not None and _normalize_match_path(backup_file) != _normalize_match_path(checkpoint_file):
        save_checkpoint(
            backup_file,
            pages,
            on_error=on_error,
            source_dir=source_dir,
            chapter_name=chapter_name,
            exported_paths=exported_paths,
            updated_at=eff_updated_at,
        )
    return ok


def load_checkpoint_summary(checkpoint_file: Path) -> CheckpointSummary | None:
    """Fast metadata-only summary reader that skips per-item OCR validation."""
    cp_file = Path(checkpoint_file)
    if not cp_file.exists():
        return None
    try:
        data = json.loads(cp_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("version") != CHECKPOINT_VERSION:
        return None
    raw_pages = data.get("pages", {})
    if not isinstance(raw_pages, dict) or not raw_pages:
        return None
    page_count = sum(1 for v in raw_pages.values() if isinstance(v, list))
    if page_count == 0:
        return None
    meta = data.get("meta", {}) if isinstance(data.get("meta"), dict) else {}
    _cache_checkpoint_meta(cp_file, meta)
    source_dir = str(meta.get("source_dir", "") or "").strip()
    chapter_name = str(meta.get("chapter_name", "") or "").strip()
    raw_exp = meta.get("exported_paths", [])
    exported_paths = [p.strip() for p in raw_exp if isinstance(p, str) and p.strip()] if isinstance(raw_exp, list) else []
    updated_at = str(meta.get("updated_at", "") or "").strip()
    if not updated_at:
        try:
            mtime = cp_file.stat().st_mtime
        except OSError:
            mtime = 0.0
        updated_at = datetime.fromtimestamp(mtime).isoformat(timespec="seconds") if mtime > 0 else ""
    has_translation = meta.get("has_translation")
    if not isinstance(has_translation, bool):
        has_translation = any(
            isinstance(item, dict) and isinstance(item.get("vi_text"), str) and item.get("vi_text", "").strip() != ""
            for items in raw_pages.values()
            if isinstance(items, list)
            for item in items
        )
    name = chapter_name or (Path(source_dir).name if source_dir else cp_file.stem)
    source_exists = bool(source_dir) and Path(source_dir).exists()
    return CheckpointSummary(
        checkpoint_file=cp_file,
        chapter_name=name,
        source_dir=source_dir,
        page_count=page_count,
        updated_at=updated_at,
        has_translation=bool(has_translation),
        exported_paths=tuple(exported_paths),
        source_exists=source_exists,
    )


def rename_checkpoint(
    checkpoint_file: Path,
    new_name: str,
    *,
    checkpoints_dir: Path | None = None,
    backup_file: Path | None = None,
) -> CheckpointSummary:
    """Update checkpoint display chapter_name without altering disk folders or updated_at order."""
    cp_file = Path(checkpoint_file)
    resolved = cp_file.resolve()
    if resolved.suffix.lower() != ".json":
        raise ValueError("Đường dẫn checkpoint không hợp lệ.")
    if checkpoints_dir is not None:
        cp_dir = Path(checkpoints_dir).resolve()
        if not resolved.is_relative_to(cp_dir):
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")
    if not cp_file.exists():
        raise FileNotFoundError("Không tìm thấy checkpoint.")

    try:
        st_stat = cp_file.stat()
        orig_times_ns: tuple[int, int] | None = (st_stat.st_atime_ns, st_stat.st_mtime_ns)
        mtime = st_stat.st_mtime
    except OSError:
        orig_times_ns = None
        mtime = 0.0

    try:
        data = json.loads(cp_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Không thể đọc checkpoint: {exc}") from exc

    if (
        not isinstance(data, dict)
        or data.get("version") != CHECKPOINT_VERSION
        or not isinstance(data.get("pages"), dict)
    ):
        raise ValueError("Checkpoint không hợp lệ hoặc sai phiên bản.")

    raw_meta = data.get("meta")
    meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    source_dir = str(meta.get("source_dir", "") or "").strip()
    cleaned = re.sub(r"[\r\n]+", " ", str(new_name or "")).strip()[:MAX_CHAPTER_NAME_LENGTH]
    eff_name = cleaned or (Path(source_dir).name if source_dir else cp_file.stem)

    if not str(meta.get("updated_at", "") or "").strip() and mtime > 0:
        meta["updated_at"] = datetime.fromtimestamp(mtime).isoformat(timespec="seconds")
    meta["chapter_name"] = eff_name
    data["meta"] = meta

    write_text_atomic(cp_file, json.dumps(data, ensure_ascii=False))
    if orig_times_ns is not None:
        try:
            os.utime(cp_file, ns=orig_times_ns)
        except OSError:
            pass
    _cache_checkpoint_meta(cp_file, meta)
    summary = load_checkpoint_summary(cp_file)
    if summary is None:
        raise ValueError("Checkpoint rỗng hoặc không hợp lệ.")
    if (
        backup_file is not None
        and Path(backup_file).exists()
        and _normalize_match_path(backup_file) != _normalize_match_path(cp_file)
    ):
        try:
            rename_checkpoint(Path(backup_file), eff_name)
        except (OSError, ValueError):
            pass
    return summary


_registry_lock = threading.Lock()


def load_external_checkpoint_paths(registry_file: Path) -> list[Path]:
    """Return deduplicated list of registered external checkpoint paths."""
    reg = Path(registry_file)
    with _registry_lock:
        if not reg.exists():
            return []
        try:
            raw = json.loads(reg.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
    if not isinstance(raw, list):
        return []
    seen: set[str] = set()
    out: list[Path] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            continue
        p = Path(item.strip())
        try:
            p = p.resolve()
        except OSError:
            pass
        norm = _normalize_match_path(p)
        if norm not in seen:
            seen.add(norm)
            out.append(p)
    return out


def register_external_checkpoint(registry_file: Path, checkpoint_file: Path) -> None:
    """Add an external checkpoint path to the persistent registry file."""
    reg = Path(registry_file)
    target = Path(checkpoint_file)
    try:
        target = target.resolve()
    except OSError:
        pass
    target_norm = _normalize_match_path(target)
    with _registry_lock:
        existing: list[str] = []
        if reg.exists():
            try:
                raw = json.loads(reg.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    existing = [str(x).strip() for x in raw if isinstance(x, str) and x.strip()]
            except (OSError, json.JSONDecodeError):
                existing = []
        if any(_normalize_match_path(x) == target_norm for x in existing):
            return
        existing.append(str(target))
        try:
            write_text_atomic(reg, json.dumps(existing, ensure_ascii=False, indent=2))
        except OSError:
            pass


def unregister_external_checkpoint(registry_file: Path, checkpoint_file: Path) -> None:
    """Remove an external checkpoint path from the persistent registry file."""
    reg = Path(registry_file)
    target_norm = _normalize_match_path(checkpoint_file)
    with _registry_lock:
        if not reg.exists():
            return
        try:
            raw = json.loads(reg.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, list):
            return
        filtered = [
            str(x).strip()
            for x in raw
            if isinstance(x, str) and x.strip() and _normalize_match_path(x) != target_norm
        ]
        try:
            write_text_atomic(reg, json.dumps(filtered, ensure_ascii=False, indent=2))
        except OSError:
            pass


def _file_sort_key(cp_file: Path, updated_at: str) -> tuple[str, float]:
    try:
        mtime = cp_file.stat().st_mtime
    except OSError:
        mtime = 0.0
    return (updated_at, mtime)


def list_saved_checkpoints(
    checkpoints_dir: Path,
    external_registry_file: Path | None = None,
) -> list[CheckpointSummary]:
    """List locally saved checkpoints (app + registered OCR-folder), deduplicated and sorted newest-first."""
    root = Path(checkpoints_dir)
    app_by_norm: dict[str, CheckpointSummary] = {}
    if root.exists():
        for cp_file in root.glob("*.json"):
            summary = load_checkpoint_summary(cp_file)
            if summary is None:
                continue
            app_by_norm[_normalize_match_path(cp_file)] = summary

    paired_app_norms: set[str] = set()
    entries: list[tuple[str, float, CheckpointSummary]] = []

    if external_registry_file is not None:
        for ext_path in load_external_checkpoint_paths(external_registry_file):
            ext_summary = load_checkpoint_summary(ext_path)
            if ext_summary is None:
                continue
            candidate_app_norms: list[str] = []
            for dir_hint in (ext_path.parent, Path(ext_summary.source_dir) if ext_summary.source_dir else None):
                if dir_hint is not None:
                    candidate_app_norms.append(
                        _normalize_match_path(build_checkpoint_path(root, dir_hint))
                    )
            paired_app: CheckpointSummary | None = None
            for cand_norm in candidate_app_norms:
                if cand_norm in app_by_norm:
                    paired_app = app_by_norm[cand_norm]
                    paired_app_norms.add(cand_norm)
                    break

            if paired_app is not None:
                ext_key = _file_sort_key(ext_summary.checkpoint_file, ext_summary.updated_at)
                app_key = _file_sort_key(paired_app.checkpoint_file, paired_app.updated_at)
                app_is_newer = (
                    app_key[0] > ext_key[0]
                    or (app_key[0] == ext_key[0] and (app_key[1] - ext_key[1]) >= 1.0)
                )
                if app_is_newer:
                    chosen = CheckpointSummary(
                        checkpoint_file=paired_app.checkpoint_file,
                        chapter_name=paired_app.chapter_name,
                        source_dir=paired_app.source_dir,
                        page_count=paired_app.page_count,
                        updated_at=paired_app.updated_at,
                        has_translation=paired_app.has_translation,
                        exported_paths=paired_app.exported_paths,
                        source_exists=paired_app.source_exists,
                        storage_kind="ocr_folder_with_backup",
                        backup_file=ext_summary.checkpoint_file.resolve(),
                    )
                else:
                    chosen = CheckpointSummary(
                        checkpoint_file=ext_summary.checkpoint_file.resolve(),
                        chapter_name=ext_summary.chapter_name,
                        source_dir=ext_summary.source_dir,
                        page_count=ext_summary.page_count,
                        updated_at=ext_summary.updated_at,
                        has_translation=ext_summary.has_translation,
                        exported_paths=ext_summary.exported_paths,
                        source_exists=ext_summary.source_exists,
                        storage_kind="ocr_folder_with_backup",
                        backup_file=paired_app.checkpoint_file.resolve(),
                    )
                sort_k = _file_sort_key(chosen.checkpoint_file, chosen.updated_at)
                entries.append((sort_k[0], sort_k[1], chosen))
            else:
                chosen = CheckpointSummary(
                    checkpoint_file=ext_summary.checkpoint_file.resolve(),
                    chapter_name=ext_summary.chapter_name,
                    source_dir=ext_summary.source_dir,
                    page_count=ext_summary.page_count,
                    updated_at=ext_summary.updated_at,
                    has_translation=ext_summary.has_translation,
                    exported_paths=ext_summary.exported_paths,
                    source_exists=ext_summary.source_exists,
                    storage_kind="ocr_folder",
                    backup_file=None,
                )
                sort_k = _file_sort_key(chosen.checkpoint_file, chosen.updated_at)
                entries.append((sort_k[0], sort_k[1], chosen))

    for norm, app_summary in app_by_norm.items():
        if norm in paired_app_norms:
            continue
        sort_k = _file_sort_key(app_summary.checkpoint_file, app_summary.updated_at)
        entries.append((sort_k[0], sort_k[1], app_summary))

    entries.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return [row[2] for row in entries]


def find_checkpoint_by_exported_path(
    checkpoints_dir: Path,
    exported_txt_path: str | Path,
) -> Path | None:
    """Find the local checkpoint whose exported_paths matches exported_txt_path."""
    target_norm = _normalize_match_path(exported_txt_path)
    for summary in list_saved_checkpoints(checkpoints_dir):
        for exp in summary.exported_paths:
            if _normalize_match_path(exp) == target_norm:
                return summary.checkpoint_file
    return None


def find_portable_checkpoint_for_txt(
    checkpoints_dir: Path,
    exported_txt_path: str | Path,
) -> Path | None:
    """Locate a checkpoint for a .txt file: sibling obyg_checkpoint.json, sibling *.json, or app registry."""
    txt_file = Path(exported_txt_path)
    parent = txt_file.parent
    if parent.exists():
        preferred = parent / FOLDER_CHECKPOINT_FILENAME
        if load_checkpoint_summary(preferred) is not None:
            return preferred
        for cand in sorted(parent.glob("*.json")):
            if load_checkpoint_summary(cand) is not None:
                return cand
    return find_checkpoint_by_exported_path(checkpoints_dir, txt_file)


def resolve_chapter_checkpoint(
    checkpoints_dir: Path,
    chapter_dir: Path,
) -> tuple[Path | None, Path | None]:
    """Return (primary, backup) existing checkpoint files for chapter_dir, preferring the newer copy."""
    folder_cp = build_folder_checkpoint_path(chapter_dir)
    app_cp = build_checkpoint_path(checkpoints_dir, chapter_dir)
    folder_sum = load_checkpoint_summary(folder_cp)
    app_sum = load_checkpoint_summary(app_cp)

    if folder_sum is not None and app_sum is not None:
        f_key = _file_sort_key(folder_cp, folder_sum.updated_at)
        a_key = _file_sort_key(app_cp, app_sum.updated_at)
        if a_key[0] > f_key[0] or (a_key[0] == f_key[0] and (a_key[1] - f_key[1]) >= 1.0):
            return app_cp, folder_cp
        return folder_cp, app_cp
    if folder_sum is not None:
        return folder_cp, None
    if app_sum is not None:
        return app_cp, None
    return None, None


def clear_all_checkpoints(
    checkpoints_dir: Path,
    on_error: Callable[[str], None] | None = None,
) -> int:
    """Delete all *.json checkpoint files in checkpoints_dir and return count removed."""
    root = Path(checkpoints_dir)
    if not root.exists():
        return 0
    removed = 0
    for cp_file in list(root.glob("*.json")):
        if clear_checkpoint(cp_file, on_error=on_error):
            removed += 1
    return removed


def clear_checkpoint(
    checkpoint_file: Path,
    on_error: Callable[[str], None] | None = None,
) -> bool:
    """Remove checkpoint file if present."""
    _invalidate_checkpoint_meta(checkpoint_file)
    if not checkpoint_file.exists():
        return True
    try:
        checkpoint_file.unlink()
        _invalidate_checkpoint_meta(checkpoint_file)
        return True
    except OSError as exc:
        _emit_error(on_error, f"⚠️ Không thể xóa checkpoint {checkpoint_file.name}: {exc}")
        return False


def build_folder_checkpoint_path(chapter_dir: Path) -> Path:
    """Return portable checkpoint path <chapter_dir>/obyg_checkpoint.json."""
    return Path(chapter_dir) / FOLDER_CHECKPOINT_FILENAME


def build_checkpoint_path(checkpoints_dir: Path, chapter_dir: Path) -> Path:
    """Build project-scoped checkpoint path <slug>_<hash8>.json from chapter_dir."""
    try:
        resolved = str(Path(chapter_dir).resolve())
    except OSError:
        resolved = os.path.abspath(str(chapter_dir))
    normalized = os.path.normcase(resolved)
    hash8 = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
    raw_name = Path(chapter_dir).name.strip()
    slug = re.sub(r'[<>:"/\\|?*\s]+', "_", raw_name).strip("._")[:40]
    if not slug:
        slug = "root"
    return Path(checkpoints_dir) / f"{slug}_{hash8}.json"
