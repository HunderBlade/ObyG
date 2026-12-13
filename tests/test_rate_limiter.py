import threading
import unittest

from ObyG.infra.key_pool import ApiKeyPool
from ObyG.infra.rate_limiter import RateLimiter, default_rpm_for_model, resolve_effective_rpm
from ObyG.workspace.config import API_PROVIDER_AI_STUDIO, API_PROVIDER_VERTEX_EXPRESS


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.now += seconds
        return True


class TestRateLimiter(unittest.TestCase):
    def test_defaults_and_unknown_model(self) -> None:
        self.assertEqual(default_rpm_for_model("gemini-3.5-flash-lite"), 15)
        self.assertEqual(default_rpm_for_model("gemini-3.8-flash"), 8)
        self.assertEqual(default_rpm_for_model("gemini-hydrogen"), 8)
        self.assertIsNone(default_rpm_for_model("gemini-9-ultra"))
        self.assertIsNone(default_rpm_for_model("gemini-3.5-flash-lite", API_PROVIDER_VERTEX_EXPRESS))
        self.assertIsNone(default_rpm_for_model("gemini-3.8-flash", API_PROVIDER_VERTEX_EXPRESS))

    def test_resolve_effective_rpm_precedence_and_zero_unlimited(self) -> None:
        overrides = {"*": 20, "gemini-3.5-flash-lite": 0, "gemini-2.5-pro": 30}
        self.assertIsNone(resolve_effective_rpm("gemini-3.5-flash-lite", overrides, API_PROVIDER_AI_STUDIO))
        self.assertEqual(resolve_effective_rpm("gemini-2.5-pro", overrides, API_PROVIDER_AI_STUDIO), 30)
        self.assertEqual(resolve_effective_rpm("gemini-3.8-flash", overrides, API_PROVIDER_AI_STUDIO), 20)
        self.assertIsNone(resolve_effective_rpm("gemini-3.8-flash", {"*": 0}, API_PROVIDER_AI_STUDIO))
        self.assertIsNone(resolve_effective_rpm("gemini-3.5-flash-lite", None, API_PROVIDER_VERTEX_EXPRESS))

    def test_vertex_mode_unlimited_unless_overridden(self) -> None:
        clock = FakeClock()
        limiter = RateLimiter(api_mode=API_PROVIDER_VERTEX_EXPRESS, clock=clock)
        self.assertIsNone(limiter.rpm_for("gemini-3.5-flash-lite"))
        for _ in range(50):
            self.assertTrue(limiter.acquire("gemini-3.5-flash-lite", clock.wait))
        self.assertEqual(clock.now, 0.0)

        limiter.set_overrides({"*": 5})
        self.assertEqual(limiter.rpm_for("gemini-3.5-flash-lite"), 5)
        limiter.set_api_mode(API_PROVIDER_AI_STUDIO)
        limiter.set_overrides({})
        self.assertEqual(limiter.rpm_for("gemini-3.5-flash-lite"), 15)

    def test_no_window_exceeds_rpm(self) -> None:
        clock = FakeClock()
        limiter = RateLimiter({"m": 5}, clock=clock)
        stamps = []
        for _ in range(40):
            self.assertTrue(limiter.acquire("m", clock.wait))
            stamps.append(clock.now)
        for t in stamps:
            in_window = [s for s in stamps if t <= s < t + 60.0]
            self.assertLessEqual(len(in_window), 5)

    def test_unknown_model_is_not_limited(self) -> None:
        clock = FakeClock()
        limiter = RateLimiter(clock=clock)
        for _ in range(100):
            self.assertTrue(limiter.acquire("gemini-9-ultra", clock.wait))
        self.assertEqual(clock.now, 0.0)

    def test_pause_all_blocks_and_reports_first_episode_only(self) -> None:
        clock = FakeClock()
        limiter = RateLimiter({"m": 100}, clock=clock)
        self.assertTrue(limiter.pause_all(30))
        self.assertFalse(limiter.pause_all(10))
        self.assertTrue(limiter.acquire("m", clock.wait))
        self.assertGreaterEqual(clock.now, 30.0)
        self.assertTrue(limiter.pause_all(5))

    def test_abort_from_wait_fn(self) -> None:
        clock = FakeClock()
        limiter = RateLimiter({"m": 1}, clock=clock)
        self.assertTrue(limiter.acquire("m", clock.wait))
        self.assertFalse(limiter.acquire("m", lambda _s: False))

    def test_invalid_override_values_ignored_and_zero_disables_limit(self) -> None:
        limiter = RateLimiter({"gemini-3.5-flash-lite": 0, "n": -3, "o": "x"})  # type: ignore[dict-item]
        self.assertIsNone(limiter.rpm_for("gemini-3.5-flash-lite"))
        self.assertIsNone(limiter.rpm_for("n"))

    def test_thread_safety_total_slots(self) -> None:
        limiter = RateLimiter({"m": 10})
        got = []

        def run() -> None:
            if limiter.acquire("m", lambda _s: False):
                got.append(1)

        threads = [threading.Thread(target=run) for _ in range(25)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(got), 10)


