"""Auto-update manifest parsing, SHA-256 verification, chunked download, and Windows self-replacement."""

from __future__ import annotations

from dataclasses import dataclass
import ctypes
from datetime import datetime
from enum import StrEnum
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from typing import Any, Callable
from urllib.error import HTTPError, URLError
import urllib.request

from ObyG import build_info
from ObyG.workspace.config import resolve_data_dir

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DOWNLOAD_CHUNK_BYTES = 65536
MAX_MANIFEST_BYTES = 128 * 1024
MAX_INSTALLER_BYTES = 512 * 1024 * 1024


class UpdateError(Exception):
    """Base error for auto-update failures."""


class UpdateCancelledError(UpdateError):
    """Raised when the user cancels an active update download."""


class UpdateIntegrityError(UpdateError):
    """Raised when a downloaded update fails SHA-256 verification."""


@dataclass(frozen=True)
class BuildIdentity:
    """Embedded build metadata identifying the running ObyG build."""

    version: str
    build_sha: str
    built_at: str


@dataclass(frozen=True)
class UpdateManifest:
    """Validated remote release manifest describing the latest ObyG.exe build."""

    version: str
    build_sha: str
    built_at: str
    sha256: str
    asset_name: str
    download_url: str
    release_notes: str = ""


class UpdateStatus(StrEnum):
    """Explicit outcome status for auto-update checks."""

    UP_TO_DATE = "up_to_date"
    UPDATE_AVAILABLE = "update_available"
    ERROR = "error"
    UNSUPPORTED_IN_DEV = "unsupported_in_dev"


@dataclass(frozen=True)
class UpdateCheckResult:
    """Outcome of checking the rolling GitHub latest release."""

    status: UpdateStatus | str
    local_build: BuildIdentity
    remote_manifest: UpdateManifest | None = None
    error_message: str = ""


def is_frozen_executable() -> bool:
    """Return True when running from a PyInstaller-packaged executable."""
    return bool(getattr(sys, "frozen", False))


def get_local_build_identity() -> BuildIdentity:
    """Return the BuildIdentity embedded in ObyG.build_info."""
    return BuildIdentity(
        version=str(getattr(build_info, "APP_VERSION", "0.1.0")).strip() or "0.1.0",
        build_sha=str(getattr(build_info, "BUILD_SHA", "dev")).strip() or "dev",
        built_at=str(getattr(build_info, "BUILT_AT", "local")).strip() or "local",
    )


def get_manifest_url(
    repo: str = build_info.GITHUB_REPO,
    tag: str = build_info.RELEASE_TAG,
    manifest_name: str = build_info.MANIFEST_NAME,
) -> str:
    """Return direct GitHub Release download URL for update_manifest.json (zero API rate-limit)."""
    clean_repo = repo.strip().strip("/")
    clean_tag = tag.strip()
    clean_name = manifest_name.strip().lstrip("/")
    return f"https://github.com/{clean_repo}/releases/download/{clean_tag}/{clean_name}"


def _allowed_download_prefix(repo: str) -> str:
    clean_repo = repo.strip().strip("/")
    return f"https://github.com/{clean_repo}/"


def parse_update_manifest(
    raw_text: str,
    repo: str = build_info.GITHUB_REPO,
) -> UpdateManifest:
    """Parse and validate update_manifest.json text into an UpdateManifest."""
    try:
        data = json.loads((raw_text or "").strip())
    except (json.JSONDecodeError, TypeError) as exc:
        raise UpdateError(f"Manifest không hợp lệ: {exc}") from exc

    if not isinstance(data, dict):
        raise UpdateError("Manifest không đúng định dạng JSON object.")

    build_sha = str(data.get("build_sha", "")).strip()
    if not build_sha or build_sha.lower() == "dev":
        raise UpdateError("Manifest thiếu mã build_sha hợp lệ.")

    sha256 = str(data.get("sha256", "")).strip().lower()
    if not _SHA256_RE.match(sha256):
        raise UpdateError("Manifest có mã SHA-256 không hợp lệ.")

    download_url = str(data.get("download_url", "")).strip()
    allowed_prefix = _allowed_download_prefix(repo)
    if not download_url.startswith(allowed_prefix):
        raise UpdateError("URL tải bản cập nhật không thuộc repository hợp lệ.")

    version = str(data.get("version", "")).strip() or "0.1.0"
    built_at = str(data.get("built_at", "")).strip()
    asset_name = str(data.get("asset_name", "")).strip() or build_info.ASSET_NAME
    release_notes = str(data.get("release_notes", "") or "").strip()

    return UpdateManifest(
        version=version,
        build_sha=build_sha,
        built_at=built_at,
        sha256=sha256,
        asset_name=asset_name,
        download_url=download_url,
        release_notes=release_notes,
    )


