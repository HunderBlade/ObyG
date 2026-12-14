import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from ObyG.ocr.batch_runner import OcrBatchRunner
from ObyG.workspace.config import (
    DEFAULT_THREADS,
    DEFAULT_THINKING,
    AppConfig,
    RuntimeBatchConfig,
    load_config,
    save_config,
)
from ObyG.infra.gemini_client import FatalOcrError, is_fatal_api_error
from ObyG.infra.image_utils import (
    EXTENSIONS,
    build_image_filedialog_pattern,
    collect_image_files,
    prepare_image_bytes,
)
from ObyG.ocr.prompts import (
    PROMPT,
    PROMPT_VI,
    REGION_OCR_PROMPT,
    REGION_OCR_PROMPT_VI,
    build_plain_ocr_prompt,
    get_ocr_prompt,
    parse_ocr_response_texts,
    strip_sfx_prefix,
)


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

        src = (Path(__file__).resolve().parents[1] / "src" / "ObyG" / "ocr" / "page_ocr.py").read_text(encoding="utf-8")
        self.assertIn("build_plain_ocr_prompt(", src)
        self.assertIn("is_region=False", src)
        self.assertIn("is_region=True", src)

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

    def test_is_fatal_api_error_ignores_incidental_numbers_in_transient_messages(self) -> None:
        self.assertFalse(is_fatal_api_error(RuntimeError("Request timed out after 400ms")))
        self.assertFalse(is_fatal_api_error(RuntimeError("503 Service Unavailable (req-404)")))
        self.assertTrue(is_fatal_api_error(RuntimeError("HTTP 404 Not Found")))
        self.assertTrue(is_fatal_api_error(RuntimeError("403 Forbidden")))
        self.assertTrue(is_fatal_api_error(RuntimeError("Error: 400 Bad Request")))

    def test_format_friendly_api_error_treats_timeout_with_400_or_404_as_network_error(self) -> None:
        from ObyG.infra.gemini_client import format_friendly_api_error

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

    def test_region_ocr_prompts_never_exclude_sfx_across_all_languages(self) -> None:
        for lang in ("jp", "en", "zh", "ko", "vi", "auto"):
            for rdir in ("rtl", "ltr"):
                p_skip = build_plain_ocr_prompt(lang, rdir, include_sfx=False, is_region=True)
                self.assertNotIn("Exclude hand-drawn SFX", p_skip)
                self.assertIn("NEVER skip or exclude sound effects", p_skip)
                self.assertIn('WITHOUT any "[SFX] " prefix', p_skip)

                p_keep = build_plain_ocr_prompt(lang, rdir, include_sfx=True, is_region=True)
                self.assertIn('"[SFX] "', p_keep)

        # Full-page mode must keep SFX exclusion intact when include_sfx=False
        for lang in ("en", "zh", "ko", "auto"):
            full_skip = build_plain_ocr_prompt(lang, "ltr", include_sfx=False, is_region=False)
            self.assertIn("Exclude hand-drawn SFX", full_skip)
        self.assertIn("WHAT TO EXCLUDE:", PROMPT)
        self.assertIn("SFX / onomatopoeia", PROMPT)

        self.assertEqual(strip_sfx_prefix("[SFX] ドゴォォン"), "ドゴォォン")
        self.assertEqual(strip_sfx_prefix("[sfx] [SFX] BOOM"), "BOOM")
        self.assertEqual(strip_sfx_prefix("Hello"), "Hello")
        self.assertEqual(strip_sfx_prefix("[SFX] "), "")

    def test_reocr_page_regions_strips_accidental_sfx_prefix_when_skip_sfx_enabled(self) -> None:
        from unittest.mock import patch
        from PIL import Image
        from ObyG.server import ServerAppState

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            cp_dir = root / "checkpoints"
            cp_dir.mkdir(parents=True, exist_ok=True)
            img_path = root / "page1.png"
            Image.new("RGB", (400, 600), "white").save(img_path)

            state = ServerAppState(config_file=cfg_path, checkpoints_dir=cp_dir)
            state.update_config({"api_key": "test-key", "source_language": "jp", "include_sfx": False})
            state.load_paths([str(img_path)])
            state.enter_edit_mode(0)

            with (
                patch("google.genai.Client", return_value=object()),
                patch.object(
                    state._ocr,
                    "call_gemini",
                    return_value=json.dumps(["[SFX] ドゴォォン", "セリフ"]),
                ),
            ):
                res_single = state.reocr_page(0, regions=[[100, 100, 300, 350]])
            self.assertEqual([it["text"] for it in res_single["items"]], ["ドゴォォン", "セリフ"])

            with (
                patch("google.genai.Client", return_value=object()),
                patch.object(
                    state._ocr,
                    "call_gemini",
                    return_value=json.dumps([
                        {"region_index": 1, "texts": ["[SFX] バッ"]},
                        {"region_index": 2, "texts": ["大丈夫"]},
                    ]),
                ),
            ):
                res_multi = state.reocr_page(0, regions=[[100, 100, 200, 200], [300, 100, 400, 200]])
            self.assertEqual(
                [it["text"] for it in res_multi["items"]],
                ["ドゴォォン", "セリフ", "バッ", "大丈夫"],
            )

            # When include_sfx=True, [SFX] prefix is preserved
            state.update_config({"include_sfx": True})
            with (
                patch("google.genai.Client", return_value=object()),
                patch.object(
                    state._ocr,
                    "call_gemini",
                    return_value=json.dumps(["[SFX] ズドン"]),
                ),
            ):
                res_keep = state.reocr_page(0, regions=[[500, 100, 600, 200]])
            self.assertEqual(res_keep["items"][-1]["text"], "[SFX] ズドン")

    def test_reocr_page_regions_auto_translates_only_new_lines_when_chapter_translated(self) -> None:
        from unittest.mock import patch
        from PIL import Image
        from ObyG.server import ServerAppState
        from ObyG.translation.translator import TranslationResult

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            cp_dir = root / "checkpoints"
            cp_dir.mkdir(parents=True, exist_ok=True)
            img1 = root / "page1.png"
            img2 = root / "page2.png"
            Image.new("RGB", (400, 600), "white").save(img1)
            Image.new("RGB", (400, 600), "white").save(img2)

            state = ServerAppState(config_file=cfg_path, checkpoints_dir=cp_dir)
            state.update_config({"api_key": "test-key", "source_language": "jp", "include_sfx": False})
            state.load_paths([str(img1), str(img2)])
            state.enter_edit_mode(0)

            # 1) Untranslated chapter: region OCR must NOT trigger translation
            with (
                patch("google.genai.Client", return_value=object()),
                patch.object(state._ocr, "call_gemini", return_value=json.dumps(["未翻訳"])),
                patch("ObyG.server.translation_service.translate_chapter") as mock_tr_untranslated,
            ):
                res_untranslated = state.reocr_page(0, regions=[[100, 100, 250, 250]])
            mock_tr_untranslated.assert_not_called()
            self.assertEqual([it.get("text") for it in res_untranslated["items"]], ["未翻訳"])
            self.assertEqual(res_untranslated["items"][0].get("vi_text", ""), "")

            # 2) Translated chapter: add translated existing line on page 0 + crop on empty page 1 too
            state.update_edit_page(
                0,
                [{"id": 1, "text": "おはよう", "vi_text": "Chào buổi sáng.", "box_2d": [10, 10, 80, 80]}],
                record_history=True,
            )
            with (
                patch("google.genai.Client", return_value=object()),
                patch.object(state._ocr, "call_gemini", return_value=json.dumps(["すごい！"])),
                patch(
                    "ObyG.server.translation_service.translate_chapter",
                    return_value=TranslationResult(translations={0: ["Tuyệt thật!"]}, completed_pages={0}),
                ) as mock_tr_active,
            ):
                res_auto = state.reocr_page(0, regions=[[200, 200, 320, 340]])

            mock_tr_active.assert_called_once()
            tr_kwargs = mock_tr_active.call_args.kwargs
            self.assertEqual([it["text"] for it in tr_kwargs["ocr_results"][0]], ["すごい！"])
            self.assertEqual(tr_kwargs["initial_context_tail"], [("おはよう", "Chào buổi sáng.")])
            self.assertEqual(len(res_auto["items"]), 2)
            self.assertEqual(res_auto["items"][0]["vi_text"], "Chào buổi sáng.")
            self.assertEqual(res_auto["items"][1]["text"], "すごい！")
            self.assertEqual(res_auto["items"][1]["vi_text"], "Tuyệt thật!")

            # Undo reverts both newly added OCR + auto-translated vi_text in one step
            undone = state.undo_page(0)
            self.assertEqual(len(undone["items"]), 1)
            self.assertEqual(undone["items"][0]["text"], "おはよう")

            # Cropping on page 1 (which has no local lines yet) still auto-translates because page 0 has vi_text
            with (
                patch("google.genai.Client", return_value=object()),
                patch.object(state._ocr, "call_gemini", return_value=json.dumps(["次へ"])),
                patch(
                    "ObyG.server.translation_service.translate_chapter",
                    return_value=TranslationResult(translations={1: ["Tiếp theo."]}, completed_pages={1}),
                ) as mock_tr_page1,
            ):
                res_page1 = state.reocr_page(1, regions=[[50, 50, 150, 150]])
            self.assertEqual(mock_tr_page1.call_args.kwargs["initial_context_tail"], [("おはよう", "Chào buổi sáng.")])
            self.assertEqual(res_page1["items"][0]["vi_text"], "Tiếp theo.")

            # 3) Translation failure preserves newly OCR'd lines without vi_text
            with (
                patch("google.genai.Client", return_value=object()),
                patch.object(state._ocr, "call_gemini", return_value=json.dumps(["大丈夫"])),
                patch("ObyG.server.translation_service.translate_chapter", side_effect=RuntimeError("429")),
            ):
                res_err = state.reocr_page(0, regions=[[300, 300, 400, 400]])
            self.assertEqual(len(res_err["items"]), 2)
            self.assertEqual(res_err["items"][1]["text"], "大丈夫")
            self.assertEqual(res_err["items"][1].get("vi_text", ""), "")

            # 4) Full-page Re-OCR (regions=None) must NOT trigger auto-translation
            with (
                patch("ObyG.server.ocr_service.OcrService.ocr_single_page", return_value=[{"id": 1, "text": "全ページ"}]),
                patch("ObyG.server.translation_service.translate_chapter") as mock_tr_full,
            ):
                res_full = state.reocr_page(0, regions=None)
            mock_tr_full.assert_not_called()
            self.assertEqual(res_full["items"][0]["text"], "全ページ")

            # 5) source_language == "vi" disables auto-translation even when vi_text exists
            state.update_config({"source_language": "vi"})
            state.update_edit_page(
                0,
                [{"id": 1, "text": "Xin chào", "vi_text": "giữ nguyên", "box_2d": [10, 10, 80, 80]}],
                record_history=True,
            )
            with (
                patch("google.genai.Client", return_value=object()),
                patch.object(state._ocr, "call_gemini", return_value=json.dumps(["Cảm ơn"])),
                patch("ObyG.server.translation_service.translate_chapter") as mock_tr_vi,
            ):
                res_vi = state.reocr_page(0, regions=[[200, 200, 300, 300]])
            mock_tr_vi.assert_not_called()
            self.assertEqual(res_vi["items"][1]["text"], "Cảm ơn")
            self.assertEqual(res_vi["items"][1].get("vi_text", ""), "")

    def test_separate_translation_model_and_thinking_persists_and_applies_to_all_translation_flows(self) -> None:
        import threading
        from unittest.mock import patch
        from PIL import Image
        from ObyG.server import ServerAppState
        from ObyG.translation.translator import TranslationResult

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            cp_dir = root / "checkpoints"
            cp_dir.mkdir(parents=True, exist_ok=True)
            img1 = root / "page1.png"
            Image.new("RGB", (400, 600), "white").save(img1)

            state = ServerAppState(config_file=cfg_path, checkpoints_dir=cp_dir)
            state.update_config({
                "api_key": "test-key",
                "model": "gemini-3.5-flash-lite",
                "thinking_level": "low",
                "translation_model": "gemini-2.5-pro",
                "translation_thinking_level": "high",
                "source_language": "jp",
            })
            state.load_paths([str(img1)])
            state.enter_edit_mode(0)
            state.update_edit_page(
                0,
                [{"id": 1, "text": "おはよう", "vi_text": "Chào buổi sáng.", "box_2d": [10, 10, 80, 80]}],
                record_history=True,
            )

            # 1) start_translation without explicit overrides uses configured translation_model/thinking
            started_threads: list[threading.Thread] = []
            orig_thread_cls = threading.Thread

            def _capture_thread(*args, **kwargs):
                t = orig_thread_cls(*args, **kwargs)
                started_threads.append(t)
                return t

            with (
                patch("google.genai.Client", return_value=object()),
                patch("ObyG.server.translation_service.threading.Thread", side_effect=_capture_thread),
                patch(
                    "ObyG.server.translation_service.translate_chapter",
                    return_value=TranslationResult(translations={0: ["Chào buổi sáng!"]}, completed_pages={0}),
                ) as mock_tr_batch,
            ):
                state.start_translation(scope="page", page_index=0)
                for t in started_threads:
                    t.join(timeout=5.0)

            self.assertEqual(mock_tr_batch.call_args.kwargs["model"], "gemini-2.5-pro")
            self.assertEqual(mock_tr_batch.call_args.kwargs["thinking_level"], "high")

            # 2) maybe_translate_region_items uses translation_model/thinking while OCR still uses config.model
            with (
                patch("google.genai.Client", return_value=object()),
                patch.object(state._ocr, "call_gemini", return_value=json.dumps(["すごい"])),
                patch(
                    "ObyG.server.translation_service.translate_chapter",
                    return_value=TranslationResult(translations={0: ["Tuyệt!"]}, completed_pages={0}),
                ) as mock_tr_region,
            ):
                state.reocr_page(0, regions=[[100, 100, 200, 200]])

            self.assertEqual(mock_tr_region.call_args.kwargs["model"], "gemini-2.5-pro")
            self.assertEqual(mock_tr_region.call_args.kwargs["thinking_level"], "high")
            self.assertEqual(state._config.model, "gemini-3.5-flash-lite")

            # 3) Selecting a new model/thinking in TranslateModal persists to config
            started_threads.clear()
            with (
                patch("google.genai.Client", return_value=object()),
                patch("ObyG.server.translation_service.threading.Thread", side_effect=_capture_thread),
                patch(
                    "ObyG.server.translation_service.translate_chapter",
                    return_value=TranslationResult(translations={0: ["Ok", "Tuyệt!"]}, completed_pages={0}),
                ),
            ):
                state.start_translation(
                    scope="page",
                    page_index=0,
                    model="gemini-2.5-flash",
                    thinking="medium",
                )
                for t in started_threads:
                    t.join(timeout=5.0)

            self.assertEqual(state._config.translation_model, "gemini-2.5-flash")
            self.assertEqual(state._config.translation_thinking_level, "medium")

            # 4) Empty translation_model falls back to config.model
            state.update_config({"translation_model": "", "translation_thinking_level": ""})
            with (
                patch("google.genai.Client", return_value=object()),
                patch.object(state._ocr, "call_gemini", return_value=json.dumps(["またね"])),
                patch(
                    "ObyG.server.translation_service.translate_chapter",
                    return_value=TranslationResult(translations={0: ["Hẹn gặp lại."]}, completed_pages={0}),
                ) as mock_tr_fallback,
            ):
                state.reocr_page(0, regions=[[220, 220, 320, 320]])
            self.assertEqual(mock_tr_fallback.call_args.kwargs["model"], "gemini-3.5-flash-lite")
            self.assertEqual(mock_tr_fallback.call_args.kwargs["thinking_level"], "low")


