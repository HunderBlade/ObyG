"""Tests for Đợt 1 PR #1 fixes: furigana export, per-block ruby, EN/digits, stop race, debug gate & JPEG SoM."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from ObyG.core import furigana
from ObyG.core import set_of_mark as som
from ObyG.core.batch_runner import OcrBatchRunner, PageResult
from ObyG.core.config import RuntimeBatchConfig, build_checkpoint_path, load_checkpoint
from ObyG.ui.ocr_workflow import OcrWorkflowMixin
from ObyG.ui.ruby_view import RubyViewMixin


def _blank(h: int = 1000, w: int = 800) -> np.ndarray:
    return np.full((h, w), 255, dtype=np.uint8)


def _draw_column(img: np.ndarray, x: int, y: int, chars: int, size: int = 24) -> None:
    step = int(size * 1.2)
    for k in range(chars):
        top = y + k * step
        img[top:top + size, x:x + size] = 0
        img[top + 4:top + size - 4, x + 4:x + size - 4] = 255


class _ExportHost(RubyViewMixin):
    def __init__(self, export_ruby: bool, ruby_view_visible: bool = False) -> None:
        self._export = export_ruby
        self.ruby_view_visible = ruby_view_visible
        self.ocr_results = {0: [{"id": 1, "text": "学校に行く"}]}
        self.page_ruby = {}
        self._take_furigana(0, [{"id": 1, "text": "学校《がっこう》に行く"}])

    def _export_furigana_selected(self) -> bool:
        return self._export


class _WorkflowHost(OcrWorkflowMixin):
    def __init__(self) -> None:
        self.is_running = False
        self.batch_runner = object()
        self.ocr_results = {0: [{"id": 1, "text": "学校に行く"}]}
        self.original_ocr_results = {0: [{"id": 1, "text": "学校に行く"}]}

    def after(self, _ms: int, fn):
        fn()


class TestCheckpointAndExportFurigana(unittest.TestCase):
    def test_checkpoint_path_uses_folder_name_and_path_hash(self) -> None:
        cp_dir = Path("D:/ObyG_Data/checkpoints")
        path = build_checkpoint_path(cp_dir, Path("D:/Manga/One Piece Vol 1"))
        self.assertRegex(path.name, r"^One_Piece_Vol_1_[0-9a-f]{8}\.json$")
        self.assertEqual(path.parent, cp_dir)

    def test_batch_flush_respects_export_furigana_while_checkpoint_keeps_ruby(self) -> None:
        for export_ruby, expected_out in ((False, "学校に行く"), (True, "学校《がっこう》に行く")):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                img = root / "001.png"
                img.write_bytes(b"img")
                out_file = root / "out.txt"
                cp_file = root / "chap_checkpoint.json"
                cfg = RuntimeBatchConfig(
                    api_key="k", model="m", thinking_level="high",
                    num_threads=1, export_furigana=export_ruby,
                )
                runner = OcrBatchRunner(
                    [img], out_file, cfg,
                    ocr_page_fn=lambda _p, _c: [{"id": 1, "text": "学校《がっこう》に行く"}],
                    checkpoint_file=cp_file,
                    request_delay=0.0,
                    clear_on_complete=False,
                )
                runner.start()
                self.assertTrue(runner.wait(timeout=5.0))
                self.assertIn(expected_out, out_file.read_text(encoding="utf-8"))
                self.assertNotIn("《》" if not export_ruby else "NOPE", out_file.read_text(encoding="utf-8"))
                cp = load_checkpoint(cp_file)
                self.assertEqual(cp.pages["001.png"][0]["text"], "学校《がっこう》に行く")

    def test_edit_export_respects_export_furigana_toggle(self) -> None:
        self.assertEqual(_ExportHost(False)._export_results()[0][0]["text"], "学校に行く")
        self.assertEqual(_ExportHost(True)._export_results()[0][0]["text"], "学校《がっこう》に行く")


class TestPerBlockFuriganaAndKana(unittest.TestCase):
    def test_clean_pairs_allows_kana_bases(self) -> None:
        pairs = furigana.clean_pairs([
            {"base": "マスター", "reading": "ごしゅじんさま"},
            {"base": "おまえ", "reading": "おれ"},
        ])
        self.assertEqual(pairs, [("マスター", "ごしゅじんさま"), ("おまえ", "おれ")])

    def test_dropped_sfx_ruby_does_not_leak_and_reordered_panels_do_not_swap(self) -> None:
        img = _blank()
        # Left panel (x=150), Right panel (x=550)
        _draw_column(img, 150, 200, 4)
        _draw_column(img, 550, 200, 4)
        page = som.find_columns(img)
        raw = json.dumps([
            {
                "marks": [], "box_2d": [50, 50, 120, 150], "text": "相棒",
                "columns": [{"marks": [], "text": "相棒"}],
                "sfx": True, "incidental": False,
                "ruby": [{"base": "相棒", "reading": "ゴミ"}],
            },
            {
                "marks": [2], "box_2d": [180, 140, 360, 200], "text": "相棒だ",
                "columns": [{"marks": [2], "text": "相棒だ"}],
                "sfx": False, "incidental": False,
                "ruby": [{"base": "相棒", "reading": "タロウ"}],
            },
            {
                "marks": [1], "box_2d": [180, 540, 360, 600], "text": "相棒よ",
                "columns": [{"marks": [1], "text": "相棒よ"}],
                "sfx": False, "incidental": False,
                "ruby": [{"base": "相棒", "reading": "あいぼう"}],
            },
        ])
        items, _ = som.resolve_response(raw, page)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["text"], "相棒《あいぼう》よ")
        self.assertEqual(items[1]["text"], "相棒《タロウ》だ")


class TestEnglishAndDigits(unittest.TestCase):
    def test_latin_multiline_not_split_and_center_digits_kept(self) -> None:
        img = _blank()
        _draw_column(img, 350, 400, 3)
        page = som.find_columns(img)
        raw = json.dumps([
            {
                "marks": [1], "box_2d": [380, 340, 520, 420], "text": "Wait a second!",
                "columns": [{"marks": [1], "text": "Wait"}, {"marks": [1], "text": "a second!"}],
                "sfx": False, "incidental": False, "ruby": [],
            },
            {
                "marks": [], "box_2d": [420, 450, 480, 530], "text": "1999",
                "columns": [], "sfx": False, "incidental": False, "ruby": [],
            },
            {
                "marks": [], "box_2d": [10, 480, 35, 520], "text": "12",
                "columns": [], "sfx": False, "incidental": False, "ruby": [],
            },
        ])
        items, _ = som.resolve_response(raw, page)
        texts = [it["text"] for it in items]
        self.assertIn("Wait a second!", texts)
        self.assertIn("1999", texts)
        self.assertNotIn("12", texts)


class TestStopRaceAndDebugAndJpeg(unittest.TestCase):
    def test_late_page_completed_callback_ignored_after_stop(self) -> None:
        host = _WorkflowHost()
        host._on_runner_page_completed(
            PageResult(page_index=0, filename="001.png", items=[{"id": 1, "text": "学校《がっこう》に行く"}], attempts=0, elapsed_sec=1.0)
        )
        self.assertEqual(host.ocr_results[0][0]["text"], "学校に行く")

    def test_runner_in_flight_count_returns_to_zero_on_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / "001.png"
            img.write_bytes(b"img")
            cfg = RuntimeBatchConfig(api_key="k", model="m", thinking_level="high", num_threads=1)
            runner = OcrBatchRunner(
                [img], root / "out.txt", cfg,
                ocr_page_fn=lambda _p, _c: (_ for _ in ()).throw(RuntimeError("boom")),
                request_delay=0.0,
            )
            runner.start()
            runner.stop()
            runner.wait(timeout=2.0)
            for t in runner._threads:
                t.join(timeout=2.0)
            self.assertEqual(runner._in_flight_count, 0)

    def test_save_raw_response_requires_obyg_debug_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dbg = Path(tmp) / "debug"
            img = Path(tmp) / "chap" / "001.png"
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("OBYG_DEBUG", None)
                som.save_raw_response(dbg, img, "{}")
                self.assertFalse((dbg / "chap" / "001.png.json").exists())
            with patch.dict(os.environ, {"OBYG_DEBUG": "1"}):
                som.save_raw_response(dbg, img, "{}")
                self.assertTrue((dbg / "chap" / "001.png.json").exists())

    def test_build_request_uses_jpeg_for_marked_image(self) -> None:
        img = _blank(600, 500)
        _draw_column(img, 250, 150, 5)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.png"
            Image.fromarray(img).save(path)
            req = som.build_request(path, 900, furigana=True)
        self.assertIsNotNone(req)
        self.assertEqual(req.contents[3].inline_data.mime_type, "image/jpeg")


if __name__ == "__main__":
    unittest.main()
