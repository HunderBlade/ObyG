"""Unit and integration tests for the local HTTP+SSE server bridge (ObyG.server)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ObyG.server import ObyGLocalServer, ServerAppState  # noqa: E402


class TestLocalServerApi(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg_path = self.root / "config.json"
        self.cp_dir = self.root / "checkpoints"
        self.cp_dir.mkdir(parents=True, exist_ok=True)
        self.dist_dir = self.root / "dist"
        self.dist_dir.mkdir(parents=True, exist_ok=True)
        (self.dist_dir / "index.html").write_text("<html><head></head><body>OK</body></html>", encoding="utf-8")

        self.img_dir = self.root / "manga"
        self.img_dir.mkdir(parents=True, exist_ok=True)
        for i in range(3):
            Image.new("RGB", (120, 180), (i * 50, 20, 40)).save(self.img_dir / f"00{i + 1}.png")

        self.state = ServerAppState(config_file=self.cfg_path, checkpoints_dir=self.cp_dir)
        self.server = ObyGLocalServer(state=self.state, dist_dir=self.dist_dir, token="test-secret-token")
        self.server.start()

    def tearDown(self) -> None:
        self.server.stop()
        self.tmp.cleanup()

    def _req(self, path: str, method: str = "GET", body: dict | None = None, token: str | None = "test-secret-token"):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {}
        if token is not None:
            headers["X-ObyG-Token"] = token
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.server.base_url}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()

    def test_auth_rejects_missing_or_wrong_token_and_injects_bootstrap(self) -> None:
        status, ctype, html = self._req("/", token=None)
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn("window.__OBYG_BOOTSTRAP__", html.decode("utf-8"))

        with self.assertRaises(urllib.error.HTTPError) as ctx1:
            self._req("/api/state", token=None)
        self.assertEqual(ctx1.exception.code, 401)

        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            self._req("/api/state", token="wrong")
        self.assertEqual(ctx2.exception.code, 401)

        status, _, raw = self._req("/api/state")
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertIn("config", payload)

    def test_config_round_trip_files_images_edit_undo_and_checkpoints(self) -> None:
        # Config update persists
        status, _, raw = self._req("/api/config", method="PUT", body={"theme": "light", "edit_split_ratio": 0.42})
        self.assertEqual(status, 200)
        cfg = json.loads(raw.decode("utf-8"))
        self.assertEqual(cfg["theme"], "light")
        self.assertEqual(cfg["edit_split_ratio"], 0.42)

        # Load image folder
        status, _, raw = self._req("/api/files/load", method="POST", body={"paths": [str(self.img_dir)]})
        self.assertEqual(status, 200)
        snap = json.loads(raw.decode("utf-8"))
        self.assertEqual(len(snap["files"]), 3)

        # Image & thumbnail bytes
        st_img, ct_img, b_img = self._req("/api/image/0")
        self.assertEqual(st_img, 200)
        self.assertEqual(ct_img, "image/jpeg")
        self.assertGreater(len(b_img), 100)

        st_th, ct_th, b_th = self._req("/api/thumbnail/0?overlay=0")
        self.assertEqual(st_th, 200)
        self.assertEqual(ct_th, "image/jpeg")
        self.assertGreater(len(b_th), 50)

        # Edit, undo, redo
        self._req("/api/edit/enter", method="POST", body={"index": 0})
        self._req(
            "/api/edit/page/0",
            method="PUT",
            body={"items": [{"id": 1, "text": "Line A", "box_2d": [10, 20, 30, 40]}], "record_history": True},
        )
        _, _, raw_u = self._req("/api/edit/page/0/undo", method="POST", body={})
        self.assertEqual(json.loads(raw_u.decode("utf-8"))["items"], [])
        _, _, raw_r = self._req("/api/edit/page/0/redo", method="POST", body={})
        self.assertEqual(len(json.loads(raw_r.decode("utf-8"))["items"]), 1)

        # Exit edit mode persists checkpoint, list/open/delete work
        self._req("/api/edit/exit", method="POST", body={})
        _, _, raw_cps = self._req("/api/checkpoints")
        cps = json.loads(raw_cps.decode("utf-8"))["items"]
        self.assertEqual(len(cps), 1)
        cp_file = cps[0]["checkpoint_file"]

        _, _, raw_del = self._req("/api/checkpoints", method="DELETE", body={"checkpoint_file": cp_file})
        self.assertTrue(json.loads(raw_del.decode("utf-8"))["deleted"])
        _, _, raw_cps2 = self._req("/api/checkpoints")
        self.assertEqual(json.loads(raw_cps2.decode("utf-8"))["items"], [])

    def test_sse_stream_logs_and_active_job_shutdown(self) -> None:
        self.assertFalse(self.state.has_active_job())
        self.state.is_running = True
        self.assertTrue(self.state.has_active_job())
        self.state.shutdown()
        self.assertFalse(self.state.has_active_job())

        sub_q = self.state.subscribe()
        try:
            self.state.log("Hello SSE")
            ev, payload = sub_q.get(timeout=2)
            self.assertEqual(ev, "log")
            self.assertEqual(payload["message"], "Hello SSE")
        finally:
            self.state.unsubscribe(sub_q)

    def test_desktop_module_imports_and_jsbridge_init(self) -> None:
        from ObyG.desktop import JsBridge

        bridge = JsBridge(self.state)
        self.assertEqual(bridge.pick_folder(), [])
        self.assertEqual(bridge.pick_images(), [])
        self.assertEqual(bridge.pick_open_txt(), "")
        self.assertEqual(bridge.pick_save_txt(), "")
        self.assertEqual(bridge.pick_context_file(), {"name": "", "content": ""})


if __name__ == "__main__":
    unittest.main()
