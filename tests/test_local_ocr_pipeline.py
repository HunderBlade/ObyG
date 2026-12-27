"""Tests for the 2-image (clean + numbered ONNX boxes) OCR pipeline."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from ObyG.workspace.config import (
    PROMPT_MODE_MANGA_JP_EN,
    PROMPT_MODE_MANGA_JP_SFX,
    PROMPT_MODE_MANGA_VI,
)
from ObyG.ocr.local_ocr_pipeline import (
    LocalOcrRequest,
    _place_label_rect,
    build_local_ocr_requests,
    local_detector_supported,
    partition_boxes_into_webtoon_bands,
)
from ObyG.ocr.onnx_detector import DetectedBox
from ObyG.ocr.prompts import CROP_OCR_PROMPT


def test_local_detector_supported_modes() -> None:
    with patch("ObyG.ocr.local_ocr_pipeline.onnx_detector_available", return_value=True):
        assert local_detector_supported(PROMPT_MODE_MANGA_JP_EN, "jp") is True
        assert local_detector_supported(PROMPT_MODE_MANGA_JP_SFX, "jp") is True
        assert local_detector_supported(PROMPT_MODE_MANGA_VI, "vi") is True
        assert local_detector_supported("", "ko") is True

    with patch("ObyG.ocr.local_ocr_pipeline.onnx_detector_available", return_value=False):
        assert local_detector_supported(PROMPT_MODE_MANGA_JP_EN, "jp") is False


def test_build_local_ocr_request_returns_none_when_no_boxes(tmp_path: Path) -> None:
    img_path = tmp_path / "blank.png"
    Image.new("RGB", (400, 600), (255, 255, 255)).save(img_path)

    with patch("ObyG.ocr.local_ocr_pipeline.detect_page_boxes", return_value=[]):
        reqs = build_local_ocr_requests(img_path, target_size=900)
    assert reqs == []


def test_build_local_ocr_request_sends_two_images_and_preserves_gemini_order(tmp_path: Path) -> None:
    img_path = tmp_path / "page.png"
    Image.new("RGB", (1000, 1000), (255, 255, 255)).save(img_path)

    detected = [
        DetectedBox(500.0, 100.0, 700.0, 400.0, 0.92, "text_bubble", bubble_box=(480.0, 80.0, 720.0, 420.0)),
        DetectedBox(100.0, 600.0, 300.0, 800.0, 0.85, "text_free", bubble_box=None),
    ]

    with patch("ObyG.ocr.local_ocr_pipeline.detect_page_boxes", return_value=detected):
        reqs = build_local_ocr_requests(img_path, target_size=900, furigana=True, include_sfx=True)
    req = reqs[0]

    assert isinstance(req, LocalOcrRequest)
    assert len(req.boxes) == 2
    assert len(req.contents) == 5  # [label1, clean_img, label2, marked_img, prompt]
    assert "Image 1" in req.contents[0]
    assert "Image 2" in req.contents[2]
    assert req.contents[1].inline_data.mime_type == "image/jpeg"
    assert req.contents[3].inline_data.mime_type == "image/jpeg"
    with Image.open(io.BytesIO(req.contents[3].inline_data.data)) as marked_img:
        assert max(marked_img.size) <= 1024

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
        reqs = build_local_ocr_requests(img_path, target_size=900, furigana=True, include_sfx=False)
    req = reqs[0] if reqs else None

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
    from ObyG.ocr.page_ocr import box_2d_to_pixel_crop as _box_2d_to_pixel_crop

    assert _box_2d_to_pixel_crop([400, 750, 700, 950], 651, 923) == (488, 369, 618, 646)


def test_place_label_rect_avoids_overlapping_close_badges() -> None:
    placed: list[tuple[int, int, int, int]] = []
    r1 = _place_label_rect(100, 100, 220, 220, 24, 18, 500, 700, placed)
    placed.append(r1)
    r2 = _place_label_rect(105, 102, 225, 222, 24, 18, 500, 700, placed)
    ix = max(0, min(r1[2], r2[2]) - max(r1[0], r2[0]))
    iy = max(0, min(r1[3], r2[3]) - max(r1[1], r2[1]))
    assert ix * iy == 0


def test_crop_ocr_prompt_decouples_sequential_boxes_from_reading_order() -> None:
    assert "STRICT SEQUENTIAL `boxes`" in CROP_OCR_PROMPT
    assert "SEPARATE `reading_order`" in CROP_OCR_PROMPT


def test_multilingual_build_local_ocr_requests_and_webtoon_tiling(tmp_path: Path) -> None:
    img_path = tmp_path / "webtoon.png"
    Image.new("RGB", (800, 4000), (255, 255, 255)).save(img_path)

    detected = [
        DetectedBox(100.0, 120.0, 400.0, 280.0, 0.90, "text_bubble"),
        DetectedBox(200.0, 1950.0, 520.0, 2120.0, 0.88, "text_bubble"),
        DetectedBox(150.0, 3600.0, 500.0, 3820.0, 0.91, "text_bubble"),
    ]
    bands = partition_boxes_into_webtoon_bands(detected, 800, 4000)
    assert len(bands) >= 2
    assert sum(len(b[2]) for b in bands) == len(detected)

    with patch("ObyG.ocr.local_ocr_pipeline.detect_page_boxes", return_value=detected):
        reqs = build_local_ocr_requests(
            img_path,
            target_size=900,
            source_language="ko",
            reading_direction="ltr",
            include_sfx=False,
        )

    assert len(reqs) == len(bands)
    assert "Korean manhwa" in reqs[0].contents[-1]
    assert "Left-to-Right, Top-to-Bottom" in reqs[0].contents[-1]
    assert '"ruby": []' in reqs[0].contents[-1]

    # Parse last band and verify coordinates map back to full-page 0..1000 space
    last_req = reqs[-1]
    raw_last = json.dumps([{"id": 1, "text": "안녕하세요", "ruby": [], "is_sfx": False}])
    items, has_invalid = last_req.parse(raw_last)
    assert has_invalid is False
    assert len(items) == 1
    assert items[0]["text"] == "안녕하세요"
    assert items[0]["box_2d"] == [900, 188, 955, 625]


def test_auto_language_prompt_preserves_spanish_diacritics_and_disables_ruby(tmp_path: Path) -> None:
    img_path = tmp_path / "es_page.png"
    Image.new("RGB", (600, 900), color="white").save(img_path)
    detected = [DetectedBox(100.0, 100.0, 400.0, 300.0, 0.92, "text_bubble")]

    with patch("ObyG.ocr.local_ocr_pipeline.detect_page_boxes", return_value=detected):
        reqs = build_local_ocr_requests(
            img_path,
            target_size=900,
            source_language="auto",
            reading_direction="ltr",
            include_sfx=False,
        )

    assert len(reqs) == 1
    prompt_text = reqs[0].contents[-1]
    assert "auto-detect source language" in prompt_text
    assert "¿, ¡, ñ" in prompt_text
    assert "without translating or anglicizing" in prompt_text
    assert '"ruby": []' in prompt_text
    assert "Left-to-Right, Top-to-Bottom" in prompt_text


def test_parse_crop_response_rescues_unboxed_sfx_when_include_sfx_enabled() -> None:
    from ObyG.ocr.local_ocr_pipeline import _parse_crop_response

    boxes = [DetectedBox(100.0, 100.0, 300.0, 200.0, 0.9, "text_bubble")]
    raw = (
        '['
        '{"id": 1, "text": "いくぞ", "ruby": [], "is_sfx": false},'
        '{"id": 0, "text": "バンッ", "ruby": [], "is_sfx": true, "box_2d": [220, 400, 380, 620]}'
        ']'
    )
    items, parse_failed = _parse_crop_response(raw, boxes, 1000, 1000, False, True)
    assert parse_failed is False
    assert items == [
        {"text": "いくぞ", "box_2d": [100, 100, 200, 300]},
        {"text": "[SFX] バンッ", "box_2d": [220, 400, 380, 620]},
    ]


def test_parse_crop_response_ignores_id_zero_when_include_sfx_disabled() -> None:
    from ObyG.ocr.local_ocr_pipeline import _parse_crop_response

    boxes = [DetectedBox(100.0, 100.0, 300.0, 200.0, 0.9, "text_bubble")]
    raw = (
        '['
        '{"id": 1, "text": "いくぞ", "ruby": [], "is_sfx": false},'
        '{"id": 0, "text": "バンッ", "ruby": [], "is_sfx": true, "box_2d": [220, 400, 380, 620]}'
        ']'
    )
    items, parse_failed = _parse_crop_response(raw, boxes, 1000, 1000, False, False)
    assert parse_failed is False
    assert items == [{"text": "いくぞ", "box_2d": [100, 100, 200, 300]}]


def test_parse_crop_response_deduplicates_rescued_sfx_by_text_or_overlap() -> None:
    from ObyG.ocr.local_ocr_pipeline import _parse_crop_response

    boxes = [DetectedBox(100.0, 100.0, 300.0, 200.0, 0.9, "text_free")]
    raw = (
        '['
        '{"id": 1, "text": "ドン", "ruby": [], "is_sfx": true},'
        # Duplicate text
        '{"id": 0, "text": "[SFX] ドン", "ruby": [], "is_sfx": true, "box_2d": [500, 500, 600, 600]},'
        # High box overlap with box 1 ([100, 100, 200, 300])
        '{"id": 0, "text": "ドンッ", "ruby": [], "is_sfx": true, "box_2d": [105, 105, 195, 295]},'
        # Distinct SFX -> kept
        '{"id": 0, "text": "ゴゴゴ", "ruby": [], "is_sfx": true, "box_2d": [400, 100, 520, 250]}'
        ']'
    )
    items, parse_failed = _parse_crop_response(raw, boxes, 1000, 1000, False, True)
    assert parse_failed is False
    assert items == [
        {"text": "[SFX] ドン", "box_2d": [100, 100, 200, 300]},
        {"text": "[SFX] ゴゴゴ", "box_2d": [400, 100, 520, 250]},
    ]


def test_build_local_ocr_requests_passes_include_sfx_and_rescue_prompt(tmp_path: Path) -> None:
    from ObyG.ocr.prompts import build_crop_ocr_prompt

    prompt_jp = build_crop_ocr_prompt(source_language="jp", reading_direction="rtl", include_sfx=True)
    assert "rescued_sfx" in prompt_jp
    assert "box_2d" in prompt_jp
    assert "sign" in prompt_jp.lower() or "clothing" in prompt_jp.lower()

    img_path = tmp_path / "sfx_page.png"
    Image.new("RGB", (600, 900), color="white").save(img_path)
    detected = [DetectedBox(100.0, 100.0, 400.0, 300.0, 0.92, "text_bubble")]

    with patch("ObyG.ocr.local_ocr_pipeline.detect_page_boxes", return_value=detected) as mock_detect:
        build_local_ocr_requests(
            img_path,
            target_size=900,
            source_language="jp",
            reading_direction="rtl",
            include_sfx=True,
        )
    assert mock_detect.call_args.kwargs.get("include_sfx") is True


def test_parse_crop_response_orders_rescued_sfx_by_reading_direction() -> None:
    from ObyG.ocr.local_ocr_pipeline import _parse_crop_response

    boxes = [
        DetectedBox(600.0, 100.0, 800.0, 200.0, 0.9, "text_bubble"),  # right
        DetectedBox(100.0, 100.0, 300.0, 200.0, 0.9, "text_bubble"),  # left
    ]
    # Gemini emits id=0 at the end, in the middle horizontally (xmin=400, xmax=500)
    raw = (
        '['
        '{"id": 1, "text": "右", "ruby": [], "is_sfx": false},'
        '{"id": 2, "text": "左", "ruby": [], "is_sfx": false},'
        '{"id": 0, "text": "ザッ", "ruby": [], "is_sfx": true, "box_2d": [100, 400, 200, 500]}'
        ']'
    )
    rtl_items, _ = _parse_crop_response(raw, boxes, 1000, 1000, False, True, reading_direction="rtl")
    assert [it["text"] for it in rtl_items] == ["右", "[SFX] ザッ", "左"]

    ltr_raw = (
        '['
        '{"id": 2, "text": "Left", "ruby": [], "is_sfx": false},'
        '{"id": 1, "text": "Right", "ruby": [], "is_sfx": false},'
        '{"id": 0, "text": "BAM", "ruby": [], "is_sfx": true, "box_2d": [100, 400, 200, 500]}'
        ']'
    )
    ltr_items, _ = _parse_crop_response(ltr_raw, boxes, 1000, 1000, False, True, reading_direction="ltr")
    assert [it["text"] for it in ltr_items] == ["Left", "[SFX] BAM", "Right"]


def test_place_label_rect_avoids_overlapping_adjacent_boxes() -> None:
    box_above = (40, 20, 260, 80)
    badge = _place_label_rect(40, 82, 160, 280, 24, 18, 500, 700, [], other_boxes=[box_above])
    ix = max(0, min(badge[2], box_above[2]) - max(badge[0], box_above[0]))
    iy = max(0, min(badge[3], box_above[3]) - max(badge[1], box_above[1]))
    assert ix * iy == 0


def test_draw_numbered_boxes_uses_distinct_colors_for_adjacent_boxes() -> None:
    from ObyG.ocr.local_ocr_pipeline import _draw_numbered_boxes
    from ObyG.ocr.onnx_detector import DetectedBox

    canvas = Image.new("RGB", (400, 400), (255, 255, 255))
    boxes = [
        DetectedBox(40.0, 40.0, 160.0, 140.0, 0.9, "text_bubble", bubble_box=(30.0, 30.0, 170.0, 150.0)),
        DetectedBox(40.0, 180.0, 160.0, 280.0, 0.9, "text_bubble", bubble_box=(30.0, 170.0, 170.0, 290.0)),
    ]
    drawn = _draw_numbered_boxes(canvas, boxes, max_side=400, pad_furigana=False)
    # Bottom-right border pixel of each box (away from badge) should have distinct non-white RGB colors
    c1 = drawn.getpixel((160, 140))
    c2 = drawn.getpixel((160, 280))
    assert c1 != (255, 255, 255)
    assert c2 != (255, 255, 255)
    assert c1 != c2


def test_crop_ocr_prompt_enforces_strict_box_boundary() -> None:
    from ObyG.ocr.prompts import build_crop_ocr_prompt

    assert "STRICT BOX BOUNDARY" in build_crop_ocr_prompt("jp", "rtl")
    assert "STRICT BOX BOUNDARY" in build_crop_ocr_prompt("en", "ltr")
    assert "STRICT SEQUENTIAL `boxes`" in build_crop_ocr_prompt("jp", "rtl")
    assert "reading_order" in build_crop_ocr_prompt("en", "ltr")


def test_parse_crop_response_decoupled_dict_preserves_box_binding_and_reading_order() -> None:
    from ObyG.ocr.local_ocr_pipeline import _parse_crop_response

    # Mirrors boxes 12 (こ), 13 (ボソ floating), 14 (小宮です… speech bubble)
    b12 = DetectedBox(100.0, 300.0, 140.0, 380.0, 0.9, "text_bubble", bubble_box=(90.0, 290.0, 150.0, 390.0))
    b13 = DetectedBox(160.0, 420.0, 200.0, 520.0, 0.85, "text_free")
    b14 = DetectedBox(60.0, 400.0, 140.0, 620.0, 0.95, "text_bubble", bubble_box=(50.0, 390.0, 150.0, 630.0))
    raw = json.dumps({
        "boxes": [
            {"id": 1, "text": "こ", "ruby": [], "is_sfx": False},
            {"id": 2, "text": "ボソボソ", "ruby": [], "is_sfx": True},
            {"id": 3, "text": "小宮です…よろしくお願いします…", "ruby": [], "is_sfx": False},
        ],
        "reading_order": [1, 3, 2],
        "rescued_sfx": [],
    })
    items, parse_failed = _parse_crop_response(raw, [b12, b13, b14], 1000, 1000, False, True)
    assert parse_failed is False
    assert [it["text"] for it in items] == ["こ", "小宮です…よろしくお願いします…", "[SFX] ボソボソ"]
    # Verify each text stayed strictly bound to its own ONNX box_2d
    assert items[0]["box_2d"] == [300, 100, 380, 140]
    assert items[1]["box_2d"] == [400, 60, 620, 140]
    assert items[2]["box_2d"] == [420, 160, 520, 200]


def test_parse_crop_response_decoupled_reading_order_fallback_and_rescued_sfx() -> None:
    from ObyG.ocr.local_ocr_pipeline import _parse_crop_response

    b1 = DetectedBox(600.0, 100.0, 800.0, 200.0, 0.9, "text_bubble")
    b2 = DetectedBox(100.0, 100.0, 300.0, 200.0, 0.9, "text_bubble")
    # Duplicate, out-of-range, bool, and omitted id=2 in reading_order must not drop b2
    raw = json.dumps({
        "boxes": [
            {"id": 1, "text": "右", "ruby": [], "is_sfx": False},
            {"id": 2, "text": "左", "ruby": [], "is_sfx": False},
        ],
        "reading_order": [1, 1, 99, True],
        "rescued_sfx": [
            {"text": "ザッ", "box_2d": [100, 400, 200, 500]},
            {"text": "ザッ", "box_2d": [100, 400, 200, 500]},
        ],
    })
    items_sfx, _ = _parse_crop_response(raw, [b1, b2], 1000, 1000, False, True, reading_direction="rtl")
    assert [it["text"] for it in items_sfx] == ["右", "[SFX] ザッ", "左"]

    items_no_sfx, _ = _parse_crop_response(raw, [b1, b2], 1000, 1000, False, False, reading_direction="rtl")
    assert [it["text"] for it in items_no_sfx] == ["右", "左"]


def test_draw_numbered_boxes_clamps_edge_touching_box_on_downscale() -> None:
    from ObyG.ocr.local_ocr_pipeline import _draw_numbered_boxes

    canvas = Image.new("RGB", (2000, 3000), (255, 255, 255))
    edge_box = DetectedBox(1999.5, 100.0, 2000.0, 200.0, 0.9, "text_free")
    drawn = _draw_numbered_boxes(canvas, [edge_box], max_side=1280, pad_furigana=False)
    assert drawn.size[1] == 1280


def test_parse_crop_response_strips_markdown_json_fences() -> None:
    from ObyG.ocr.local_ocr_pipeline import _parse_crop_response

    b1 = DetectedBox(100.0, 100.0, 200.0, 200.0, 0.9, "text_bubble")
    fenced = '```json\n{"boxes": [{"id": 1, "text": "OK", "ruby": [], "is_sfx": false}], "reading_order": [1], "rescued_sfx": []}\n```'
    items, has_invalid = _parse_crop_response(fenced, [b1], 1000, 1000, False, True)
    assert has_invalid is False
    assert [it["text"] for it in items] == ["OK"]


def test_parse_crop_response_inserts_rescued_sfx_near_same_panel_anchor() -> None:
    from ObyG.ocr.local_ocr_pipeline import _parse_crop_response

    r_top = DetectedBox(600.0, 50.0, 900.0, 150.0, 0.9, "text_bubble")
    r_bot = DetectedBox(600.0, 400.0, 900.0, 500.0, 0.9, "text_bubble")
    l_top = DetectedBox(100.0, 50.0, 400.0, 150.0, 0.9, "text_bubble")
    raw = json.dumps({
        "boxes": [
            {"id": 1, "text": "右1", "ruby": [], "is_sfx": False},
            {"id": 2, "text": "右2", "ruby": [], "is_sfx": False},
            {"id": 3, "text": "左1", "ruby": [], "is_sfx": False},
        ],
        "reading_order": [1, 2, 3],
        "rescued_sfx": [
            {"text": "ドン", "box_2d": [200, 100, 300, 350]},
        ],
    })
    items, has_invalid = _parse_crop_response(raw, [r_top, r_bot, l_top], 1000, 1000, False, True, reading_direction="rtl")
    assert has_invalid is False
    assert [it["text"] for it in items] == ["右1", "右2", "左1", "[SFX] ドン"]


def test_deduplicate_band_items_removes_overlapping_webtoon_duplicates() -> None:
    from ObyG.ocr.local_ocr_pipeline import deduplicate_band_items

    items = [
        {"text": "[SFX] ドン", "box_2d": [450, 100, 500, 300]},
        {"text": "[SFX] ドン", "box_2d": [455, 105, 502, 298]},
        {"text": "別文字", "box_2d": [600, 100, 650, 300]},
    ]
    deduped = deduplicate_band_items(items)
    assert [it["text"] for it in deduped] == ["[SFX] ドン", "別文字"]


def test_supports_part_media_resolution() -> None:
    from ObyG.ocr.local_ocr_pipeline import supports_part_media_resolution

    assert supports_part_media_resolution("gemini-3.5-flash-lite") is True
    assert supports_part_media_resolution("gemini-4-hydrogen") is True
    assert supports_part_media_resolution("models/gemini-3.0-flash") is True
    assert supports_part_media_resolution("gemini-2.5-flash") is False
    assert supports_part_media_resolution("") is False


def test_build_local_ocr_requests_applies_asymmetric_media_resolution_and_dense_size(tmp_path: Path) -> None:
    from google.genai import types

    img_path = tmp_path / "dense_jp.png"
    Image.new("RGB", (1800, 2600), color="white").save(img_path)
    detected = [DetectedBox(100.0, 100.0, 400.0, 300.0, 0.92, "text_bubble")]

    with patch("ObyG.ocr.local_ocr_pipeline.detect_page_boxes", return_value=detected):
        reqs_g3 = build_local_ocr_requests(
            img_path,
            target_size=900,
            source_language="jp",
            reading_direction="rtl",
            model="gemini-3.5-flash-lite",
        )
        reqs_g25 = build_local_ocr_requests(
            img_path,
            target_size=900,
            source_language="jp",
            reading_direction="rtl",
            model="gemini-2.5-flash",
        )

    img1_part_g3 = reqs_g3[0].contents[1]
    img2_part_g3 = reqs_g3[0].contents[3]
    assert img1_part_g3.media_resolution.level == types.PartMediaResolutionLevel.MEDIA_RESOLUTION_HIGH
    assert img2_part_g3.media_resolution.level == types.PartMediaResolutionLevel.MEDIA_RESOLUTION_MEDIUM

    # Clean JP furigana image should be encoded with min side >= 1440
    import io

    clean_img = Image.open(io.BytesIO(img1_part_g3.inline_data.data))
    assert min(clean_img.size) >= 1440

    img1_part_g25 = reqs_g25[0].contents[1]
    img2_part_g25 = reqs_g25[0].contents[3]
    assert img1_part_g25.media_resolution is None
    assert img2_part_g25.media_resolution is None
