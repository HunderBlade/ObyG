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

    def test_ui_language_updates_idle_status_and_new_logs(self) -> None:
        self.assertEqual(self.state.status_text, "Sẵn sàng xử lý")
        self.state.update_config({"ui_language": "en"})
        self.assertEqual(self.state.status_text, "Ready")
        snap = self.state.load_paths([str(self.img_dir)])
        self.assertEqual(snap["status_text"], "Ready")
        self.assertTrue(any("Loaded 3 files." in line for line in snap["logs"]))
        self.state.update_config({"ui_language": "vi"})
        self.assertEqual(self.state.status_text, "Sẵn sàng xử lý")

    def test_security_headers_and_error_status_mapping(self) -> None:
        from unittest.mock import patch

        req = urllib.request.Request(
            f"{self.server.base_url}/api/state",
            headers={"X-ObyG-Token": "test-secret-token"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.headers.get("Referrer-Policy"), "no-referrer")

        with patch.object(self.state, "get_snapshot", side_effect=KeyError("boom")):
            req500 = urllib.request.Request(
                f"{self.server.base_url}/api/state",
                headers={"X-ObyG-Token": "test-secret-token"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req500, timeout=5)
            self.assertEqual(ctx.exception.code, 500)
            ctx.exception.close()

    def test_empty_host_rejected_and_500_redacts_api_key(self) -> None:
        import http.client
        from unittest.mock import patch

        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            conn.putrequest("GET", "/api/state", skip_host=True)
            conn.putheader("X-ObyG-Token", "test-secret-token")
            conn.putheader("Host", "")
            conn.endheaders()
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 403)
        finally:
            conn.close()

        secret = "AIzaTestLeakSecretKey1234567890"
        self.state.update_config({"api_key": secret})
        with patch.object(self.state, "get_snapshot", side_effect=KeyError(f"boom {secret}")):
            req500 = urllib.request.Request(
                f"{self.server.base_url}/api/state",
                headers={"X-ObyG-Token": "test-secret-token"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req500, timeout=5)
            body = ctx.exception.read().decode("utf-8")
            self.assertEqual(ctx.exception.code, 500)
            self.assertNotIn(secret, body)
            self.assertIn("***", body)
            ctx.exception.close()

    def test_desktop_module_imports_and_jsbridge_init(self) -> None:
        from ObyG.desktop import JsBridge

        bridge = JsBridge(self.state)
        self.assertEqual(bridge.pick_folder(), [])
        self.assertEqual(bridge.pick_images(), [])
        self.assertEqual(bridge.pick_open_txt(), "")
        self.assertEqual(bridge.pick_save_txt(), "")
        self.assertEqual(bridge.pick_context_file(), {"name": "", "content": ""})

    def test_load_paths_increments_media_revision_and_serves_new_folder_image(self) -> None:
        _, _, raw_init = self._req("/api/state")
        self.assertEqual(json.loads(raw_init.decode("utf-8"))["media_revision"], 0)

        # Load folder A
        _, _, raw_a = self._req("/api/files/load", method="POST", body={"paths": [str(self.img_dir)]})
        snap_a = json.loads(raw_a.decode("utf-8"))
        self.assertEqual(snap_a["media_revision"], 1)
        _, _, bytes_a = self._req("/api/image/0")

        # Load folder B with a distinct image at index 0
        folder_b = self.root / "manga_b"
        folder_b.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (200, 260), (240, 200, 30)).save(folder_b / "001.png")

        _, _, raw_b = self._req("/api/files/load", method="POST", body={"paths": [str(folder_b)]})
        snap_b = json.loads(raw_b.decode("utf-8"))
        self.assertEqual(snap_b["media_revision"], 2)
        _, _, bytes_b = self._req("/api/image/0")
        self.assertNotEqual(bytes_a, bytes_b)

        # Reload same folder B (e.g., after external image replacement) increments revision again
        _, _, raw_b2 = self._req("/api/files/load", method="POST", body={"paths": [str(folder_b)]})
        self.assertEqual(json.loads(raw_b2.decode("utf-8"))["media_revision"], 3)

        # Save & reopen checkpoint increments revision again
        self._req("/api/edit/enter", method="POST", body={"index": 0})
        self._req(
            "/api/edit/page/0",
            method="PUT",
            body={"items": [{"id": 1, "text": "Saved", "box_2d": [10, 10, 50, 50]}], "record_history": True},
        )
        self._req("/api/edit/exit", method="POST", body={})
        _, _, raw_cps = self._req("/api/checkpoints")
        cp_file = json.loads(raw_cps.decode("utf-8"))["items"][0]["checkpoint_file"]
        _, _, raw_reopen = self._req("/api/checkpoints/open", method="POST", body={"checkpoint_file": cp_file})
        self.assertEqual(json.loads(raw_reopen.decode("utf-8"))["media_revision"], 4)

    def test_checkpoint_rename_preserves_order_and_survives_resave_and_rejects_outside_path(self) -> None:
        import shutil
        import time

        raw_a = self.root / "series_a" / "ch01" / "raw"
        raw_b = self.root / "series_b" / "ch02" / "raw"
        raw_a.mkdir(parents=True, exist_ok=True)
        raw_b.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (100, 140), (10, 20, 30)).save(raw_a / "001.png")
        Image.new("RGB", (100, 140), (40, 50, 60)).save(raw_b / "001.png")

        # Save checkpoint A first, then checkpoint B 1.1s later so updated_at order is deterministic
        self._req("/api/files/load", method="POST", body={"paths": [str(raw_a)]})
        self._req("/api/edit/enter", method="POST", body={"index": 0})
        self._req(
            "/api/edit/page/0",
            method="PUT",
            body={"items": [{"id": 1, "text": "Line A", "box_2d": [5, 5, 20, 20]}], "record_history": True},
        )
        self._req("/api/edit/exit", method="POST", body={})

        time.sleep(1.1)

        self._req("/api/files/load", method="POST", body={"paths": [str(raw_b)]})
        self._req("/api/edit/enter", method="POST", body={"index": 0})
        self._req(
            "/api/edit/page/0",
            method="PUT",
            body={"items": [{"id": 1, "text": "Line B", "box_2d": [5, 5, 20, 20]}], "record_history": True},
        )
        self._req("/api/edit/exit", method="POST", body={})

        _, _, raw_list = self._req("/api/checkpoints")
        items = json.loads(raw_list.decode("utf-8"))["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["chapter_name"], "raw")
        self.assertEqual(items[1]["chapter_name"], "raw")
        self.assertEqual(items[0]["source_dir"], str(raw_b))
        self.assertEqual(items[1]["source_dir"], str(raw_a))
        self.assertTrue(items[0]["source_exists"])
        self.assertTrue(items[1]["source_exists"])

        cp_a = items[1]["checkpoint_file"]
        orig_updated_a = items[1]["updated_at"]

        # Rename older checkpoint A -> preserves updated_at and list order
        st_ren, _, raw_ren = self._req(
            "/api/checkpoints/rename",
            method="POST",
            body={"checkpoint_file": cp_a, "chapter_name": "One Piece Ch.1120"},
        )
        self.assertEqual(st_ren, 200)
        renamed_item = json.loads(raw_ren.decode("utf-8"))["item"]
        self.assertEqual(renamed_item["chapter_name"], "One Piece Ch.1120")
        self.assertEqual(renamed_item["updated_at"], orig_updated_a)

        _, _, raw_list2 = self._req("/api/checkpoints")
        items2 = json.loads(raw_list2.decode("utf-8"))["items"]
        self.assertEqual([it["checkpoint_file"] for it in items2], [items[0]["checkpoint_file"], cp_a])
        self.assertEqual(items2[1]["chapter_name"], "One Piece Ch.1120")

        # Reopen renamed checkpoint, edit, and exit edit mode -> custom name survives persist_checkpoint()
        self._req("/api/checkpoints/open", method="POST", body={"checkpoint_file": cp_a})
        self._req(
            "/api/edit/page/0",
            method="PUT",
            body={"items": [{"id": 1, "text": "Edited A", "box_2d": [5, 5, 20, 20]}], "record_history": True},
        )
        self._req("/api/edit/exit", method="POST", body={})

        _, _, raw_list3 = self._req("/api/checkpoints")
        by_cp = {it["checkpoint_file"]: it for it in json.loads(raw_list3.decode("utf-8"))["items"]}
        self.assertEqual(by_cp[cp_a]["chapter_name"], "One Piece Ch.1120")

        # Blank rename resets back to folder leaf name ("raw")
        _, _, raw_reset = self._req(
            "/api/checkpoints/rename",
            method="POST",
            body={"checkpoint_file": cp_a, "chapter_name": "   "},
        )
        self.assertEqual(json.loads(raw_reset.decode("utf-8"))["item"]["chapter_name"], "raw")

        # Deleting source folder A flips source_exists to False
        shutil.rmtree(raw_a)
        _, _, raw_list4 = self._req("/api/checkpoints")
        by_cp4 = {it["checkpoint_file"]: it for it in json.loads(raw_list4.decode("utf-8"))["items"]}
        self.assertFalse(by_cp4[cp_a]["source_exists"])

        # Outside checkpoint path rejected on both rename and delete
        outside = str(self.root / "outside.json")
        Path(outside).write_text("{}", encoding="utf-8")
        with self.assertRaises(urllib.error.HTTPError) as err_ren:
            self._req("/api/checkpoints/rename", method="POST", body={"checkpoint_file": outside, "chapter_name": "X"})
        self.assertEqual(err_ren.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as err_del:
            self._req("/api/checkpoints", method="DELETE", body={"checkpoint_file": outside})
        self.assertEqual(err_del.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as err_open:
            self._req("/api/checkpoints/open", method="POST", body={"checkpoint_file": outside})
        self.assertEqual(err_open.exception.code, 400)

    def test_static_sibling_prefix_traversal_and_oversized_json_rejected(self) -> None:
        sibling = self.root / "dist_secret"
        sibling.mkdir(parents=True, exist_ok=True)
        (sibling / "leak.txt").write_text("TOP_SECRET", encoding="utf-8")

        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            conn.request("GET", "/../dist_secret/leak.txt")
            resp = conn.getresponse()
            body = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertNotIn("TOP_SECRET", body)
            self.assertIn("window.__OBYG_BOOTSTRAP__", body)

            conn.request(
                "POST",
                "/api/logs/clear",
                body=b"{}",
                headers={
                    "X-ObyG-Token": "test-secret-token",
                    "Content-Type": "application/json",
                    "Content-Length": str(17 * 1024 * 1024),
                },
            )
            resp2 = conn.getresponse()
            resp2.read()
            self.assertEqual(resp2.status, 400)
        finally:
            conn.close()

    def test_check_keys_health_checks_all_keys_forwards_api_mode_and_reorders_results(self) -> None:
        from unittest.mock import patch

        self.state.update_config({"api_key": "AIzaDeadPrimary", "ocr_api_keys": ["AIzaHealthyBackup"]})
        seen_modes: list[str] = []

        def fake_probe(key: str, api_mode: str = "Google AI Studio") -> None:
            seen_modes.append(api_mode)
            if key == "AIzaDeadPrimary":
                raise RuntimeError("HTTP 401 API_KEY_INVALID")

        with patch("ObyG.server.state.probe_api_key", side_effect=fake_probe):
            st, _, raw = self._req(
                "/api/keys/health",
                method="POST",
                body={
                    "keys": ["AIzaDeadPrimary", "AIzaHealthyBackup"],
                    "api_mode": "Vertex AI Express",
                },
            )
        self.assertEqual(st, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertEqual(seen_modes, ["Vertex AI Express", "Vertex AI Express"])
        self.assertEqual(payload["reordered_keys"], ["AIzaHealthyBackup", "AIzaDeadPrimary"])
        self.assertEqual([r["ok"] for r in payload["results"]], [True, False])
        self.assertEqual([r["index"] for r in payload["results"]], [0, 1])
        # Draft modal check must not mutate saved config until user clicks Save
        self.assertEqual(self.state._config.api_key, "AIzaDeadPrimary")

    def test_bilingual_export_persists_all_paths_and_reopens_from_vi_or_interleaved_txt(self) -> None:
        self._req("/api/files/load", method="POST", body={"paths": [str(self.img_dir)]})
        self._req("/api/edit/enter", method="POST", body={"index": 0})
        self._req(
            "/api/edit/page/0",
            method="PUT",
            body={
                "items": [{"id": 1, "text": "こんにちは", "vi_text": "Xin chào", "box_2d": [10, 10, 40, 40]}],
                "record_history": True,
            },
        )
        dest = self.root / "chapter_out.txt"
        st_exp, _, raw_exp = self._req("/api/export/final", method="POST", body={"dest_path": str(dest)})
        self.assertEqual(st_exp, 200)
        written_paths = json.loads(raw_exp.decode("utf-8"))["paths"]
        self.assertEqual(len(written_paths), 3)

        _, _, raw_cps = self._req("/api/checkpoints")
        cps = json.loads(raw_cps.decode("utf-8"))["items"]
        self.assertEqual(len(cps), 1)
        self.assertEqual(cps[0]["exported_paths"], written_paths)

        self._req("/api/edit/exit", method="POST", body={})
        for p in written_paths:
            st_open, _, raw_open = self._req(
                "/api/checkpoints/reopen-txt",
                method="POST",
                body={"txt_path": p},
            )
            self.assertEqual(st_open, 200)
            self.assertTrue(json.loads(raw_open.decode("utf-8"))["is_edit_mode"])
            self._req("/api/edit/exit", method="POST", body={})


if __name__ == "__main__":
    unittest.main()
