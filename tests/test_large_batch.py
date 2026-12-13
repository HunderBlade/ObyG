import json
from pathlib import Path
import tempfile
import time
import unittest

from ObyG.ocr.batch_runner import (
    OcrBatchRunner,
    ProgressSnapshot,
    estimate_remaining_seconds,
    format_progress_status,
)
from ObyG.workspace.checkpoints import (
    BatchCheckpoint,
    build_checkpoint_path,
    clear_checkpoint,
    load_checkpoint,
    save_checkpoint,
)
from ObyG.workspace.config import (
    MAX_LOG_LINES,
    MAX_RECOMMENDED_BATCH_SIZE,
    MAX_THREADS,
    MIN_THREADS,
    THREAD_OPTIONS,
    RuntimeBatchConfig,
)
from ObyG.infra.gemini_client import FatalOcrError
from ObyG.infra.image_utils import build_page_checkpoint_keys, collect_image_files

_TEST_CP_FILE = "test_checkpoint.json"


class TestCheckpointPersistence(unittest.TestCase):
    """T002: Atomic checkpoint load/save/clear and error reporting."""

    def test_constants_match_contract(self) -> None:
        self.assertEqual(MAX_RECOMMENDED_BATCH_SIZE, 200)
        self.assertEqual(MAX_LOG_LINES, 500)
        self.assertEqual(THREAD_OPTIONS, tuple(str(n) for n in range(MIN_THREADS, MAX_THREADS + 1)))

    def test_save_load_and_clear_checkpoint_without_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp_path = Path(tmp) / _TEST_CP_FILE
            errors: list[str] = []
            pages = {
                "page_001.png": [{"id": 1, "text": "hello"}],
                "page_002.png": [{"id": 1, "text": "world"}],
            }
            self.assertTrue(save_checkpoint(cp_path, pages, on_error=errors.append))
            self.assertEqual(errors, [])

            raw_text = cp_path.read_text(encoding="utf-8")
            self.assertNotIn("api_key", raw_text)

            loaded = load_checkpoint(cp_path, on_error=errors.append)
            self.assertEqual(loaded, BatchCheckpoint(version=1, pages=pages))
            self.assertEqual(errors, [])

            self.assertTrue(clear_checkpoint(cp_path, on_error=errors.append))
            self.assertFalse(cp_path.exists())
            self.assertEqual(errors, [])

    def test_corrupted_or_invalid_version_checkpoint_reports_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp_path = Path(tmp) / _TEST_CP_FILE
            cp_path.write_text("{bad json", encoding="utf-8")

            errors: list[str] = []
            loaded = load_checkpoint(cp_path, on_error=errors.append)
            self.assertEqual(loaded, BatchCheckpoint(version=1, pages={}))
            self.assertEqual(len(errors), 1)

            cp_path.write_text(json.dumps({"version": 99, "pages": {}}), encoding="utf-8")
            errors.clear()
            loaded_v = load_checkpoint(cp_path, on_error=errors.append)
            self.assertEqual(loaded_v, BatchCheckpoint(version=1, pages={}))
            self.assertEqual(len(errors), 1)