class TestApiKeyPoolRateLimits(unittest.TestCase):
    def test_vertex_mode_unlimited_and_no_unbounded_window(self) -> None:
        clock = FakeClock()
        pool = ApiKeyPool(["AIzaKey1"], api_mode=API_PROVIDER_VERTEX_EXPRESS, clock=clock)
        self.assertIsNone(pool.rpm_for("gemini-3.5-flash-lite"))
        for _ in range(50):
            slot = pool.acquire("gemini-3.5-flash-lite", clock.wait)
            self.assertIsNotNone(slot)
        self.assertEqual(clock.now, 0.0)
        self.assertEqual(len(slot.window), 0)  # type: ignore[union-attr]
        snap = pool.get_status_snapshot("gemini-3.5-flash-lite")
        self.assertEqual(snap[0]["state"], "healthy")

    def test_overrides_zero_and_wildcard_precedence(self) -> None:
        clock = FakeClock()
        pool = ApiKeyPool(
            ["AIzaKey1"],
            overrides={"*": 20, "gemini-3.5-flash-lite": 0},
            api_mode=API_PROVIDER_AI_STUDIO,
            clock=clock,
        )
        self.assertIsNone(pool.rpm_for("gemini-3.5-flash-lite"))
        self.assertEqual(pool.rpm_for("gemini-3.8-flash"), 20)
        for _ in range(30):
            self.assertIsNotNone(pool.acquire("gemini-3.5-flash-lite", clock.wait))
        self.assertEqual(clock.now, 0.0)

        pool.set_overrides({"*": 0})
        self.assertIsNone(pool.rpm_for("gemini-3.8-flash"))

    def test_set_api_mode_switches_effective_rpm(self) -> None:
        pool = ApiKeyPool(["AIzaKey1"], api_mode=API_PROVIDER_AI_STUDIO)
        self.assertEqual(pool.rpm_for("gemini-3.5-flash-lite"), 15)
        pool.set_api_mode(API_PROVIDER_VERTEX_EXPRESS)
        self.assertIsNone(pool.rpm_for("gemini-3.5-flash-lite"))
        snap = pool.get_status_snapshot("gemini-3.5-flash-lite")
        self.assertEqual(snap[0]["state"], "healthy")


