"""Unit tests for whole-chapter Gemini translation, chunking, reconciliation, and cancellation."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
import unittest

from ObyG.editor.export import derive_bilingual_export_paths
from ObyG.translation.translator import (
    TRANSLATION_CHUNK_MAX_PAGES,
    build_translation_chunks,
    build_translation_system_prompt,
    parse_translation_response,
    reconcile_page_translations,
    translate_chapter,
)


class _FakeModels:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict] = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return self._handler(kwargs, len(self.calls))


class _FakeClient:
    def __init__(self, handler) -> None:
        self.models = _FakeModels(handler)


class TestTranslatorCore(unittest.TestCase):
    def test_build_translation_chunks_skips_empty_pages_and_chunks_over_40(self) -> None:
        ocr_results = {0: []}
        for p in range(1, 86):
            if p == 10:
                ocr_results[p] = [{"id": 1, "text": "   "}]
            else:
                ocr_results[p] = [{"id": 1, "text": f"セリフ{p}"}]

        chunks = build_translation_chunks(ocr_results)
        self.assertEqual(len(chunks), 5)
        for chunk in chunks[:-1]:
            self.assertEqual(len(chunk), TRANSLATION_CHUNK_MAX_PAGES)
        self.assertEqual(len(chunks[-1]), 4)  # 85 - 1 empty = 84 pages
        self.assertNotIn(0, chunks[0])
        self.assertNotIn(10, chunks[0])

    def test_parse_translation_response_handles_fenced_json(self) -> None:
        raw = '```json\n{"pages": [{"page_index": 0, "lines": ["Xin chào", "Đi thôi"]}]}\n```'
        parsed = parse_translation_response(raw)
        self.assertEqual(parsed, {0: ["Xin chào", "Đi thôi"]})

    def test_reconcile_page_translations_pads_short_and_truncates_long(self) -> None:
        jp_items = [{"id": 1, "text": "A"}, {"id": 2, "text": "B"}, {"id": 3, "text": "C"}]
        aligned_short, exact_short = reconcile_page_translations(jp_items, ["Một"])
        self.assertFalse(exact_short)
        self.assertEqual(aligned_short, ["Một", "", ""])

        aligned_long, exact_long = reconcile_page_translations(jp_items, ["1", "2", "3", "4"])
        self.assertFalse(exact_long)
        self.assertEqual(aligned_long, ["1", "2", "3"])

        aligned_ok, exact_ok = reconcile_page_translations(jp_items, ["1", "2", "3"])
        self.assertTrue(exact_ok)
        self.assertEqual(aligned_ok, ["1", "2", "3"])

    def test_translate_chapter_multi_chunk_passes_rolling_context(self) -> None:
        chunk_size = TRANSLATION_CHUNK_MAX_PAGES
        total_pages = chunk_size + 5
        ocr_results = {p: [{"id": 1, "text": f"台詞{p}"}] for p in range(total_pages)}

        def handler(kwargs, call_num: int):
            contents = kwargs["contents"]
            if call_num == 1:
                pages = [{"page_index": p, "lines": [f"Thoại {p}"]} for p in range(chunk_size)]
            else:
                self.assertIn("NGỮ CẢNH CÁC CÂU THOẠI TRƯỚC ĐÓ", contents)
                self.assertIn(f"Thoại {chunk_size - 1}", contents)
                pages = [{"page_index": p, "lines": [f"Thoại {p}"]} for p in range(chunk_size, total_pages)]
            return SimpleNamespace(text=json.dumps({"pages": pages}, ensure_ascii=False))

        client = _FakeClient(handler)
        res = translate_chapter(
            client=client,
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            supports_thinking=True,
            ocr_results=ocr_results,
        )
        self.assertFalse(res.cancelled)
        self.assertIsNone(res.error_message)
        self.assertEqual(len(res.completed_pages), total_pages)
        self.assertEqual(res.translations[0], ["Thoại 0"])
        self.assertEqual(res.translations[total_pages - 1], [f"Thoại {total_pages - 1}"])
        self.assertEqual(len(client.models.calls), 2)

    def test_translate_chapter_cancel_preserves_completed_chunks(self) -> None:
        chunk_size = TRANSLATION_CHUNK_MAX_PAGES
        total_pages = chunk_size + 5
        ocr_results = {p: [{"id": 1, "text": f"台詞{p}"}] for p in range(total_pages)}
        cancel_event = threading.Event()

        def handler(_kwargs, call_num: int):
            if call_num == 1:
                cancel_event.set()
                pages = [{"page_index": p, "lines": [f"Thoại {p}"]} for p in range(chunk_size)]
                return SimpleNamespace(text=json.dumps({"pages": pages}, ensure_ascii=False))
            raise AssertionError("Should not run second chunk after cancellation")

        client = _FakeClient(handler)
        res = translate_chapter(
            client=client,
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            supports_thinking=True,
            ocr_results=ocr_results,
            cancel_event=cancel_event,
        )
        self.assertTrue(res.cancelled)
        self.assertEqual(len(res.completed_pages), chunk_size)
        self.assertEqual(len(res.failed_pages), 5)
        self.assertEqual(res.translations[0], ["Thoại 0"])

    def test_translate_chapter_error_preserves_partial_results_and_sanitizes_key(self) -> None:
        chunk_size = TRANSLATION_CHUNK_MAX_PAGES
        total_pages = chunk_size + 5
        ocr_results = {p: [{"id": 1, "text": f"台詞{p}"}] for p in range(total_pages)}

        def handler(_kwargs, call_num: int):
            if call_num == 1:
                pages = [{"page_index": p, "lines": [f"Thoại {p}"]} for p in range(chunk_size)]
                return SimpleNamespace(text=json.dumps({"pages": pages}, ensure_ascii=False))
            raise RuntimeError("API failure with key AIzaSecretKey123456")

        client = _FakeClient(handler)
        res = translate_chapter(
            client=client,
            model="gemini-3.5-flash-lite",
            thinking_level="high",
            supports_thinking=True,
            ocr_results=ocr_results,
            api_key="AIzaSecretKey123456",
        )
        self.assertIsNotNone(res.error_message)
        self.assertNotIn("AIzaSecretKey123456", res.error_message)
        self.assertEqual(len(res.completed_pages), chunk_size)
        self.assertEqual(len(res.failed_pages), 5)

    def test_multilingual_translation_prompts_and_export_suffixes(self) -> None:
        from pathlib import Path

        ko_prompt = build_translation_system_prompt(honorifics_mode="keep", source_language="ko")
        self.assertIn("tiếng Hàn", ko_prompt)
        self.assertIn("oppa, hyung", ko_prompt)
        self.assertNotIn("-san, -kun", ko_prompt)

        zh_prompt = build_translation_system_prompt(source_language="zh")
        self.assertIn("tiếng Trung", zh_prompt)
        self.assertNotIn("-san, -kun", zh_prompt)

        en_prompt = build_translation_system_prompt(source_language="en")
        self.assertIn("tiếng Anh", en_prompt)
        self.assertNotIn("-san, -kun", en_prompt)

        self.assertEqual(
            derive_bilingual_export_paths(Path("ch01.txt"), "jp"),
            (Path("ch01_jap.txt"), Path("ch01_vi.txt")),
        )
        self.assertEqual(
            derive_bilingual_export_paths(Path("ch01.txt"), "en"),
            (Path("ch01_en.txt"), Path("ch01_vi.txt")),
        )
        self.assertEqual(
            derive_bilingual_export_paths(Path("ch01.txt"), "zh"),
            (Path("ch01_zh.txt"), Path("ch01_vi.txt")),
        )
        self.assertEqual(
            derive_bilingual_export_paths(Path("ch01.txt"), "ko"),
            (Path("ch01_ko.txt"), Path("ch01_vi.txt")),
        )

        auto_prompt = build_translation_system_prompt(source_language="auto")
        self.assertIn("NGÔN NGỮ NGUỒN TỰ NHẬN DIỆN", auto_prompt)
        self.assertIn("tú/usted", auto_prompt)
        self.assertNotIn("-san, -kun", auto_prompt)

        self.assertEqual(
            derive_bilingual_export_paths(Path("ch01.txt"), "auto"),
            (Path("ch01_src.txt"), Path("ch01_vi.txt")),
        )
        self.assertEqual(
            derive_bilingual_export_paths(Path("ch01_src.txt"), "auto"),
            (Path("ch01_src.txt"), Path("ch01_vi.txt")),
        )

        jp_to_en_prompt = build_translation_system_prompt(
            honorifics_mode="keep", source_language="jp", target_language="en"
        )
        self.assertIn("English", jp_to_en_prompt)
        self.assertIn("Tanaka-san", jp_to_en_prompt)

        self.assertEqual(
            derive_bilingual_export_paths(Path("ch01.txt"), "jp", target_language="en"),
            (Path("ch01_jap.txt"), Path("ch01_en.txt")),
        )

    def test_translate_chapter_injects_initial_context_tail(self) -> None:
        client = _FakeClient(
            lambda _kwargs, _call: SimpleNamespace(
                text=json.dumps({"pages": [{"page_index": 0, "lines": ["Khỏe không?"]}]})
            )
        )
        res = translate_chapter(
            client=client,
            model="gemini-2.5-flash",
            thinking_level="off",
            supports_thinking=True,
            ocr_results={0: [{"id": 1, "text": "元気か？"}]},
            initial_context_tail=[("おはよう", "Chào buổi sáng.")],
        )
        self.assertEqual(res.translations, {0: ["Khỏe không?"]})
        contents = client.models.calls[0]["contents"]
        self.assertIn("NGỮ CẢNH CÁC CÂU THOẠI TRƯỚC ĐÓ", contents)
        self.assertIn("おはよう", contents)
        self.assertIn("Chào buổi sáng.", contents)

    def test_prompts_enforce_standard_punctuation_and_linked_lines(self) -> None:
        vi_prompt = build_translation_system_prompt()
        self.assertIn("~~", vi_prompt)
        self.assertIn("--", vi_prompt)
        self.assertIn("chuẩn của văn bản tiếng Việt", vi_prompt)
        self.assertIn("KHÔNG thêm dấu chấm `.` ở cuối dòng đang nối", vi_prompt)

        en_prompt = build_translation_system_prompt(target_language="en")
        self.assertIn("~~", en_prompt)
        self.assertIn("--", en_prompt)
        self.assertIn("do NOT add a trailing period `.` to the non-final continuing line", en_prompt)

    def test_reconcile_page_translations_sanitizes_punctuation(self) -> None:
        cases = [
            ({"text": "遊びに行こう〜"}, "Đi chơi nha~~", "Đi chơi nha"),
            ({"text": "遊びに行こう〜！"}, "Đi chơi nha~~!", "Đi chơi nha!"),
            ({"text": "遊びに行こう！〜"}, "Đi chơi nha!~~", "Đi chơi nha!"),
            ({"text": "待って――"}, "Khoan đã--", "Khoan đã..."),
            ({"text": "待って—"}, "Khoan đã —", "Khoan đã..."),
            ({"text": "待って…――"}, "Khoan đã...--", "Khoan đã..."),
            ({"text": "待って――！"}, "Khoan đã--!", "Khoan đã...!"),
            ({"text": "ダメ――やめて！"}, "Không--đừng làm vậy!", "Không... đừng làm vậy!"),
            ({"text": "――わざとじゃない。"}, "--tôi không cố ý.", "...tôi không cố ý."),
            ({"text": "田中さんが言った。"}, "Tanaka-san nói vậy.", "Tanaka-san nói vậy."),
            ({"text": "もし明日雨が降ったら"}, "Nếu ngày mai trời mưa", "Nếu ngày mai trời mưa"),
            ({"text": "[SFX] ドン〜"}, "[SFX] Ầm~~", "[SFX] Ầm"),
        ]
        jp_items = [item for item, _, _ in cases]
        raw_lines = [raw for _, raw, _ in cases]
        expected = [exp for _, _, exp in cases]

        aligned, exact = reconcile_page_translations(jp_items, raw_lines)
        self.assertTrue(exact)
        self.assertEqual(aligned, expected)

    def test_open_checkpoint_and_exit_edit_clear_last_translation_context(self) -> None:
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from ObyG.server.state import ServerAppState
        from ObyG.translation.translator import TranslationResult
        from ObyG.workspace.checkpoints import save_checkpoint

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_file = root / "config.json"
            cp_dir = root / "checkpoints"
            cp_dir.mkdir()
            cp_ch2 = cp_dir / "ch2.json"
            save_checkpoint(
                cp_ch2,
                {"001.png": [{"id": 1, "text": "おはよう"}]},
                source_dir=str(root / "ch2_imgs"),
                chapter_name="Chap 2",
            )

            st = ServerAppState(config_file=cfg_file, checkpoints_dir=cp_dir)
            st.update_config(
                {
                    "api_key": "AIzaFakeKey1234567890",
                    "translation_context_enabled": True,
                    "translation_context_text": "Stale Setup Context",
                }
            )
            st.doc.image_files = [root / "ch1_imgs" / "001.png"]
            st.doc.has_page_images = [False]
            st.doc.ocr_results = {0: [{"id": 1, "text": "やあ"}]}
            st._workspace.open_checkpoint()
            st._workspace.has_ocr_results = True

            seen_contexts: list[str] = []
            done = threading.Event()

            def _fake_translate(**kwargs):
                seen_contexts.append(kwargs.get("custom_context", ""))
                done.set()
                return TranslationResult(
                    translations={0: ["Chào."]},
                    completed_pages={0},
                )

            def _wait_idle() -> None:
                deadline = threading.Event()
                for _ in range(100):
                    if not st.is_translating:
                        return
                    deadline.wait(0.05)

            with patch("ObyG.server.translation_service.translate_chapter", side_effect=_fake_translate):
                st.start_translation(scope="chapter", context_text="Chapter 1 lore")
                self.assertTrue(done.wait(timeout=5.0))
                _wait_idle()

            self.assertEqual(seen_contexts, ["Chapter 1 lore"])
            self.assertEqual(st._last_translation_settings.get("context_text"), "Chapter 1 lore")

            st.open_checkpoint(str(cp_ch2))
            self.assertEqual(st._last_translation_settings, {})

            done.clear()
            with patch("ObyG.server.translation_service.translate_chapter", side_effect=_fake_translate):
                st.start_translation(scope="chapter", context_text="")
                self.assertTrue(done.wait(timeout=5.0))
                _wait_idle()

            self.assertEqual(seen_contexts, ["Chapter 1 lore", ""])
            self.assertEqual(st._last_translation_settings.get("context_text"), "")

            st._last_translation_settings["context_text"] = "temp"
            st.exit_edit_mode()
            self.assertEqual(st._last_translation_settings, {})


if __name__ == "__main__":
    unittest.main()
