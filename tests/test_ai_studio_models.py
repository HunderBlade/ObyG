from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import unittest

from ObyG.core.batch_runner import OcrBatchRunner
from ObyG.core.config import (
    DEFAULT_MODEL,
    DEFAULT_PROMPT_MODE,
    DEFAULT_THINKING,
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_VI,
    AppConfig,
    RuntimeBatchConfig,
    load_config,
    normalize_prompt_mode,
    normalize_thinking_level,
    save_config,
)
from ObyG.core.gemini_client import (
    ModelOption,
    build_thinking_config_kwargs,
    fetch_available_models,
    filter_and_sort_models,
    is_fatal_api_error,
)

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

        result = filter_and_sort_models(raw)
        self.assertEqual(
            result,
            [
                ModelOption("gemini-3.5-flash-lite", True),
                ModelOption("gemini-3.1-flash-lite", True),
                ModelOption("gemini-2.5-flash", True),
                ModelOption("gemini-2.0-flash", False),
            ],
        )

    def test_fetch_available_models_validates_key_and_uses_client_factory(self) -> None:
        with self.assertRaises(ValueError):
            fetch_available_models("   ")

        fake_items = [
            _FakeRemoteModel("models/gemini-2.5-pro", ["generateContent"], thinking=True),
            _FakeRemoteModel("models/gemini-2.0-flash-lite", ["generateContent"], thinking=False),
        ]
        models_aq = fetch_available_models(
            "AQ.vertex.key",
            client_factory=lambda key: _FakeClient(fake_items),
        )
        self.assertEqual(len(models_aq), 2)
        models = fetch_available_models(
            "  AIzaFakeKey123  ",
            client_factory=lambda key: _FakeClient(fake_items),
        )
        self.assertEqual(
            models,
            [
                ModelOption("gemini-2.5-pro", True),
                ModelOption("gemini-2.0-flash-lite", False),
            ],
        )

    def test_fetch_available_models_closes_client_on_success_and_error(self) -> None:
        class _ClosingClient:
            def __init__(self, items=None, fail: bool = False) -> None:
                self.closed = 0
                self._items = items or []
                self._fail = fail
                self.models = self

            def list(self):
                if self._fail:
                    raise RuntimeError("network error")
                return self._items

            def close(self) -> None:
                self.closed += 1

        ok_client = _ClosingClient([_FakeRemoteModel("models/gemini-2.5-pro", ["generateContent"], thinking=True)])
        result = fetch_available_models("AIzaOk", client_factory=lambda _k: ok_client)
        self.assertEqual(len(result), 1)
        self.assertEqual(ok_client.closed, 1)

        err_client = _ClosingClient(fail=True)
        with self.assertRaises(RuntimeError):
            fetch_available_models("AIzaErr", client_factory=lambda _k: err_client)
        self.assertEqual(err_client.closed, 1)


class TestThinkingLevelSync(unittest.TestCase):
    def test_normalize_thinking_level_maps_legacy_none_to_minimal_and_supports_all_five(self) -> None:
        self.assertEqual(normalize_thinking_level("none"), "minimal")
        for level in ("minimal", "low", "medium", "high", "xhigh"):
            self.assertEqual(normalize_thinking_level(level), level)
        self.assertEqual(normalize_thinking_level("invalid"), DEFAULT_THINKING)

    def test_build_thinking_config_kwargs_respects_model_support(self) -> None:
        self.assertEqual(
            build_thinking_config_kwargs("minimal", True),
            {"thinking_level": "minimal"},
        )
        self.assertEqual(
            build_thinking_config_kwargs("xhigh", True),
            {"thinking_level": "xhigh"},
        )
        self.assertEqual(
            build_thinking_config_kwargs("high", False),
            {},
        )


class _FakeStatusError(Exception):
    def __init__(self, code: int, message: str = "api error") -> None:
        super().__init__(message)
        self.code = code


class TestKeyValidationAndFatalErrors(unittest.TestCase):
    def test_is_fatal_api_error_classifies_permanent_vs_transient_errors(self) -> None:
        for code in (400, 401, 403, 404):
            self.assertTrue(is_fatal_api_error(_FakeStatusError(code)))
        self.assertTrue(is_fatal_api_error(RuntimeError("400 INVALID_ARGUMENT: API_KEY_INVALID")))
        self.assertTrue(is_fatal_api_error(RuntimeError("PERMISSION_DENIED")))

        for code in (429, 500, 502, 503, 504):
            self.assertFalse(is_fatal_api_error(_FakeStatusError(code)))
        self.assertFalse(is_fatal_api_error(TimeoutError("request timed out")))
        self.assertFalse(is_fatal_api_error(ConnectionError("connection reset")))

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
            cfg = AppConfig(
                api_key="AIzaKey123",
                thinking_level="xhigh",
                num_threads=3,
                model="gemini-2.5-pro",
            )
            self.assertTrue(save_config(cfg_path, cfg))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded, cfg)

            legacy_path = Path(tmp) / "legacy_config.json"
            legacy_path.write_text(
                json.dumps({"api_key": "AIzaOld", "thinking_level": "none", "num_threads": 2}),
                encoding="utf-8",
            )
            legacy_loaded = load_config(legacy_path)
            self.assertEqual(legacy_loaded.model, DEFAULT_MODEL)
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
            seen_configs: list[RuntimeBatchConfig] = []

            def fake_ocr(_path: Path, cfg: RuntimeBatchConfig):
                seen_configs.append(cfg)
                return [{"id": 1, "text": "ok"}]

            runner = OcrBatchRunner(
                image_files=[img],
                output_file=out,
                initial_config=RuntimeBatchConfig(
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
                RuntimeBatchConfig(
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
            self.assertEqual(seen_configs[0].thinking_level, "none")

    def test_normalize_prompt_mode_and_config_persistence_with_legacy_fallback(self) -> None:
        self.assertEqual(normalize_prompt_mode(None), PROMPT_MODE_MANGA_JP_EN)
        self.assertEqual(normalize_prompt_mode("unknown"), PROMPT_MODE_MANGA_JP_EN)
        self.assertEqual(normalize_prompt_mode("Manga (JP / EN)"), PROMPT_MODE_MANGA_JP_EN)
        self.assertEqual(normalize_prompt_mode("manga_vi"), PROMPT_MODE_MANGA_VI)
        self.assertEqual(
            normalize_prompt_mode("Manga Tiếng Việt (VI)"),
            PROMPT_MODE_MANGA_VI,
        )

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "ObyG_Data" / "config.json"
            cfg = AppConfig(
                api_key="AIzaKey123",
                thinking_level="high",
                num_threads=2,
                model="gemini-3.5-flash-lite",
                prompt_mode=PROMPT_MODE_MANGA_VI,
            )
            self.assertTrue(save_config(cfg_path, cfg))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.prompt_mode, PROMPT_MODE_MANGA_VI)

            legacy_path = Path(tmp) / "legacy.json"
            legacy_path.write_text(
                json.dumps({"api_key": "AIzaOld", "model": "gemini-3.5-flash-lite"}),
                encoding="utf-8",
            )
            legacy_loaded = load_config(legacy_path)
            self.assertEqual(legacy_loaded.prompt_mode, DEFAULT_PROMPT_MODE)


if __name__ == "__main__":
    unittest.main()
