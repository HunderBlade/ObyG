import threading
import unittest

from ObyG.infra.rate_limiter import RateLimiter, default_rpm_for_model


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
        self.assertEqual(default_rpm_for_model("gemini-3.5-flash-lite"), 12)
        self.assertEqual(default_rpm_for_model("gemini-3.8-flash"), 4)
        self.assertIsNone(default_rpm_for_model("gemini-9-ultra"))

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

    def test_invalid_override_values_ignored(self) -> None:
        limiter = RateLimiter({"m": 0, "n": -3, "o": "x"})  # type: ignore[dict-item]
        self.assertIsNone(limiter.rpm_for("m"))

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


if __name__ == "__main__":
    unittest.main()
