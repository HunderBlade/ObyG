"""Unit tests for the local ONNX comic/manga text & bubble detector."""

from __future__ import annotations

import numpy as np
from PIL import Image

from ObyG.ocr.onnx_detector import (
    DetectedBox,
    _models_cache_dir,
    compute_webtoon_tile_slices,
    detect_page_boxes,
    letterbox_image,
    merge_and_group_detections,
    nms_boxes,
    pad_box_for_furigana,
    postprocess_rtdetr,
    postprocess_yolo11,
    sort_boxes_reading_order,
    unletterbox_boxes,
)


def test_letterbox_and_unletterbox_round_trip() -> None:
    img = Image.new("RGB", (800, 1200), (255, 255, 255))
    tensor, ratio, pad = letterbox_image(img, target_size=1024)
    assert tensor.shape == (1, 3, 1024, 1024)
    assert tensor.dtype == np.float32
    assert 0.0 <= float(tensor.min()) <= float(tensor.max()) <= 1.0

    # Original box [100, 200, 300, 600] -> forward -> unletterbox
    orig = np.array([[100.0, 200.0, 300.0, 600.0]], dtype=np.float32)
    px, py = pad
    scaled = np.array(
        [[orig[0, 0] * ratio + px, orig[0, 1] * ratio + py, orig[0, 2] * ratio + px, orig[0, 3] * ratio + py]],
        dtype=np.float32,
    )
    recovered = unletterbox_boxes(scaled, ratio, pad, (800, 1200))
    assert np.allclose(recovered, orig, atol=1.0)


def test_nms_boxes_suppresses_overlapping() -> None:
    boxes = np.array(
        [
            [10.0, 10.0, 100.0, 100.0],
            [14.0, 12.0, 102.0, 98.0],  # high IoU with 0
            [200.0, 200.0, 260.0, 280.0],
        ],
        dtype=np.float32,
    )
    scores = np.array([0.9, 0.7, 0.8], dtype=np.float32)
    keep = nms_boxes(boxes, scores, iou_threshold=0.5)
    assert keep == [0, 2]


def test_nms_boxes_suppresses_nested_box_with_low_iou() -> None:
    boxes = np.array(
        [
            [100.0, 100.0, 200.0, 300.0],  # outer box (area 20,000)
            [110.0, 120.0, 150.0, 260.0],  # inner box (area 5,600 -> IoU 0.28 < 0.45, IoS 1.0 >= 0.70)
        ],
        dtype=np.float32,
    )
    scores = np.array([0.85, 0.90], dtype=np.float32)
    keep = nms_boxes(boxes, scores, iou_threshold=0.45, containment_threshold=0.70)
    assert keep == [1]


def test_postprocess_rtdetr_splits_classes_and_filters_conf() -> None:
    labels = np.array([[0, 1, 2, 1]], dtype=np.int64)
    boxes = np.array(
        [
            [[10, 10, 200, 300], [30, 30, 120, 250], [400, 50, 480, 220], [500, 500, 550, 550]],
        ],
        dtype=np.float32,
    )
    scores = np.array([[0.85, 0.90, 0.75, 0.20]], dtype=np.float32)

    bubbles, texts = postprocess_rtdetr(labels, boxes, scores, conf_threshold=0.4)
    assert len(bubbles) == 1
    assert bubbles[0][:4] == (10.0, 10.0, 200.0, 300.0)
    assert len(texts) == 2
    assert texts[0].kind == "text_bubble"
    assert texts[1].kind == "text_free"


