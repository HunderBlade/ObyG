"""Auto-update check, download, and Windows installer launch service."""

from __future__ import annotations

from dataclasses import asdict
import threading
import time
from typing import TYPE_CHECKING, Any

from ObyG.infra.updater import (
    UpdateCancelledError,
    UpdateError,
    UpdateManifest,
    check_for_update,
    cleanup_stale_installers,
    download_update_file,
    get_installer_download_path,
    get_local_build_identity,
    launch_windows_installer,
)
from ObyG.workspace.state import InvalidStateTransitionError

if TYPE_CHECKING:
    from ObyG.server.state import ServerAppState


class UpdateService:
    """Manages GitHub Release update checks and background installer downloads."""

    def __init__(self, state: ServerAppState) -> None:
        self._state = state

    def get_update_state(self) -> dict[str, Any]:
        s = self._state
        with s._lock:
            local = get_local_build_identity()
            manifest_dict = asdict(s._update_manifest) if s._update_manifest is not None else None
            total = s._update_total
            downloaded = s._update_downloaded
            ratio = (downloaded / total) if total > 0 else 0.0
            return {
                "status": s._update_status,
                "local_build": asdict(local),
                "remote_manifest": manifest_dict,
                "error": s._update_error,
                "downloaded_bytes": downloaded,
                "total_bytes": total,
                "progress_ratio": min(1.0, max(0.0, ratio)),
            }

    def publish_update_state(self) -> dict[str, Any]:
        snap = self.get_update_state()
        self._state.publish("update_state", snap)
        return snap

    def check_update(self, manual: bool = False) -> dict[str, Any]:
        s = self._state
        with s._lock:
            if s._update_status in ("downloading", "installing"):
                return self.get_update_state()
            s._update_status = "checking"
            s._update_error = ""
            s._update_downloaded = 0
            s._update_total = 0
        self.publish_update_state()

        try:
            cleanup_stale_installers()
        except Exception:
            pass

        result = check_for_update()
        with s._lock:
            s._update_status = str(result.status)
            s._update_manifest = result.remote_manifest
            s._update_error = result.error_message or ""
        return self.publish_update_state()

    def start_update_download(self) -> dict[str, Any]:
        s = self._state
        with s._lock:
            if s.has_active_job():
                raise InvalidStateTransitionError(
                    "Đang có tác vụ OCR hoặc dịch đang chạy. Vui lòng chờ hoàn tất hoặc hủy trước khi cập nhật.",
                    action="install_update",
                    phase=s._workspace.phase,
                    job=s._workspace.job,
                    allowed_actions=s._workspace.allowed_actions(),
                )
            if s._update_status in ("downloading", "installing"):
                return self.get_update_state()
            if s._update_manifest is None or s._update_status != "update_available":
                raise ValueError("Hiện chưa có bản cập nhật khả dụng.")
            manifest = s._update_manifest
            cancel_ev = threading.Event()
            s._update_cancel_event = cancel_ev
            s._update_status = "downloading"
            s._update_error = ""
            s._update_downloaded = 0
            s._update_total = 0

        snap = self.publish_update_state()
        t = threading.Thread(
            target=self.run_update_download,
            args=(manifest, cancel_ev),
            daemon=True,
            name="ObyG-UpdateDownload",
        )
        with s._lock:
            s._update_thread = t
        t.start()
        return snap

    def run_update_download(self, manifest: UpdateManifest, cancel_ev: threading.Event) -> None:
        s = self._state
        last_emit = 0.0

        def _on_progress(downloaded: int, total: int) -> None:
            nonlocal last_emit
            now = time.monotonic()
            with s._lock:
                s._update_downloaded = downloaded
                s._update_total = total
            if now - last_emit >= 0.1 or (total > 0 and downloaded >= total):
                last_emit = now
                self.publish_update_state()

        try:
            dest = get_installer_download_path(manifest)
            download_update_file(
                manifest.download_url,
                dest,
                expected_sha256=manifest.sha256,
                on_progress=_on_progress,
                cancel_event=cancel_ev,
            )
            launch_windows_installer(
                dest,
                silent=True,
                expected_sha256=manifest.sha256,
            )
            with s._lock:
                s._update_status = "installing"
                exit_fn = s._on_request_exit
            self.publish_update_state()
            if exit_fn is not None:
                timer = threading.Timer(0.15, exit_fn)
                timer.daemon = True
                timer.start()
        except UpdateCancelledError:
            with s._lock:
                s._update_status = "update_available"
                s._update_error = ""
                s._update_downloaded = 0
                s._update_total = 0
            self.publish_update_state()
        except UpdateError as exc:
            with s._lock:
                s._update_status = "error"
                s._update_error = str(exc)
            self.publish_update_state()
        except Exception as exc:
            with s._lock:
                s._update_status = "error"
                s._update_error = f"Lỗi khi cập nhật: {exc}"
            self.publish_update_state()

    def cancel_update_download(self) -> dict[str, Any]:
        s = self._state
        with s._lock:
            if s._update_cancel_event is not None:
                s._update_cancel_event.set()
        return self.get_update_state()