class TestServiceRateLimitWiring(unittest.TestCase):
    def test_ocr_service_wires_overrides_api_mode_and_request_delay(self) -> None:
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from PIL import Image
        from ObyG.server.state import ServerAppState
        from ObyG.workspace.config import API_PROVIDER_VERTEX_EXPRESS

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / "001.png"
            Image.new("RGB", (64, 64), (0, 0, 0)).save(img)
            state = ServerAppState(config_file=root / "config.json", checkpoints_dir=root / "cp")
            state.update_config(
                {
                    "api_key": "AIzaTestKey123",
                    "api_mode": API_PROVIDER_VERTEX_EXPRESS,
                    "rpm_overrides": {"*": 0},
                    "request_delay_sec": 0.25,
                }
            )
            state.load_paths([str(img)])

            captured: dict = {}

            class _FakeRunner:
                def __init__(self, *args, **kwargs) -> None:
                    captured["request_delay"] = kwargs.get("request_delay")
                    captured["key_pool"] = kwargs.get("key_pool")

                def start(self) -> None:
                    pass

                def resume(self, cfg) -> None:
                    captured["resumed_cfg"] = cfg

            with patch("ObyG.server.ocr_service.OcrBatchRunner", _FakeRunner):
                state.start_batch_ocr()

            pool = captured["key_pool"]
            self.assertEqual(captured["request_delay"], 0.25)
            self.assertIsNone(pool.rpm_for("gemini-3.5-flash-lite"))

            state._workspace.pause_ocr()
            state.update_config({"api_mode": API_PROVIDER_AI_STUDIO, "rpm_overrides": {"*": 9}})
            state.resume_ocr()
            self.assertEqual(pool.rpm_for("gemini-3.5-flash-lite"), 9)

    def test_translation_service_wires_overrides_and_api_mode(self) -> None:
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from ObyG.server.state import ServerAppState
        from ObyG.workspace.config import API_PROVIDER_VERTEX_EXPRESS

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = ServerAppState(config_file=root / "config.json", checkpoints_dir=root / "cp")
            state.update_config(
                {
                    "api_key": "AIzaTestKey123",
                    "api_mode": API_PROVIDER_VERTEX_EXPRESS,
                    "rpm_overrides": {"gemini-2.5-pro": 42},
                }
            )
            state.ocr_results[0] = [{"id": 1, "text": "こんにちは", "vi_text": "xin chào", "box_2d": [0, 0, 10, 10]}]
            state._workspace.on_files_loaded(True)
            state._workspace.enter_edit()

            captured_pools: list = []

            class _SpyThread:
                def __init__(self, target=None, daemon=None) -> None:
                    self._target = target

                def start(self) -> None:
                    pass

            with patch("ObyG.server.translation_service.threading.Thread", _SpyThread):
                state.start_translation(scope="chapter")
                captured_pools.append(state._active_key_pool)

            pool = captured_pools[0]
            self.assertIsNotNone(pool)
            self.assertIsNone(pool.rpm_for("gemini-3.5-flash-lite"))
            self.assertEqual(pool.rpm_for("gemini-2.5-pro"), 42)

            with patch("ObyG.server.translation_service.translate_chapter") as mock_tr, patch(
                "ObyG.server.translation_service.create_genai_client", return_value=object()
            ):
                mock_tr.return_value = type(
                    "R", (), {"translations": {0: ["xin chào"]}, "failed_pages": set()}
                )()
                state._translation.maybe_translate_region_items(
                    0, [{"id": 2, "text": "テスト", "box_2d": [0, 0, 10, 10]}]
                )
                region_pool = mock_tr.call_args.kwargs["key_pool"]
                self.assertIsNone(region_pool.rpm_for("gemini-3.5-flash-lite"))
                self.assertEqual(region_pool.rpm_for("gemini-2.5-pro"), 42)

    def test_batch_runner_fallback_pool_and_resume_syncs_api_mode(self) -> None:
        from pathlib import Path
        import tempfile
        from ObyG.ocr.batch_runner import OcrBatchRunner
        from ObyG.workspace.config import API_PROVIDER_VERTEX_EXPRESS, RuntimeBatchConfig

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "001.png"
            p.write_bytes(b"1")
            runner = OcrBatchRunner(
                image_files=[p],
                initial_config=RuntimeBatchConfig(
                    api_key="AIzaOne123",
                    ocr_api_keys=("AIzaOne123", "AIzaTwo123"),
                    model="gemini-3.5-flash-lite",
                    thinking_level="high",
                    num_threads=1,
                    api_mode=API_PROVIDER_VERTEX_EXPRESS,
                ),
                ocr_page_fn=lambda _p, _c: [],
            )
            self.assertIsNotNone(runner._key_pool)
            self.assertIsNone(runner._key_pool.rpm_for("gemini-3.5-flash-lite"))
            runner.resume(
                RuntimeBatchConfig(
                    api_key="AIzaOne123",
                    ocr_api_keys=("AIzaOne123", "AIzaTwo123"),
                    model="gemini-3.5-flash-lite",
                    thinking_level="high",
                    num_threads=1,
                    api_mode=API_PROVIDER_AI_STUDIO,
                )
            )
            self.assertEqual(runner._key_pool.rpm_for("gemini-3.5-flash-lite"), 15)


if __name__ == "__main__":
    unittest.main()
