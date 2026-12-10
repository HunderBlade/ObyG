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

from ObyG.core import set_of_mark as som  # noqa: E402
from ObyG.core import text_boxes  # noqa: E402
from ObyG.core.batch_runner import OcrBatchRunner  # noqa: E402
from ObyG.core.config import (  # noqa: E402
    DEFAULT_PAGES_PER_REQUEST,
    MAX_PAGES_PER_REQUEST,
    AppConfig,
    RuntimeBatchConfig,
    load_config,
    normalize_pages_per_request,
    save_config,
)
from ObyG.core.prompts import (  # noqa: E402
    BatchSomRubyPage,
    MultiRegionCropEntry,
    build_multi_page_plain_prompt,
    build_multi_page_som_prompt,
    build_multi_region_crop_prompt,
    parse_multi_page_raw_sections,
    parse_multi_region_response,
)
from ObyG.ui.ocr_workflow import OcrWorkflowMixin  # noqa: E402
from test_text_boxes import blank, draw_column  # noqa: E402


class TestPagesPerRequestConfigAndParsers(unittest.TestCase):
    def test_normalize_pages_per_request_and_round_trip(self) -> None:
        self.assertEqual(DEFAULT_PAGES_PER_REQUEST, 3)
        self.assertEqual(normalize_pages_per_request(None), 3)
        self.assertEqual(normalize_pages_per_request(True), 3)
        self.assertEqual(normalize_pages_per_request(0), 3)
        self.assertEqual(normalize_pages_per_request(-5), 3)
        self.assertEqual(normalize_pages_per_request("bad"), 3)
        self.assertEqual(normalize_pages_per_request(1), 1)
        self.assertEqual(normalize_pages_per_request("4"), 4)
        self.assertEqual(normalize_pages_per_request(99), MAX_PAGES_PER_REQUEST)

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            save_config(cfg_path, AppConfig(pages_per_request=4))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.pages_per_request, 4)

    def test_multi_page_and_multi_region_parsers(self) -> None:
        self.assertIn("PAGE 0", build_multi_page_plain_prompt("BASE", 3))
        self.assertIn("PAGE 2", build_multi_page_som_prompt("BASE", 3))
        self.assertIn("REGION 3", build_multi_region_crop_prompt("BASE", 3))

        raw_pages = '```json\n[{"page_index": 0, "items": [{"box_2d": [1, 2, 3, 4], "text": "A"}]}, {"page_index": 2, "items": []}, {"page_index": 99, "items": []}]\n```'
        sections = parse_multi_page_raw_sections(raw_pages, page_count=3)
        self.assertEqual(set(sections.keys()), {0, 2})
        self.assertEqual(json.loads(sections[0])[0]["text"], "A")
        self.assertEqual(json.loads(sections[2]), [])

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


