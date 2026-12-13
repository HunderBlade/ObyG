"""Unit tests for whole-chapter Gemini translation, chunking, reconciliation, and cancellation."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
import unittest

from ObyG.translation.translator import (
    TRANSLATION_CHUNK_MAX_PAGES,
    build_translation_chunks,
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
        self.assertEqual(len(chunks), 3)
        self.assertEqual(len(chunks[0]), TRANSLATION_CHUNK_MAX_PAGES)
        self.assertEqual(len(chunks[1]), TRANSLATION_CHUNK_MAX_PAGES)
        self.assertEqual(len(chunks[2]), 4)  # 85 - 1 empty = 84 pages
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
        ocr_results = {p: [{"id": 1, "text": f"台詞{p}"}] for p in range(45)}

        def handler(kwargs, call_num: int):
            contents = kwargs["contents"]
            if call_num == 1:
                pages = [{"page_index": p, "lines": [f"Thoại {p}"]} for p in range(40)]
            else:
                self.assertIn("NGỮ CẢNH CÁC CÂU THOẠI TRƯỚC ĐÓ", contents)
                self.assertIn("Thoại 39", contents)
                pages = [{"page_index": p, "lines": [f"Thoại {p}"]} for p in range(40, 45)]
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
        self.assertEqual(len(res.completed_pages), 45)
        self.assertEqual(res.translations[0], ["Thoại 0"])
        self.assertEqual(res.translations[44], ["Thoại 44"])
        self.assertEqual(len(client.models.calls), 2)

    def test_translate_chapter_cancel_preserves_completed_chunks(self) -> None:
        ocr_results = {p: [{"id": 1, "text": f"台詞{p}"}] for p in range(45)}
        cancel_event = threading.Event()

        def handler(_kwargs, call_num: int):
            if call_num == 1:
                cancel_event.set()
                pages = [{"page_index": p, "lines": [f"Thoại {p}"]} for p in range(40)]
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
        self.assertEqual(len(res.completed_pages), 40)
        self.assertEqual(len(res.failed_pages), 5)
        self.assertEqual(res.translations[0], ["Thoại 0"])

    def test_translate_chapter_error_preserves_partial_results_and_sanitizes_key(self) -> None:
        ocr_results = {p: [{"id": 1, "text": f"台詞{p}"}] for p in range(45)}

        def handler(_kwargs, call_num: int):
            if call_num == 1:
                pages = [{"page_index": p, "lines": [f"Thoại {p}"]} for p in range(40)]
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
        self.assertEqual(len(res.completed_pages), 40)
        self.assertEqual(len(res.failed_pages), 5)


if __name__ == "__main__":
    unittest.main()