class TestReocrKeyRotation(unittest.TestCase):
    def _make_state(self, tmp: str, keys: list[str]):
        from PIL import Image
        from ObyG.server.state import ServerAppState

        root = Path(tmp)
        img = root / "001.png"
        Image.new("RGB", (400, 600), color="white").save(img)
        state = ServerAppState(config_file=root / "cfg.json", checkpoints_dir=root / "cps")
        state.update_config({"api_key": keys[0], "ocr_api_keys": keys})
        state.load_paths([str(img)])
        state.ocr_results[0] = [{"id": 1, "text": "元の文", "box_2d": [10, 10, 100, 100]}]
        state.enter_edit_mode(0)
        return state, img

    def test_reocr_rotates_all_keys_3_rounds_before_failing(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            state, _ = self._make_state(tmp, ["keyA", "keyB"])
            tried_keys: list[str] = []
            sleeps: list[float] = []

            def fake_client(api_key: str, **_kw):
                return SimpleNamespace(api_key=api_key)

            def fake_call(client, _cfg, _contents, _schema):
                tried_keys.append(client.api_key)
                raise RuntimeError("503 Service Unavailable")

            with (
                patch("ObyG.server.ocr_service.create_genai_client", side_effect=fake_client),
                patch.object(state._ocr, "call_gemini", side_effect=fake_call),
                patch("ObyG.server.ocr_service.time.sleep", side_effect=sleeps.append),
            ):
                with self.assertRaises(RuntimeError):
                    state.reocr_page(0, regions=[[100, 100, 200, 200]])

            self.assertEqual(tried_keys, ["keyA", "keyB", "keyA", "keyB", "keyA", "keyB"])
            self.assertEqual(sleeps, [1.0, 2.0])

    def test_reocr_succeeds_on_next_key_without_failing(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            state, _ = self._make_state(tmp, ["keyA", "keyB"])
            tried_keys: list[str] = []
            sleeps: list[float] = []

            def fake_client(api_key: str, **_kw):
                return SimpleNamespace(api_key=api_key)

            def fake_call(client, _cfg, _contents, _schema):
                tried_keys.append(client.api_key)
                if client.api_key == "keyA":
                    raise RuntimeError("503 Service Unavailable")
                return json.dumps(["新しい文"])

            with (
                patch("ObyG.server.ocr_service.create_genai_client", side_effect=fake_client),
                patch.object(state._ocr, "call_gemini", side_effect=fake_call),
                patch("ObyG.server.ocr_service.time.sleep", side_effect=sleeps.append),
            ):
                res = state.reocr_page(0, regions=[[100, 100, 200, 200]])

            self.assertEqual(tried_keys, ["keyA", "keyB"])
            self.assertEqual(sleeps, [])
            self.assertEqual(res["items"][-1]["text"], "新しい文")

    def test_reocr_drops_per_key_fatal_keys_from_subsequent_rounds(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from ObyG.infra.gemini_client import FatalOcrError

        with tempfile.TemporaryDirectory() as tmp:
            state, _ = self._make_state(tmp, ["keyDead", "keyGood"])
            tried_keys: list[str] = []

            def fake_client(api_key: str, **_kw):
                return SimpleNamespace(api_key=api_key)

            def fake_call(client, _cfg, _contents, _schema):
                tried_keys.append(client.api_key)
                if client.api_key == "keyDead":
                    raise FatalOcrError("403 API key not valid")
                if len(tried_keys) == 2:
                    raise RuntimeError("503 Service Unavailable")
                return json.dumps(["復活"])

            with (
                patch("ObyG.server.ocr_service.create_genai_client", side_effect=fake_client),
                patch.object(state._ocr, "call_gemini", side_effect=fake_call),
                patch("ObyG.server.ocr_service.time.sleep"),
            ):
                res = state.reocr_page(0, regions=[[100, 100, 200, 200]])

            self.assertEqual(tried_keys, ["keyDead", "keyGood", "keyGood"])
            self.assertEqual(res["items"][-1]["text"], "復活")

    def test_reocr_stops_early_on_model_not_found(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            state, _ = self._make_state(tmp, ["keyA", "keyB"])
            tried_keys: list[str] = []

            def fake_client(api_key: str, **_kw):
                return SimpleNamespace(api_key=api_key)

            def fake_call(client, _cfg, _contents, _schema):
                tried_keys.append(client.api_key)
                raise RuntimeError("404 models/nonexistent is not found")

            with (
                patch("ObyG.server.ocr_service.create_genai_client", side_effect=fake_client),
                patch.object(state._ocr, "call_gemini", side_effect=fake_call),
                patch("ObyG.server.ocr_service.time.sleep"),
            ):
                with self.assertRaises(RuntimeError):
                    state.reocr_page(0, regions=[[100, 100, 200, 200]])

            self.assertEqual(tried_keys, ["keyA"])

    def test_full_page_reocr_runs_onnx_once_while_rotating_keys(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from ObyG.ocr.local_ocr_pipeline import LocalOcrRequest
        from ObyG.ocr.onnx_detector import DetectedBox

        with tempfile.TemporaryDirectory() as tmp:
            state, _ = self._make_state(tmp, ["keyA", "keyB"])
            tried_keys: list[str] = []
            onnx_calls = {"n": 0}

            def fake_build_requests(*_args, **_kw):
                onnx_calls["n"] += 1
                return [
                    LocalOcrRequest(
                        contents=["img"],
                        schema=list[dict],
                        parse=lambda raw: (json.loads(raw), False),
                        boxes=[DetectedBox(10.0, 10.0, 100.0, 100.0, 0.9, "text_bubble")],
                    )
                ]

            def fake_client(api_key: str, **_kw):
                return SimpleNamespace(api_key=api_key)

            def fake_call(client, _cfg, _contents, _schema):
                tried_keys.append(client.api_key)
                if client.api_key == "keyA":
                    raise RuntimeError("429 Resource exhausted")
                return json.dumps([{"text": "全ページ成功", "box_2d": [10, 10, 100, 100]}])

            with (
                patch("ObyG.ocr.page_ocr.local_detector_supported", return_value=True),
                patch("ObyG.ocr.page_ocr.build_local_ocr_requests", side_effect=fake_build_requests),
                patch("ObyG.server.ocr_service.create_genai_client", side_effect=fake_client),
                patch.object(state._ocr, "call_gemini", side_effect=fake_call),
                patch("ObyG.server.ocr_service.time.sleep"),
            ):
                res = state.reocr_page(0, regions=None)

            self.assertEqual(onnx_calls["n"], 1)
            self.assertEqual(tried_keys, ["keyA", "keyB"])
            self.assertEqual(res["items"][0]["text"], "全ページ成功")


if __name__ == "__main__":
    unittest.main()
