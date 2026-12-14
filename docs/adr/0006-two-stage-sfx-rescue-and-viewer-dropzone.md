# ADR 0006: Two-stage SFX rescue in Local SoM OCR and left-pane WebView2 dropzone

- **Status:** Accepted
- **Date:** 2026-12-14
- **Scope:** `src/ObyG/desktop.py`, `src/ObyG/ocr/{onnx_detector,local_ocr_pipeline,prompts}.py`, `src/ObyG/server/ocr_service.py`, `desktop/src/App.tsx`, `desktop/src/features/editor/ImageViewer.tsx`

## Context

1. File drag-and-drop in Edge WebView2 failed to fire because neither `desktop.py` nor the React UI called `preventDefault()` on `dragover`/`dragenter`, and the left pane (`ImageViewer`) had no visual dropzone feedback or Edit Mode safety guard.
2. When `include_sfx=True` (`Giữ SFX`), stylized hand-drawn manga SFX was frequently missed in Local SoM OCR because ONNX (`RT-DETR-v2` conf `0.40`, `YOLO11s` conf `0.35`) dropped low-confidence or unboxed SFX and `CropOcrItem` only accepted numbered IDs `1..N` despite Gemini already seeing the clean full page (`Image 1`).

## Decision

1. **Left-pane WebView2 dropzone & context-aware drop routing:**
   - Prevent default on `dragover`/`dragenter` so WebView2 dispatches `drop` reliably, scoped to the left pane (`ImageViewer`) with a visual drop overlay (`"Thả ảnh, thư mục, checkpoint (.json) hoặc .txt vào đây"`, or `"Thả thư mục ảnh để gắn vào chương hiện tại"` when in text-only mode) so the right pane (`EditPanel` row reordering) is never interfered with.
   - Route drops by workspace state:
     - Setup / empty state: load the dropped images, folder, checkpoint `.json`, or `.txt` immediately.
     - Edit Mode text-only + dropped image folder: attach the image folder (`attachImageFolder`) to the active **Chương đã lưu**.
     - Edit Mode with images: prompt confirmation before replacing the active chapter.
2. **Two-stage SFX rescue when `include_sfx=True`:**
   - **Stage 1 (ONNX recall boost):** When `include_sfx=True`, lower confidence thresholds for free/non-bubble text detections (`RT-DETR` `text_free` from `0.40` to `0.22` and `YOLO11s` from `0.35` to `0.22`) while keeping `include_sfx=False` behavior unchanged (still preserving narration and small off-bubble dialogue).
   - **Stage 2 (Unboxed `extra_sfx` rescue in the same Gemini call):** When `include_sfx=True`, extend the Local SoM schema/prompt so Gemini can return an optional `extra_sfx` list (`text` + estimated `box_2d` `[ymin, xmin, ymax, xmax]` in `0..1000`) for clear hand-drawn SFX on `Image 1` not covered by any numbered box `1..N` (zero extra API calls).
   - **Anti-noise & ordering guardrails:** Exclude signage, clothing, and background prop lettering; deduplicate `extra_sfx` against already-read boxes (matching normalized text or high box overlap `IoU`/`IoS >= 0.5`); prefix all rescued SFX with `"[SFX] "`; and sort them inline with other **Dòng thoại** by **Chiều đọc** (`rtl`/`ltr`) using `box_2d`.
   - Apply consistently across Local SoM and full-page fallback; preserve **Vùng khoanh** behavior unchanged per `GLOSSARY.md`.

## Considered Options

- **Running a separate second Gemini pass dedicated to SFX:** Rejected because it doubles API latency and quota usage when Gemini already receives `Image 1`.
- **Hard-filtering all off-bubble text when `include_sfx=False`:** Rejected because it would drop narration boxes and small hand-written dialogue outside speech bubbles.

## Consequences

- `GLOSSARY.md` requires no changes because domain terms (**Dòng thoại**, **Vùng khoanh**, **Chiều đọc**, **Chương đã lưu**) keep their existing definitions.
- Lowering ONNX thresholds only when `include_sfx=True` keeps default (`include_sfx=False`) precision untouched while increasing SFX recall.