def test_postprocess_yolo11_parses_1x5xN() -> None:
    # Two candidates: one high-conf at center (512, 512) size 100x200, one low-conf
    out = np.zeros((1, 5, 3), dtype=np.float32)
    out[0, :, 0] = [512.0, 512.0, 100.0, 200.0, 0.88]
    out[0, :, 1] = [515.0, 512.0, 98.0, 198.0, 0.65]  # overlaps 0
    out[0, :, 2] = [100.0, 100.0, 50.0, 50.0, 0.15]  # below threshold

    dets = postprocess_yolo11(out, ratio=1.0, pad=(0.0, 0.0), orig_size=(1024, 1024), conf_threshold=0.35)
    assert len(dets) == 1
    d = dets[0]
    assert d.kind == "text_yolo"
    assert abs(d.x1 - 462.0) < 1e-3
    assert abs(d.y1 - 412.0) < 1e-3
    assert abs(d.x2 - 562.0) < 1e-3
    assert abs(d.y2 - 612.0) < 1e-3


def test_merge_and_group_detections_merges_nms_and_assigns_bubbles() -> None:
    bubbles = [(50.0, 50.0, 300.0, 400.0, 0.9)]
    rtdetr_texts = [
        DetectedBox(80.0, 90.0, 160.0, 320.0, 0.85, "text_bubble"),
        DetectedBox(500.0, 100.0, 580.0, 300.0, 0.80, "text_free"),
    ]
    yolo_texts = [
        DetectedBox(82.0, 92.0, 158.0, 318.0, 0.92, "text_yolo"),  # overlaps first -> wins NMS
        DetectedBox(200.0, 100.0, 260.0, 300.0, 0.78, "text_yolo"),  # inside same bubble
    ]
    merged = merge_and_group_detections(bubbles, rtdetr_texts, yolo_texts, page_w=800, page_h=1200)
    assert len(merged) == 3
    in_bubble = [b for b in merged if b.bubble_box is not None]
    assert len(in_bubble) == 2
    assert all(b.bubble_box == (50.0, 50.0, 300.0, 400.0) for b in in_bubble)


def test_pad_box_for_furigana_clamps_to_bubble_and_page() -> None:
    padded = pad_box_for_furigana(
        (100.0, 100.0, 200.0, 300.0),
        page_w=800,
        page_h=1200,
        bubble_box=(90.0, 80.0, 210.0, 320.0),
    )
    assert padded[0] >= 90.0
    assert padded[1] >= 80.0
    assert padded[2] <= 210.0
    assert padded[3] <= 320.0
    assert padded[2] - padded[0] > 100.0


def test_sort_boxes_reading_order_manga_right_to_left_top_to_bottom() -> None:
    gray = np.full((1200, 800), 255, dtype=np.uint8)
    left_box = DetectedBox(100.0, 100.0, 200.0, 300.0, 0.9, "text_bubble")
    right_box = DetectedBox(550.0, 120.0, 650.0, 320.0, 0.9, "text_bubble")
    lower_box = DetectedBox(550.0, 700.0, 650.0, 900.0, 0.9, "text_bubble")

    ordered = sort_boxes_reading_order([left_box, lower_box, right_box], gray)
    assert ordered == [right_box, left_box, lower_box]


def test_sort_boxes_reading_order_keeps_right_column_before_left_in_same_band() -> None:
    gray = np.full((1200, 800), 255, dtype=np.uint8)
    # Reproduces bottom panel: right (3 -> 4 -> 7 -> 8) before left (5 -> 6) even when 5 sits slightly higher than 7/8
    b3 = DetectedBox(680.0, 760.0, 740.0, 920.0, 0.9, "text_bubble")
    b4 = DetectedBox(500.0, 760.0, 570.0, 920.0, 0.9, "text_bubble")
    b7 = DetectedBox(420.0, 880.0, 490.0, 1080.0, 0.9, "text_bubble")
    b8 = DetectedBox(330.0, 930.0, 400.0, 1120.0, 0.9, "text_bubble")
    b5 = DetectedBox(150.0, 750.0, 210.0, 890.0, 0.9, "text_bubble")
    b6 = DetectedBox(40.0, 840.0, 120.0, 1040.0, 0.9, "text_bubble")

    ordered = sort_boxes_reading_order([b6, b8, b3, b5, b7, b4], gray)
    assert ordered == [b3, b4, b7, b8, b5, b6]