def _parse_built_at(value: str) -> datetime | None:
    """Parse ISO UTC built_at timestamp (%Y-%m-%dT%H:%M:%SZ), returning None on invalid input."""
    text = (value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def is_update_available(local_build: BuildIdentity, remote_manifest: UpdateManifest) -> bool:
    """Return True when remote_manifest represents a different, valid build that is not older than local_build."""
    local_sha = (local_build.build_sha or "").strip().lower()
    remote_sha = (remote_manifest.build_sha or "").strip().lower()
    if not local_sha or local_sha == "dev":
        return False
    if not remote_sha or remote_sha == "dev":
        return False
    if local_sha == remote_sha:
        return False
    local_dt = _parse_built_at(local_build.built_at)
    remote_dt = _parse_built_at(remote_manifest.built_at)
    if local_dt is not None and remote_dt is not None and remote_dt < local_dt:
        return False
    return True


def check_for_update(
    timeout_sec: float = 8.0,
    force_in_dev: bool = False,
    opener: Callable[..., Any] | None = None,
) -> UpdateCheckResult:
    """Fetch remote update_manifest.json and compare with local BuildIdentity."""
    local_build = get_local_build_identity()
    if not is_frozen_executable() and not force_in_dev:
        return UpdateCheckResult(
            status="unsupported_in_dev",
            local_build=local_build,
        )

    url = get_manifest_url()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"ObyG-Updater/{local_build.version}",
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        },
    )
    open_fn = opener if opener is not None else urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout_sec) as resp:
            raw_bytes = resp.read(MAX_MANIFEST_BYTES + 1)
        if len(raw_bytes) > MAX_MANIFEST_BYTES:
            raise UpdateError(f"Manifest vượt quá giới hạn kích thước ({MAX_MANIFEST_BYTES} bytes).")
        raw_text = raw_bytes.decode("utf-8")
        manifest = parse_update_manifest(raw_text)
    except HTTPError as exc:
        return UpdateCheckResult(
            status="error",
            local_build=local_build,
            error_message=f"Không thể kiểm tra cập nhật (HTTP {exc.code}).",
        )
    except (URLError, TimeoutError, OSError, UnicodeDecodeError) as exc:
        return UpdateCheckResult(
            status="error",
            local_build=local_build,
            error_message=f"Lỗi kết nối khi kiểm tra cập nhật: {exc}",
        )
    except UpdateError as exc:
        return UpdateCheckResult(
            status="error",
            local_build=local_build,
            error_message=str(exc),
        )

    status = "update_available" if is_update_available(local_build, manifest) else "up_to_date"
    return UpdateCheckResult(
        status=status,
        local_build=local_build,
        remote_manifest=manifest,
    )


