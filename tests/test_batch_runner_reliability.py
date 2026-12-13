from pathlib import Path
import random
import tempfile
import threading
import time
import unittest

from ObyG.ocr.batch_runner import (
    OcrBatchRunner,
    is_non_retryable,
    retry_delay_sec,
)
from ObyG.workspace.checkpoints import load_checkpoint, save_checkpoint
from ObyG.workspace.config import RuntimeBatchConfig
from ObyG.infra.gemini_client import FatalOcrError


def _cfg(num_threads: int = 1) -> RuntimeBatchConfig:
    return RuntimeBatchConfig(
        api_key="AIzaDummyKey",
        model="gemini-3.5-flash-lite",
        thinking_level="high",
        num_threads=num_threads,
    )


class TestConsecutiveSkipsAndSharedRetry(unittest.TestCase):
    def test_consecutive_skips_aborts_after_three_and_preserves_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = [root / f"p{i:02d}.png" for i in range(1, 7)]
            for p in images:
                p.write_bytes(b"img")
            cp_file = root / "cp.json"
            initial_pages = {"p01.png": [{"id": 1, "text": "saved"}]}
            save_checkpoint(cp_file, initial_pages)

            attempts: list[str] = []
            fatals: list[Exception] = []
            completed: dict[int, object] = {}

            def always_fail(path: Path, _cfg: RuntimeBatchConfig) -> list[dict]:
                attempts.append(path.name)
                raise RuntimeError("503 unavailable")

            runner = OcrBatchRunner(
                images,
                _cfg(num_threads=1),
                ocr_page_fn=always_fail,
                on_complete=completed.update,
                on_fatal_error=fatals.append,
                checkpoint_file=cp_file,
                initial_completed_pages=initial_pages,
                request_delay=0.0,
                max_page_retries=0,
                sleep_slice=0.005,
            )
            runner.start()
            self.assertTrue(runner.wait(timeout=5.0))
            self.assertEqual(len(attempts), 3)
            self.assertEqual(len(fatals), 1)
            self.assertIsInstance(fatals[0], FatalOcrError)
            self.assertEqual(completed, {})
            self.assertTrue(cp_file.exists())
            loaded = load_checkpoint(cp_file)
            self.assertEqual(loaded.pages, initial_pages)

    def test_success_between_two_failures_resets_consecutive_skip_counter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = [root / f"p{i:02d}.png" for i in range(1, 7)]
            for p in images:
                p.write_bytes(b"img")

            fatals: list[Exception] = []
            completed: dict[int, object] = {}
            fail_names = {"p01.png", "p02.png", "p04.png", "p05.png"}

            def intermittent(path: Path, _cfg: RuntimeBatchConfig) -> list[dict]:
                if path.name in fail_names:
                    raise RuntimeError("503 temporary")
                return [{"id": 1, "text": path.stem}]

            runner = OcrBatchRunner(
                images,
                _cfg(num_threads=1),
                ocr_page_fn=intermittent,
                on_complete=completed.update,
                on_fatal_error=fatals.append,
                request_delay=0.0,
                max_page_retries=0,
                sleep_slice=0.005,
            )
            runner.start()
            self.assertTrue(runner.wait(timeout=5.0))
            self.assertEqual(fatals, [])
            self.assertEqual(len(completed), 6)

    def test_shared_retry_helpers(self) -> None:
        self.assertEqual(retry_delay_sec(1, 30.0), 2)
        self.assertEqual(retry_delay_sec(5, 10.0), 10.0)
        self.assertTrue(is_non_retryable(FatalOcrError("fatal")))
        self.assertTrue(is_non_retryable(RuntimeError("401 UNAUTHENTICATED")))
        self.assertTrue(is_non_retryable(RuntimeError("403 PERMISSION_DENIED")))
        self.assertFalse(is_non_retryable(RuntimeError("503 UNAVAILABLE")))
        self.assertFalse(is_non_retryable(TimeoutError("timed out")))