def test_sort_boxes_reading_order_topological_across_intermediate_box() -> None:
    gray = np.full((1200, 800), 255, dtype=np.uint8)
    # upper_left sits clearly above lower_right (even though an intermediate middle_right box sits between them)
    upper_left = DetectedBox(100.0, 100.0, 220.0, 260.0, 0.9, "text_bubble")
    middle_right = DetectedBox(500.0, 160.0, 620.0, 320.0, 0.9, "text_bubble")
    lower_right = DetectedBox(520.0, 480.0, 640.0, 640.0, 0.9, "text_bubble")

    ordered = sort_boxes_reading_order([lower_right, upper_left, middle_right], gray)
    assert ordered.index(upper_left) < ordered.index(lower_right)
    assert ordered == [middle_right, upper_left, lower_right]


def test_sort_boxes_reading_order_ltr_orders_left_before_right() -> None:
    gray = np.full((1200, 800), 255, dtype=np.uint8)
    left_box = DetectedBox(100.0, 120.0, 220.0, 280.0, 0.9, "text_bubble")
    right_box = DetectedBox(520.0, 100.0, 640.0, 260.0, 0.9, "text_bubble")
    lower_box = DetectedBox(120.0, 700.0, 240.0, 860.0, 0.9, "text_bubble")

    ordered = sort_boxes_reading_order([right_box, lower_box, left_box], gray, reading_direction="ltr")
    assert ordered == [left_box, right_box, lower_box]


def test_compute_webtoon_tile_slices_and_tiled_detect_page_boxes() -> None:
    assert compute_webtoon_tile_slices(800, 1600) == [(0, 1600)]
    slices = compute_webtoon_tile_slices(800, 4000)
    assert len(slices) >= 3
    assert slices[0][0] == 0
    assert slices[-1][1] == 4000
    for (a1, a2), (b1, b2) in zip(slices, slices[1:]):
        assert b1 < a2
        assert b2 > a2

    tall_img = Image.new("RGB", (800, 4000), (255, 255, 255))
    call_idx = {"n": 0}

    def fake_rtdetr(tile: Image.Image):
        idx = call_idx["n"]
        call_idx["n"] += 1
        return ([(90.0, 90.0 + idx * 10, 310.0, 260.0 + idx * 10, 0.9)], [])

    def fake_yolo(_tile: Image.Image):
        return [DetectedBox(100.0, 100.0, 300.0, 240.0, 0.85, "text_yolo")]

    from unittest.mock import patch

    with (
        patch("ObyG.ocr.onnx_detector._run_rtdetr", side_effect=fake_rtdetr),
        patch("ObyG.ocr.onnx_detector._run_yolo11", side_effect=fake_yolo),
    ):
        boxes = detect_page_boxes(tall_img, reading_direction="ltr")

    assert len(boxes) == len(slices)
    assert boxes[0].y1 < boxes[-1].y1
    assert boxes[-1].y1 > 2500.0


def test_models_cache_dir_uses_writable_data_dir_when_frozen() -> None:
    import os
    from pathlib import Path
    from unittest.mock import patch

    with patch.dict(os.environ, {"OBYG_MODELS_DIR": "", "OBYG_DATA_DIR": ""}, clear=False):
        frozen_dir = _models_cache_dir(is_frozen=True, local_appdata=r"C:\Users\alice\AppData\Local")
        assert frozen_dir == Path(r"C:\Users\alice\AppData\Local\ObyG\ObyG_Data\models")

    with patch.dict(os.environ, {"OBYG_MODELS_DIR": "", "OBYG_DATA_DIR": r"C:\tmp\obyg_custom"}, clear=False):
        assert _models_cache_dir(is_frozen=True) == Path(r"C:\tmp\obyg_custom\models")

    with patch.dict(os.environ, {"OBYG_MODELS_DIR": r"D:\onnx_cache"}, clear=False):
        assert _models_cache_dir(is_frozen=True) == Path(r"D:\onnx_cache")


