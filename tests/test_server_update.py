"""Unit and integration tests for auto-update endpoints in ObyG.server."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ObyG.infra.updater import (  # noqa: E402
    BuildIdentity,
    UpdateCancelledError,
    UpdateCheckResult,
    UpdateManifest,
)
from ObyG.server import ObyGLocalServer, ServerAppState  # noqa: E402


def _sample_local() -> BuildIdentity:
    return BuildIdentity(version="0.5.0", build_sha="aaa1111", built_at="2026-12-01T00:00:00Z")


def _sample_manifest() -> UpdateManifest:
    return UpdateManifest(
        version="0.6.0",
        build_sha="bbb2222",
        built_at="2026-12-13T00:00:00Z",
        sha256="a" * 64,
        asset_name="ObyG-Setup.exe",
        download_url="https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe",
        release_notes="- Auto-update UI",
    )


class TestServerUpdateApi(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg_path = self.root / "config.json"
        self.cp_dir = self.root / "checkpoints"
        self.cp_dir.mkdir(parents=True, exist_ok=True)
        self.dist_dir = self.root / "dist"
        self.dist_dir.mkdir(parents=True, exist_ok=True)
        (self.dist_dir / "index.html").write_text("<html><head></head><body>OK</body></html>", encoding="utf-8")

        self.state = ServerAppState(config_file=self.cfg_path, checkpoints_dir=self.cp_dir)
        self.server = ObyGLocalServer(state=self.state, dist_dir=self.dist_dir, token="test-secret-token")
        self.server.start()

    def tearDown(self) -> None:
        self.server.stop()
        self.tmp.cleanup()

    def _req(self, path: str, method: str = "GET", body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"X-ObyG-Token": "test-secret-token"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.server.base_url}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_get_update_status_initial_idle(self) -> None:
        status, data = self._req("/api/update/status")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "idle")
        self.assertIn("version", data["local_build"])
        self.assertIn("build_sha", data["local_build"])
        self.assertIsNone(data["remote_manifest"])
        self.assertEqual(data["downloaded_bytes"], 0)
        self.assertEqual(data["total_bytes"], 0)
        self.assertEqual(data["progress_ratio"], 0.0)

    def test_check_update_outcomes_and_sse_event(self) -> None:
        sub_q = self.state.subscribe()
        try:
            manifest = _sample_manifest()
            local = _sample_local()

            for expected_status, res_manifest, err_msg in (
                ("update_available", manifest, ""),
                ("up_to_date", manifest, ""),
                ("unsupported_in_dev", None, ""),
                ("error", None, "Network timeout"),
            ):
                fake_res = UpdateCheckResult(
                    status=expected_status,
                    local_build=local,
                    remote_manifest=res_manifest,
                    error_message=err_msg,
                )
                with (
                    patch("ObyG.server.update_service.cleanup_stale_installers", return_value=0),
                    patch("ObyG.server.update_service.check_for_update", return_value=fake_res),
                ):
                    status, data = self._req("/api/update/check", method="POST", body={"manual": True})

                self.assertEqual(status, 200)
                self.assertEqual(data["status"], expected_status)
                self.assertEqual(data["error"], err_msg)
                if res_manifest is not None:
                    self.assertEqual(data["remote_manifest"]["build_sha"], "bbb2222")
                else:
                    self.assertIsNone(data["remote_manifest"])

            events = []
            while not sub_q.empty():
                events.append(sub_q.get_nowait())
            update_events = [payload for ev, payload in events if ev == "update_state"]
            self.assertTrue(any(p["status"] == "checking" for p in update_events))
            self.assertTrue(any(p["status"] == "update_available" for p in update_events))
            self.assertTrue(any(p["status"] == "up_to_date" for p in update_events))
            self.assertTrue(any(p["status"] == "unsupported_in_dev" for p in update_events))
            self.assertTrue(any(p["status"] == "error" for p in update_events))
        finally:
            self.state.unsubscribe(sub_q)

    def test_install_rejects_without_available_update_or_when_busy(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx1:
            self._req("/api/update/install", method="POST", body={})
        self.assertIn(ctx1.exception.code, (400, 409))

        fake_res = UpdateCheckResult(
            status="update_available",
            local_build=_sample_local(),
            remote_manifest=_sample_manifest(),
        )
        with (
            patch("ObyG.server.update_service.cleanup_stale_installers", return_value=0),
            patch("ObyG.server.update_service.check_for_update", return_value=fake_res),
        ):
            self._req("/api/update/check", method="POST", body={"manual": False})

        with patch.object(self.state, "has_active_job", return_value=True):
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                self._req("/api/update/install", method="POST", body={})
            self.assertIn(ctx2.exception.code, (400, 409))

    def test_install_downloads_verifies_launches_and_exits(self) -> None:
        fake_res = UpdateCheckResult(
            status="update_available",
            local_build=_sample_local(),
            remote_manifest=_sample_manifest(),
        )
        with (
            patch("ObyG.server.update_service.cleanup_stale_installers", return_value=0),
            patch("ObyG.server.update_service.check_for_update", return_value=fake_res),
        ):
            self._req("/api/update/check", method="POST", body={"manual": False})

        exit_called = threading.Event()
        self.state.set_exit_handler(exit_called.set)
        installer_dest = self.root / "ObyG-Setup-bbb2222.exe"

        def fake_download(url, dest_path, expected_sha256, on_progress=None, cancel_event=None, **kwargs):
            if on_progress:
                on_progress(50, 100)
                on_progress(100, 100)
            Path(dest_path).write_bytes(b"MZ")
            return Path(dest_path)

        with (
            patch("ObyG.server.update_service.get_installer_download_path", return_value=installer_dest),
            patch("ObyG.server.update_service.download_update_file", side_effect=fake_download) as mock_dl,
            patch("ObyG.server.update_service.launch_windows_installer") as mock_launch,
        ):
            status, data = self._req("/api/update/install", method="POST", body={})
            self.assertEqual(status, 200)
            self.assertIn(data["status"], ("downloading", "installing"))
            self.assertTrue(exit_called.wait(timeout=3.0), "Expected exit handler to be invoked")
            mock_dl.assert_called_once()
            mock_launch.assert_called_once_with(
                installer_dest,
                silent=True,
                expected_sha256=_sample_manifest().sha256,
            )

        _, final_data = self._req("/api/update/status")
        self.assertEqual(final_data["status"], "installing")

    def test_cancel_download_reverts_to_update_available(self) -> None:
        fake_res = UpdateCheckResult(
            status="update_available",
            local_build=_sample_local(),
            remote_manifest=_sample_manifest(),
        )
        with (
            patch("ObyG.server.update_service.cleanup_stale_installers", return_value=0),
            patch("ObyG.server.update_service.check_for_update", return_value=fake_res),
        ):
            self._req("/api/update/check", method="POST", body={"manual": False})

        started = threading.Event()
        installer_dest = self.root / "ObyG-Setup-bbb2222.exe"

        def blocking_download(url, dest_path, expected_sha256, on_progress=None, cancel_event=None, **kwargs):
            started.set()
            while not cancel_event.is_set():
                time.sleep(0.02)
            raise UpdateCancelledError("cancelled")

        with (
            patch("ObyG.server.update_service.get_installer_download_path", return_value=installer_dest),
            patch("ObyG.server.update_service.download_update_file", side_effect=blocking_download),
        ):
            self._req("/api/update/install", method="POST", body={})
            self.assertTrue(started.wait(timeout=2.0))
            status, _ = self._req("/api/update/cancel", method="POST", body={})
            self.assertEqual(status, 200)

            deadline = time.time() + 2.0
            final_status = None
            while time.time() < deadline:
                _, st_data = self._req("/api/update/status")
                if st_data["status"] == "update_available":
                    final_status = st_data["status"]
                    break
                time.sleep(0.02)
            self.assertEqual(final_status, "update_available")


if __name__ == "__main__":
    unittest.main()
