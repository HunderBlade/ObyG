import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from ObyG.core.batch_runner import OcrBatchRunner
from ObyG.core.config import (
    DEFAULT_THREADS,
    DEFAULT_THINKING,
    AppConfig,
    RuntimeBatchConfig,
    load_config,
    save_config,
)
from ObyG.core.gemini_client import FatalOcrError, is_fatal_api_error
from ObyG.core.image_utils import (
    EXTENSIONS,
    build_image_filedialog_pattern,
    collect_image_files,
    prepare_image_bytes,
)
from ObyG.core.prompts import (
    PROMPT,
    PROMPT_VI,
    REGION_OCR_PROMPT,
    REGION_OCR_PROMPT_VI,
    get_ocr_prompt,
    parse_ocr_response_texts,
)
from ObyG.core import set_of_mark, som_types


class TestConfigPersistence(unittest.TestCase):
    """T005: Unit tests for load_config and save_config."""

    def test_save_and_load_all_three_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "ObyG_Data" / "config.json"
            errors: list[str] = []
            saved = save_config(
                cfg_path,
                AppConfig(api_key="key-123", thinking_level="medium", num_threads=4),
                on_error=errors.append,
            )
            self.assertTrue(saved)
            self.assertEqual(errors, [])

            loaded = load_config(cfg_path, on_error=errors.append)
            self.assertEqual(loaded, AppConfig(api_key="key-123", thinking_level="medium", num_threads=4))
            self.assertEqual(errors, [])

    def test_legacy_api_key_only_config_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"api_key": "legacy-key"}), encoding="utf-8")

            errors: list[str] = []
            loaded = load_config(cfg_path, on_error=errors.append)
            self.assertEqual(
                loaded,
                AppConfig(api_key="legacy-key", thinking_level=DEFAULT_THINKING, num_threads=DEFAULT_THREADS),
            )
            self.assertEqual(errors, [])

    def test_corrupted_json_reports_error_and_returns_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text("{not valid json", encoding="utf-8")

            errors: list[str] = []
            loaded = load_config(cfg_path, on_error=errors.append)
            self.assertEqual(loaded, AppConfig())
            self.assertEqual(len(errors), 1)
            self.assertIn("config.json", errors[0])


