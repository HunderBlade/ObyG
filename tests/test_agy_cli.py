from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ObyG.infra import agy_cli
from ObyG.server.state import ServerAppState
from ObyG.translation.translator import translate_chapter
from ObyG.workspace.config import (
    DEFAULT_AGY_TRANSLATION_MODEL,
    TRANSLATION_PROVIDER_AGY_CLI,
    TRANSLATION_PROVIDER_DEFAULT,
    AppConfig,
    apply_config_patch,
    load_config,
    save_config,
)


class _FakeProc:
    def __init__(self, stdout: str, stderr: str = "", returncode: int = 0, block_until_kill: bool = False) -> None:
        self.pid = 4242
        self._returncode = returncode
        self._block = block_until_kill
        self._killed = threading.Event()
        self.stdout = io.StringIO(stdout)
        self.stderr = io.StringIO(stderr)

    def poll(self) -> int | None:
        if self._block and not self._killed.is_set():
            return None
        return self._returncode

    @property
    def returncode(self) -> int:
        return self._returncode

    def kill(self) -> None:
        self._returncode = -9
        self._killed.set()


class AgyCliTests(unittest.TestCase):
    def test_parse_agy_models_output_skips_status_lines(self) -> None:
        raw = "\n".join(
            [
                "Fetching available models...",
                "gemini-helium-high\tGemini Helium (High)",
                "gemini-4-hydrogen-medium\tGemini Hydrogen (Medium)",
                "gemini-helium-high\tDuplicate Should Skip",
                "",
            ]
        )
        parsed = agy_cli.parse_agy_models_output(raw)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["name"], "gemini-helium-high")
        self.assertEqual(parsed[0]["display_name"], "Gemini Helium (High)")
        self.assertFalse(parsed[0]["supports_thinking"])
        self.assertEqual(parsed[0]["thinking_levels"], [])

    def test_parse_agy_models_output_filters_orchestrator_models(self) -> None:
        raw = "\n".join(
            [
                "gemini-helium-high\tGemini Helium (High)",
                "gemini-pro-orchestrator-neon\tOrchestrator (Neon)",
                "gemini-pro-orchestrator\tOrchestrator (Carbon)",
                "claude-sonnet-5-5-medium\tClaude Sonnet 5.5 (Medium)",
                "claude-opus-5-5-high\tClaude Opus 5.5 (High)",
            ]
        )
        parsed = agy_cli.parse_agy_models_output(raw)
        self.assertEqual(
            [m["name"] for m in parsed],
            [
                "gemini-helium-high",
                "claude-sonnet-5-5-medium",
                "claude-opus-5-5-high",
            ],
        )

    def test_state_get_agy_models_retries_after_unavailable_and_caches_available(self) -> None:
        unavailable = {
            "available": False,
            "executable": "",
            "models": [dict(m) for m in agy_cli.FALLBACK_AGY_MODELS],
            "error": "timeout",
        }
        available = {
            "available": True,
            "executable": "C:/bin/agy.exe",
            "models": [
                {
                    "name": "gemini-helium-high",
                    "display_name": "Gemini Helium (High)",
                    "supports_thinking": False,
                    "thinking_levels": [],
                    "is_preview": False,
                }
            ],
            "error": "",
        }
        refreshed = {
            **available,
            "models": [
                {
                    "name": "claude-sonnet-5-5-medium",
                    "display_name": "Claude Sonnet 5.5 (Medium)",
                    "supports_thinking": False,
                    "thinking_levels": [],
                    "is_preview": False,
                }
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state = ServerAppState(
                config_file=root / "config.json",
                checkpoints_dir=root / "checkpoints",
            )
            with patch(
                "ObyG.server.state.list_agy_models",
                side_effect=[unavailable, available, refreshed],
            ) as mock_list:
                r1 = state.get_agy_models()
                r2 = state.get_agy_models()
                r3 = state.get_agy_models()
                r4 = state.get_agy_models(refresh=True)

        self.assertFalse(r1["available"])
        self.assertTrue(r2["available"])
        self.assertEqual(r3, available)
        self.assertEqual(r4, refreshed)
        self.assertEqual(mock_list.call_count, 3)

    def test_list_agy_models_missing_binary_returns_fallback(self) -> None:
        with patch.object(agy_cli, "find_agy_executable", return_value=None):
            res = agy_cli.list_agy_models()
        self.assertFalse(res["available"])
        self.assertEqual(res["executable"], "")
        self.assertTrue(len(res["models"]) > 0)
        self.assertEqual(res["models"][0]["name"], agy_cli.DEFAULT_AGY_MODEL)

    def test_list_agy_models_available_parses_stdout(self) -> None:
        fake_res = SimpleNamespace(
            returncode=0,
            stdout="Fetching...\ngemini-helium-high\tGemini Helium (High)\n",
            stderr="",
        )
        with (
            patch.object(agy_cli, "find_agy_executable", return_value="C:/bin/agy.exe"),
            patch("subprocess.run", return_value=fake_res),
        ):
            res = agy_cli.list_agy_models()
        self.assertTrue(res["available"])
        self.assertEqual(res["error"], "")
        self.assertEqual([m["name"] for m in res["models"]], ["gemini-helium-high"])

    def test_run_agy_prompt_returns_structured_output_and_cleans_up(self) -> None:
        envelope = {
            "conversation_id": "conv-123",
            "status": "SUCCESS",
            "structured_output": {"pages": [{"page_index": 0, "lines": ["Xin chào."]}]},
            "response": "",
        }
        fake_proc = _FakeProc(json.dumps(envelope))
        cleaned: list[str] = []

        class _InlineThread:
            def __init__(self, target=None, args=(), daemon=True) -> None:
                self._target = target
                self._args = args

            def start(self) -> None:
                if self._target is not None:
                    self._target(*self._args)

            def join(self, timeout=None) -> None:
                return None

        with (
            patch.object(agy_cli, "find_agy_executable", return_value="C:/bin/agy.exe"),
            patch("subprocess.Popen", return_value=fake_proc) as popen_mock,
            patch.object(agy_cli, "cleanup_agy_conversation", side_effect=lambda cid, exe: cleaned.append(cid)),
            patch("threading.Thread", _InlineThread),
        ):
            out = agy_cli.run_agy_prompt(
                prompt="hello",
                model="gemini-helium-high",
                json_schema={"type": "object"},
            )

        self.assertEqual(out["structured_output"], envelope["structured_output"])
        self.assertEqual(out["conversation_id"], "conv-123")
        self.assertEqual(cleaned, ["conv-123"])
        cmd = popen_mock.call_args[0][0]
        self.assertIn("--output-format", cmd)
        self.assertIn("--disable-slash-commands", cmd)
        self.assertIn("--json-schema", cmd)
        self.assertIn("gemini-helium-high", cmd)

    def test_run_agy_prompt_raises_on_error_status(self) -> None:
        envelope = {
            "conversation_id": "conv-err",
            "status": "ERROR",
            "error": "quota exceeded",
            "response": "",
        }
        fake_proc = _FakeProc(json.dumps(envelope), returncode=1)
        with (
            patch.object(agy_cli, "find_agy_executable", return_value="C:/bin/agy.exe"),
            patch("subprocess.Popen", return_value=fake_proc),
            patch.object(agy_cli, "cleanup_agy_conversation"),
        ):
            with self.assertRaises(agy_cli.AgyCliError) as ctx:
                agy_cli.run_agy_prompt(prompt="hello")
        self.assertIn("quota exceeded", str(ctx.exception))

    def test_run_agy_prompt_honors_cancel_event(self) -> None:
        cancel_ev = threading.Event()
        fake_proc = _FakeProc("", block_until_kill=True)
        killed: list[int] = []

        def _trigger_kill(proc) -> None:
            killed.append(proc.pid)
            proc.kill()

        cancel_ev.set()
        with patch.object(agy_cli, "find_agy_executable", return_value="C:/bin/agy.exe"):
            with self.assertRaises(agy_cli.AgyCliCancelledError):
                agy_cli.run_agy_prompt(prompt="hello", cancel_event=cancel_ev)

        cancel_ev2 = threading.Event()
        timer = threading.Timer(0.05, cancel_ev2.set)
        timer.start()
        try:
            with (
                patch.object(agy_cli, "find_agy_executable", return_value="C:/bin/agy.exe"),
                patch("subprocess.Popen", return_value=fake_proc),
                patch.object(agy_cli, "_kill_process_tree", side_effect=_trigger_kill),
            ):
                with self.assertRaises(agy_cli.AgyCliCancelledError):
                    agy_cli.run_agy_prompt(prompt="hello", cancel_event=cancel_ev2)
        finally:
            timer.cancel()
        self.assertEqual(killed, [4242])

    def test_translate_chapter_via_agy_cli_without_api_key_and_splits_oversized_prompt(self) -> None:
        long_line = "あ" * 8000
        ocr_results = {
            0: [{"id": 1, "text": long_line}],
            1: [{"id": 1, "text": long_line}],
            2: [{"id": 1, "text": long_line}],
        }
        calls: list[dict] = []

        def _fake_run_agy(*, prompt: str, model: str, json_schema=None, cancel_event=None, on_log=None):
            calls.append({"prompt": prompt, "model": model, "has_schema": json_schema is not None})
            pages = []
            for idx in (0, 1, 2):
                if f'"page_index": {idx}' in prompt:
                    pages.append({"page_index": idx, "lines": [f"Trang {idx}."]})
            return {
                "structured_output": {"pages": pages},
                "response": "",
                "conversation_id": f"c-{len(calls)}",
            }

        with patch("ObyG.translation.translator.run_agy_prompt", side_effect=_fake_run_agy):
            res = translate_chapter(
                client=None,
                model="gemini-helium-high",
                thinking_level="",
                supports_thinking=False,
                ocr_results=ocr_results,
                api_key="",
                translation_provider=TRANSLATION_PROVIDER_AGY_CLI,
            )

        self.assertIsNone(res.error_message)
        self.assertEqual(res.completed_pages, {0, 1, 2})
        self.assertEqual(res.translations[0], ["Trang 0."])
        self.assertEqual(res.translations[1], ["Trang 1."])
        self.assertEqual(res.translations[2], ["Trang 2."])
        self.assertGreater(len(calls), 1)
        self.assertTrue(all(c["model"] == "gemini-helium-high" and c["has_schema"] for c in calls))

    def test_translate_chapter_via_agy_cli_falls_back_to_response_text(self) -> None:
        def _fake_run_agy(*, prompt: str, model: str, json_schema=None, cancel_event=None, on_log=None):
            return {
                "structured_output": None,
                "response": '```json\n{"pages": [{"page_index": 0, "lines": ["Chào."]}]}\n```',
                "conversation_id": "c-fb",
            }

        with patch("ObyG.translation.translator.run_agy_prompt", side_effect=_fake_run_agy):
            res = translate_chapter(
                client=None,
                model="gemini-helium-high",
                thinking_level="",
                supports_thinking=False,
                ocr_results={0: [{"id": 1, "text": "やあ"}]},
                api_key="",
                translation_provider=TRANSLATION_PROVIDER_AGY_CLI,
            )

        self.assertIsNone(res.error_message)
        self.assertEqual(res.translations, {0: ["Chào."]})

    def test_config_round_trip_for_agy_provider(self) -> None:
        cfg = AppConfig()
        self.assertEqual(cfg.translation_provider, TRANSLATION_PROVIDER_DEFAULT)
        self.assertEqual(cfg.agy_translation_model, DEFAULT_AGY_TRANSLATION_MODEL)

        patched = apply_config_patch(
            cfg,
            {"translation_provider": "agy_cli", "agy_translation_model": "gemini-4-carbon-high"},
        )
        self.assertEqual(patched.translation_provider, TRANSLATION_PROVIDER_AGY_CLI)
        self.assertEqual(patched.agy_translation_model, "gemini-4-carbon-high")

        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "config.json"
            self.assertTrue(save_config(cfg_path, patched))
            loaded = load_config(cfg_path)
        self.assertEqual(loaded.translation_provider, TRANSLATION_PROVIDER_AGY_CLI)
        self.assertEqual(loaded.agy_translation_model, "gemini-4-carbon-high")


if __name__ == "__main__":
    unittest.main()
