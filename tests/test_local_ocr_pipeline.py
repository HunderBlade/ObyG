"""Tests for the 2-image (clean + numbered ONNX boxes) OCR pipeline."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from ObyG.workspace.config import PROMPT_MODE_MANGA_JP_EN, PROMPT_MODE_MANGA_JP_SFX, PROMPT_MODE_MANGA_VI
from ObyG.ocr.local_ocr_pipeline import (
    LocalOcrRequest,
    _place_label_rect,
    build_local_ocr_request,
    local_detector_supported,
)
from ObyG.ocr.onnx_detector import DetectedBox
from ObyG.ocr.prompts import CROP_OCR_PROMPT


def test_local_detector_supported_modes() -> None:
    with patch("ObyG.ocr.local_ocr_pipeline.onnx_detector_available", return_value=True):
        assert local_detector_supported(PROMPT_MODE_MANGA_JP_EN) is True
        assert local_detector_supported(PROMPT_MODE_MANGA_JP_SFX) is True
        assert local_detector_supported(PROMPT_MODE_MANGA_VI) is False

    with patch("ObyG.ocr.local_ocr_pipeline.onnx_detector_available", return_value=False):
        assert local_detector_supported(PROMPT_MODE_MANGA_JP_EN) is False


def test_build_local_ocr_request_returns_none_when_no_boxes(tmp_path: Path) -> None:
    img_path = tmp_path / "blank.png"
    Image.new("RGB", (400, 600), (255, 255, 255)).save(img_path)

    with patch("ObyG.ocr.local_ocr_pipeline.detect_page_boxes", return_value=[]):
        req = build_local_ocr_request(img_path, target_size=900)
    assert req is None


def test_build_local_ocr_request_sends_two_images_and_preserves_gemini_order(tmp_path: Path) -> None:
    img_path = tmp_path / "page.png"
    Image.new("RGB", (1000, 1000), (255, 255, 255)).save(img_path)

    detected = [
        DetectedBox(500.0, 100.0, 700.0, 400.0, 0.92, "text_bubble", bubble_box=(480.0, 80.0, 720.0, 420.0)),
        DetectedBox(100.0, 600.0, 300.0, 800.0, 0.85, "text_free", bubble_box=None),
    ]

    with patch("ObyG.ocr.local_ocr_pipeline.detect_page_boxes", return_value=detected):
        req = build_local_ocr_request(img_path, target_size=900, furigana=True, include_sfx=True)

    assert isinstance(req, LocalOcrRequest)
    assert len(req.boxes) == 2
    assert len(req.contents) == 5  # [label1, clean_img, label2, marked_img, prompt]
    assert "Image 1" in req.contents[0]
    assert "Image 2" in req.contents[2]
    assert req.contents[1].inline_data.mime_type == "image/jpeg"
    assert req.contents[3].inline_data.mime_type == "image/jpeg"
    with Image.open(io.BytesIO(req.contents[3].inline_data.data)) as marked_img:
        assert max(marked_img.size) <= 768

    # Gemini returns box #2 before box #1 (and repeats #2) -> parser preserves #2 then #1 and deduplicates
    raw_response = json.dumps(
        [
            {"id": 2, "text": "ドゴォォ", "ruby": [], "is_sfx": True},
            {"id": 1, "text": "漢字だ", "ruby": [{"base": "漢字", "reading": "かんじ"}], "is_sfx": False},
            {"id": 2, "text": "ドゴォォ", "ruby": [], "is_sfx": True},
            {"id": 3, "text": "ノイズ", "ruby": [], "is_sfx": False},
        ]
    )
    items, has_invalid = req.parse(raw_response)
    assert has_invalid is False
    assert len(items) == 2
    assert items[0]["text"] == "[SFX] ドゴォォ"
    assert items[0]["box_2d"] == [600, 100, 800, 300]
    assert items[1]["text"] == "漢字《かんじ》だ"
    assert items[1]["box_2d"] == [100, 500, 400, 700]


def test_parse_skips_free_sfx_and_keeps_bubble_text_when_include_sfx_false(tmp_path: Path) -> None:
    img_path = tmp_path / "page.png"
    Image.new("RGB", (1000, 1000), (255, 255, 255)).save(img_path)

    detected = [
        DetectedBox(100.0, 600.0, 160.0, 700.0, 0.90, "text_bubble", bubble_box=(80.0, 580.0, 180.0, 720.0)),
        DetectedBox(300.0, 600.0, 450.0, 800.0, 0.85, "text_free", bubble_box=None),
    ]

    with patch("ObyG.ocr.local_ocr_pipeline.detect_page_boxes", return_value=detected):
        req = build_local_ocr_request(img_path, target_size=900, furigana=True, include_sfx=False)

    assert req is not None
    assert "SFX EXCLUSION" in req.contents[-1]

    raw_response = json.dumps(
        [
            {"id": 1, "text": "まぁ", "ruby": [], "is_sfx": True},
            {"id": 2, "text": "スパァァァン", "ruby": [], "is_sfx": True},
        ]
    )
    items, has_invalid = req.parse(raw_response)
    assert has_invalid is False
    assert len(items) == 1
    assert items[0]["text"] == "まぁ"


def test_box_2d_to_pixel_crop_converts_ymin_xmin_ymax_xmax() -> None:
    from ObyG.server.ocr_service import _box_2d_to_pixel_crop

    assert _box_2d_to_pixel_crop([400, 750, 700, 950], 651, 923) == (488, 369, 618, 646)


def test_place_label_rect_avoids_overlapping_close_badges() -> None:
    placed: list[tuple[int, int, int, int]] = []
    r1 = _place_label_rect(100, 100, 220, 220, 24, 18, 500, 700, placed)
    placed.append(r1)
    r2 = _place_label_rect(105, 102, 225, 222, 24, 18, 500, 700, placed)
    ix = max(0, min(r1[2], r2[2]) - max(r1[0], r2[0]))
    iy = max(0, min(r1[3], r2[3]) - max(r1[1], r2[1]))
    assert ix * iy == 0


def test_crop_ocr_prompt_warns_against_numerical_id_order() -> None:
    assert "NOT the reading order" in CROP_OCR_PROMPT
    assert "NEVER blindly output `1, 2, 3" in CROP_OCR_PROMPT