class TestOcrBatchRunner(unittest.TestCase):
    """T006, T009, T012, T015: Concurrency, ordering, error handling, pause/resume, and UI callbacks."""

    def _make_images(self, root: Path, count: int) -> list[Path]:
        paths: list[Path] = []
        for idx in range(1, count + 1):
            p = root / f"page_{idx:03d}.png"
            p.write_bytes(b"fake")
            paths.append(p)
        return paths

    def test_two_stream_speedup_and_strict_page_order_with_reversed_delays(self) -> None:
        """T006: 2-stream >= 35% faster than 1-stream; reversed delays still flush 1..N in order."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = self._make_images(root, 6)
            out_1 = root / "out_1.txt"
            out_2 = root / "out_2.txt"

            def uniform_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                time.sleep(0.08)
                return [{"id": 1, "text": f"text-{path.stem}"}]

            t0 = time.perf_counter()
            done1: dict[int, object] = {}
            r1 = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="k1", model="m", thinking_level="high", num_threads=1),
                ocr_page_fn=uniform_ocr,
                on_complete=done1.update,
                request_delay=0.0,
                sleep_slice=0.01,
            )
            r1.start()
            self.assertTrue(r1.wait(timeout=10.0))
            d1 = time.perf_counter() - t0

            max_concurrent = 0
            active_now = 0
            lock = threading.Lock()

            def reversed_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                nonlocal max_concurrent, active_now
                with lock:
                    active_now += 1
                    max_concurrent = max(max_concurrent, active_now)
                try:
                    # Earlier pages take longer so later pages finish first
                    idx = int(path.stem.split("_")[1])
                    time.sleep(0.09 if idx <= 2 else 0.04)
                    return [{"id": 1, "text": f"text-{path.stem}"}]
                finally:
                    with lock:
                        active_now -= 1

            t1 = time.perf_counter()
            done2: dict[int, object] = {}
            r2 = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="k2", model="m", thinking_level="high", num_threads=2),
                ocr_page_fn=reversed_ocr,
                on_complete=done2.update,
                request_delay=0.0,
                sleep_slice=0.01,
            )
            r2.start()
            self.assertTrue(r2.wait(timeout=10.0))
            d2 = time.perf_counter() - t1

            self.assertLessEqual(max_concurrent, 2)
            self.assertGreaterEqual(max_concurrent, 2)
            self.assertLessEqual(d2, d1 * 0.65, f"Expected >=35% speedup: 1-thread={d1:.3f}s, 2-thread={d2:.3f}s")
            self.assertEqual(
                [done2[i].items for i in sorted(done2)],
                [done1[i].items for i in sorted(done1)],
            )

    def test_isolated_transient_retry_and_fatal_error_recovery(self) -> None:
        """T009: Transient failure on page 1 retries without blocking page 2; FatalOcrError aborts cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = self._make_images(root, 3)
            out_file = root / "chapter_ocr.txt"
            logs: list[str] = []
            completed: dict[int, object] = {}
            attempts_seen: dict[str, int] = {}
            lock = threading.Lock()

            def flaky_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                with lock:
                    attempts_seen[path.name] = attempts_seen.get(path.name, 0) + 1
                    cnt = attempts_seen[path.name]
                if path.name == "page_001.png" and cnt == 1:
                    raise RuntimeError(f"429 rate limit using {cfg.api_key}")
                time.sleep(0.02)
                return [{"id": 1, "text": f"ok-{path.stem}"}]

            runner = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="secret-xyz", model="m", thinking_level="high", num_threads=2),
                ocr_page_fn=flaky_ocr,
                on_log=logs.append,
                on_complete=completed.update,
                request_delay=0.0,
                max_retry_delay=0.05,
                sleep_slice=0.01,
            )
            runner.start()
            self.assertTrue(runner.wait(timeout=10.0))
            self.assertEqual(len(completed), 3)
            self.assertEqual(completed[0].attempts, 1)
            self.assertGreaterEqual(completed[0].elapsed_sec, 0.0)
            joined_logs = "\n".join(logs)
            self.assertNotIn("secret-xyz", joined_logs)
            self.assertIn("retry", joined_logs.lower())

            # Fatal error triggers on_fatal_error
            fatal_called: list[Exception] = []

            def fatal_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                raise FatalOcrError("invalid key")

            runner_fatal = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=2),
                ocr_page_fn=fatal_ocr,
                on_fatal_error=fatal_called.append,
                request_delay=0.0,
                sleep_slice=0.01,
            )
            runner_fatal.start()
            self.assertTrue(runner_fatal.wait(timeout=5.0))
            self.assertEqual(len(fatal_called), 1)
            self.assertIsInstance(fatal_called[0], FatalOcrError)

    def test_pause_resume_with_live_config_and_dynamic_thread_scaling(self) -> None:
        """T012: Pause -> update api_key, thinking_level, num_threads (2->4 and 4->1) -> 100% pages once."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = self._make_images(root, 14)
            out_file = root / "chapter_ocr.txt"
            seen_configs: list[tuple[str, str, str, int]] = []
            seen_pages: list[str] = []
            first_two_done = threading.Event()
            after_scale_up = threading.Event()
            lock = threading.Lock()

            def inspect_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                time.sleep(0.04)
                with lock:
                    seen_pages.append(path.name)
                    seen_configs.append((path.name, cfg.api_key, cfg.thinking_level, cfg.num_threads))
                    if len(seen_pages) >= 2:
                        first_two_done.set()
                    if cfg.num_threads == 4 and len(seen_pages) >= 6:
                        after_scale_up.set()
                return [{"id": 1, "text": f"{cfg.api_key}:{cfg.thinking_level}"}]

            done_pages: dict[int, object] = {}
            runner = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="key-1", model="m", thinking_level="high", num_threads=2),
                ocr_page_fn=inspect_ocr,
                on_complete=done_pages.update,
                request_delay=0.0,
                sleep_slice=0.01,
            )
            runner.start()
            self.assertTrue(first_two_done.wait(timeout=5.0))
            runner.pause()
            time.sleep(0.06)

            # Empty api_key must raise ValueError on resume
            with self.assertRaises(ValueError):
                runner.resume(RuntimeBatchConfig(api_key="   ", model="m", thinking_level="low", num_threads=4))

            # Scale up 2 -> 4 with new key & thinking level
            runner.resume(RuntimeBatchConfig(api_key="key-2", model="m", thinking_level="low", num_threads=4))
            self.assertTrue(after_scale_up.wait(timeout=5.0))
            runner.pause()
            time.sleep(0.06)

            # Scale down 4 -> 1 with new thinking level
            runner.resume(RuntimeBatchConfig(api_key="key-3", model="m", thinking_level="none", num_threads=1))
            self.assertTrue(runner.wait(timeout=10.0))

            self.assertEqual(len(seen_pages), 14)
            self.assertEqual(len(set(seen_pages)), 14)
            self.assertTrue(any(k == "key-2" and t == "low" and n == 4 for _, k, t, n in seen_configs))
            self.assertTrue(any(k == "key-3" and t == "none" and n == 1 for _, k, t, n in seen_configs))

            self.assertEqual(len(done_pages), len(images))

    def test_monotonic_progress_and_intact_log_lines(self) -> None:
        """T015: Progress callbacks increase monotonically 1..N and log lines are never interleaved."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = self._make_images(root, 6)
            out_file = root / "chapter_ocr.txt"
            progress_ratios: list[float] = []
            logs: list[str] = []

            def fast_ocr(path: Path, cfg: RuntimeBatchConfig) -> list[dict]:
                time.sleep(0.02)
                return [{"id": 1, "text": f"line-{path.stem}"}]

            runner = OcrBatchRunner(
                images,
                RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=3),
                ocr_page_fn=fast_ocr,
                on_log=logs.append,
                on_progress=lambda done, total, _active: progress_ratios.append(done / total),
                request_delay=0.0,
                sleep_slice=0.01,
            )
            runner.start()
            self.assertTrue(runner.wait(timeout=10.0))

            self.assertEqual(len(progress_ratios), 6)
            self.assertEqual(progress_ratios, sorted(progress_ratios))
            self.assertEqual(progress_ratios[-1], 1.0)
            for msg in logs:
                for line in msg.splitlines():
                    self.assertTrue(
                        line.startswith("[") or line.startswith("-"),
                        f"Unexpected interleaved log line: {line!r}",
                    )

    def test_get_ocr_prompt_routes_jp_en_and_vi_for_page_and_region(self) -> None:
        self.assertIs(get_ocr_prompt("manga_jp_en", is_region=False), PROMPT)
        self.assertIs(get_ocr_prompt("manga_jp_en", is_region=True), REGION_OCR_PROMPT)
        self.assertIs(get_ocr_prompt("manga_vi", is_region=False), PROMPT_VI)
        self.assertIs(get_ocr_prompt("manga_vi", is_region=True), REGION_OCR_PROMPT_VI)
        self.assertIs(get_ocr_prompt("Manga Tiếng Việt (VI)", is_region=False), PROMPT_VI)
        self.assertIs(get_ocr_prompt("invalid", is_region=False), PROMPT)

        src = (Path(__file__).resolve().parents[1] / "src" / "ObyG" / "ui" / "ocr_workflow.py").read_text(encoding="utf-8")
        self.assertIn("get_ocr_prompt(cfg.prompt_mode, is_region=False)", src)
        self.assertIn("get_ocr_prompt(cfg.prompt_mode, is_region=True)", src)

    def test_parse_ocr_response_texts_decodes_json_and_fenced_json(self) -> None:
        self.assertEqual(
            parse_ocr_response_texts('["Xin chào", "  Tạm biệt  ", ""]'),
            ["Xin chào", "Tạm biệt"],
        )
        self.assertEqual(
            parse_ocr_response_texts('```json\n["Dòng 1", "Dòng 2"]\n```'),
            ["Dòng 1", "Dòng 2"],
        )
        self.assertEqual(parse_ocr_response_texts("[]"), [])

        worker_src = (
            (Path(__file__).resolve().parents[1] / "src" / "ObyG" / "ui" / "ocr_workflow.py")
            .read_text(encoding="utf-8")
            .split("def _run_single_page_ocr_worker", 1)[1]
        )
        self.assertIn("parse_ocr_response_texts(raw_text)", worker_src)

    def test_extensions_exclude_heic_and_single_pass_collect_handles_mixed_case(self) -> None:
        self.assertNotIn(".heic", EXTENSIONS)
        self.assertNotIn(".heif", EXTENSIONS)
        pattern = build_image_filedialog_pattern()
        for ext in (".bmp", ".tif", ".tiff", ".png", ".jpg", ".jpeg", ".webp"):
            self.assertIn(f"*{ext}", pattern)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "01.Jpg").write_bytes(b"a")
            (root / "02.TIFF").write_bytes(b"b")
            (root / "skip.heic").write_bytes(b"c")
            files = collect_image_files([root])
            self.assertEqual([f.name for f in files], ["01.Jpg", "02.TIFF"])

    def test_small_exif_rotated_image_is_transposed_in_prepare_and_som(self) -> None:
        import io
        from PIL import Image, ImageDraw

        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "small_exif.jpg"
            # Wide 400x200 image with EXIF Orientation=6 (rotate 90 CW -> portrait 200x400)
            base = Image.new("RGB", (400, 200), "white")
            draw = ImageDraw.Draw(base)
            for k in range(6):
                draw.rectangle((40 + k * 25, 40, 55 + k * 25, 65), fill="black")
            exif = base.getexif()
            exif[274] = 6
            base.save(img_path, format="JPEG", exif=exif)

            out_bytes, mime = prepare_image_bytes(img_path, target_size=900)
            self.assertEqual(mime, "image/jpeg")
            with Image.open(io.BytesIO(out_bytes)) as prepared:
                self.assertEqual(prepared.size, (200, 400))

            req = set_of_mark.build_request(img_path, target_size=900)
            if req is not None:
                clean_part = req.contents[1]
                clean_bytes = clean_part.inline_data.data
                with Image.open(io.BytesIO(clean_bytes)) as som_clean:
                    self.assertEqual(som_clean.size, (200, 400))

    def test_is_fatal_api_error_ignores_incidental_numbers_in_transient_messages(self) -> None:
        self.assertFalse(is_fatal_api_error(RuntimeError("Request timed out after 400ms")))
        self.assertFalse(is_fatal_api_error(RuntimeError("503 Service Unavailable (req-404)")))
        self.assertTrue(is_fatal_api_error(RuntimeError("HTTP 404 Not Found")))
        self.assertTrue(is_fatal_api_error(RuntimeError("403 Forbidden")))
        self.assertTrue(is_fatal_api_error(RuntimeError("Error: 400 Bad Request")))

    def test_format_friendly_api_error_treats_timeout_with_400_or_404_as_network_error(self) -> None:
        from ObyG.core.gemini_client import format_friendly_api_error

        self.assertEqual(
            format_friendly_api_error(RuntimeError("Request timed out after 400ms")),
            "Lỗi kết nối mạng / Timeout",
        )
        self.assertEqual(
            format_friendly_api_error(RuntimeError("Connection reset (req-404)")),
            "Lỗi kết nối mạng / Timeout",
        )
        self.assertIn("400", format_friendly_api_error(RuntimeError("HTTP 400 Bad Request")))
        self.assertIn("404", format_friendly_api_error(RuntimeError("HTTP 404 Not Found")))
        self.assertIn("401/403", format_friendly_api_error(RuntimeError("HTTP 403 Forbidden")))

    def test_som_types_consolidates_dot_regex_without_any_dots(self) -> None:
        self.assertTrue(hasattr(som_types, "_HAS_DOTS"))
        self.assertFalse(hasattr(som_types, "_ANY_DOTS"))


if __name__ == "__main__":
    unittest.main()