def test_postprocess_rtdetr_lowers_free_text_threshold_when_configured() -> None:
    from ObyG.ocr.onnx_detector import SFX_RTDETR_FREE_CONF, postprocess_rtdetr

    labels = np.array([[0, 1, 2, 2]])
    boxes = np.array([
        [
            [10.0, 10.0, 200.0, 200.0],  # bubble score 0.25 -> skipped (<0.40)
            [20.0, 20.0, 100.0, 100.0],  # text_bubble score 0.25 -> skipped (<0.40)
            [300.0, 20.0, 420.0, 120.0],  # text_free score 0.25 -> kept when free_text_conf=0.22
            [300.0, 150.0, 420.0, 220.0],  # text_free score 0.15 -> skipped (<0.22)
        ]
    ])
    scores = np.array([[0.25, 0.25, 0.25, 0.15]])

    bubbles_default, texts_default = postprocess_rtdetr(labels, boxes, scores)
    assert bubbles_default == []
    assert texts_default == []

    bubbles_sfx, texts_sfx = postprocess_rtdetr(
        labels,
        boxes,
        scores,
        free_text_conf_threshold=SFX_RTDETR_FREE_CONF,
    )
    assert bubbles_sfx == []
    assert len(texts_sfx) == 1
    assert texts_sfx[0].kind == "text_free"
    assert texts_sfx[0].score == 0.25


def test_detect_page_boxes_passes_lower_thresholds_only_when_include_sfx() -> None:
    from unittest.mock import patch
    from PIL import Image
    from ObyG.ocr.onnx_detector import SFX_RTDETR_FREE_CONF, SFX_YOLO_CONF

    img = Image.new("RGB", (400, 600), "white")
    seen_rtdetr_kwargs: list[dict[str, object]] = []
    seen_yolo_kwargs: list[dict[str, object]] = []

    def fake_rtdetr(_img: Image.Image, **kwargs: object):
        seen_rtdetr_kwargs.append(dict(kwargs))
        return [], []

    def fake_yolo(_img: Image.Image, **kwargs: object):
        seen_yolo_kwargs.append(dict(kwargs))
        return []

    with (
        patch("ObyG.ocr.onnx_detector._run_rtdetr", side_effect=fake_rtdetr),
        patch("ObyG.ocr.onnx_detector._run_yolo11", side_effect=fake_yolo),
    ):
        detect_page_boxes(img, include_sfx=False)
        detect_page_boxes(img, include_sfx=True)

    assert len(seen_rtdetr_kwargs) == 2
    assert seen_rtdetr_kwargs[0].get("free_text_conf") is None
    assert seen_rtdetr_kwargs[1].get("free_text_conf") == SFX_RTDETR_FREE_CONF
    assert seen_yolo_kwargs[0].get("conf_threshold") != SFX_YOLO_CONF
    assert seen_yolo_kwargs[1].get("conf_threshold") == SFX_YOLO_CONF


def test_wbf_blends_coordinates_toward_yolo_and_boosts_agreed_score() -> None:
    bubbles = [(50.0, 50.0, 350.0, 450.0, 0.9)]
    # Identical normalized score (0.50 each): RT-DETR conf 0.70 ([0.40..1.0]->0.50), YOLO conf 0.675 ([0.35..1.0]->0.50)
    rtdetr_texts = [DetectedBox(100.0, 100.0, 200.0, 300.0, 0.70, "text_bubble")]
    yolo_texts = [DetectedBox(112.0, 106.0, 212.0, 306.0, 0.675, "text_yolo")]

    merged = merge_and_group_detections(bubbles, rtdetr_texts, yolo_texts, page_w=800, page_h=1200)
    assert len(merged) == 1
    fused = merged[0]
    # YOLO weight (1.2) > RT-DETR weight (1.0) -> blended x1 > midpoint (106.0)
    assert 106.0 < fused.x1 < 112.0
    assert 103.0 < fused.y1 < 106.0
    # Agreement boost raises score above single-model normalized baseline (0.50)
    assert fused.score > 0.50
    assert fused.bubble_box == (50.0, 50.0, 350.0, 450.0)
    assert fused.kind == "text_bubble"