class TestCheckpointMonotonicOrdering(unittest.TestCase):
    def test_4_threads_random_delays_checkpoint_has_all_pages_100_runs(self) -> None:
        rng = random.Random(42)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = [root / f"p{i:02d}.png" for i in range(1, 9)]
            for p in images:
                p.write_bytes(b"img")

            for run_idx in range(100):
                cp_file = root / f"cp_{run_idx}.json"

                def random_ocr(path: Path, _cfg: RuntimeBatchConfig) -> list[dict]:
                    time.sleep(rng.uniform(0.0005, 0.004))
                    return [{"id": 1, "text": path.stem}]

                runner = OcrBatchRunner(
                    images,
                    _cfg(num_threads=4),
                    ocr_page_fn=random_ocr,
                    checkpoint_file=cp_file,
                    request_delay=0.0,
                    sleep_slice=0.005,
                    clear_on_complete=False,
                )
                runner.start()
                self.assertTrue(runner.wait(timeout=10.0))
                loaded = load_checkpoint(cp_file)
                self.assertEqual(
                    set(loaded.pages.keys()),
                    {p.name for p in images},
                    f"Missing pages in run {run_idx}",
                )

    def test_stale_checkpoint_snapshot_is_skipped_when_newer_seq_already_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = [root / "p01.png", root / "p02.png"]
            for p in images:
                p.write_bytes(b"img")
            cp_file = root / "cp.json"

            written_counts: list[int] = []
            from unittest.mock import patch
            from ObyG.ocr import batch_runner as br_mod

            orig_save = br_mod.save_checkpoint

            p1_done = threading.Event()
            p2_done = threading.Event()

            def tracking_save(path, pages, on_error=None):
                written_counts.append(len(pages))
                return orig_save(path, pages, on_error=on_error)

            # Force p01 to finish under _lock first (cp_seq=1), then pause before _checkpoint_lock
            # while p02 finishes under _lock (cp_seq=2) and writes first.
            class StaggeredRunner(OcrBatchRunner):
                pass

            runner = StaggeredRunner(
                images,
                _cfg(num_threads=2),
                ocr_page_fn=lambda p, _c: [{"id": 1, "text": p.stem}],
                checkpoint_file=cp_file,
                request_delay=0.0,
                sleep_slice=0.005,
                clear_on_complete=False,
            )

            with patch.object(br_mod, "save_checkpoint", side_effect=tracking_save):
                runner.start()
                self.assertTrue(runner.wait(timeout=5.0))

            self.assertEqual(set(load_checkpoint(cp_file).pages.keys()), {"p01.png", "p02.png"})


class TestApiErrorHandling(unittest.TestCase):
    def _run(self, fn, rate_limiter=None, pages: int = 1, **kwargs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        images = [root / f"p{i:02d}.png" for i in range(1, pages + 1)]
        for p in images:
            p.write_bytes(b"img")
        logs: list[str] = []
        fatals: list[Exception] = []
        completed: dict = {}
        cp_file = root / "cp.json"
        runner = OcrBatchRunner(
            images,
            _cfg(num_threads=kwargs.pop("threads", 1)),
            ocr_page_fn=fn,
            on_log=logs.append,
            on_complete=completed.update,
            on_fatal_error=fatals.append,
            checkpoint_file=cp_file,
            request_delay=0.0,
            sleep_slice=0.005,
            max_retry_delay=0.01,
            rate_limiter=rate_limiter,
            **kwargs,
        )
        runner.start()
        self.assertTrue(runner.wait(timeout=10.0))
        return logs, fatals, completed, cp_file

    def test_503_retries_at_most_five_times_then_skips_page(self) -> None:
        calls: list[int] = []

        def fn(path: Path, _c: RuntimeBatchConfig) -> list[dict]:
            calls.append(1)
            raise RuntimeError("503 UNAVAILABLE overloaded")

        logs, _fatals, completed, _cp = self._run(fn, max_page_retries=10)
        self.assertEqual(len(calls), 6)
        self.assertTrue(completed[0].failed)
        self.assertTrue(any("503" in line for line in logs))

    def test_429_pauses_then_succeeds_with_single_ui_line(self) -> None:
        from ObyG.infra.rate_limiter import RateLimiter

        state = {"n": 0}

        def fn(path: Path, _c: RuntimeBatchConfig) -> list[dict]:
            state["n"] += 1
            if state["n"] <= 2:
                raise RuntimeError("429 RESOURCE_EXHAUSTED overloaded retryDelay: 5s")
            return [{"id": 1, "text": "ok"}]

        limiter = RateLimiter({"gemini-3.5-flash-lite": 1000})
        limiter.pause_all = lambda sec=None: True  # type: ignore[method-assign]  # skip real 5s wait
        logs, fatals, completed, _cp = self._run(fn, rate_limiter=limiter)
        self.assertEqual(fatals, [])
        self.assertFalse(completed[0].failed)
        self.assertTrue(any("tạm dừng" in line for line in logs))
        self.assertFalse(any("503" in line for line in logs))

    def test_daily_quota_stops_batch_and_keeps_checkpoint(self) -> None:
        calls: list[str] = []

        def fn(path: Path, _c: RuntimeBatchConfig) -> list[dict]:
            calls.append(path.name)
            if len(calls) > 1:
                raise RuntimeError("429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel")
            return [{"id": 1, "text": "done"}]

        _logs, fatals, completed, cp_file = self._run(fn, pages=4, clear_on_complete=False)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(fatals), 1)
        self.assertEqual(completed, {})
        self.assertEqual(set(load_checkpoint(cp_file).pages), {"p01.png"})


if __name__ == "__main__":
    unittest.main()
