from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest

from ObyG import engine as ocr_engine

ROOT = Path(__file__).resolve().parent.parent


class _SpyGenaiModule:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def Client(self, **kwargs):
        self.calls.append(kwargs)
        return {"client_kwargs": kwargs}


class TestDualApiKeySupport(unittest.TestCase):
    def test_normalize_api_mode_defaults_to_ai_studio(self) -> None:
        self.assertEqual(ocr_engine.normalize_api_mode(None), ocr_engine.API_PROVIDER_AI_STUDIO)
        self.assertEqual(ocr_engine.normalize_api_mode("unknown"), ocr_engine.API_PROVIDER_AI_STUDIO)
        self.assertEqual(ocr_engine.normalize_api_mode("Google AI Studio"), ocr_engine.API_PROVIDER_AI_STUDIO)
        self.assertEqual(ocr_engine.normalize_api_mode("Vertex AI Express"), ocr_engine.API_PROVIDER_VERTEX_EXPRESS)
        self.assertEqual(ocr_engine.normalize_api_mode("vertex_express"), ocr_engine.API_PROVIDER_VERTEX_EXPRESS)

    def test_create_genai_client_routes_by_explicit_api_mode_not_aq_prefix(self) -> None:
        spy = _SpyGenaiModule()
        client_aq_default = ocr_engine.create_genai_client("  AQ.MyAiStudioKey  ", genai_module=spy)
        client_studio = ocr_engine.create_genai_client(
            "  AIzaStudioKey  ",
            api_mode=ocr_engine.API_PROVIDER_AI_STUDIO,
            genai_module=spy,
        )
        client_vertex = ocr_engine.create_genai_client(
            "  AQ.VertexKey  ",
            api_mode=ocr_engine.API_PROVIDER_VERTEX_EXPRESS,
            genai_module=spy,
        )

        self.assertEqual(client_aq_default, {"client_kwargs": {"api_key": "AQ.MyAiStudioKey"}})
        self.assertEqual(client_studio, {"client_kwargs": {"api_key": "AIzaStudioKey"}})
        self.assertEqual(client_vertex, {"client_kwargs": {"vertexai": True, "api_key": "AQ.VertexKey"}})

        with self.assertRaises(ValueError):
            ocr_engine.create_genai_client("   ", genai_module=spy)

    def test_app_config_persists_api_mode_with_ai_studio_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = ocr_engine.AppConfig(
                api_key="AQ.Key",
                thinking_level="high",
                num_threads=2,
                model="gemini-3.5-flash-lite",
                api_mode=ocr_engine.API_PROVIDER_VERTEX_EXPRESS,
            )
            self.assertTrue(ocr_engine.save_config(cfg_path, cfg))
            self.assertEqual(ocr_engine.load_config(cfg_path), cfg)

            legacy_path = Path(tmp) / "legacy.json"
            legacy_path.write_text(json.dumps({"api_key": "AQ.Key"}), encoding="utf-8")
            self.assertEqual(ocr_engine.load_config(legacy_path).api_mode, ocr_engine.DEFAULT_API_MODE)

    def test_sanitize_error_message_keeps_up_to_220_chars_and_redacts_key(self) -> None:
        secret = "AQ.SecretKeyValue"
        long_msg = f"403 PERMISSION_DENIED with {secret}: " + ("x" * 250)
        sanitized = ocr_engine._sanitize_error_message(RuntimeError(long_msg), secret)
        self.assertNotIn(secret, sanitized)
        self.assertIn("***", sanitized)
        self.assertEqual(len(sanitized), 220)

    def test_pause_resume_switches_api_mode_between_ai_studio_and_vertex_express(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p1 = root / "001.png"
            p2 = root / "002.png"
            p1.write_bytes(b"1")
            p2.write_bytes(b"2")
            out = root / "chapter_ocr.txt"
            modes_seen: list[str] = []

            def fake_ocr(_path: Path, cfg: ocr_engine.RuntimeBatchConfig):
                modes_seen.append(cfg.api_mode)
                if len(modes_seen) == 1:
                    runner.pause()
                return [{"id": 1, "text": cfg.api_mode}]

            runner = ocr_engine.OcrBatchRunner(
                image_files=[p1, p2],
                output_file=out,
                initial_config=ocr_engine.RuntimeBatchConfig(
                    api_key="AQ.Key1",
                    model="gemini-3.5-flash-lite",
                    thinking_level="high",
                    num_threads=1,
                    api_mode=ocr_engine.API_PROVIDER_AI_STUDIO,
                ),
                ocr_page_fn=fake_ocr,
                request_delay=0.0,
            )
            runner.start()
            deadline = time.time() + 3.0
            while not modes_seen and time.time() < deadline:
                time.sleep(0.02)

            runner.resume(
                ocr_engine.RuntimeBatchConfig(
                    api_key="AQ.Key1",
                    model="gemini-3.5-flash-lite",
                    thinking_level="high",
                    num_threads=1,
                    api_mode=ocr_engine.API_PROVIDER_VERTEX_EXPRESS,
                )
            )
            self.assertTrue(runner.wait(timeout=5.0))
            self.assertEqual(
                modes_seen,
                [ocr_engine.API_PROVIDER_AI_STUDIO, ocr_engine.API_PROVIDER_VERTEX_EXPRESS],
            )

    def test_obyg_ui_exposes_api_mode_dropdown_and_does_not_block_aq_keys(self) -> None:
        src = "\n".join(
            (ROOT / "src" / "ObyG" / rel).read_text(encoding="utf-8")
            for rel in ("app.py", "ui/settings_panel.py", "ui/ocr_workflow.py")
        )
        self.assertIn("combo_api_mode", src)
        self.assertIn("create_genai_client", src)
        self.assertNotIn("Khóa API không tương thích", src)


if __name__ == "__main__":
    unittest.main()
