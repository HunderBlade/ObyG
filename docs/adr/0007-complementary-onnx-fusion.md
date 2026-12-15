# ADR 0007: Complementary ONNX Fusion (WBF + Agreement Boost + Provider-Aware Parallelism)

- **Status:** Accepted
- **Date:** 2026-12-15
- **Scope:** `src/ObyG/ocr/onnx_detector.py`, `tests/test_onnx_detector.py`

## Context

`onnx_detector.py` runs two local models per page/tile (`RT-DETR-v2` at `640px` for bubbles + text, and `YOLO11s` at `1024px` for text) sequentially and merges them via raw-score greedy NMS (`rtdetr_texts + yolo_texts`). This had four drawbacks:

1. **Uncalibrated cross-model scores:** Raw confidence values from RT-DETR and YOLO11s are not directly comparable, causing one model to suppress the other arbitrarily during NMS.
2. **No coordinate refinement:** Overlapping detections discarded the second box instead of blending coordinates, losing YOLO11s's sharper 1024px bounds when both models agreed.
3. **Single-model false positives:** Low-confidence isolated detections from a single model passed straight through without agreement checks.
4. **Sequential CPU latency:** Running both sessions back-to-back doubled per-page wall-clock latency on CPU.

## Decision

1. **Per-model score normalization:** Normalize each model's confidence linearly from its active input threshold `[min_conf, 1.0] -> [0.0, 1.0]` before fusion.
2. **Complementary WBF & agreement boost:**
   - Cluster cross-model detections where `IoU >= 0.45` or `IoS >= 0.70`.
   - Blend cluster coordinates using weighted averaging (`normalized_score * model_weight`), weighted toward `YOLO11s` (`1.2` vs `1.0` for `RT-DETR-v2`) due to its 1024px input resolution.
   - Apply an agreement boost when both models agree on a cluster.
   - Source `bubble_box` exclusively from `RT-DETR-v2` and run a final overlap/containment deduplication pass after fusion so Gemini never receives duplicate overlapping boxes.
3. **Role-aware single-model filtering & ADR-0006 compatibility:**
   - Keep a softer single-model acceptance threshold for `YOLO11s` on small text (measured relative to page dimensions) or off-bubble regions so it continues rescuing small/free text.
   - Tighten single-model filtering for other isolated detections (especially low-confidence in-bubble single detections) to drop false positives.
   - When `include_sfx=True` (`Giữ SFX`), relax off-bubble single-model filtering to match ADR-0006's `0.22` recall floor.
4. **Provider-aware parallel execution:**
   - Execute `RT-DETR-v2` and `YOLO11s` concurrently via `ThreadPoolExecutor(max_workers=2)` on CPU with bounded `intra_op_num_threads` to avoid thread oversubscription during multi-page batches.
   - Fall back to sequential execution when `DmlExecutionProvider` (DirectML GPU) is active to prevent GPU driver contention or crashes.
5. **Internal constants only:** Keep all fusion weights, thresholds, and relative size ratios internal to `onnx_detector.py` without adding UI or `AppConfig` fields. `GLOSSARY.md` requires no changes.

## Considered Options

- **Single-model RT-DETR only:** Cuts compute in half, but reduces recall on small text, dense pages, and SFX.
- **Gated / Cascade conditional YOLO:** Runs YOLO only on empty bubbles or when `include_sfx=True`; saves compute on clean pages, but risks missing off-bubble narration/dialogue when `include_sfx=False`.
- **Unconditional parallel execution across all providers:** Risks DirectML GPU driver instability under concurrent `InferenceSession.run()` calls.

## Consequences

- Higher box coordinate accuracy and fewer false positives without changing `detect_page_boxes`'s public contract (`list[DetectedBox]`), `local_ocr_pipeline.py`, or `server` interfaces.
- Lower per-page wall-clock latency on CPU while keeping DirectML execution safe.
- ADR-0006 (`Giữ SFX`) and reading-order sorting (`rtl`/`ltr`) remain intact.
