"""Tests for headless --smoke-test mode in ObyG.desktop."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from ObyG.desktop import run_smoke_test


class TestDesktopSmoke(unittest.TestCase):
    def test_smoke_test_succeeds_with_valid_dist_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dist_dir = Path(tmp) / "dist"
            dist_dir.mkdir(parents=True, exist_ok=True)
            (dist_dir / "index.html").write_text(
                "<!doctype html><html><body>ObyG</body></html>",
                encoding="utf-8",
            )
            rc = run_smoke_test(dist_dir=dist_dir)
            self.assertEqual(rc, 0)

    def test_smoke_test_fails_and_logs_when_dist_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_dir = Path(tmp) / "missing_dist"
            log_file = Path(tmp) / "smoke_error.log"
            rc = run_smoke_test(dist_dir=missing_dir, error_log_path=log_file)
            self.assertNotEqual(rc, 0)
            self.assertTrue(log_file.is_file())
            self.assertIn("index.html", log_file.read_text(encoding="utf-8"))

    def test_resolve_window_icon_returns_existing_ico(self) -> None:
        import ctypes
        import sys
        from ObyG.desktop import _resolve_window_icon

        icon_path = _resolve_window_icon()
        self.assertIsNotNone(icon_path)
        assert icon_path is not None
        self.assertTrue(Path(icon_path).is_file())
        self.assertEqual(Path(icon_path).suffix.lower(), ".ico")
        if sys.platform.startswith("win"):
            for size in (32, 16):
                hicon = ctypes.windll.user32.LoadImageW(None, icon_path, 1, size, size, 0x10)
                self.assertNotEqual(hicon, 0, f"Windows LoadImageW failed for {size}x{size} icon")
                ctypes.windll.user32.DestroyIcon(hicon)

    def test_patch_pywebview_winforms_on_close_prevents_double_close_keyerror(self) -> None:
        from types import SimpleNamespace
        from ObyG.desktop import _patch_pywebview_winforms_on_close

        class _FakeBrowserView:
            instances: dict[str, object] = {}

            class BrowserForm:
                def __init__(self, uid: str) -> None:
                    self.uid = uid

                def on_close(self, *_: object) -> None:
                    del _FakeBrowserView.instances[self.uid]

        fake_mod = SimpleNamespace(BrowserView=_FakeBrowserView)
        form = _FakeBrowserView.BrowserForm("master")
        _FakeBrowserView.instances["master"] = form

        self.assertTrue(_patch_pywebview_winforms_on_close(fake_mod))
        self.assertTrue(_patch_pywebview_winforms_on_close(fake_mod))

        form.on_close()
        self.assertNotIn("master", _FakeBrowserView.instances)
        # Duplicate WM_CLOSE must be a safe no-op rather than raising KeyError('master')
        form.on_close()


if __name__ == "__main__":
    unittest.main()
