from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import unittest

from ObyG import engine as ocr_engine

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class _FakeRemoteModel:
    name: str
    supported_actions: list[str]
    thinking: bool = False


class _FakeModelsResource:
    def __init__(self, items):
        self._items = items

    def list(self):
        return list(self._items)


class _FakeClient:
    def __init__(self, items):
        self.models = _FakeModelsResource(items)


class TestDynamicModelDiscovery(unittest.TestCase):
    def test_filter_and_sort_models_keeps_ocr_gemini_models_and_prioritizes_defaults(self) -> None:
        raw = [
            _FakeRemoteModel("models/gemini-2.5-flash", ["generateContent"], thinking=True),
            _FakeRemoteModel("models/gemini-2.0-flash", ["generateContent"], thinking=False),
            _FakeRemoteModel("models/gemini-3.1-flash-lite", ["generateContent"], thinking=True),
            _FakeRemoteModel("models/gemini-3.5-flash-lite", ["generateContent"], thinking=True),
            _FakeRemoteModel("models/gemini-3.5-flash-lite", ["generateContent"], thinking=True),
            _FakeRemoteModel("models/gemini-2.5-pro-preview-tts", ["generateContent"], thinking=False),
            _FakeRemoteModel("models/gemini-2.5-flash-image", ["generateContent"], thinking=False),
            _FakeRemoteModel("models/gemini-embedding-001", ["embedContent"], thinking=False),
            _FakeRemoteModel("models/imagen-3.0-generate-002", ["predict"], thinking=False),
            _FakeRemoteModel("models/veo-2.0-generate-001", ["predictLongRunning"], thinking=False),
            _FakeRemoteModel("models/gemma-3-27b-it", ["generateContent"], thinking=False),
        ]

        result = ocr_engine.filter_and_sort_models(raw)
        self.assertEqual(
            result,
            [
                ocr_engine.ModelOption("gemini-3.5-flash-lite", True),
                ocr_engine.ModelOption("gemini-3.1-flash-lite", True),
                ocr_engine.ModelOption("gemini-2.5-flash", True),
                ocr_engine.ModelOption("gemini-2.0-flash", False),
            ],
        )

    def test_fetch_available_models_validates_key_and_uses_client_factory(self) -> None:
        with self.assertRaises(ValueError):
            ocr_engine.fetch_available_models("   ")

        fake_items = [
            _FakeRemoteModel("models/gemini-2.5-pro", ["generateContent"], thinking=True),
            _FakeRemoteModel("models/gemini-2.0-flash-lite", ["generateContent"], thinking=False),
        ]
        models_aq = ocr_engine.fetch_available_models(
            "AQ.vertex.key",
            client_factory=lambda key: _FakeClient(fake_items),
        )
        self.assertEqual(len(models_aq), 2)
        models = ocr_engine.fetch_available_models(
            "  AIzaFakeKey123  ",
            client_factory=lambda key: _FakeClient(fake_items),
        )
        self.assertEqual(
            models,
            [
                ocr_engine.ModelOption("gemini-2.5-pro", True),
                ocr_engine.ModelOption("gemini-2.0-flash-lite", False),
            ],
        )


class TestThinkingLevelSync(unittest.TestCase):
    def test_normalize_thinking_level_maps_legacy_none_to_minimal_and_supports_all_five(self) -> None:
        self.assertEqual(ocr_engine.normalize_thinking_level("none"), "minimal")
        for level in ("minimal", "low", "medium", "high", "xhigh"):
            self.assertEqual(ocr_engine.normalize_thinking_level(level), level)
        self.assertEqual(ocr_engine.normalize_thinking_level("invalid"), ocr_engine.DEFAULT_THINKING)

    def test_build_thinking_config_kwargs_respects_model_support(self) -> None:
        self.assertEqual(
            ocr_engine.build_thinking_config_kwargs("minimal", True),
            {"thinking_level": "minimal"},
        )
        self.assertEqual(
            ocr_engine.build_thinking_config_kwargs("xhigh", True),
            {"thinking_level": "xhigh"},
        )
        self.assertEqual(
            ocr_engine.build_thinking_config_kwargs("high", False),
            {},
        )


class _FakeStatusError(Exception):
    def __init__(self, code: int, message: str = "api error") -> None:
        super().__init__(message)
        self.code = code


class TestKeyValidationAndFatalErrors(unittest.TestCase):
    def test_is_vertex_express_key_detects_aq_prefix(self) -> None:
        self.assertTrue(ocr_engine.is_vertex_express_key("AQ.Ab8RN6L..."))
        self.assertTrue(ocr_engine.is_vertex_express_key("  AQ.xyz  "))
        self.assertFalse(ocr_engine.is_vertex_express_key("AIzaSyFakeKey"))
        self.assertFalse(ocr_engine.is_vertex_express_key(""))

    def test_is_fatal_api_error_classifies_permanent_vs_transient_errors(self) -> None:
        for code in (400, 401, 403, 404):
            self.assertTrue(ocr_engine.is_fatal_api_error(_FakeStatusError(code)))
        self.assertTrue(ocr_engine.is_fatal_api_error(RuntimeError("400 INVALID_ARGUMENT: API_KEY_INVALID")))
        self.assertTrue(ocr_engine.is_fatal_api_error(RuntimeError("PERMISSION_DENIED")))

        for code in (429, 500, 502, 503, 504):
            self.assertFalse(ocr_engine.is_fatal_api_error(_FakeStatusError(code)))
        self.assertFalse(ocr_engine.is_fatal_api_error(TimeoutError("request timed out")))
        self.assertFalse(ocr_engine.is_fatal_api_error(ConnectionError("connection reset")))

    def test_obyg_wires_dual_client_and_fatal_ocr_error(self) -> None:
        src = "\n".join(
            (ROOT / "src" / "ObyG" / rel).read_text(encoding="utf-8")
            for rel in ("app.py", "ui/settings_panel.py", "ui/ocr_workflow.py")
        )
        self.assertIn("create_genai_client", src)
        self.assertIn("combo_api_mode", src)
        self.assertIn("is_fatal_api_error", src)
        self.assertIn("FatalOcrError", src)