def compute_file_sha256(file_path: Path) -> str:
    """Compute lowercase hexadecimal SHA-256 digest for file_path."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            chunk = fh.read(_DOWNLOAD_CHUNK_BYTES)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def _cleanup_file(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def download_update_file(
    url: str,
    dest_path: Path,
    expected_sha256: str,
    on_progress: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout_sec: float = 30.0,
    repo: str = build_info.GITHUB_REPO,
    opener: Callable[..., Any] | None = None,
) -> Path:
    """Stream-download update executable, support cancellation, verify SHA-256, and move to dest_path."""
    clean_url = (url or "").strip()
    if not clean_url.startswith(_allowed_download_prefix(repo)):
        raise UpdateError("URL tải bản cập nhật không hợp lệ.")
    clean_expected = (expected_sha256 or "").strip().lower()
    if not _SHA256_RE.match(clean_expected):
        raise UpdateError("Mã SHA-256 kỳ vọng không hợp lệ.")

    dest = Path(dest_path)
    part_path = dest.with_name(f"{dest.name}.part")
    _cleanup_file(part_path)

    req = urllib.request.Request(
        clean_url,
        headers={"User-Agent": "ObyG-Updater/1.0"},
    )
    open_fn = opener if opener is not None else urllib.request.urlopen

    try:
        with open_fn(req, timeout=timeout_sec) as resp:
            total_header = resp.headers.get("Content-Length") if hasattr(resp, "headers") and resp.headers else None
            try:
                total_bytes = int(total_header) if total_header is not None else 0
            except (TypeError, ValueError):
                total_bytes = 0
            if total_bytes > MAX_INSTALLER_BYTES:
                raise UpdateError(
                    f"Tệp bộ cài vượt quá giới hạn kích thước ({MAX_INSTALLER_BYTES} bytes)."
                )

            downloaded = 0
            with open(part_path, "wb") as out:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateCancelledError("Người dùng đã hủy tải bản cập nhật.")
                    chunk = resp.read(_DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    if downloaded + len(chunk) > MAX_INSTALLER_BYTES:
                        raise UpdateError(
                            f"Tệp bộ cài vượt quá giới hạn kích thước ({MAX_INSTALLER_BYTES} bytes)."
                        )
                    out.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total_bytes)
                if on_progress is not None and total_bytes <= 0 and downloaded > 0:
                    on_progress(downloaded, downloaded)

        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCancelledError("Người dùng đã hủy tải bản cập nhật.")

        actual_sha256 = compute_file_sha256(part_path)
        if actual_sha256 != clean_expected:
            raise UpdateIntegrityError(
                "Tệp tải về không khớp mã kiểm tra toàn vẹn (SHA-256). Đã hủy cập nhật."
            )

        os.replace(part_path, dest)
        return dest
    except UpdateError:
        _cleanup_file(part_path)
        raise
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        _cleanup_file(part_path)
        raise UpdateError(f"Không thể tải bản cập nhật: {exc}") from exc


def cleanup_stale_installers(
    temp_dir: Path | None = None,
    keep_path: Path | None = None,
) -> int:
    """Remove leftover ObyG-Setup-*.exe(.part) files from the update directory."""
    target_dir = Path(temp_dir) if temp_dir is not None else resolve_data_dir() / "updates"
    if not target_dir.is_dir():
        return 0
    keep_resolved = Path(keep_path).resolve() if keep_path is not None else None
    removed = 0
    for pattern in ("ObyG-Setup-*.exe", "ObyG-Setup-*.exe.part"):
        for candidate in target_dir.glob(pattern):
            if not candidate.is_file():
                continue
            try:
                if keep_resolved is not None and candidate.resolve() == keep_resolved:
                    continue
                candidate.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def get_installer_download_path(
    manifest: UpdateManifest,
    temp_dir: Path | None = None,
) -> Path:
    """Return a writable path for downloading ObyG-Setup.exe."""
    target_dir = Path(temp_dir) if temp_dir is not None else resolve_data_dir() / "updates"
    target_dir.mkdir(parents=True, exist_ok=True)
    raw_sha = (manifest.build_sha or "").strip()
    safe_sha = re.sub(r"[^A-Za-z0-9_-]", "", raw_sha) or "latest"
    return target_dir / f"ObyG-Setup-{safe_sha}.exe"


def build_installer_launch_args(silent: bool = True) -> list[str]:
    """Return Inno Setup command-line arguments for an in-place upgrade."""
    if silent:
        return ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/SP-"]
    return ["/NORESTART", "/CLOSEAPPLICATIONS"]


def launch_windows_installer(
    installer_path: Path,
    silent: bool = True,
    expected_sha256: str | None = None,
) -> None:
    """Launch the downloaded Windows installer (elevated via UAC on Windows)."""
    path = Path(installer_path)
    if not path.is_file():
        raise UpdateError("Không tìm thấy tệp bộ cài cập nhật.")

    if expected_sha256 is not None:
        clean_expected = expected_sha256.strip().lower()
        actual_sha256 = compute_file_sha256(path)
        if actual_sha256 != clean_expected:
            raise UpdateIntegrityError(
                "Tệp bộ cài cập nhật không khớp mã kiểm tra toàn vẹn (SHA-256). Đã hủy cập nhật."
            )

    args = build_installer_launch_args(silent=silent)
    if sys.platform == "win32":
        rc = int(
            ctypes.windll.shell32.ShellExecuteW(
                None,
                "runas",
                str(path),
                subprocess.list2cmdline(args),
                str(path.parent),
                1,
            )
        )
        if rc <= 32:
            if rc == 5:
                raise UpdateCancelledError("Người dùng đã hủy cấp quyền quản trị (UAC).")
            raise UpdateError(f"Không thể khởi chạy bộ cài cập nhật (mã lỗi {rc}).")
        return

    subprocess.Popen(
        [str(path), *args],
        cwd=str(path.parent),
        close_fds=True,
    )