def test_single_model_low_confidence_in_bubble_is_filtered_when_sfx_off() -> None:
    bubbles = [(50.0, 50.0, 450.0, 550.0, 0.9)]
    # RT-DETR 0.45 -> norm 0.083 (< 0.30); YOLO large in-bubble 0.40 -> norm 0.077 (< 0.30)
    rtdetr_texts = [
        DetectedBox(80.0, 80.0, 180.0, 220.0, 0.45, "text_bubble"),
        DetectedBox(250.0, 80.0, 350.0, 220.0, 0.85, "text_bubble"),  # strong single-model -> kept
    ]
    yolo_texts = [
        DetectedBox(80.0, 280.0, 260.0, 480.0, 0.40, "text_yolo"),  # large in-bubble low-conf -> dropped
    ]

    merged = merge_and_group_detections(
        bubbles, rtdetr_texts, yolo_texts, page_w=800, page_h=1200, include_sfx=False
    )
    assert len(merged) == 1
    assert abs(merged[0].x1 - 250.0) < 1e-3


def test_yolo_rescues_small_and_off_bubble_text() -> None:
    bubbles = [(50.0, 50.0, 300.0, 300.0, 0.9)]
    yolo_texts = [
        # Small box inside bubble: 30x40 = 1200 / (800*1200) = 0.00125 <= 0.008; conf 0.42 -> norm 0.108 >= 0.08
        DetectedBox(100.0, 100.0, 130.0, 140.0, 0.42, "text_yolo"),
        # Off-bubble box: outside bubble; conf 0.42 -> norm 0.108 >= 0.08
        DetectedBox(500.0, 500.0, 650.0, 700.0, 0.42, "text_yolo"),
    ]

    merged = merge_and_group_detections(
        bubbles, [], yolo_texts, page_w=800, page_h=1200, include_sfx=False
    )
    assert len(merged) == 2


def test_include_sfx_preserves_low_conf_off_bubble_detections() -> None:
    rtdetr_texts = [DetectedBox(400.0, 100.0, 520.0, 240.0, 0.25, "text_free")]
    yolo_texts = [DetectedBox(100.0, 600.0, 250.0, 760.0, 0.25, "text_yolo")]

    merged = merge_and_group_detections(
        [], rtdetr_texts, yolo_texts, page_w=800, page_h=1200, include_sfx=True
    )
    assert len(merged) == 2


def test_fusion_deduplicates_nested_and_overlapping_clusters() -> None:
    # A large box and a smaller nested box from different models with IoS >= 0.70 should merge into 1
    rtdetr_texts = [DetectedBox(100.0, 100.0, 260.0, 340.0, 0.80, "text_free")]
    yolo_texts = [DetectedBox(115.0, 120.0, 220.0, 310.0, 0.88, "text_yolo")]

    merged = merge_and_group_detections([], rtdetr_texts, yolo_texts, page_w=800, page_h=1200)
    assert len(merged) == 1


