# ADR 0001: Adaptive Hybrid Crop-Isolation OCR

- **Status:** Accepted
- **Date:** 2026-12-27

## Context

ObyG uses local ONNX detectors (`RT-DETR-v2` + `YOLO11s`) to localize manga text boxes and sends a 2-image Set-of-Mark (SoM) request (`Image 1` clean full page + `Image 2` numbered boxes `1..N`) to Gemini (`gemini-3.1-flash-lite-preview` default) for transcription.

On dense manga pages (`N = 15`) where adjacent speech bubbles continue a single sentence (e.g., boxes `7+8`, `10+11`, `13+14`), 2-image SoM still merges adjacent bubbles and produces cascading ID shifts and duplicate backfills even with decoupled `CropOcrResponse(boxes, reading_order, rescued_sfx)` and strict sequential `1..N` instructions. Additionally, `GUTTER_CLEAN = 0.998` in `reading_layout.py` is too strict when a thin speech-bubble outline crosses a panel gutter, causing out-of-order cross-panel numbering (`9, 12` vs `10, 11`).

## Decision

Adopt **Adaptive Hybrid Crop Isolation**:

1. **Sparse, well-separated pages (`N < 8` with no tightly adjacent box pairs)** keep the existing 2-image SoM pipeline for low latency and token efficiency.
2. **Dense or tightly adjacent pages (`N >= 8` or any overlapping/tightly adjacent box pair)** pre-call switch to **Multi-Part Individual Crops** (`BOX 1: <crop1> ... BOX N: <cropN>`) plus one low-resolution numbered `OVERVIEW` image for `reading_order` and unboxed `rescued_sfx`. Pages exceeding 16 boxes are chunked at `<= 16` boxes per request.
3. **Bounded single-box crop rescue** in `ocr_page` re-OCRs missing `text_bubble` IDs (and duplicate long `text_bubble` texts on SoM responses), capped at 6 boxes per band to bound RPM.
4. **Panel gutter tolerance** in `reading_layout.py` is relaxed from `0.998` to `0.96` so thin bubble outlines crossing a panel border do not prevent XY-cut splitting (guarded by `FRAME_SHARE = 0.5`).

## Alternatives Considered

### Unconditional Crop Isolation on Every Page
- **Strongest argument:** Single code path; removes neighbor pixels structurally on every page regardless of density; preserves native crop resolution for furigana on all pages.
- **Why rejected:** Adds vision-token and latency overhead on normal 3–6 box pages where 2-image SoM already works, especially on Gemini 2.5 models that lack per-Part `media_resolution`.
- **Falsifier:** If sparse pages (`N < 8`) still exhibit `>2%` merge or shift errors in live benchmarks.

### Labeled Contact-Sheet Grid
- **Strongest argument:** Single vision image containing all crops reduces per-Part image count limits and index-drop risk.
- **Why rejected:** Packing 15–30 tall, narrow vertical manga crops into a single grid forces aggressive downscaling that degrades small furigana/Kanji strokes and re-introduces cross-tile border bleed.
- **Falsifier:** If Multi-Part Individual Crops show `>2%` cross-part ID shifting or `>2.5×` input tokens / `>2×` latency vs. 2-image SoM on a 20-page dense-manga benchmark.

## Consequences

- Dense pages and touching dialogue bubbles isolate each box's pixels physically before transcription, eliminating sentence-continuation merges at the source.
- Sparse pages keep existing 2-image SoM latency and token cost.
- Extra branching and chunking logic live entirely inside `src/ObyG/ocr/local_ocr_pipeline.py`, `src/ObyG/ocr/prompts.py`, and `src/ObyG/ocr/page_ocr.py`, keeping the public `CropOcrResponse` contract unchanged.

## Amendment (2026-12-28): Reading-Order Ownership & OVERVIEW Resolution

Live testing on a dense 14-box Japanese page confirmed 14/14 accurate box-to-text matching under `isolated_crops`, but revealed severe reading-order scrambling caused by sending `OVERVIEW` at `MEDIA_RESOLUTION_LOW` (~70 vision tokens) when `include_sfx=False`. Additionally, two deterministic layout defects were identified (`reading_layout.py`'s one-sided `_gutter_runs` splitting dark interior shadows and cross-column jumps).

Amended policy:
1. **`isolated_crops` reading order**: Deterministic `sort_boxes_reading_order` is the sole reading-order authority (Gemini's `reading_order` is ignored). When `include_sfx=False`, `OVERVIEW` is omitted to save tokens and latency.
2. **Upgraded `OVERVIEW` when `include_sfx=True`**: Rendered at `max_side = 1280` with `MEDIA_RESOLUTION_HIGH` (Gemini 3+/4+) so unboxed SFX rescue remains legible.
3. **Sparse 2-image SoM (`N < 8`)**: Retains Gemini `reading_order` guarded by a global anti-inversion check (`> 65%` inverted pairs falls back to deterministic `1..N`).
4. **Two-sided black gutter guard**: `reading_layout.py` requires `FRAME_SHARE` support on both sides of `black_runs` so dark shadows inside artwork do not cause false vertical panel cuts.
