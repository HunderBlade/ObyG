import hashlib
import inspect
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import ObyG.app as obyg_app
from ObyG.core import updater as ocr_engine
from ObyG.ui.settings_panel import SettingsPanelMixin


class _FakeHttpResponse:
    def __init__(self, payload: bytes, chunk_size: int = 1024, on_read=None) -> None:
        self._payload = payload
        self._offset = 0
        self._chunk_size = chunk_size
        self._on_read = on_read
        self.headers = {"Content-Length": str(len(payload))}

    def read(self, size: int = -1) -> bytes:
        if self._offset >= len(self._payload):
            return b""
        step = len(self._payload) if size < 0 else min(size, self._chunk_size)
        chunk = self._payload[self._offset : self._offset + step]
        self._offset += len(chunk)
        if self._on_read is not None:
            self._on_read(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class TestManifestAndCheck(unittest.TestCase):
    def test_parse_update_manifest_validates_fields_sha_and_url(self) -> None:
        valid_sha = "a" * 64
        raw = json.dumps(
            {
                "version": "0.1.0",
                "build_sha": "abc1234",
                "built_at": "2026-12-03T12:00:00Z",
                "sha256": valid_sha.upper(),
                "asset_name": "ObyG-Setup.exe",
                "download_url": "https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe",
                "release_notes": "Add auto update",
            }
        )
        manifest = ocr_engine.parse_update_manifest(raw)
        self.assertEqual(manifest.build_sha, "abc1234")
        self.assertEqual(manifest.sha256, valid_sha)

        # Reject invalid SHA-256
        bad_sha_raw = json.dumps(
            {
                "build_sha": "abc1234",
                "sha256": "1234",
                "download_url": "https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG.exe",
            }
        )
        with self.assertRaises(ocr_engine.UpdateError):
            ocr_engine.parse_update_manifest(bad_sha_raw)

        # Reject external/non-HTTPS URL
        bad_url_raw = json.dumps(
            {
                "build_sha": "abc1234",
                "sha256": valid_sha,
                "download_url": "https://evil.example.com/ObyG.exe",
            }
        )
        with self.assertRaises(ocr_engine.UpdateError):
            ocr_engine.parse_update_manifest(bad_url_raw)

        # Reject "dev" build_sha
        bad_sha_dev = json.dumps(
            {
                "build_sha": "dev",
                "sha256": valid_sha,
                "download_url": "https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG.exe",
            }
        )
        with self.assertRaises(ocr_engine.UpdateError):
            ocr_engine.parse_update_manifest(bad_sha_dev)

    def test_check_for_update_handles_dev_up_to_date_available_and_network_error(self) -> None:
        # Dev mode returns unsupported_in_dev when not frozen
        with patch("ObyG.core.updater.is_frozen_executable", return_value=False):
            res_dev = ocr_engine.check_for_update()
            self.assertEqual(res_dev.status, "unsupported_in_dev")

        valid_sha = "b" * 64
        manifest_payload = json.dumps(
            {
                "version": "0.1.0",
                "build_sha": "999aaaa",
                "built_at": "2026-12-03T12:00:00Z",
                "sha256": valid_sha,
                "asset_name": "ObyG-Setup.exe",
                "download_url": "https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe",
                "release_notes": "Release note",
            }
        ).encode("utf-8")

        # Update available when local build_sha differs
        with (
            patch("ObyG.core.updater.is_frozen_executable", return_value=True),
            patch(
                "ObyG.core.updater.get_local_build_identity",
                return_value=ocr_engine.BuildIdentity("0.1.0", "111bbbb", "2026-12-03T10:00:00Z"),
            ),
        ):
            res_avail = ocr_engine.check_for_update(opener=lambda *_a, **_kw: _FakeHttpResponse(manifest_payload))
            self.assertEqual(res_avail.status, "update_available")
            self.assertIsNotNone(res_avail.remote_manifest)

        # Up to date when build_sha matches
        with (
            patch("ObyG.core.updater.is_frozen_executable", return_value=True),
            patch(
                "ObyG.core.updater.get_local_build_identity",
                return_value=ocr_engine.BuildIdentity("0.1.0", "999AAAA", "2026-12-03T12:00:00Z"),
            ),
        ):
            res_same = ocr_engine.check_for_update(opener=lambda *_a, **_kw: _FakeHttpResponse(manifest_payload))
            self.assertEqual(res_same.status, "up_to_date")

        # Network failure returns error cleanly without raising
        def _fail_open(*_a, **_kw):
            raise URLError("offline")

        with patch("ObyG.core.updater.is_frozen_executable", return_value=True):
            res_err = ocr_engine.check_for_update(opener=_fail_open)
            self.assertEqual(res_err.status, "error")
            self.assertIn("Lỗi kết nối", res_err.error_message)


class TestDownloadIntegrityAndInstallerLaunch(unittest.TestCase):
    def test_download_update_file_verifies_sha256_and_cleans_up_on_cancel_or_mismatch(self) -> None:
        payload = b"ObyG-SETUP-BINARY-CONTENT" * 50
        good_sha = hashlib.sha256(payload).hexdigest()
        url = "https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe"

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "ObyG-Setup-abc1234.exe"
            progress_events: list[tuple[int, int]] = []
            out = ocr_engine.download_update_file(
                url=url,
                dest_path=dest,
                expected_sha256=good_sha,
                on_progress=lambda d, t: progress_events.append((d, t)),
                opener=lambda *_a, **_kw: _FakeHttpResponse(payload, chunk_size=256),
            )
            self.assertEqual(out, dest)
            self.assertEqual(dest.read_bytes(), payload)
            self.assertFalse(dest.with_name(f"{dest.name}.part").exists())
            self.assertGreaterEqual(len(progress_events), 2)
            self.assertEqual(progress_events[-1], (len(payload), len(payload)))

            # Checksum mismatch deletes .part and does not write dest
            dest_bad = Path(tmp) / "ObyG_bad.exe.new"
            with self.assertRaises(ocr_engine.UpdateIntegrityError):
                ocr_engine.download_update_file(
                    url=url,
                    dest_path=dest_bad,
                    expected_sha256="0" * 64,
                    opener=lambda *_a, **_kw: _FakeHttpResponse(payload),
                )
            self.assertFalse(dest_bad.exists())
            self.assertFalse(dest_bad.with_name(f"{dest_bad.name}.part").exists())

            # Cancel mid-download cleans up .part
            dest_cancel = Path(tmp) / "ObyG_cancel.exe.new"
            cancel_ev = threading.Event()
            with self.assertRaises(ocr_engine.UpdateCancelledError):
                ocr_engine.download_update_file(
                    url=url,
                    dest_path=dest_cancel,
                    expected_sha256=good_sha,
                    cancel_event=cancel_ev,
                    opener=lambda *_a, **_kw: _FakeHttpResponse(
                        payload,
                        chunk_size=128,
                        on_read=lambda _c: cancel_ev.set(),
                    ),
                )
            self.assertFalse(dest_cancel.exists())
            self.assertFalse(dest_cancel.with_name(f"{dest_cancel.name}.part").exists())

    def test_get_installer_download_path_sanitizes_sha_and_creates_dir(self) -> None:
        manifest = ocr_engine.UpdateManifest(
            version="0.3.0",
            build_sha="ab/c:1234!",
            built_at="2026-12-06T00:00:00Z",
            sha256="a" * 64,
            asset_name="ObyG-Setup.exe",
            download_url="https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe",
        )
        with tempfile.TemporaryDirectory() as tmp:
            target_dir = Path(tmp) / "nested" / "obyg_updates"
            path = ocr_engine.get_installer_download_path(manifest, temp_dir=target_dir)
            self.assertTrue(target_dir.is_dir())
            self.assertEqual(path, target_dir / "ObyG-Setup-abc1234.exe")

    def test_build_installer_launch_args_silent_vs_interactive(self) -> None:
        silent_args = ocr_engine.build_installer_launch_args(silent=True)
        self.assertIn("/SILENT", silent_args)
        self.assertIn("/CLOSEAPPLICATIONS", silent_args)
        self.assertIn("/NORESTART", silent_args)

        interactive_args = ocr_engine.build_installer_launch_args(silent=False)
        self.assertNotIn("/SILENT", interactive_args)
        self.assertIn("/CLOSEAPPLICATIONS", interactive_args)

    def test_launch_windows_installer_handles_missing_file_uac_cancel_error_and_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.exe"
            with self.assertRaises(ocr_engine.UpdateError):
                ocr_engine.launch_windows_installer(missing)

            installer = Path(tmp) / "ObyG-Setup.exe"
            installer.write_bytes(b"stub")

            with patch("ObyG.core.updater.sys.platform", "win32"):
                with patch("ObyG.core.updater.ctypes.windll", create=True) as mock_windll:
                    mock_windll.shell32.ShellExecuteW.return_value = 42
                    ocr_engine.launch_windows_installer(installer, silent=True)
                    mock_windll.shell32.ShellExecuteW.assert_called_once()
                    call_args = mock_windll.shell32.ShellExecuteW.call_args[0]
                    self.assertEqual(call_args[1], "runas")
                    self.assertEqual(call_args[2], str(installer))
                    self.assertIn("/SILENT", call_args[3])

                    mock_windll.shell32.ShellExecuteW.return_value = 5
                    with self.assertRaises(ocr_engine.UpdateCancelledError):
                        ocr_engine.launch_windows_installer(installer, silent=True)

                    mock_windll.shell32.ShellExecuteW.return_value = 2
                    with self.assertRaises(ocr_engine.UpdateError):
                        ocr_engine.launch_windows_installer(installer, silent=True)

    def test_cleanup_stale_installers_removes_old_files_and_keeps_selected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing_dir"
            self.assertEqual(ocr_engine.cleanup_stale_installers(temp_dir=missing), 0)

            updates_dir = Path(tmp) / "obyg_updates"
            updates_dir.mkdir()
            old_exe = updates_dir / "ObyG-Setup-111aaaa.exe"
            old_part = updates_dir / "ObyG-Setup-222bbbb.exe.part"
            keep_exe = updates_dir / "ObyG-Setup-333cccc.exe"
            unrelated = updates_dir / "notes.txt"
            for f in (old_exe, old_part, keep_exe, unrelated):
                f.write_bytes(b"data")

            removed = ocr_engine.cleanup_stale_installers(temp_dir=updates_dir, keep_path=keep_exe)
            self.assertEqual(removed, 2)
            self.assertFalse(old_exe.exists())
            self.assertFalse(old_part.exists())
            self.assertTrue(keep_exe.exists())
            self.assertTrue(unrelated.exists())


class TestUpdaterUiGuardsAndWiring(unittest.TestCase):
    def test_can_run_update_blocks_during_ocr_reocr_and_edit_mode(self) -> None:
        app = obyg_app.ObyGApp.__new__(obyg_app.ObyGApp)
        app.is_running = False
        app.is_reocr_running = False
        app.is_edit_mode = False
        app.is_downloading_update = False

        ok, _ = app._can_run_update()
        self.assertTrue(ok)

        app.is_running = True
        self.assertFalse(app._can_run_update()[0])
        app.is_running = False

        app.is_reocr_running = True
        self.assertFalse(app._can_run_update()[0])
        app.is_reocr_running = False

        app.is_edit_mode = True
        self.assertFalse(app._can_run_update()[0])

    def test_ui_and_workflow_files_wire_auto_update(self) -> None:
        settings_src = inspect.getsource(SettingsPanelMixin.setup_right_panel)
        self.assertIn("btn_check_update", settings_src)
        self.assertIn("check_updates_async(manual=True)", settings_src)

        init_src = inspect.getsource(obyg_app.ObyGApp.__init__)
        self.assertIn("is_frozen_executable()", init_src)
        self.assertIn("cleanup_stale_installers()", init_src)
        self.assertIn("check_updates_async(manual=False)", init_src)

        root = Path(__file__).resolve().parents[1]
        ci_path = root / ".github" / "workflows" / "ci.yml"
        self.assertTrue(ci_path.exists())
        ci_text = ci_path.read_text(encoding="utf-8")
        self.assertIn("unittest", ci_text)

        workflow_path = root / ".github" / "workflows" / "release-latest.yml"
        self.assertTrue(workflow_path.exists())
        wf_text = workflow_path.read_text(encoding="utf-8")
        self.assertIn("update_manifest.json", wf_text)
        self.assertIn("ObyG.spec", wf_text)
        self.assertIn("ObyG-Setup.exe", wf_text)
        self.assertIn(r"installer\ObyG.iss", wf_text)
        self.assertIn("cancel-in-progress: false", wf_text)
        self.assertIn("refs/heads/main", wf_text)
        self.assertIn("--notes-file", wf_text)
        self.assertIn("gh release delete-asset latest ObyG.exe", wf_text)
        self.assertNotIn('git tag -f "v$version"', wf_text)
        setup_upload_idx = wf_text.index("gh release upload latest dist/ObyG-Setup.exe --clobber")
        manifest_upload_idx = wf_text.index("gh release upload latest dist/update_manifest.json --clobber")
        self.assertLess(setup_upload_idx, manifest_upload_idx)

        spec_text = (root / "ObyG.spec").read_text(encoding="utf-8")
        self.assertIn("COLLECT(", spec_text)
        self.assertIn("exclude_binaries=True", spec_text)

        iss_path = root / "installer" / "ObyG.iss"
        self.assertTrue(iss_path.exists())
        iss_text = iss_path.read_text(encoding="utf-8")
        self.assertIn("PrivilegesRequired=admin", iss_text)
        self.assertIn("CloseApplications=force", iss_text)
        self.assertIn("runasoriginaluser", iss_text)
        self.assertIn("OutputBaseFilename=ObyG-Setup", iss_text)
        self.assertIn("[InstallDelete]", iss_text)
        self.assertIn(r"{app}\_internal", iss_text)


class TestUpdaterUiMixin(unittest.TestCase):
    def _run_download_scenario(self, download_side_effect=None, launch_side_effect=None):
        import threading
        from unittest.mock import MagicMock
        from ObyG.ui.updater_ui import UpdaterUiMixin

        done = threading.Event()
        modal = MagicMock()
        modal.winfo_exists.return_value = True

        class _DummyUpdaterHost(UpdaterUiMixin):
            def __init__(self) -> None:
                self.is_downloading_update = False
                self.is_running = False
                self.is_reocr_running = False
                self.is_edit_mode = False
                self.destroyed = False

            def after(self, _ms: int, fn) -> None:
                fn()
                done.set()

            def destroy(self) -> None:
                self.destroyed = True

        host = _DummyUpdaterHost()
        manifest = ocr_engine.UpdateManifest(
            version="0.3.0",
            build_sha="abc1234",
            built_at="2026-12-06T00:00:00Z",
            sha256="a" * 64,
            asset_name="ObyG-Setup.exe",
            download_url="https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe",
        )
        with tempfile.TemporaryDirectory() as tmp:
            installer_path = Path(tmp) / "ObyG-Setup-abc1234.exe"
            with patch("ObyG.ui.updater_ui.ctk.CTkToplevel", return_value=modal), \
                    patch("ObyG.ui.updater_ui.ctk.CTkFrame", return_value=MagicMock()), \
                    patch("ObyG.ui.updater_ui.ctk.CTkLabel", return_value=MagicMock()), \
                    patch("ObyG.ui.updater_ui.ctk.CTkProgressBar", return_value=MagicMock()), \
                    patch("ObyG.ui.updater_ui.ctk.CTkButton", return_value=MagicMock()), \
                    patch("ObyG.ui.updater_ui.get_installer_download_path", return_value=installer_path), \
                    patch("ObyG.ui.updater_ui.ensure_directory_writable"), \
                    patch("ObyG.ui.updater_ui.cleanup_stale_installers"), \
                    patch("ObyG.ui.updater_ui.download_update_file", side_effect=download_side_effect), \
                    patch("ObyG.ui.updater_ui.launch_windows_installer", side_effect=launch_side_effect) as launcher, \
                    patch("ObyG.ui.updater_ui.messagebox.showerror") as showerror:
                host._start_update_download(manifest)
                self.assertTrue(done.wait(timeout=3.0))
        return host, modal, showerror, launcher

    def test_download_cancel_resets_state_closes_modal_and_keeps_app_open(self) -> None:
        host, modal, showerror, launcher = self._run_download_scenario(
            download_side_effect=ocr_engine.UpdateCancelledError("cancelled"),
        )
        self.assertFalse(host.is_downloading_update)
        modal.destroy.assert_called_once()
        showerror.assert_not_called()
        launcher.assert_not_called()
        self.assertFalse(host.destroyed)

    def test_integrity_error_shows_error_and_keeps_app_open(self) -> None:
        host, modal, showerror, launcher = self._run_download_scenario(
            download_side_effect=ocr_engine.UpdateIntegrityError("bad sha"),
        )
        self.assertFalse(host.is_downloading_update)
        modal.destroy.assert_called_once()
        showerror.assert_called_once_with("Lỗi xác thực tệp", "bad sha")
        launcher.assert_not_called()
        self.assertFalse(host.destroyed)

    def test_launch_updater_failure_shows_error_and_does_not_destroy_app(self) -> None:
        host, modal, showerror, launcher = self._run_download_scenario(
            download_side_effect=lambda **_kw: Path("ObyG-Setup-abc1234.exe"),
            launch_side_effect=OSError("blocked"),
        )
        self.assertFalse(host.is_downloading_update)
        modal.destroy.assert_called_once()
        launcher.assert_called_once()
        showerror.assert_called_once()
        self.assertEqual(showerror.call_args[0][0], "Cập nhật thất bại")
        self.assertFalse(host.destroyed)

    def test_uac_cancel_keeps_app_open_without_error_dialog(self) -> None:
        host, modal, showerror, launcher = self._run_download_scenario(
            download_side_effect=lambda **_kw: Path("ObyG-Setup-abc1234.exe"),
            launch_side_effect=ocr_engine.UpdateCancelledError("uac declined"),
        )
        self.assertFalse(host.is_downloading_update)
        modal.destroy.assert_called_once()
        launcher.assert_called_once()
        showerror.assert_not_called()
        self.assertFalse(host.destroyed)

    def test_successful_installer_launch_destroys_app(self) -> None:
        host, modal, showerror, launcher = self._run_download_scenario(
            download_side_effect=lambda **_kw: Path("ObyG-Setup-abc1234.exe"),
            launch_side_effect=None,
        )
        self.assertFalse(host.is_downloading_update)
        modal.destroy.assert_called_once()
        launcher.assert_called_once()
        showerror.assert_not_called()
        self.assertTrue(host.destroyed)


class TestAutoUpdaterHardening(unittest.TestCase):
    def test_launch_windows_installer_verifies_expected_sha256_before_launch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            installer = Path(tmp) / "ObyG-Setup.exe"
            installer.write_bytes(b"original-bytes")
            good_sha = ocr_engine.compute_file_sha256(installer)
            installer.write_bytes(b"tampered-bytes")

            with patch("ObyG.core.updater.sys.platform", "win32"), \
                    patch("ObyG.core.updater.ctypes.windll", create=True) as mock_windll, \
                    patch("ObyG.core.updater.subprocess.Popen") as mock_popen:
                with self.assertRaises(ocr_engine.UpdateIntegrityError):
                    ocr_engine.launch_windows_installer(installer, silent=True, expected_sha256=good_sha)
                mock_windll.shell32.ShellExecuteW.assert_not_called()
                mock_popen.assert_not_called()

    def test_default_update_paths_use_resolve_data_dir_updates(self) -> None:
        manifest = ocr_engine.UpdateManifest(
            version="0.3.0",
            build_sha="abc1234",
            built_at="2026-12-06T00:00:00Z",
            sha256="a" * 64,
            asset_name="ObyG-Setup.exe",
            download_url="https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe",
        )
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "ObyG_Data"
            with patch("ObyG.core.updater.resolve_data_dir", return_value=data_dir):
                dl_path = ocr_engine.get_installer_download_path(manifest)
                self.assertEqual(dl_path, data_dir / "updates" / "ObyG-Setup-abc1234.exe")

                stale = data_dir / "updates" / "ObyG-Setup-old9999.exe"
                stale.write_bytes(b"old")
                removed = ocr_engine.cleanup_stale_installers(keep_path=dl_path)
                self.assertEqual(removed, 1)
                self.assertFalse(stale.exists())

    def test_is_update_available_guards_against_downgrade_with_built_at(self) -> None:
        local = ocr_engine.BuildIdentity(
            version="0.3.0",
            build_sha="1111111",
            built_at="2026-12-06T12:00:00Z",
        )
        older_remote = ocr_engine.UpdateManifest(
            version="0.3.0",
            build_sha="2222222",
            built_at="2026-12-06T11:00:00Z",
            sha256="a" * 64,
            asset_name="ObyG-Setup.exe",
            download_url="https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe",
        )
        newer_remote = ocr_engine.UpdateManifest(
            version="0.3.0",
            build_sha="3333333",
            built_at="2026-12-06T13:00:00Z",
            sha256="a" * 64,
            asset_name="ObyG-Setup.exe",
            download_url="https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe",
        )
        bad_time_remote = ocr_engine.UpdateManifest(
            version="0.3.0",
            build_sha="4444444",
            built_at="not-a-timestamp",
            sha256="a" * 64,
            asset_name="ObyG-Setup.exe",
            download_url="https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe",
        )

        self.assertFalse(ocr_engine.is_update_available(local, older_remote))
        self.assertTrue(ocr_engine.is_update_available(local, newer_remote))
        self.assertTrue(ocr_engine.is_update_available(local, bad_time_remote))


if __name__ == "__main__":
    unittest.main()