def test_detect_page_boxes_runs_parallel_on_cpu_and_sequential_on_dml() -> None:
    import threading
    from unittest.mock import patch

    img = Image.new("RGB", (400, 600), "white")
    barrier = threading.Barrier(2, timeout=1.5)
    seq_active = {"count": 0, "max_concurrent": 0}

    def fake_rtdetr_parallel(_img: Image.Image, **_kwargs: object):
        barrier.wait()
        return [], [DetectedBox(20.0, 20.0, 120.0, 80.0, 0.85, "text_free")]

    def fake_yolo_parallel(_img: Image.Image, **_kwargs: object):
        barrier.wait()
        return [DetectedBox(22.0, 22.0, 118.0, 78.0, 0.88, "text_yolo")]

    with (
        patch("ObyG.ocr.onnx_detector._should_run_parallel", return_value=True),
        patch("ObyG.ocr.onnx_detector._run_rtdetr", side_effect=fake_rtdetr_parallel),
        patch("ObyG.ocr.onnx_detector._run_yolo11", side_effect=fake_yolo_parallel),
    ):
        boxes = detect_page_boxes(img)
    assert len(boxes) == 1

    def fake_rtdetr_seq(_img: Image.Image, **_kwargs: object):
        seq_active["count"] += 1
        seq_active["max_concurrent"] = max(seq_active["max_concurrent"], seq_active["count"])
        seq_active["count"] -= 1
        return [], [DetectedBox(20.0, 20.0, 120.0, 80.0, 0.85, "text_free")]

    def fake_yolo_seq(_img: Image.Image, **_kwargs: object):
        seq_active["count"] += 1
        seq_active["max_concurrent"] = max(seq_active["max_concurrent"], seq_active["count"])
        seq_active["count"] -= 1
        return [DetectedBox(22.0, 22.0, 118.0, 78.0, 0.88, "text_yolo")]

    with (
        patch("ObyG.ocr.onnx_detector._should_run_parallel", return_value=False),
        patch("ObyG.ocr.onnx_detector._run_rtdetr", side_effect=fake_rtdetr_seq),
        patch("ObyG.ocr.onnx_detector._run_yolo11", side_effect=fake_yolo_seq),
    ):
        boxes_seq = detect_page_boxes(img)
    assert len(boxes_seq) == 1
    assert seq_active["max_concurrent"] == 1


def test_pad_box_for_furigana_clamps_floating_sfx_and_neighbors() -> None:
    # Floating SFX (bubble_box=None) uses tighter padding and clamps against adjacent speech bubble
    sfx = (160.0, 420.0, 200.0, 520.0)
    neighbor_bubble = (60.0, 400.0, 150.0, 620.0)
    padded = pad_box_for_furigana(
        sfx,
        page_w=800,
        page_h=1200,
        bubble_box=None,
        neighbor_boxes=[neighbor_bubble],
    )
    assert padded[0] >= neighbor_bubble[2] + 1.0
    assert padded[0] <= sfx[0]
    assert padded[2] - sfx[2] <= 2.5


def test_sort_boxes_reading_order_keeps_spatial_rtl_order_with_floating_sfx() -> None:
    gray = np.full((1200, 800), 255, dtype=np.uint8)
    b1 = DetectedBox(680.0, 60.0, 760.0, 260.0, 0.9, "text_bubble", bubble_box=(670.0, 50.0, 770.0, 270.0))
    b3 = DetectedBox(520.0, 60.0, 560.0, 140.0, 0.85, "text_free")
    b4 = DetectedBox(520.0, 150.0, 560.0, 220.0, 0.85, "text_free")
    b5 = DetectedBox(400.0, 60.0, 440.0, 220.0, 0.85, "text_free")
    b2 = DetectedBox(140.0, 80.0, 220.0, 240.0, 0.95, "text_bubble", bubble_box=(130.0, 70.0, 230.0, 250.0))

    ordered_top = sort_boxes_reading_order([b2, b5, b4, b3, b1], gray, reading_direction="rtl")
    assert ordered_top == [b1, b3, b4, b5, b2]

    b6 = DetectedBox(680.0, 420.0, 760.0, 620.0, 0.9, "text_bubble", bubble_box=(670.0, 410.0, 770.0, 630.0))
    b9 = DetectedBox(320.0, 420.0, 360.0, 520.0, 0.85, "text_free")
    b7 = DetectedBox(210.0, 420.0, 270.0, 600.0, 0.95, "text_bubble", bubble_box=(200.0, 410.0, 280.0, 610.0))
    b8 = DetectedBox(100.0, 420.0, 170.0, 640.0, 0.95, "text_bubble", bubble_box=(90.0, 410.0, 180.0, 650.0))

    ordered_mid = sort_boxes_reading_order([b8, b7, b9, b6], gray, reading_direction="rtl")
    assert ordered_mid == [b6, b9, b7, b8]


