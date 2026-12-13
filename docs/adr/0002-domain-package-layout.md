# ADR 0002: Domain Package Layout & Facade Decomposition

- **Status:** Accepted
- **Date:** 2026-12-13
- **Scope:** `src/ObyG/`, `desktop/src/`, `packaging/`

## Context

As ObyG migrated to React 19 + Edge WebView2 (`v0.5.0`) and added local ONNX detection, multi-key pooling, and in-app editing, `src/ObyG/core/` accumulated 21 flat modules across unrelated concerns, `src/ObyG/server/state.py` grew to ~1,500 lines, `src/ObyG/core/config.py` grew to ~1,000 lines mixing configuration and checkpoint persistence, `desktop/src/components/` flattened 14 files together, and packaging assets were split across the repository root (`ObyG.spec`) and `installer/`.

## Decision

1. **Domain-scoped Python subpackages under `ObyG`:** Replace `src/ObyG/core/` directly (no shim re-exports) with five cohesive domain packages while keeping the root `ObyG` package name intact for entrypoints and packaging:
   - `ObyG.ocr`: ONNX detector, local OCR dual-image pipeline, prompts, ink-snapping fallback, panel reading layout, furigana, and batch runner.
   - `ObyG.translation`: batch JP→VI translator and translation policy.
   - `ObyG.editor`: Edit Mode line transformations, session state, and export formatting.
   - `ObyG.workspace`: `WorkspaceMachine` state machine, `config` (`AppConfig`, normalizers, patcher), and `checkpoints` (atomic checkpoint persistence & metadata cache).
   - `ObyG.infra`: Gemini client factory, API key pool, rate limiter, error classifier/logger, image utilities, and auto-updater.
2. **Facade + Collaborators in `ObyG.server`:** Keep `ServerAppState` (`server/state.py`) as a thin thread-safe facade preserving the existing public API and lock discipline, delegating domain work to five focused services (`media_cache.py`, `ocr_service.py`, `translation_service.py`, `edit_service.py`, `update_service.py`).
3. **Feature-grouped Frontend (`desktop/src/`):** Organize into `api/`, `lib/`, `hooks/` (`useWorkspaceStream`, `useGlobalShortcuts`), and `features/` (`layout/`, `setup/`, `editor/`, `modals/`).
4. **Unified `packaging/` directory:** Consolidate `ObyG.spec` and `ObyG.iss` under `packaging/`, bundling `desktop/dist` directly and removing legacy Tkinter/Set-of-Mark leftovers.
