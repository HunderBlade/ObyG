# ADR 0001: Explicit State Machines for ObyG

- **Status:** Accepted
- **Date:** 2026-12-12
- **Scope:** `src/ObyG/core/`, `src/ObyG/server/`, `src/ObyG/app.py`, `src/ObyG/ui/`, `desktop/src/`

## Context

Previously, ObyG tracked application lifecycle across five independent boolean flags (`is_running`, `is_paused`, `is_translating`, `is_reocr_running`, `is_edit_mode`) plus implicit sub-states in `OcrBatchRunner`, `ApiKeyPool`, `Updater`, and React components (`App.tsx`, `ImageViewer.tsx`, `EditPanel.tsx`). This created:
1. **Concurrency gaps** (e.g., `reocr_page()` could run during `translating`, and `start_translation()` could run during `reocr_page()`).
2. **Stale/racy UI states** (React modal state surviving close, 450ms typing debounce overwriting Undo/page switches, SSE/REST bootstrap race).
3. **Low AI-Agent ergonomics (AX)**: API consumers had to infer valid actions from 5 booleans and Vietnamese `status_text`.

## Decision

### 1. Two-Axis `WorkspaceMachine` (`src/ObyG/core/workspace_state.py`)
Workspace state is modeled as two orthogonal enums:
- `WorkspacePhase`: `empty` | `ready` | `editing`
- `JobKind`: `idle` | `ocr_preflight` | `ocr_running` | `ocr_paused` | `ocr_stopping` | `reocr_page` | `translating` | `translate_cancelling`

At most **one** job can be active at any time. Legacy boolean attributes (`is_running`, `is_paused`, `is_translating`, `is_reocr_running`, `is_edit_mode`) remain exposed as derived `@property` (with backward-compatible setters) on both `ServerAppState` and `ObyGApp`.

### 2. Hybrid Transition Strictness & HTTP 409 Contract
- **Conflicting transitions** (e.g., `reocr_page` while `translating`, `start_ocr` while `ocr_running`) raise `InvalidStateTransitionError(RuntimeError)` and return **HTTP 409 Conflict** with:
  ```json
  {
    "error": "<human-readable Vietnamese message>",
    "code": "INVALID_STATE_TRANSITION",
    "phase": "editing",
    "job": "translating",
    "allowed_actions": { "...": true }
  }
  ```
- **Idempotent commands** (`pause_ocr` when already `ocr_paused`, `resume_ocr` when already `ocr_running`, `cancel_ocr`/`cancel_translation` when `idle`) succeed as safe no-ops (**HTTP 200**).

### 3. Backend-Owned Post-OCR Orchestration
`ServerAppState._on_complete()` decides the next phase after batch OCR:
- If `translation_mode == "before"`, `prompt_mode != "manga_vi"`, and Japanese text exists → transitions directly into `translating` and enters `editing` on page `0` upon completion.
- Otherwise → transitions directly into `editing` on page `0`.

### 4. Sub-Machine Telemetry (`RunnerState`, `KeySlotState`, `UpdateStatus`)
- `OcrBatchRunner.state`: `idle | running | paused | stopping | completed | completed_with_errors | stopped | failed`.
- `ApiKeyPool.get_status_snapshot()`: returns masked per-key status (`healthy | rpm_throttled | cooldown | disabled`) without exposing raw API keys, exposed as `WorkspaceSnapshot.key_pool`.
- `UpdateStatus`: `StrEnum` for auto-update check outcomes; `_can_run_update()` also blocks during `is_translating`.

### 5. Frontend React Discriminated Unions
- `App.tsx`: `ActiveModal` (`none | page_picker | saved_chapters | api_keys | translate`) with conditional mounting and unified `Escape` handling; `ConnectionState` (`bootstrapping | connected | reconnecting | offline`).
- `ImageViewer.tsx`: `ViewerTool` (`pan | crop`) and `ZoomState` (`fit | manual`) with `setPointerCapture`.
- `EditPanel.tsx`: `EditSyncStatus` (`clean | typing | saving | dirty`) with mandatory debounce flush before structural edits, Undo/Redo, page navigation, Re-OCR, Save, or Exit.