def test_sort_boxes_reading_order_avoids_cycle_with_floating_sfx_and_bubbles() -> None:
    gray = np.full((600, 500), 255, dtype=np.uint8)
    a = DetectedBox(100.0, 150.0, 200.0, 300.0, 0.9, "text_bubble", bubble_box=(100.0, 150.0, 200.0, 300.0))
    b = DetectedBox(210.0, 10.0, 280.0, 155.0, 0.85, "text_free")
    c = DetectedBox(210.0, 150.0, 310.0, 300.0, 0.9, "text_bubble", bubble_box=(210.0, 150.0, 310.0, 300.0))
    d = DetectedBox(100.0, 10.0, 180.0, 155.0, 0.85, "text_free")
    e = DetectedBox(150.0, 350.0, 250.0, 450.0, 0.9, "text_bubble", bubble_box=(150.0, 350.0, 250.0, 450.0))

    ordered = sort_boxes_reading_order([a, b, c, d, e], gray, reading_direction="rtl")
    assert ordered[-1] == e
    assert ordered.index(b) < ordered.index(c)
    assert ordered.index(d) < ordered.index(a)


def test_compute_spread_tile_slices_and_tiled_detect_page_boxes() -> None:
    from unittest.mock import patch

    from ObyG.ocr.onnx_detector import compute_spread_tile_slices

    assert compute_spread_tile_slices(800, 1200) == [(0, 800)]
    assert compute_spread_tile_slices(1000, 1000) == [(0, 1000)]

    slices = compute_spread_tile_slices(2400, 1600)
    assert len(slices) == 2
    assert slices[0][0] == 0
    assert slices[1][1] == 2400
    assert slices[1][0] < slices[0][1]

    spread_img = Image.new("RGB", (2400, 1600), (255, 255, 255))
    rt_calls: list[tuple[int, int]] = []
    yo_calls: list[tuple[int, int]] = []

    def fake_rtdetr(img: Image.Image, **_kwargs: object):
        rt_calls.append(img.size)
        return [], [DetectedBox(100.0, 200.0, 260.0, 400.0, 0.9, "text_free")]

    def fake_yolo(img: Image.Image, **_kwargs: object):
        yo_calls.append(img.size)
        return [DetectedBox(102.0, 202.0, 258.0, 398.0, 0.88, "text_yolo")]

    with (
        patch("ObyG.ocr.onnx_detector._should_run_parallel", return_value=False),
        patch("ObyG.ocr.onnx_detector._run_rtdetr", side_effect=fake_rtdetr),
        patch("ObyG.ocr.onnx_detector._run_yolo11", side_effect=fake_yolo),
    ):
        boxes = detect_page_boxes(spread_img, reading_direction="rtl")

    assert len(rt_calls) == 2
    assert len(yo_calls) == 2
    assert len(boxes) == 2
    # Right-tile box must be shifted by +slices[1][0]
    assert any(b.x1 >= slices[1][0] for b in boxes)
    assert any(b.x1 < slices[0][1] for b in boxes)


def test_pad_box_for_furigana_preserves_yolo_furigana_while_clamping_neighbors() -> None:
    box = (200.0, 200.0, 300.0, 400.0)
    left_neighbor = (50.0, 180.0, 194.0, 420.0)
    padded_sfx = pad_box_for_furigana(
        box,
        page_w=800,
        page_h=1200,
        bubble_box=None,
        kind="text_free",
    )
    padded_yolo = pad_box_for_furigana(
        box,
        page_w=800,
        page_h=1200,
        bubble_box=None,
        kind="text_yolo",
        neighbor_boxes=[left_neighbor],
    )
    # text_yolo preserves wider furigana margin than floating SFX on unclamped right side
    assert (padded_yolo[2] - box[2]) > (padded_sfx[2] - box[2])
    # ...yet still clamps against left neighbor box
    assert padded_yolo[0] >= left_neighbor[2] + 1.0
