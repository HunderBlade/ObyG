"""Auto-update manifest parsing, SHA-256 verification, chunked download, and Windows self-replacement."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
from typing import Any, Callable
from urllib.error import HTTPError, URLError
import urllib.request

from ObyG import build_info

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DOWNLOAD_CHUNK_BYTES = 65536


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


@dataclass(frozen=True)
class UpdateCheckResult:
    """Outcome of checking the rolling GitHub latest release."""

    status: str  # "up_to_date" | "update_available" | "error" | "unsupported_in_dev"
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


def is_update_available(local_build: BuildIdentity, remote_manifest: UpdateManifest) -> bool:
    """Return True when remote_manifest represents a different, valid build than local_build."""
    local_sha = (local_build.build_sha or "").strip().lower()
    remote_sha = (remote_manifest.build_sha or "").strip().lower()
    if not local_sha or local_sha == "dev":
        return False
    if not remote_sha or remote_sha == "dev":
        return False
    return local_sha != remote_sha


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
            raw_bytes = resp.read()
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


def ensure_directory_writable(target_dir: Path) -> None:
    """Verify target_dir permits creating and deleting files before downloading."""
    probe = Path(target_dir) / f".obyg_write_test_{os.getpid()}.tmp"
    try:
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as exc:
        raise UpdateError(
            f"Không có quyền ghi vào thư mục ứng dụng ({target_dir}): {exc}"
        ) from exc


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

            downloaded = 0
            with open(part_path, "wb") as out:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateCancelledError("Người dùng đã hủy tải bản cập nhật.")
                    chunk = resp.read(_DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total_bytes)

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


def _escape_cmd_percent(value: str) -> str:
    """Escape '%' as '%%' so cmd.exe does not expand environment variables or strip '%'."""
    return value.replace("%", "%%")


def build_windows_replace_script(
    current_exe: Path,
    new_exe: Path,
    wait_pid: int,
) -> str:
    """Build a detached Windows .cmd script that replaces current_exe and relaunches it."""
    cur_str = _escape_cmd_percent(str(Path(current_exe)))
    new_str = _escape_cmd_percent(str(Path(new_exe)))
    bak_str = f"{cur_str}.bak"
    exe_dir = _escape_cmd_percent(str(Path(current_exe).parent))

    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        f'set "TARGET_EXE={cur_str}"',
        f'set "NEW_EXE={new_str}"',
        f'set "BAK_EXE={bak_str}"',
        f"set /a TRIES=0",
        ":wait_loop",
        f'tasklist /FI "PID eq {int(wait_pid)}" 2>nul | find "{int(wait_pid)}" >nul',
        "if not errorlevel 1 (",
        "  set /a TRIES+=1",
        "  if %TRIES% GEQ 60 goto do_replace",
        "  timeout /t 1 /nobreak >nul",
        "  goto wait_loop",
        ")",
        ":do_replace",
        'if exist "%BAK_EXE%" del /f /q "%BAK_EXE%" >nul 2>&1',
        'if exist "%TARGET_EXE%" move /y "%TARGET_EXE%" "%BAK_EXE%" >nul 2>&1',
        'move /y "%NEW_EXE%" "%TARGET_EXE%" >nul 2>&1',
        "if errorlevel 1 (",
        '  if exist "%BAK_EXE%" move /y "%BAK_EXE%" "%TARGET_EXE%" >nul 2>&1',
        "  goto cleanup",
        ")",
        'if exist "%BAK_EXE%" del /f /q "%BAK_EXE%" >nul 2>&1',
        f'start "" /D "{exe_dir}" "%TARGET_EXE%"',
        ":cleanup",
        'del /f /q "%~f0" >nul 2>&1',
    ]
    return "\r\n".join(lines) + "\r\n"


def launch_windows_updater(
    current_exe: Path,
    new_exe: Path,
    wait_pid: int | None = None,
) -> Path:
    """Write the Windows self-replace script to %TEMP% and launch it detached."""
    pid = os.getpid() if wait_pid is None else int(wait_pid)
    script_content = build_windows_replace_script(current_exe, new_exe, pid)
    fd, script_raw = tempfile.mkstemp(prefix="obyg_update_", suffix=".cmd")
    os.close(fd)
    script_path = Path(script_raw)
    script_path.write_text(script_content, encoding="utf-8")

    creation_flags = 0
    if sys.platform == "win32":
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)

    subprocess.Popen(
        ["cmd.exe", "/c", str(script_path)],
        cwd=str(Path(current_exe).parent),
        creationflags=creation_flags,
        close_fds=True,
    )
    return script_path
