"""Tests for pre-OCR API key health checks, flexible key failover, and primary promotion."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from ObyG.core.api_errors import ApiErrorKind
from ObyG.core.config import RuntimeBatchConfig
from ObyG.core.gemini_client import ModelOption, probe_api_key
from ObyG.core.key_pool import ApiKeyPool, check_api_keys_health, promote_healthy_primary
from ObyG.core.translator import translate_chapter
from ObyG.ui.ocr_workflow import OcrWorkflowMixin
from ObyG.ui.settings_panel import SettingsPanelMixin


class _FakeEntry:
    def __init__(self, value: str = "", state: str = "normal") -> None:
        self._value = value
        self._state = state

    def get(self) -> str:
        return self._value

    def cget(self, key: str) -> str:
        if key == "state":
            return self._state
        raise KeyError(key)

    def configure(self, **kwargs) -> None:
        if "state" in kwargs:
            self._state = kwargs["state"]

    def delete(self, _start, _end=None) -> None:
        if self._state == "disabled":
            raise RuntimeError("cannot edit disabled entry")
        self._value = ""

    def insert(self, _idx, text: str) -> None:
        if self._state == "disabled":
            raise RuntimeError("cannot edit disabled entry")
        self._value += text


class _FakeWidget:
    def __init__(self, value: str = "") -> None:
        self._value = value
        self.cfg: dict = {}

    def get(self) -> str:
        return self._value

    def set(self, val) -> None:
        self._value = str(val)

    def configure(self, **kwargs) -> None:
        self.cfg.update(kwargs)


class _ImmediateThread:
    def __init__(self, target=None, daemon: bool = False, **_kwargs) -> None:
        self._target = target

    def start(self) -> None:
        if self._target is not None:
            self._target()


class _DummySettingsHost(SettingsPanelMixin):
    def __init__(self, primary: str, extras: list[str]) -> None:
        self.entry_api = _FakeEntry(primary, state="disabled")
        self.ocr_api_keys = list(extras)
        self.btn_manage_keys = _FakeWidget()
        self.combo_api_mode = _FakeWidget("Google AI Studio")
        self.combo_model = _FakeWidget("gemini-3.5-flash-lite")
        self.combo_thinking = _FakeWidget("high")
        self.btn_refresh_models = _FakeWidget()
        self.is_loading_models = False
        self.is_running = False
        self.is_paused = False
        self.model_options = {}
        self.logs: list[str] = []
        self.saved_snapshots: list[tuple[str, list[str]]] = []

    def log(self, msg: str) -> None:
        self.logs.append(msg)

    def after(self, _ms: int, fn) -> None:
        fn()

    def save_settings(self) -> None:
        self.saved_snapshots.append((self.entry_api.get(), list(self.ocr_api_keys)))


class _DummyPreOcrHost(OcrWorkflowMixin, SettingsPanelMixin):
    def __init__(self, image_files: list[Path], primary: str, extras: list[str]) -> None:
        self.image_files = list(image_files)
        self.entry_api = _FakeEntry(primary)
        self.ocr_api_keys = list(extras)
        self.btn_manage_keys = _FakeWidget()
        self.combo_model = _FakeWidget("gemini-3.5-flash-lite")
        self.combo_thinking = _FakeWidget("high")
        self.combo_threads = _FakeWidget("2")
        self.combo_api_mode = _FakeWidget("Google AI Studio")
        self.combo_prompt_mode = _FakeWidget("Manga (JP / EN)")
        self.model_options = {"gemini-3.5-flash-lite": ModelOption("gemini-3.5-flash-lite", True)}
        self.btn_start = _FakeWidget()
        self.btn_pause = _FakeWidget()
        self.btn_stop = _FakeWidget()
        self.canvas_frame = _FakeWidget()
        self.progress_bar = _FakeWidget()
        self.lbl_status_main = _FakeWidget()
        self.ocr_results = {}
        self.original_ocr_results = {}
        self.rpm_overrides = {}
        self.is_running = False
        self.is_paused = False
        self.batch_runner = None
        self.logs: list[str] = []
        self.reset_calls = 0

    def log(self, msg: str) -> None:
        self.logs.append(msg)

    def after(self, _ms: int, fn) -> None:
        fn()

    def _clear_edit_histories(self) -> None:
        pass

    def save_settings(self) -> None:
        pass

    def set_config_controls_state(self, _state: str) -> None:
        pass

    def reset_ui_after_ocr_fail(self) -> None:
        self.is_running = False
        self.reset_calls += 1


class TestKeyHealthAndPromotion(unittest.TestCase):
    def test_probe_api_key_lists_models_and_closes_client(self) -> None:
        closed = []

        class _Client:
            class models:
                @staticmethod
                def list():
                    return iter([SimpleNamespace(name="models/gemini-3.5-flash-lite")])

            @staticmethod
            def close():
                closed.append(True)

        probe_api_key("AIzaTestKey1234567890", client_factory=lambda _k: _Client())
        self.assertEqual(closed, [True])

    def test_check_api_keys_health_partial_and_redacted(self) -> None:
        k1 = "AIzaSecretKeyOne1234567890"
        k2 = "AIzaSecretKeyTwo1234567890"
        k3 = "AIzaSecretKeyTri1234567890"

        def _probe(key: str) -> None:
            if key == k1:
                raise RuntimeError(f"401 API_KEY_INVALID for {k1}")
            if key == k3:
                raise RuntimeError("timed out")

        results = check_api_keys_health([k1, k2, k3, k2], _probe)
        self.assertEqual(len(results), 3)
        self.assertFalse(results[0].ok)
        self.assertEqual(results[0].error_kind, ApiErrorKind.KEY_INVALID)
        self.assertNotIn(k1, results[0].message_vi)
        self.assertTrue(results[1].ok)
        self.assertFalse(results[2].ok)
        self.assertEqual(results[2].error_kind, ApiErrorKind.NETWORK)

    def test_promote_healthy_primary_behaviors(self) -> None:
        k1, k2, k3 = "AIzaPrimary0001", "AIzaBackup0002", "AIzaBackup0003"
        # Primary failed -> replacement promoted, failed primary pushed to end
        new_p, new_ext = promote_healthy_primary(k1, [k2, k3], k1, replacement_key=k3)
        self.assertEqual(new_p, k3)
        self.assertEqual(new_ext, (k2, k1))

        # Primary empty -> first extra promoted
        new_p2, new_ext2 = promote_healthy_primary("", [k2, k3], "")
        self.assertEqual(new_p2, k2)
        self.assertEqual(new_ext2, (k3,))

        # Non-primary failed -> primary stays unchanged
        new_p3, new_ext3 = promote_healthy_primary(k1, [k2, k3], k2)
        self.assertEqual(new_p3, k1)
        self.assertEqual(new_ext3, (k2, k3))

        # Single key -> stays unchanged
        new_p4, new_ext4 = promote_healthy_primary(k1, [], k1)
        self.assertEqual(new_p4, k1)
        self.assertEqual(new_ext4, ())


class TestSettingsKeyFailover(unittest.TestCase):
    def test_promote_primary_updates_disabled_entry_and_persists(self) -> None:
        k1, k2, k3 = "AIzaDeadPrimary1234", "AIzaHealthyTwo1234", "AIzaHealthyTri1234"
        host = _DummySettingsHost(k1, [k2, k3])

        promoted = host._promote_primary_key_on_failure(k1, replacement_key=k2, reason="401")
        self.assertEqual(promoted, k2)
        self.assertEqual(host.entry_api.get(), k2)
        self.assertEqual(host.entry_api.cget("state"), "disabled")
        self.assertEqual(host.ocr_api_keys, [k3, k1])
        self.assertEqual(host.saved_snapshots[-1], (k2, [k3, k1]))
        self.assertIn("Key (3)", host.btn_manage_keys.cfg.get("text", ""))
        self.assertTrue(any("tự động đổi" in msg for msg in host.logs))

    def test_resolve_all_api_keys_promotes_when_primary_empty(self) -> None:
        k2, k3 = "AIzaBackupA1234567", "AIzaBackupB1234567"
        host = _DummySettingsHost("", [k2, k3])
        keys = host._resolve_all_api_keys()
        self.assertEqual(keys, (k2, k3))
        self.assertEqual(host.entry_api.get(), k2)
        self.assertEqual(host.ocr_api_keys, [k3])

    def test_refresh_models_async_falls_back_and_promotes_healthy_key(self) -> None:
        k1, k2 = "AIzaBadKey0000001", "AIzaGoodKey000002"
        host = _DummySettingsHost(k1, [k2])

        def _fake_fetch(key: str, api_mode: str = "Google AI Studio"):
            if key == k1:
                raise RuntimeError("401 API_KEY_INVALID")
            return [ModelOption("gemini-3.5-flash-lite", True)]

        with (
            patch("ObyG.ui.settings_panel.threading.Thread", _ImmediateThread),
            patch("ObyG.ui.settings_panel.fetch_available_models", side_effect=_fake_fetch),
        ):
            host.refresh_models_async(manual=True)

        self.assertEqual(host.entry_api.get(), k2)
        self.assertEqual(host.ocr_api_keys, [k1])
        self.assertIn("gemini-3.5-flash-lite", host.model_options)


class TestPreOcrHealthCheck(unittest.TestCase):
    def test_all_keys_fail_blocks_ocr_start(self) -> None:
        import threading as _threading

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "001.png"
            img.write_bytes(b"fake")
            host = _DummyPreOcrHost([img], "AIzaDead1", ["AIzaDead2"])
            done = _threading.Event()
            orig_after = host.after

            def _after(ms, fn):
                orig_after(ms, fn)
                if not host.is_running:
                    done.set()

            host.after = _after

            with (
                patch("ObyG.ui.ocr_workflow.probe_api_key", side_effect=RuntimeError("401 API_KEY_INVALID")),
                patch("ObyG.ui.ocr_workflow.messagebox.showerror") as mock_err,
                patch("ObyG.ui.ocr_workflow.OcrBatchRunner") as mock_runner,
            ):
                host.start_ocr_thread()
                self.assertTrue(done.wait(timeout=2.0))

            mock_err.assert_called_once()
            mock_runner.assert_not_called()
            self.assertEqual(host.reset_calls, 1)
            self.assertFalse(host.is_running)

    def test_partial_fail_swaps_dead_primary_and_runs_with_healthy_keys(self) -> None:
        import threading as _threading

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "001.png"
            img.write_bytes(b"fake")
            k1, k2, k3 = "AIzaDeadPrimary111", "AIzaGoodKey222222", "AIzaGoodKey333333"
            host = _DummyPreOcrHost([img], k1, [k2, k3])
            done = _threading.Event()
            orig_after = host.after

            def _probe(key: str, api_mode: str = "Google AI Studio") -> None:
                if key == k1:
                    raise RuntimeError("401 API_KEY_INVALID")

            captured = {}

            class _FakeRunner:
                def __init__(self, **kwargs) -> None:
                    captured.update(kwargs)

                def start(self) -> None:
                    captured["started"] = True
                    done.set()

            def _after(ms, fn):
                orig_after(ms, fn)

            host.after = _after

            with (
                patch("ObyG.ui.ocr_workflow.probe_api_key", side_effect=_probe),
                patch("ObyG.ui.ocr_workflow.OcrBatchRunner", _FakeRunner),
            ):
                host.start_ocr_thread()
                self.assertTrue(done.wait(timeout=2.0))

            self.assertTrue(captured.get("started"))
            self.assertEqual(captured["key_pool"].all_keys(), (k2, k3))
            self.assertEqual(host.entry_api.get(), k2)
            self.assertEqual(host.ocr_api_keys, [k3, k1])


class TestTranslationKeyPoolFailover(unittest.TestCase):
    def test_translate_chapter_switches_key_on_fatal_key_error_and_429(self) -> None:
        k1, k2, k3 = "AIzaTransBad1111", "AIzaTrans4292222", "AIzaTransGood333"
        pool = ApiKeyPool([k1, k2, k3])
        disabled_events: list[tuple[str, str, str | None]] = []
        calls: list[str] = []

        class _FakeClient:
            def __init__(self, key: str) -> None:
                self._key = key
                self.models = self

            def generate_content(self, **_kwargs):
                calls.append(self._key)
                if self._key == k1:
                    raise RuntimeError("401 API_KEY_INVALID")
                if self._key == k2:
                    raise RuntimeError("429 RESOURCE_EXHAUSTED retryDelay: 5s")
                payload = {"pages": [{"page_index": 0, "lines": ["Xin chào."]}]}
                return SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))

            def close(self) -> None:
                pass

        result = translate_chapter(
            client=None,
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            supports_thinking=True,
            ocr_results={0: [{"id": 1, "text": "こんにちは"}]},
            key_pool=pool,
            client_factory=_FakeClient,
            on_key_disabled=lambda fk, rsn, rep: disabled_events.append((fk, rsn, rep)),
        )

        self.assertEqual(result.translations, {0: ["Xin chào."]})
        self.assertEqual(calls, [k1, k2, k3])
        self.assertEqual(len(disabled_events), 1)
        self.assertEqual(disabled_events[0][0], k1)
        self.assertEqual(disabled_events[0][2], k2)

    def test_translate_chapter_returns_error_when_all_keys_exhausted(self) -> None:
        k1, k2 = "AIzaBadAll111111", "AIzaBadAll222222"
        pool = ApiKeyPool([k1, k2])

        class _BadClient:
            def __init__(self, _key: str) -> None:
                self.models = self

            def generate_content(self, **_kwargs):
                raise RuntimeError("403 PERMISSION_DENIED")

        result = translate_chapter(
            client=None,
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            supports_thinking=True,
            ocr_results={0: [{"id": 1, "text": "こんにちは"}]},
            key_pool=pool,
            client_factory=_BadClient,
        )

        self.assertFalse(result.translations)
        self.assertTrue(result.error_message)
        self.assertNotIn(k1, result.error_message)
        self.assertNotIn(k2, result.error_message)


if __name__ == "__main__":
    unittest.main()
