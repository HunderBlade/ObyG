"""Unit tests for Multi-Key OCR Pool, single-page batching, and Multi-Crop OCR (030-multi-key-ocr-pool)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ObyG.core.api_errors import (  # noqa: E402
    ApiErrorKind,
    BATCH_FATAL_KINDS,
    PER_KEY_FATAL_KINDS,
    redact_secrets,
)
from ObyG.core.batch_runner import OcrBatchRunner  # noqa: E402
from ObyG.core.config import (  # noqa: E402
    DEFAULT_THREADS,
    MAX_THREADS,
    THREAD_OPTIONS,
    AppConfig,
    RuntimeBatchConfig,
    build_ocr_key_pool,
    load_config,
    mask_api_key,
    normalize_num_threads,
    normalize_ocr_api_keys,
    save_config,
)
from ObyG.core.key_pool import AllKeysExhaustedError, ApiKeyPool  # noqa: E402
from ObyG.core.prompts import (  # noqa: E402
    MultiRegionCropEntry,
    build_multi_region_crop_prompt,
    parse_multi_region_response,
)
from ObyG.ui.ocr_workflow import OcrWorkflowMixin  # noqa: E402
from ObyG.ui.translation_workflow import TranslationWorkflowMixin  # noqa: E402


class TestConfigAndRedaction(unittest.TestCase):
    def test_threads_expanded_to_8_with_default_2(self) -> None:
        self.assertEqual(DEFAULT_THREADS, 2)
        self.assertEqual(MAX_THREADS, 8)
        self.assertEqual(THREAD_OPTIONS, tuple(str(n) for n in range(1, 9)))
        self.assertEqual(normalize_num_threads("6"), 6)
        self.assertEqual(normalize_num_threads("8"), 8)
        self.assertEqual(normalize_num_threads("99"), DEFAULT_THREADS)

    def test_normalize_and_build_ocr_key_pool_and_mask(self) -> None:
        raw = "  AIzaKeyPrimary  \n\n AIzaKeyTwo \n AIzaKeyTwo \n  AIzaKeyThree \n"
        extras = normalize_ocr_api_keys(raw, primary_key="AIzaKeyPrimary")
        self.assertEqual(extras, ("AIzaKeyTwo", "AIzaKeyThree"))
        self.assertEqual(
            build_ocr_key_pool("AIzaKeyPrimary", extras),
            ("AIzaKeyPrimary", "AIzaKeyTwo", "AIzaKeyThree"),
        )
        self.assertEqual(mask_api_key("AIzaSecret1234", index=2), "Key #2 (...1234)")
        self.assertEqual(mask_api_key("ab"), "Key (***)")

    def test_save_and_load_config_persists_ocr_api_keys_and_ignores_legacy_pages_per_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = AppConfig(
                api_key="AIzaPrimary",
                ocr_api_keys=("AIzaSecond", "AIzaThird"),
                num_threads=6,
            )
            self.assertTrue(save_config(cfg_path, cfg))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.api_key, "AIzaPrimary")
            self.assertEqual(loaded.ocr_api_keys, ("AIzaSecond", "AIzaThird"))
            self.assertEqual(loaded.num_threads, 6)

            # Legacy config with pages_per_request and without ocr_api_keys loads cleanly
            cfg_path.write_text(
                json.dumps({"api_key": "AIzaLegacyOnly", "pages_per_request": 3}),
                encoding="utf-8",
            )
            legacy = load_config(cfg_path)
            self.assertEqual(legacy.api_key, "AIzaLegacyOnly")
            self.assertEqual(legacy.ocr_api_keys, ())

    def test_redact_secrets_masks_all_keys(self) -> None:
        msg = "Error using key1=custom_secret_one and key2=custom_secret_two and AIza123456789012345678901"
        redacted = redact_secrets(msg, ("custom_secret_one", "custom_secret_two"))
        self.assertNotIn("custom_secret_one", redacted)
        self.assertNotIn("custom_secret_two", redacted)
        self.assertNotIn("AIza123456789012345678901", redacted)
        self.assertEqual(redacted.count("***"), 3)

    def test_error_kind_sets_distinguish_per_key_vs_batch_fatal(self) -> None:
        self.assertEqual(PER_KEY_FATAL_KINDS, frozenset({ApiErrorKind.KEY_INVALID, ApiErrorKind.QUOTA_DAILY}))
        self.assertEqual(BATCH_FATAL_KINDS, frozenset({ApiErrorKind.MODEL_NOT_FOUND, ApiErrorKind.BAD_REQUEST}))


class TestApiKeyPool(unittest.TestCase):
    def test_round_robin_and_per_key_rpm_multiplies_capacity(self) -> None:
        now = [100.0]
        pool = ApiKeyPool(
            ["key-1", "key-2", "key-3"],
            overrides={"gemini-3.5-flash-lite": 2},
            clock=lambda: now[0],
        )
        acquired: list[str] = []
        sleeps: list[float] = []

        def fake_wait(sec: float) -> bool:
            sleeps.append(sec)
            now[0] += sec
            return True

        # 3 keys * 2 RPM = 6 immediate acquires with 0 sleeps
        for _ in range(6):
            slot = pool.acquire("gemini-3.5-flash-lite", wait_fn=fake_wait)
            assert slot is not None
            acquired.append(slot.key)

        self.assertEqual(acquired, ["key-1", "key-2", "key-3", "key-1", "key-2", "key-3"])
        self.assertEqual(sleeps, [])

        # 7th acquire must wait for the 60s window to expire
        slot7 = pool.acquire("gemini-3.5-flash-lite", wait_fn=fake_wait)
        assert slot7 is not None
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], 60.0, places=2)

    def test_pause_key_only_blocks_that_key_and_disable_key_exhausts_gracefully(self) -> None:
        now = [10.0]
        pool = ApiKeyPool(["key-1", "key-2"], overrides={"gemini-3.5-flash-lite": 10}, clock=lambda: now[0])
        pool.pause_key("key-1", 30.0)

        # Next acquires route exclusively to healthy key-2 without waiting
        sleeps: list[float] = []
        s1 = pool.acquire("gemini-3.5-flash-lite", wait_fn=lambda sec: (sleeps.append(sec), True)[1])
        s2 = pool.acquire("gemini-3.5-flash-lite", wait_fn=lambda sec: (sleeps.append(sec), True)[1])
        assert s1 is not None and s2 is not None
        self.assertEqual([s1.key, s2.key], ["key-2", "key-2"])
        self.assertEqual(sleeps, [])

        # Disable key-2 -> key-1 is still enabled (just cooling down), then disable key-1 -> exhausted
        newly, rem = pool.disable_key("key-2", "401")
        self.assertTrue(newly)
        self.assertEqual(rem, 1)
        newly2, rem2 = pool.disable_key("key-1", "RPD")
        self.assertTrue(newly2)
        self.assertEqual(rem2, 0)
        with self.assertRaises(AllKeysExhaustedError):
            pool.acquire("gemini-3.5-flash-lite")

    def test_update_keys_preserves_healthy_and_resets_newly_added(self) -> None:
        now = [0.0]
        pool = ApiKeyPool(["key-1", "key-2"], clock=lambda: now[0])
        pool.disable_key("key-2", "429 RPD")
        self.assertEqual(pool.enabled_count(), 1)

        # Replacing key-2 with key-3 restores 2 enabled keys
        pool.update_keys(["key-1", "key-3"])
        self.assertEqual(pool.all_keys(), ("key-1", "key-3"))
        self.assertEqual(pool.enabled_count(), 2)


class TestBatchRunnerMultiKey(unittest.TestCase):
    def test_batch_runner_runs_single_page_and_fails_over_on_429_and_401(self) -> None:
        pages = [Path(f"p{i}.png") for i in range(4)]
        calls: list[tuple[str, str]] = []
        logs: list[str] = []

        def fake_ocr(path: Path, cfg: RuntimeBatchConfig):
            calls.append((path.name, cfg.api_key))
            if cfg.api_key == "AIzaKeyBad1111" and path.name == "p0.png":
                raise RuntimeError("401 API_KEY_INVALID AIzaKeyBad1111")
            if cfg.api_key == "AIzaKeyRate2222" and path.name == "p1.png":
                raise RuntimeError("429 RESOURCE_EXHAUSTED retry delay 20s")
            return [{"id": 1, "text": f"ok-{path.name}-{cfg.api_key[-4:]}"}]

        pool = ApiKeyPool(["AIzaKeyBad1111", "AIzaKeyRate2222", "AIzaKeyGood3333"])
        runner = OcrBatchRunner(
            image_files=pages,
            initial_config=RuntimeBatchConfig(
                api_key="AIzaKeyBad1111",
                ocr_api_keys=("AIzaKeyRate2222", "AIzaKeyGood3333"),
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
            ),
            ocr_page_fn=fake_ocr,
            on_log=logs.append,
            request_delay=0.0,
            sleep_slice=0.005,
            key_pool=pool,
        )
        runner.start()
        self.assertTrue(runner.wait(timeout=10.0))

        self.assertIsNone(runner._fatal_error)
        self.assertEqual(len(runner._results), 4)
        self.assertFalse(any(res.failed for res in runner._results.values()))
        # Key #1 disabled after p0, Key #2 paused after p1, Key #3 picked up seamlessly
        self.assertEqual(pool.enabled_count(), 2)
        # Ensure raw keys never leaked into logs
        joined_logs = "\n".join(logs)
        for secret in ("AIzaKeyBad1111", "AIzaKeyRate2222", "AIzaKeyGood3333"):
            self.assertNotIn(secret, joined_logs)

    def test_batch_runner_aborts_when_all_keys_disabled_or_shared_400(self) -> None:
        fatal_errors: list[Exception] = []
        pool = ApiKeyPool(["AIzaKeyOne1111", "AIzaKeyTwo2222"])
        runner = OcrBatchRunner(
            image_files=[Path("p0.png"), Path("p1.png")],
            initial_config=RuntimeBatchConfig(
                api_key="AIzaKeyOne1111",
                ocr_api_keys=("AIzaKeyTwo2222",),
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
            ),
            ocr_page_fn=lambda _p, _c: (_ for _ in ()).throw(RuntimeError("429 requests per day quota exceeded")),
            on_fatal_error=fatal_errors.append,
            request_delay=0.0,
            sleep_slice=0.005,
            key_pool=pool,
        )
        runner.start()
        self.assertTrue(runner.wait(timeout=10.0))
        self.assertEqual(len(fatal_errors), 1)
        self.assertEqual(pool.enabled_count(), 0)

        # Shared 400 BAD_REQUEST aborts immediately even with 2 healthy keys
        calls_400: list[str] = []
        fatal_400: list[Exception] = []
        runner_400 = OcrBatchRunner(
            image_files=[Path("p0.png")],
            initial_config=RuntimeBatchConfig(
                api_key="AIzaKeyOne1111",
                ocr_api_keys=("AIzaKeyTwo2222",),
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
            ),
            ocr_page_fn=lambda _p, c: (
                calls_400.append(c.api_key),
                (_ for _ in ()).throw(RuntimeError("400 INVALID_ARGUMENT")),
            )[1],
            on_fatal_error=fatal_400.append,
            request_delay=0.0,
            sleep_slice=0.005,
        )
        runner_400.start()
        self.assertTrue(runner_400.wait(timeout=10.0))
        self.assertEqual(len(fatal_400), 1)
        self.assertEqual(len(calls_400), 1)

    def test_resume_updates_key_pool_with_new_keys(self) -> None:
        pool = ApiKeyPool(["AIzaOldKey1111"])
        runner = OcrBatchRunner(
            image_files=[Path("p0.png")],
            initial_config=RuntimeBatchConfig(
                api_key="AIzaOldKey1111",
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
            ),
            ocr_page_fn=lambda _p, _c: [],
            key_pool=pool,
        )
        runner.pause()
        runner.resume(
            RuntimeBatchConfig(
                api_key="AIzaOldKey1111",
                ocr_api_keys=("AIzaNewKey2222",),
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=2,
            )
        )
        self.assertEqual(pool.all_keys(), ("AIzaOldKey1111", "AIzaNewKey2222"))


class TestMultiCropAndReocrPool(unittest.TestCase):
    def test_multi_region_crop_prompt_and_parser_preserved(self) -> None:
        self.assertIn("REGION 3", build_multi_region_crop_prompt("BASE", 3))
        raw_regions = json.dumps(
            [
                {"region_index": 1, "texts": ["台詞1"]},
                {"region_index": 3, "texts": ["[sfx] [SFX] ドン", ""]},
                {"region_index": 5, "texts": ["ignored"]},
            ],
            ensure_ascii=False,
        )
        regions = parse_multi_region_response(raw_regions, region_count=3)
        self.assertEqual(regions, {0: ["台詞1"], 2: ["[SFX] ドン"]})

    def test_multi_crop_and_reocr_fail_over_across_multiple_keys(self) -> None:
        class _Host(OcrWorkflowMixin):
            def __init__(self, img_path: Path) -> None:
                self.image_files = [img_path]
                self.current_img_index = 0
                self.is_edit_mode = True
                self.is_reocr_running = False
                self.reocr_model_override = None
                self.reocr_thinking_override = None
                self.model_options = {}
                self.ocr_results = {0: [{"id": 1, "text": "既存の行"}]}
                self.edit_rows = [{"id": 1, "entry": SimpleNamespace(get=lambda: "既存の行")}]
                self.preview_meta = {"orig_size": (1000, 1000)}
                self.entry_api = SimpleNamespace(get=lambda: "AIzaKeyOne1111")
                self.logs: list[str] = []

            def after(self, _ms: int, fn):
                fn()

            def log(self, msg: str) -> None:
                self.logs.append(msg)

            def _flush_typing_snapshot(self) -> None:
                return None

            def save_current_edit_text(self) -> None:
                return None

            def _validate_api_key(self, *_a) -> bool:
                return True

            def _build_runtime_config(self) -> RuntimeBatchConfig:
                return RuntimeBatchConfig(
                    api_key="AIzaKeyOne1111",
                    ocr_api_keys=("AIzaKeyTwo2222",),
                    model="gemini-3.5-flash-lite",
                    thinking_level="high",
                    num_threads=1,
                )

            def _set_reocr_busy(self, busy: bool) -> None:
                self.is_reocr_running = busy

            def _exit_crop_mode(self) -> None:
                return None

            def _get_live_edit_items(self):
                return list(self.ocr_results[0])

            def add_row_ui(self, _idx: int, item: dict) -> None:
                self.edit_rows.append({"id": item["id"], "entry": SimpleNamespace(get=lambda t=item["text"]: t)})

            def populate_edit_table(self, _idx: int, select_default: bool = True) -> None:
                return None

            def select_row(self, _idx: int, cursor_to_start: bool = True) -> None:
                return None

            def _record_structural_snapshot(self) -> None:
                return None

        class _ImmediateThread:
            def __init__(self, target=None, daemon=None) -> None:
                self._target = target

            def start(self) -> None:
                self._target()

        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "p.png"
            Image.new("RGB", (1000, 1000), (255, 255, 255)).save(img_path)

            host = _Host(img_path)
            keys_seen: list[str] = []

            def fake_call(_client, cfg, _contents, schema):
                keys_seen.append(cfg.api_key)
                if cfg.api_key == "AIzaKeyOne1111":
                    raise RuntimeError("401 API_KEY_INVALID AIzaKeyOne1111")
                self.assertEqual(schema, list[MultiRegionCropEntry])
                return json.dumps(
                    [
                        {"region_index": 1, "texts": ["補1"]},
                        {"region_index": 2, "texts": ["補2"]},
                    ],
                    ensure_ascii=False,
                )

            with (
                patch("ObyG.ui.ocr_workflow.create_genai_client", side_effect=lambda k, **_kw: SimpleNamespace(key=k, close=lambda: None)),
                patch("ObyG.ui.ocr_workflow._call_gemini", side_effect=fake_call),
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
            ):
                host._run_single_page_ocr_worker(
                    0,
                    crop_box=(100, 100, 200, 200),
                    crop_boxes=[(100, 100, 200, 200), (300, 300, 400, 400)],
                )

            self.assertEqual(keys_seen, ["AIzaKeyOne1111", "AIzaKeyTwo2222"])
            self.assertEqual([it["text"] for it in host.ocr_results[0]], ["既存の行", "補1", "補2"])
            self.assertNotIn("AIzaKeyOne1111", "\n".join(host.logs))


class TestTranslationUsesPrimaryKeyOnly(unittest.TestCase):
    def test_translate_config_uses_only_primary_key(self) -> None:
        class _Host(TranslationWorkflowMixin):
            def __init__(self) -> None:
                self.translate_model_override = None
                self.translate_thinking_override = None
                self.model_options = {}

            def _build_runtime_config(self) -> RuntimeBatchConfig:
                return RuntimeBatchConfig(
                    api_key="AIzaPrimaryOnly",
                    ocr_api_keys=("AIzaExtraOne", "AIzaExtraTwo"),
                    model="gemini-3.5-flash-lite",
                    thinking_level="high",
                    num_threads=4,
                )

        api_key, *_rest = _Host()._resolve_translate_config()
        self.assertEqual(api_key, "AIzaPrimaryOnly")


if __name__ == "__main__":
    unittest.main()
