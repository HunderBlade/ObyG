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
from typing import Any, Callable, Iterable, Sequence

from ObyG.workspace.config import (
    CHECKPOINT_VERSION,
    FOLDER_CHECKPOINT_FILENAME,
    _emit_error,
    normalize_box_2d,
    write_text_atomic,
)

MAX_CHAPTER_NAME_LENGTH = 120
MAX_FOLDER_NAME_LENGTH = 80
FOLDERS_REGISTRY_FILENAME = "checkpoint_folders.json"


def normalize_folder_name(raw: Any) -> str:
    """Normalize a 1-level saved-chapter folder name."""
    if not isinstance(raw, str):
        return ""
    return re.sub(r"[\r\n]+", " ", raw).strip()[:MAX_FOLDER_NAME_LENGTH]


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
    folder: str = ""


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
    folder: str = ""


@dataclass(frozen=True)
class OpenedCheckpoint:
    """Resolved checkpoint payload and storage pairing returned by CheckpointStore."""

    checkpoint: BatchCheckpoint
    work_dir: Path
    primary_file: Path
    backup_file: Path | None = None
    warnings: tuple[str, ...] = ()
    reconstructed: bool = False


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
    folder = normalize_folder_name(meta.get("folder", ""))
    return BatchCheckpoint(
        version=CHECKPOINT_VERSION,
        pages=clean_pages,
        source_dir=source_dir,
        chapter_name=chapter_name,
        exported_paths=exported_paths,
        updated_at=updated_at,
        has_translation=has_translation,
        folder=folder,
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
    folder: str | None = None,
) -> bool:
    """Atomically write checkpoint pages + metadata via temp file + os.replace."""
    existing_meta: dict[str, Any] = {}
    need_existing_meta = (
        source_dir is None
        or not isinstance(chapter_name, str)
        or not chapter_name.strip()
        or exported_paths is None
        or folder is None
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

    eff_folder = (
        normalize_folder_name(folder)
        if folder is not None
        else normalize_folder_name(existing_meta.get("folder", ""))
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
            "folder": eff_folder,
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
    folder: str | None = None,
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
        folder=folder,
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
            folder=folder,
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
    folder = normalize_folder_name(meta.get("folder", ""))
    return CheckpointSummary(
        checkpoint_file=cp_file,
        chapter_name=name,
        source_dir=source_dir,
        page_count=page_count,
        updated_at=updated_at,
        has_translation=bool(has_translation),
        exported_paths=tuple(exported_paths),
        source_exists=source_exists,
        folder=folder,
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


def set_checkpoint_folder(
    checkpoint_file: Path,
    folder: str,
    *,
    checkpoints_dir: Path | None = None,
    backup_file: Path | None = None,
) -> CheckpointSummary:
    """Update checkpoint meta.folder without altering disk folders or updated_at order."""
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
    eff_folder = normalize_folder_name(folder)

    if not str(meta.get("updated_at", "") or "").strip() and mtime > 0:
        meta["updated_at"] = datetime.fromtimestamp(mtime).isoformat(timespec="seconds")
    meta["folder"] = eff_folder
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
            set_checkpoint_folder(Path(backup_file), eff_folder)
        except (OSError, ValueError):
            pass
    return summary


_folders_lock = threading.Lock()


def _dedupe_sort_folders(folders: Iterable[str]) -> list[str]:
    by_lower: dict[str, str] = {}
    for raw in folders:
        clean = normalize_folder_name(raw)
        if not clean:
            continue
        key = clean.lower()
        if key not in by_lower:
            by_lower[key] = clean
    return sorted(by_lower.values(), key=lambda s: [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)])


def load_checkpoint_folders(folders_file: Path) -> list[str]:
    """Load persisted virtual folder names for Saved Chapters."""
    reg = Path(folders_file)
    with _folders_lock:
        if not reg.exists():
            return []
        try:
            raw = json.loads(reg.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
    if not isinstance(raw, list):
        return []
    return _dedupe_sort_folders(raw)


def save_checkpoint_folders(folders_file: Path, folders: Iterable[str]) -> list[str]:
    """Atomically persist deduplicated, naturally sorted virtual folder names."""
    reg = Path(folders_file)
    cleaned = _dedupe_sort_folders(folders)
    with _folders_lock:
        write_text_atomic(reg, json.dumps(cleaned, ensure_ascii=False, indent=2))
    return cleaned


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


def is_app_copy_newer(
    ext_file: Path,
    ext_updated_at: str,
    app_file: Path,
    app_updated_at: str,
) -> bool:
    """Return True if the app checkpoint copy is strictly newer than the OCR-folder copy."""
    ext_key = _file_sort_key(ext_file, ext_updated_at)
    app_key = _file_sort_key(app_file, app_updated_at)
    return app_key[0] > ext_key[0] or (
        app_key[0] == ext_key[0] and (app_key[1] - ext_key[1]) >= 1.0
    )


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
                app_is_newer = is_app_copy_newer(
                    ext_summary.checkpoint_file,
                    ext_summary.updated_at,
                    paired_app.checkpoint_file,
                    paired_app.updated_at,
                )
                primary_item = paired_app if app_is_newer else ext_summary
                secondary_file = (
                    ext_summary.checkpoint_file.resolve()
                    if app_is_newer
                    else paired_app.checkpoint_file.resolve()
                )
                chosen = CheckpointSummary(
                    checkpoint_file=primary_item.checkpoint_file.resolve(),
                    chapter_name=primary_item.chapter_name,
                    source_dir=primary_item.source_dir,
                    page_count=primary_item.page_count,
                    updated_at=primary_item.updated_at,
                    has_translation=primary_item.has_translation,
                    exported_paths=primary_item.exported_paths,
                    source_exists=primary_item.source_exists,
                    storage_kind="ocr_folder_with_backup",
                    backup_file=secondary_file,
                    folder=primary_item.folder,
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
                    folder=ext_summary.folder,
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
        if is_app_copy_newer(folder_cp, folder_sum.updated_at, app_cp, app_sum.updated_at):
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


class CheckpointStore:
    """Deep module owning Chương đã lưu storage, dual-backup pairing, probing, and .txt sync."""

    def __init__(
        self,
        checkpoints_dir: Path,
        external_registry_file: Path | None = None,
    ) -> None:
        self._checkpoints_dir = Path(checkpoints_dir)
        self._external_registry_file = (
            Path(external_registry_file)
            if external_registry_file is not None
            else self._checkpoints_dir.parent / "external_checkpoints.json"
        )
        self._folders_file = self._checkpoints_dir.parent / FOLDERS_REGISTRY_FILENAME
        self._meta_cache: dict[Path, tuple[int, int, CheckpointSummary | None]] = {}
        self._meta_lock = threading.Lock()

    @property
    def checkpoints_dir(self) -> Path:
        return self._checkpoints_dir

    @property
    def external_registry_file(self) -> Path:
        return self._external_registry_file

    def _is_in_app_dir(self, cp_file: Path) -> bool:
        try:
            return cp_file.resolve().is_relative_to(self._checkpoints_dir.resolve())
        except OSError:
            return False

    def _invalidate_cache(self, cp_file: Path) -> None:
        resolved = cp_file.resolve()
        with self._meta_lock:
            self._meta_cache.pop(resolved, None)
        _invalidate_checkpoint_meta(cp_file)

    def _load_summary(self, cp_file: Path) -> CheckpointSummary | None:
        if not cp_file.exists():
            self._invalidate_cache(cp_file)
            return None
        resolved = cp_file.resolve()
        try:
            st = cp_file.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            self._invalidate_cache(cp_file)
            return None
        with self._meta_lock:
            cached = self._meta_cache.get(resolved)
        if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
            return cached[2]
        summary = load_checkpoint_summary(cp_file)
        with self._meta_lock:
            self._meta_cache[resolved] = (sig[0], sig[1], summary)
        return summary

    def storage_paths(self, chapter_dir: Path, storage_mode: str) -> tuple[Path, Path | None]:
        """Compute (primary_path, optional_backup_path) for chapter_dir under storage_mode."""
        if storage_mode == "ocr_folder":
            return (
                build_folder_checkpoint_path(chapter_dir),
                build_checkpoint_path(self._checkpoints_dir, chapter_dir),
            )
        return (build_checkpoint_path(self._checkpoints_dir, chapter_dir), None)

    def resolve_existing(self, chapter_dir: Path) -> tuple[Path | None, Path | None]:
        """Return (primary, backup) existing checkpoints for chapter_dir, preferring the newer copy."""
        folder_cp = build_folder_checkpoint_path(chapter_dir)
        app_cp = build_checkpoint_path(self._checkpoints_dir, chapter_dir)
        folder_sum = self._load_summary(folder_cp)
        app_sum = self._load_summary(app_cp)

        if folder_sum is not None and app_sum is not None:
            if is_app_copy_newer(folder_cp, folder_sum.updated_at, app_cp, app_sum.updated_at):
                return app_cp, folder_cp
            return folder_cp, app_cp
        if folder_sum is not None:
            return folder_cp, None
        if app_sum is not None:
            return app_cp, None
        return None, None

    def can_reopen(self, chapter_dir: Path) -> bool:
        """Return True if chapter_dir has a reopenable checkpoint in folder or app storage."""
        primary, _ = self.resolve_existing(chapter_dir)
        return primary is not None

    def register_external(self, cp_file: Path) -> None:
        """Register cp_file in external_checkpoints.json if stored outside checkpoints_dir."""
        if self._is_in_app_dir(cp_file):
            return
        register_external_checkpoint(self._external_registry_file, cp_file)

    def unregister_external(self, cp_file: Path) -> None:
        """Remove cp_file from external_checkpoints.json if present."""
        unregister_external_checkpoint(self._external_registry_file, cp_file)

    def probe_folder(self, folder: Path) -> list[tuple[str, Path]]:
        """Probe a folder with no images for portable checkpoint JSON or .txt exports."""
        preferred_cp = folder / FOLDER_CHECKPOINT_FILENAME
        if self._load_summary(preferred_cp) is not None:
            return [("json", preferred_cp)]
        for cand_json in sorted(folder.glob("*.json")):
            if self._load_summary(cand_json) is not None:
                return [("json", cand_json)]
        return [("txt", cand_txt) for cand_txt in sorted(folder.glob("*.txt")) if cand_txt.is_file()]

    def save(
        self,
        cp_file: Path,
        pages: dict[str, list[dict[str, Any]]],
        *,
        backup_file: Path | None = None,
        source_dir: str = "",
        chapter_name: str | None = None,
        exported_paths: list[str] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> bool:
        """Persist checkpoint (and optional backup) and register external locations."""
        ok = save_checkpoint_with_backup(
            cp_file,
            pages,
            backup_file=backup_file,
            source_dir=source_dir,
            chapter_name=chapter_name,
            exported_paths=exported_paths,
            on_error=on_error,
        )
        self._invalidate_cache(cp_file)
        if backup_file is not None:
            self._invalidate_cache(backup_file)
        if ok:
            self.register_external(cp_file)
        return ok

    def open_checkpoint(
        self,
        checkpoint_path: Path | str,
        *,
        storage_mode: str = "app",
    ) -> OpenedCheckpoint:
        """Load a .json checkpoint, preferring any newer paired app backup."""
        cp_file = Path(checkpoint_path).resolve()
        if cp_file.suffix.lower() != ".json" or not cp_file.is_file():
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")
        cp = load_checkpoint(cp_file)
        if not cp.pages:
            raise ValueError("Checkpoint rỗng hoặc không hợp lệ.")

        is_external = not self._is_in_app_dir(cp_file)
        work_dir = (
            cp_file.parent
            if is_external
            else (Path(cp.source_dir) if cp.source_dir else cp_file.parent)
        )
        backup_file: Path | None = None
        if is_external:
            self.register_external(cp_file)
            cand_backup = build_checkpoint_path(self._checkpoints_dir, work_dir)
            if cand_backup.exists() or storage_mode == "ocr_folder":
                backup_file = cand_backup
            if cand_backup.exists():
                backup_sum = self._load_summary(cand_backup)
                primary_sum = self._load_summary(cp_file)
                if backup_sum is not None and primary_sum is not None:
                    if is_app_copy_newer(
                        cp_file,
                        primary_sum.updated_at,
                        cand_backup,
                        backup_sum.updated_at,
                    ):
                        cp = load_checkpoint(cand_backup)
        else:
            if work_dir.is_dir():
                cand_folder = build_folder_checkpoint_path(work_dir)
                if cand_folder.exists():
                    backup_file = cand_folder

        return OpenedCheckpoint(
            checkpoint=cp,
            work_dir=work_dir,
            primary_file=cp_file,
            backup_file=backup_file,
        )

    def open_txt(
        self,
        txt_path: Path | str,
        *,
        storage_mode: str = "app",
        jp_prefix: str = "JP:",
        vi_prefix: str = "VI:",
        pair_separator: str = "---",
        include_line_numbers: bool = False,
    ) -> OpenedCheckpoint:
        """Open an exported .txt file via its portable checkpoint (syncing if newer) or reconstruct one."""
        from ObyG.editor.txt_import import (
            find_bilingual_pair_files,
            parse_exported_txt,
            sync_checkpoint_with_txt,
        )

        target = Path(txt_path)
        if target.suffix.lower() == ".json":
            return self.open_checkpoint(target, storage_mode=storage_mode)
        if not target.is_file():
            raise ValueError("Không tìm thấy file .txt đã chọn.")

        cp_file = find_portable_checkpoint_for_txt(self._checkpoints_dir, target)
        if cp_file is not None and cp_file.is_file():
            cp = load_checkpoint(cp_file)
            if cp.pages:
                is_external = not self._is_in_app_dir(cp_file)
                work_dir = target.parent if target.parent.is_dir() else cp_file.parent
                backup_file = (
                    build_checkpoint_path(self._checkpoints_dir, work_dir) if is_external else None
                )
                pair = find_bilingual_pair_files(target)
                txt_candidates = list(pair) if pair is not None else [target]
                try:
                    max_txt_mtime = max(p.stat().st_mtime for p in txt_candidates if p.exists())
                    txt_newer = max_txt_mtime > cp_file.stat().st_mtime + 1.0
                except OSError:
                    txt_newer = False
                warnings: list[str] = []
                if txt_newer:
                    try:
                        parsed = parse_exported_txt(
                            target,
                            jp_prefix=jp_prefix,
                            vi_prefix=vi_prefix,
                            pair_separator=pair_separator,
                            include_line_numbers=include_line_numbers,
                        )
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
                    self.register_external(cp_file)
                return OpenedCheckpoint(
                    checkpoint=cp,
                    work_dir=work_dir,
                    primary_file=cp_file,
                    backup_file=backup_file,
                    warnings=tuple(warnings),
                    reconstructed=False,
                )

        parsed = parse_exported_txt(
            target,
            jp_prefix=jp_prefix,
            vi_prefix=vi_prefix,
            pair_separator=pair_separator,
            include_line_numbers=include_line_numbers,
        )
        new_cp = BatchCheckpoint(
            pages=parsed.pages,
            source_dir=str(target.parent),
            chapter_name=target.parent.name or target.stem,
            exported_paths=tuple(str(p) for p in parsed.source_txt_paths),
            has_translation=parsed.has_translation,
        )
        new_cp_file, new_backup = self.storage_paths(target.parent, storage_mode)
        return OpenedCheckpoint(
            checkpoint=new_cp,
            work_dir=target.parent,
            primary_file=new_cp_file,
            backup_file=new_backup,
            reconstructed=True,
        )

    def list(self) -> list[CheckpointSummary]:
        """List saved checkpoints across app and external locations, deduplicated newest-first."""
        return list_saved_checkpoints(
            self._checkpoints_dir,
            external_registry_file=self._external_registry_file,
        )

    def rename(self, checkpoint_path: Path | str, new_name: str) -> CheckpointSummary:
        """Rename a saved checkpoint (and any paired backup copy)."""
        cp_file = Path(checkpoint_path).resolve()
        is_in_app = self._is_in_app_dir(cp_file)
        summaries = self.list()
        matched = next(
            (it for it in summaries if it.checkpoint_file.resolve() == cp_file),
            None,
        )
        if not is_in_app and matched is None:
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")
        backup_file = matched.backup_file if matched is not None else None
        updated = rename_checkpoint(cp_file, new_name, backup_file=backup_file)
        self._invalidate_cache(cp_file)
        if backup_file is not None:
            self._invalidate_cache(backup_file)
        return updated

    def delete(self, checkpoint_path: Path | str) -> bool:
        """Delete a saved checkpoint, any paired backup copy, and unregister external entries."""
        cp_file = Path(checkpoint_path).resolve()
        if cp_file.suffix.lower() != ".json":
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")
        is_in_app = self._is_in_app_dir(cp_file)
        summaries = self.list()
        matched = next(
            (it for it in summaries if it.checkpoint_file.resolve() == cp_file),
            None,
        )
        if not is_in_app and matched is None:
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")

        ok = clear_checkpoint(cp_file)
        self._invalidate_cache(cp_file)
        if matched is not None and matched.backup_file is not None:
            clear_checkpoint(matched.backup_file)
            self._invalidate_cache(matched.backup_file)
            self.unregister_external(matched.backup_file)
        self.unregister_external(cp_file)
        return ok

    def clear_all(self) -> int:
        """Delete all checkpoints in app storage and all registered external checkpoints."""
        removed = clear_all_checkpoints(self._checkpoints_dir)
        for item in self.list():
            if clear_checkpoint(item.checkpoint_file):
                removed += 1
            self._invalidate_cache(item.checkpoint_file)
            self.unregister_external(item.checkpoint_file)
        with self._meta_lock:
            self._meta_cache.clear()
        return removed

    def list_folders(self, summaries: Sequence[CheckpointSummary] | None = None) -> list[str]:
        """Return union of persisted empty/custom folders and folders referenced by saved checkpoints."""
        persisted = load_checkpoint_folders(self._folders_file)
        items = summaries if summaries is not None else self.list()
        used = [s.folder for s in items if s.folder]
        return _dedupe_sort_folders([*persisted, *used])

    def create_folder(self, name: str) -> list[str]:
        """Create a new empty virtual folder (case-insensitive unique)."""
        clean = normalize_folder_name(name)
        if not clean:
            raise ValueError("Tên thư mục không được để trống.")
        existing = self.list_folders()
        if any(f.lower() == clean.lower() for f in existing):
            raise ValueError("Thư mục đã tồn tại.")
        save_checkpoint_folders(self._folders_file, [*existing, clean])
        return self.list_folders()

    def rename_folder(self, old_name: str, new_name: str) -> tuple[list[str], list[CheckpointSummary]]:
        """Rename a virtual folder and batch-update every member checkpoint and its backup."""
        old_clean = normalize_folder_name(old_name)
        new_clean = normalize_folder_name(new_name)
        if not old_clean or not new_clean:
            raise ValueError("Tên thư mục không được để trống.")
        summaries = self.list()
        existing = self.list_folders(summaries)
        if old_clean not in existing:
            raise ValueError("Không tìm thấy thư mục cần đổi tên.")
        if new_clean.lower() != old_clean.lower() and any(f.lower() == new_clean.lower() for f in existing):
            raise ValueError("Thư mục mới đã tồn tại.")

        updated_folders = [new_clean if f == old_clean else f for f in existing]
        save_checkpoint_folders(self._folders_file, updated_folders)
        for item in summaries:
            if item.folder == old_clean:
                set_checkpoint_folder(item.checkpoint_file, new_clean, backup_file=item.backup_file)
                self._invalidate_cache(item.checkpoint_file)
                if item.backup_file is not None:
                    self._invalidate_cache(item.backup_file)
        refreshed = self.list()
        return self.list_folders(refreshed), refreshed

    def delete_folder(self, name: str) -> tuple[list[str], list[CheckpointSummary]]:
        """Delete a virtual folder and move member chapters back to Uncategorized without deleting them."""
        clean = normalize_folder_name(name)
        if not clean:
            raise ValueError("Tên thư mục không được để trống.")
        summaries = self.list()
        persisted = load_checkpoint_folders(self._folders_file)
        remaining = [f for f in persisted if f != clean]
        save_checkpoint_folders(self._folders_file, remaining)
        for item in summaries:
            if item.folder == clean:
                set_checkpoint_folder(item.checkpoint_file, "", backup_file=item.backup_file)
                self._invalidate_cache(item.checkpoint_file)
                if item.backup_file is not None:
                    self._invalidate_cache(item.backup_file)
        refreshed = self.list()
        return self.list_folders(refreshed), refreshed

    def set_folder(self, checkpoint_path: Path | str, folder: str) -> tuple[CheckpointSummary, list[str]]:
        """Assign or clear a saved checkpoint's virtual folder (syncing any paired backup)."""
        cp_file = Path(checkpoint_path).resolve()
        is_in_app = self._is_in_app_dir(cp_file)
        summaries = self.list()
        matched = next(
            (it for it in summaries if it.checkpoint_file.resolve() == cp_file),
            None,
        )
        if not is_in_app and matched is None:
            raise ValueError("Đường dẫn checkpoint không hợp lệ.")
        backup_file = matched.backup_file if matched is not None else None
        clean_folder = normalize_folder_name(folder)
        updated = set_checkpoint_folder(cp_file, clean_folder, backup_file=backup_file)
        self._invalidate_cache(cp_file)
        if backup_file is not None:
            self._invalidate_cache(backup_file)
        if clean_folder:
            persisted = load_checkpoint_folders(self._folders_file)
            if not any(f.lower() == clean_folder.lower() for f in persisted):
                save_checkpoint_folders(self._folders_file, [*persisted, clean_folder])
        return updated, self.list_folders()
