import json
from pathlib import Path
import tempfile
import time
import unittest

from ObyG.engine import (
    BatchCheckpoint,
    CHECKPOINT_FILENAME,
    FatalOcrError,
    MAX_LOG_LINES,
    MAX_RECOMMENDED_BATCH_SIZE,
    OcrBatchRunner,
    ProgressSnapshot,
    RuntimeBatchConfig,
    build_checkpoint_path,
    clear_checkpoint,
    estimate_remaining_seconds,
    format_progress_status,
    load_checkpoint,
    save_checkpoint,
    trim_log_lines,
)


class TestCheckpointPersistence(unittest.TestCase):
    """T002: Atomic checkpoint load/save/clear and error reporting."""

    def test_constants_match_contract(self) -> None:
        self.assertEqual(MAX_RECOMMENDED_BATCH_SIZE, 200)
        self.assertEqual(MAX_LOG_LINES, 500)
        self.assertEqual(CHECKPOINT_FILENAME, ".ObyG_checkpoint.json")

    def test_save_load_and_clear_checkpoint_without_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp_path = Path(tmp) / CHECKPOINT_FILENAME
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
            cp_path = Path(tmp) / CHECKPOINT_FILENAME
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
                    cp_file = root / CHECKPOINT_FILENAME

                    def fast_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                        if count <= 50 and path.name.endswith("1.png"):
                            time.sleep(0.005)
                        return [{"id": 1, "text": f"ocr-{path.stem}"}]

                    completed: dict[int, object] = {}
                    runner = OcrBatchRunner(
                        images,
                        out_file,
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

                    expected = "".join(f"/{img.name}\nocr-{img.stem}\n\n" for img in images)
                    self.assertEqual(out_file.read_text(encoding="utf-8"), expected)

    def test_checkpoint_resume_at_midpoint_and_100pct_completed_edge_case(self) -> None:
        """T006 & C1: Resuming mid-batch skips completed pages and matches uninterrupted output."""
        for total, done_count in ((120, 50), (200, 100)):
            with self.subTest(total=total, done=done_count):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    images = self._make_images(root, total)
                    out_full = root / "full.txt"
                    out_resumed = root / "resumed.txt"
                    cp_file = root / CHECKPOINT_FILENAME

                    def det_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                        return [{"id": 1, "text": f"text-{path.stem}"}]

                    r_full = OcrBatchRunner(
                        images,
                        out_full,
                        RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=2),
                        ocr_page_fn=det_ocr,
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

                    r_res = OcrBatchRunner(
                        images,
                        out_resumed,
                        RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=2),
                        ocr_page_fn=resume_ocr,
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
                        out_resumed.read_text(encoding="utf-8"),
                        out_full.read_text(encoding="utf-8"),
                    )

        # Edge case C1: 100% already completed in checkpoint
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = self._make_images(root, 5)
            out_file = root / "done.txt"
            cp_file = root / CHECKPOINT_FILENAME
            initial_pages = {img.name: [{"id": 1, "text": f"cached-{img.stem}"}] for img in images}
            save_checkpoint(cp_file, initial_pages)

            called: list[str] = []
            done_results: dict[int, object] = {}

            def never_called(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                called.append(path.name)
                return []

            r_done = OcrBatchRunner(
                images,
                out_file,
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
            cp_file = root / CHECKPOINT_FILENAME

            def fail_later(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                if path.name in ("page_004.png", "page_005.png", "page_006.png"):
                    raise FatalOcrError(f"fatal using {cfg.api_key}")
                return [{"id": 1, "text": f"ok-{path.stem}"}]

            runner = OcrBatchRunner(
                images,
                out_file,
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
                root / "out.txt",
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

    def test_trim_log_lines_caps_to_max_lines(self) -> None:
        lines = [f"line-{i}" for i in range(700)]
        trimmed = trim_log_lines(lines, MAX_LOG_LINES)
        self.assertEqual(len(trimmed), MAX_LOG_LINES)
        self.assertEqual(trimmed[0], "line-200")
        self.assertEqual(trimmed[-1], "line-699")


class TestProjectScopedCheckpoints(unittest.TestCase):
    def test_build_checkpoint_path_handles_vietnamese_special_chars_and_collisions(self) -> None:
        cp_dir = Path("D:/Repo/ObyG/ObyG_Data/checkpoints")
        p1 = build_checkpoint_path(cp_dir, Path("D:/Manga/A/Chap 1: Mở đầu?"))
        p2 = build_checkpoint_path(cp_dir, Path("D:/Manga/B/Chap 2"))
        self.assertEqual(p1.parent, cp_dir)
        self.assertTrue(p1.name.endswith("_checkpoint.json"))
        self.assertNotIn(":", p1.name)
        self.assertNotIn("?", p1.name)
        self.assertNotEqual(p1.name, p2.name)

    def test_runner_with_clear_on_complete_false_preserves_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = [root / "p1.png", root / "p2.png"]
            for p in images:
                p.write_bytes(b"img")
            cp_file = root / "checkpoints" / "chap_12345678.json"
            runner = OcrBatchRunner(
                images,
                root / "out.txt",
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


if __name__ == "__main__":
    unittest.main()