class TestBatchRunnerMultiImage(unittest.TestCase):
    def test_batch_runner_groups_pages_and_falls_back_only_for_missing(self) -> None:
        pages = [Path(f"p{i}.png") for i in range(9)]
        batch_calls: list[list[str]] = []
        single_calls: list[str] = []

        def fake_batch(paths: list[Path], _cfg: RuntimeBatchConfig):
            names = [p.name for p in paths]
            batch_calls.append(names)
            if names == ["p3.png", "p4.png", "p5.png"]:
                # Simulate p4.png missing/invalid while p3 and p5 are valid
                return {
                    0: ([{"id": 1, "text": "ok-p3.png"}], False),
                    1: ([], True),
                    2: ([{"id": 1, "text": "ok-p5.png"}], False),
                }
            return {
                idx: ([{"id": 1, "text": f"ok-{p.name}"}], False)
                for idx, p in enumerate(paths)
            }

        def fake_single(path: Path, _cfg: RuntimeBatchConfig):
            single_calls.append(path.name)
            return [{"id": 1, "text": f"single-{path.name}"}]

        with tempfile.TemporaryDirectory() as tmp:
            cp_file = Path(tmp) / "cp.json"
            runner = OcrBatchRunner(
                image_files=pages,
                initial_config=RuntimeBatchConfig(
                    api_key="AIzaDummyKey",
                    model="gemini-3.5-flash-lite",
                    thinking_level="high",
                    num_threads=1,
                    pages_per_request=3,
                ),
                ocr_page_fn=fake_single,
                ocr_batch_fn=fake_batch,
                checkpoint_file=cp_file,
                request_delay=0.0,
                sleep_slice=0.005,
                clear_on_complete=False,
            )
            runner.start()
            self.assertTrue(runner.wait(timeout=10.0))

        self.assertEqual(len(batch_calls), 3)
        self.assertEqual(single_calls, ["p4.png"])
        self.assertEqual(runner._results[0].items[0]["text"], "ok-p0.png")
        self.assertEqual(runner._results[4].items[0]["text"], "single-p4.png")
        self.assertEqual(runner._results[8].items[0]["text"], "ok-p8.png")

    def test_pages_per_request_one_uses_single_page_path(self) -> None:
        pages = [Path(f"p{i}.png") for i in range(4)]
        batch_calls: list = []
        single_calls: list[str] = []

        runner = OcrBatchRunner(
            image_files=pages,
            initial_config=RuntimeBatchConfig(
                api_key="AIzaDummyKey",
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
                pages_per_request=1,
            ),
            ocr_page_fn=lambda p, _c: single_calls.append(p.name) or [{"id": 1, "text": p.name}],
            ocr_batch_fn=lambda paths, _c: batch_calls.append(paths) or {},
            request_delay=0.0,
            sleep_slice=0.005,
        )
        runner.start()
        self.assertTrue(runner.wait(timeout=10.0))
        self.assertEqual(batch_calls, [])
        self.assertEqual(len(single_calls), 4)

    def test_exhausted_503_batch_falls_back_to_single_page_per_item(self) -> None:
        pages = [Path(f"p{i}.png") for i in range(3)]
        single_calls: list[str] = []
        fatal_errors: list[Exception] = []

        def failing_batch(_paths: list[Path], _cfg: RuntimeBatchConfig):
            raise RuntimeError("503 UNAVAILABLE. This model is currently experiencing high demand.")

        def single_ok(path: Path, _cfg: RuntimeBatchConfig):
            single_calls.append(path.name)
            return [{"id": 1, "text": f"ok-{path.name}"}]

        runner = OcrBatchRunner(
            image_files=pages,
            initial_config=RuntimeBatchConfig(
                api_key="AIzaDummyKey",
                model="gemini-3.5-flash-lite",
                thinking_level="high",
                num_threads=1,
                pages_per_request=3,
            ),
            ocr_page_fn=single_ok,
            ocr_batch_fn=failing_batch,
            on_fatal_error=fatal_errors.append,
            request_delay=0.0,
            max_retry_delay=0.1,
            sleep_slice=0.005,
            max_overload_retries=1,
        )
        runner.start()
        self.assertTrue(runner.wait(timeout=10.0))
        self.assertEqual(fatal_errors, [])
        self.assertEqual(single_calls, ["p0.png", "p1.png", "p2.png"])
        self.assertEqual(len(runner._results), 3)


@unittest.skipUnless(text_boxes.ink_refine_available(), "OpenCV not installed")
class TestSomMultiPageBuilder(unittest.TestCase):
    def test_build_multi_page_request_combines_clean_and_marked_pairs(self) -> None:
        img = blank()
        draw_column(img, 700, 200, 5)
        with tempfile.TemporaryDirectory() as tmp:
            p0 = Path(tmp) / "p0.png"
            p1 = Path(tmp) / "p1.png"
            Image.fromarray(img).convert("RGB").save(p0)
            Image.fromarray(img).convert("RGB").save(p1)

            req = som.build_multi_page_request([p0, p1], target_size=900, furigana=True, include_sfx=True)
            self.assertIsNotNone(req)
            self.assertEqual(set(req.slot_requests.keys()), {0, 1})
            self.assertEqual(req.plain_slots, [])
            self.assertEqual(req.schema, list[BatchSomRubyPage])
            self.assertEqual(req.contents[0], "PAGE 0 — IMAGE 1 (clean page):")
            self.assertEqual(req.contents[4], "PAGE 1 — IMAGE 1 (clean page):")
            self.assertIn("PAGE 0 through PAGE 1", req.contents[-1])