class TestLargeBatchExecution(unittest.TestCase):
    """T004, T006, T009: Batch sizes <= 200, checkpoint resume, and error preservation."""

    def _make_images(self, root: Path, count: int) -> list[Path]:
        paths: list[Path] = []
        for idx in range(1, count + 1):
            p = root / f"page_{idx:03d}.png"
            p.write_bytes(b"img")
            paths.append(p)
        return paths

    def test_batches_up_to_200_images_complete_in_order_and_clean_checkpoint(self) -> None:
        """T004: Multiple batch sizes <= 200 (1, 50, 200) complete 1..N in order."""
        for count in (1, 50, 200):
            with self.subTest(count=count):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    images = self._make_images(root, count)
                    out_file = root / "chapter_ocr.txt"
                    cp_file = root / _TEST_CP_FILE

                    def fast_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                        if count <= 50 and path.name.endswith("1.png"):
                            time.sleep(0.005)
                        return [{"id": 1, "text": f"ocr-{path.stem}"}]

                    completed: dict[int, object] = {}
                    runner = OcrBatchRunner(
                        images,
                        RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=2),
                        ocr_page_fn=fast_ocr,
                        on_complete=completed.update,
                        checkpoint_file=cp_file,
                        request_delay=0.0,
                        sleep_slice=0.005,
                    )
                    runner.start()
                    self.assertTrue(runner.wait(timeout=15.0))
                    self.assertEqual(len(completed), count)
                    self.assertFalse(cp_file.exists())

                    self.assertEqual(
                        [completed[i].items for i in range(count)],
                        [[{"id": 1, "text": f"ocr-{img.stem}"}] for img in images],
                    )

    def test_checkpoint_resume_at_midpoint_and_100pct_completed_edge_case(self) -> None:
        """T006 & C1: Resuming mid-batch skips completed pages and matches uninterrupted output."""
        for total, done_count in ((120, 50), (200, 100)):
            with self.subTest(total=total, done=done_count):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    images = self._make_images(root, total)
                    out_full = root / "full.txt"
                    out_resumed = root / "resumed.txt"
                    cp_file = root / _TEST_CP_FILE

                    def det_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                        return [{"id": 1, "text": f"text-{path.stem}"}]

                    done_full: dict[int, object] = {}
                    r_full = OcrBatchRunner(
                        images,
                        RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=2),
                        ocr_page_fn=det_ocr,
                        on_complete=done_full.update,
                        request_delay=0.0,
                        sleep_slice=0.005,
                    )
                    r_full.start()
                    self.assertTrue(r_full.wait(timeout=15.0))

                    # Pre-populate checkpoint with first done_count pages
                    initial_pages = {
                        images[i].name: [{"id": 1, "text": f"text-{images[i].stem}"}]
                        for i in range(done_count)
                    }
                    save_checkpoint(cp_file, initial_pages)

                    executed_pages: list[str] = []

                    def resume_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                        executed_pages.append(path.name)
                        return [{"id": 1, "text": f"text-{path.stem}"}]

                    done_res: dict[int, object] = {}
                    r_res = OcrBatchRunner(
                        images,
                        RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=2),
                        ocr_page_fn=resume_ocr,
                        on_complete=done_res.update,
                        checkpoint_file=cp_file,
                        initial_completed_pages=initial_pages,
                        request_delay=0.0,
                        sleep_slice=0.005,
                    )
                    r_res.start()
                    self.assertTrue(r_res.wait(timeout=15.0))

                    self.assertEqual(len(executed_pages), total - done_count)
                    self.assertEqual(len(set(executed_pages)), total - done_count)
                    self.assertFalse(cp_file.exists())
                    self.assertEqual(
                        [done_res[i].items for i in sorted(done_res)],
                        [done_full[i].items for i in sorted(done_full)],
                    )

        # Edge case C1: 100% already completed in checkpoint
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = self._make_images(root, 5)
            out_file = root / "done.txt"
            cp_file = root / _TEST_CP_FILE
            initial_pages = {img.name: [{"id": 1, "text": f"cached-{img.stem}"}] for img in images}
            save_checkpoint(cp_file, initial_pages)

            called: list[str] = []
            done_results: dict[int, object] = {}

            def never_called(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                called.append(path.name)
                return []

            r_done = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=2),
                ocr_page_fn=never_called,
                on_complete=done_results.update,
                checkpoint_file=cp_file,
                initial_completed_pages=initial_pages,
                request_delay=0.0,
                sleep_slice=0.005,
            )
            r_done.start()
            self.assertTrue(r_done.wait(timeout=5.0))
            self.assertEqual(called, [])
            self.assertEqual(len(done_results), 5)
            self.assertFalse(cp_file.exists())

    def test_fatal_error_preserves_completed_checkpoint_without_secret(self) -> None:
        """T009: FatalOcrError keeps already-completed pages in checkpoint and omits api_key."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = self._make_images(root, 6)
            out_file = root / "chapter_ocr.txt"
            cp_file = root / _TEST_CP_FILE

            def fail_later(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                if path.name in ("page_004.png", "page_005.png", "page_006.png"):
                    raise FatalOcrError(f"fatal using {cfg.api_key}")
                return [{"id": 1, "text": f"ok-{path.stem}"}]

            runner = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="super-secret-key", model="m", thinking_level="high", num_threads=1),
                ocr_page_fn=fail_later,
                checkpoint_file=cp_file,
                request_delay=0.0,
                sleep_slice=0.005,
            )
            runner.start()
            self.assertTrue(runner.wait(timeout=5.0))
            self.assertTrue(cp_file.exists())
            raw = cp_file.read_text(encoding="utf-8")
            self.assertNotIn("super-secret-key", raw)
            loaded = load_checkpoint(cp_file)
            self.assertIn("page_001.png", loaded.pages)
            self.assertIn("page_003.png", loaded.pages)


class TestEtaAndLogLimits(unittest.TestCase):
    """T012: Session-based ETA, ProgressSnapshot callback, and log line trimming."""

    def test_estimate_and_format_progress_status(self) -> None:
        self.assertIsNone(estimate_remaining_seconds(0, 100, 5.0))
        eta = estimate_remaining_seconds(completed_in_session=50, remaining_pages=150, elapsed_sec=25.0)
        self.assertAlmostEqual(eta, 75.0)

        status_none = format_progress_status(100, 200, 2, None)
        self.assertIn("100/200", status_none)
        self.assertIn("50%", status_none)
        self.assertIn("ETA: --", status_none)

        status_eta = format_progress_status(100, 200, 2, 75.0)
        self.assertIn("01m15s", status_eta)

    def test_runner_emits_progress_snapshot_while_keeping_3_arg_on_progress(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = [root / "p1.png", root / "p2.png"]
            for p in images:
                p.write_bytes(b"img")
            three_arg_calls: list[tuple[int, int, int]] = []
            snapshots: list[ProgressSnapshot] = []

            runner = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=2),
                ocr_page_fn=lambda p, _c: [{"id": 1, "text": p.stem}],
                on_progress=lambda d, t, a: three_arg_calls.append((d, t, a)),
                on_progress_snapshot=snapshots.append,
                request_delay=0.0,
                sleep_slice=0.005,
            )
            runner.start()
            self.assertTrue(runner.wait(timeout=5.0))
            self.assertEqual(len(three_arg_calls), 2)
            self.assertEqual(len(snapshots), 2)
            self.assertEqual(snapshots[-1].completed_total, 2)
            self.assertEqual(snapshots[-1].total, 2)
            self.assertEqual(snapshots[-1].completed_in_session, 2)
            self.assertIsNotNone(snapshots[-1].eta_sec)

    def test_pause_duration_is_excluded_from_elapsed_and_eta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = [root / f"p{i}.png" for i in range(1, 4)]
            for p in images:
                p.write_bytes(b"img")

            snapshots: list[ProgressSnapshot] = []
            first_done = __import__("threading").Event()

            def fast_ocr(path: Path, _cfg: RuntimeBatchConfig) -> list[dict]:
                time.sleep(0.02)
                if path.name == "p1.png":
                    first_done.set()
                return [{"id": 1, "text": path.stem}]

            cfg = RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=1)
            runner = OcrBatchRunner(
                images,
                cfg,
                ocr_page_fn=fast_ocr,
                on_progress_snapshot=snapshots.append,
                request_delay=0.0,
                sleep_slice=0.005,
            )
            runner.start()
            self.assertTrue(first_done.wait(timeout=3.0))
            runner.pause()
            time.sleep(0.35)
            runner.resume(cfg)
            self.assertTrue(runner.wait(timeout=5.0))

            self.assertGreaterEqual(len(snapshots), 2)
            self.assertLess(snapshots[-1].elapsed_sec, 0.28)
            self.assertEqual(snapshots[-1].eta_sec, 0.0)

    def test_pause_scale_down_simultaneous_wakeup_does_not_deadlock(self) -> None:
        threading_mod = __import__("threading")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = [root / f"p{i}.png" for i in range(1, 7)]
            for p in images:
                p.write_bytes(b"img")

            for initial_threads in (2, 4):
                for _iteration in range(5):
                    started = threading_mod.Barrier(initial_threads)
                    release_first = threading_mod.Event()
                    first_batch = {f"p{i}.png" for i in range(1, initial_threads + 1)}

                    def ocr_fn(path: Path, _cfg: RuntimeBatchConfig) -> list[dict]:
                        if path.name in first_batch:
                            started.wait(timeout=3.0)
                            release_first.wait(timeout=3.0)
                        return [{"id": 1, "text": path.stem}]

                    cfg = RuntimeBatchConfig(
                        api_key="k",
                        model="m",
                        thinking_level="high",
                        num_threads=initial_threads,
                    )
                    runner = OcrBatchRunner(
                        images,
                        cfg,
                        ocr_page_fn=ocr_fn,
                        request_delay=0.0,
                        sleep_slice=0.005,
                    )
                    runner.start()
                    # Wait until all N workers are inside ocr_fn on their first page, then pause
                    time.sleep(0.03)
                    runner.pause()
                    release_first.set()
                    # Give workers a moment to finish page 1 and park at _pause_event.wait()
                    time.sleep(0.03)

                    scaled_cfg = RuntimeBatchConfig(
                        api_key="k",
                        model="m",
                        thinking_level="high",
                        num_threads=1,
                    )
                    runner.resume(scaled_cfg)
                    self.assertTrue(runner.wait(timeout=5.0))
                    for t in runner._threads:
                        t.join(timeout=2.0)
                    self.assertEqual(len(runner._results), len(images))
                    self.assertEqual(runner._live_workers, 0)


class TestProjectScopedCheckpoints(unittest.TestCase):
    def test_build_checkpoint_path_handles_vietnamese_special_chars_and_collisions(self) -> None:
        cp_dir = Path("D:/Repo/ObyG/ObyG_Data/checkpoints")
        p1 = build_checkpoint_path(cp_dir, Path("D:/Manga/A/Chap 1: Mở đầu?"))
        p2 = build_checkpoint_path(cp_dir, Path("D:/Manga/B/Chap 2"))
        raw_a = build_checkpoint_path(cp_dir, Path("D:/MangaA/raw"))
        raw_b = build_checkpoint_path(cp_dir, Path("D:/MangaB/raw"))
        self.assertEqual(p1.parent, cp_dir)
        self.assertRegex(p1.name, r"^Chap_1_Mở_đầu_[0-9a-f]{8}\.json$")
        self.assertNotIn(":", p1.name)
        self.assertNotIn("?", p1.name)
        self.assertNotEqual(p1.name, p2.name)
        self.assertNotEqual(raw_a.name, raw_b.name)

    def test_runner_with_output_file_none_preserves_existing_txt_and_supports_nested_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chap1 = root / "Chap1"
            chap2 = root / "Chap2"
            chap1.mkdir()
            chap2.mkdir()
            for p in (chap1 / "02.png", chap1 / "01.png", chap2 / "02.png", chap2 / "01.png"):
                p.write_bytes(b"img")

            existing_txt = root / "existing.txt"
            existing_txt.write_text("KEEP MANUAL EDITS", encoding="utf-8")

            images = collect_image_files([root])
            keys = build_page_checkpoint_keys(images)
            self.assertEqual(keys, ["Chap1/01.png", "Chap1/02.png", "Chap2/01.png", "Chap2/02.png"])

            cp_file = root / "checkpoints" / "root_abc12345.json"
            runner = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=2),
                ocr_page_fn=lambda p, _c: [{"id": 1, "text": f"{p.parent.name}-{p.name}"}],
                checkpoint_file=cp_file,
                request_delay=0.0,
                sleep_slice=0.005,
                clear_on_complete=False,
                page_keys=keys,
            )
            runner.start()
            self.assertTrue(runner.wait(timeout=5.0))
            self.assertEqual(existing_txt.read_text(encoding="utf-8"), "KEEP MANUAL EDITS")

            loaded = load_checkpoint(cp_file)
            self.assertEqual(set(loaded.pages.keys()), set(keys))
            self.assertEqual(loaded.pages["Chap1/01.png"][0]["text"], "Chap1-01.png")
            self.assertEqual(loaded.pages["Chap2/01.png"][0]["text"], "Chap2-01.png")

    def test_runner_with_clear_on_complete_false_preserves_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = [root / "p1.png", root / "p2.png"]
            for p in images:
                p.write_bytes(b"img")
            cp_file = root / "checkpoints" / "chap_12345678.json"
            runner = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=1),
                ocr_page_fn=lambda p, _c: [{"id": 1, "text": p.stem}],
                checkpoint_file=cp_file,
                request_delay=0.0,
                sleep_slice=0.005,
                clear_on_complete=False,
            )
            runner.start()
            self.assertTrue(runner.wait(timeout=5.0))
            self.assertTrue(cp_file.exists())

    def test_pause_does_not_wait_for_slow_checkpoint_write(self) -> None:
        from unittest.mock import patch

        threading_mod = __import__("threading")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = [root / "p1.png", root / "p2.png"]
            for p in images:
                p.write_bytes(b"img")
            cp_file = root / "cp.json"
            writing = threading_mod.Event()
            release_write = threading_mod.Event()

            def slow_save(_cp, _pages, on_error=None):
                writing.set()
                release_write.wait(timeout=5.0)
                return True

            cfg = RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=1)
            runner = OcrBatchRunner(
                images,
                cfg,
                ocr_page_fn=lambda p, _c: [{"id": 1, "text": p.stem}],
                checkpoint_file=cp_file,
                request_delay=0.0,
                sleep_slice=0.005,
                clear_on_complete=False,
            )
            with patch("ObyG.ocr.batch_runner.save_checkpoint", side_effect=slow_save):
                runner.start()
                self.assertTrue(writing.wait(timeout=5.0))
                t0 = time.perf_counter()
                runner.pause()
                elapsed = time.perf_counter() - t0
                release_write.set()
                runner.resume(cfg)
                self.assertTrue(runner.wait(timeout=5.0))
            self.assertLess(elapsed, 0.2)


if __name__ == "__main__":
    unittest.main()