class TestConfigModelPersistenceAndResume(unittest.TestCase):
    def test_save_and_load_config_persists_model_and_migrates_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "ObyG_Data" / "config.json"
            cfg = ocr_engine.AppConfig(
                api_key="AIzaKey123",
                thinking_level="xhigh",
                num_threads=3,
                model="gemini-2.5-pro",
            )
            self.assertTrue(ocr_engine.save_config(cfg_path, cfg))
            loaded = ocr_engine.load_config(cfg_path)
            self.assertEqual(loaded, cfg)

            legacy_path = Path(tmp) / "legacy_config.json"
            legacy_path.write_text(
                json.dumps({"api_key": "AIzaOld", "thinking_level": "none", "num_threads": 2}),
                encoding="utf-8",
            )
            legacy_loaded = ocr_engine.load_config(legacy_path)
            self.assertEqual(legacy_loaded.model, ocr_engine.DEFAULT_MODEL)
            self.assertEqual(legacy_loaded.thinking_level, "minimal")

    def test_unused_model_constant_removed_and_runtime_supports_thinking_preserved(self) -> None:
        src = "\n".join(
            (ROOT / "src" / "ObyG" / rel).read_text(encoding="utf-8")
            for rel in ("app.py", "ui/settings_panel.py")
        )
        self.assertNotIn('MODEL = "gemini-3.5-flash-lite"', src)
        self.assertIn("supports_thinking=self._current_model_supports_thinking()", src)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / "001.png"
            img.write_bytes(b"fake")
            out = root / "chapter_ocr.txt"
            seen_configs: list[ocr_engine.RuntimeBatchConfig] = []

            def fake_ocr(_path: Path, cfg: ocr_engine.RuntimeBatchConfig):
                seen_configs.append(cfg)
                return [{"id": 1, "text": "ok"}]

            runner = ocr_engine.OcrBatchRunner(
                image_files=[img],
                output_file=out,
                initial_config=ocr_engine.RuntimeBatchConfig(
                    api_key="AIzaKey",
                    model="gemini-3.5-flash-lite",
                    thinking_level="high",
                    num_threads=1,
                    supports_thinking=True,
                ),
                ocr_page_fn=fake_ocr,
                request_delay=0.0,
            )
            runner.pause()
            runner.start()
            runner.resume(
                ocr_engine.RuntimeBatchConfig(
                    api_key="AIzaKey",
                    model="gemini-2.0-flash",
                    thinking_level="high",
                    num_threads=1,
                    supports_thinking=False,
                )
            )
            self.assertTrue(runner.wait(timeout=5.0))
            self.assertEqual(len(seen_configs), 1)
            self.assertEqual(seen_configs[0].model, "gemini-2.0-flash")
            self.assertFalse(seen_configs[0].supports_thinking)
            self.assertEqual(seen_configs[0].thinking_level, ocr_engine.THINKING_UNSUPPORTED_LABEL)

    def test_normalize_prompt_mode_and_config_persistence_with_legacy_fallback(self) -> None:
        self.assertEqual(ocr_engine.normalize_prompt_mode(None), ocr_engine.PROMPT_MODE_MANGA_JP_EN)
        self.assertEqual(ocr_engine.normalize_prompt_mode("unknown"), ocr_engine.PROMPT_MODE_MANGA_JP_EN)
        self.assertEqual(ocr_engine.normalize_prompt_mode("Manga (JP / EN)"), ocr_engine.PROMPT_MODE_MANGA_JP_EN)
        self.assertEqual(ocr_engine.normalize_prompt_mode("manga_vi"), ocr_engine.PROMPT_MODE_MANGA_VI)
        self.assertEqual(
            ocr_engine.normalize_prompt_mode("Manga Tiếng Việt (VI)"),
            ocr_engine.PROMPT_MODE_MANGA_VI,
        )

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "ObyG_Data" / "config.json"
            cfg = ocr_engine.AppConfig(
                api_key="AIzaKey123",
                thinking_level="high",
                num_threads=2,
                model="gemini-3.5-flash-lite",
                prompt_mode=ocr_engine.PROMPT_MODE_MANGA_VI,
            )
            self.assertTrue(ocr_engine.save_config(cfg_path, cfg))
            loaded = ocr_engine.load_config(cfg_path)
            self.assertEqual(loaded.prompt_mode, ocr_engine.PROMPT_MODE_MANGA_VI)

            legacy_path = Path(tmp) / "legacy.json"
            legacy_path.write_text(
                json.dumps({"api_key": "AIzaOld", "model": "gemini-3.5-flash-lite"}),
                encoding="utf-8",
            )
            legacy_loaded = ocr_engine.load_config(legacy_path)
            self.assertEqual(legacy_loaded.prompt_mode, ocr_engine.DEFAULT_PROMPT_MODE)


if __name__ == "__main__":
    unittest.main()