class TestMultiCropSingleRequest(unittest.TestCase):
    def test_multi_crop_sends_single_request_and_falls_back_for_missing_region(self) -> None:
        class _Host(OcrWorkflowMixin):
            def __init__(self, img_path: Path) -> None:
                self.is_edit_mode = True
                self.is_reocr_running = False
                self.current_img_index = 0
                self.image_files = [img_path]
                self.ocr_results = {0: [{"id": 1, "text": "既存の行", "box_2d": [10, 10, 50, 50]}]}
                self.edit_rows = [{"id": 1, "entry": SimpleNamespace(get=lambda: "既存の行")}]
                self.preview_meta = {"orig_size": (1000, 1000)}
                self.model_options = {}
                self.reocr_model_override = None
                self.reocr_thinking_override = None
                self.entry_api = SimpleNamespace(get=lambda: "AIzaDummyKey")
                self.combo_model = SimpleNamespace(get=lambda: "gemini-3.5-flash-lite")
                self.combo_thinking = SimpleNamespace(get=lambda: "high")
                self.combo_threads = SimpleNamespace(get=lambda: "1")
                self.combo_api_mode = SimpleNamespace(get=lambda: "Google AI Studio")
                self.combo_prompt_mode = SimpleNamespace(get=lambda: "Manga (JP / EN)")
                self.lbl_reocr_status = SimpleNamespace(configure=lambda **_kw: None)

            def after(self, _ms, fn):
                fn()

            def log(self, _msg: str) -> None:
                return None

            def _flush_typing_snapshot(self) -> None:
                return None

            def save_current_edit_text(self) -> None:
                return None

            def _validate_api_key(self, *_a) -> bool:
                return True

            def _build_runtime_config(self) -> RuntimeBatchConfig:
                return RuntimeBatchConfig(
                    api_key="AIzaDummyKey",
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

            # 1) All 3 regions returned in 1 combined request
            host = _Host(img_path)
            schemas_seen: list = []

            def fake_call_all(_client, _cfg, _contents, schema):
                schemas_seen.append(schema)
                return json.dumps(
                    [
                        {"region_index": 1, "texts": ["補1"]},
                        {"region_index": 2, "texts": []},
                        {"region_index": 3, "texts": ["補2"]},
                    ],
                    ensure_ascii=False,
                )

            with (
                patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=SimpleNamespace(close=lambda: None)),
                patch("ObyG.ui.ocr_workflow._call_gemini", side_effect=fake_call_all),
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
            ):
                host._run_single_page_ocr_worker(
                    0,
                    crop_box=(100, 100, 200, 200),
                    crop_boxes=[(100, 100, 200, 200), (300, 300, 400, 400), (500, 500, 600, 600)],
                )

            self.assertEqual(schemas_seen, [list[MultiRegionCropEntry]])
            self.assertEqual([it["text"] for it in host.ocr_results[0]], ["既存の行", "補1", "補2"])

            # 2) Region #2 missing -> 1 combined call + 1 fallback call only for region #2
            host2 = _Host(img_path)
            answers = [
                json.dumps([{"region_index": 1, "texts": ["A"]}, {"region_index": 3, "texts": ["C"]}]),
                '["B"]',
            ]
            with (
                patch("ObyG.ui.ocr_workflow.create_genai_client", return_value=SimpleNamespace(close=lambda: None)),
                patch("ObyG.ui.ocr_workflow._call_gemini", side_effect=lambda *_a, **_kw: answers.pop(0)),
                patch("ObyG.ui.ocr_workflow.threading.Thread", _ImmediateThread),
            ):
                host2._run_single_page_ocr_worker(
                    0,
                    crop_box=(100, 100, 200, 200),
                    crop_boxes=[(100, 100, 200, 200), (300, 300, 400, 400), (500, 500, 600, 600)],
                )

            self.assertEqual(answers, [])
            self.assertEqual([it["text"] for it in host2.ocr_results[0]], ["既存の行", "A", "B", "C"])


if __name__ == "__main__":
    unittest.main()
