# ADR 0005: Portable OCR-folder checkpoints, dual backup, text-only editing, and reverse `.txt` import

- **Status:** Accepted
- **Date:** 2026-12-14
- **Scope:** `src/ObyG/workspace/{config,checkpoints}.py`, `src/ObyG/editor/export.py`, `src/ObyG/server/{edit_service,ocr_service,state,http_server}.py`, `src/ObyG/desktop.py`, `desktop/src/features/{modals/SavedChaptersModal,setup/SetupPanel,editor/ImageViewer}.tsx`

## Context

Previously, **Chương đã lưu** (`checkpoints`) were stored exclusively under `ObyG_Data/checkpoints/<slug>_<hash8>.json`, backend path validation rejected any `.json` outside `cp_dir`, `open_checkpoint` failed when `meta.source_dir` or images were missing, and "Mở từ file .txt" only matched `meta.exported_paths` without parsing `.txt`. Users moving chapters across folders or machines could not reopen their work.

## Decision

1. **Storage mode toggle & dual backup:** Add a checkpoint storage setting (`app` default vs `ocr_folder`, persisted in `config.json`, toggled at the top of `SavedChaptersModal`). In `ocr_folder` mode, write the primary checkpoint to `<ocr_folder>/obyg_checkpoint.json` and also write an automatic backup to `ObyG_Data/checkpoints/<slug>_<hash8>.json`. Existing checkpoints are not auto-migrated. `SavedChaptersModal` deduplicates paired entries into a single row (`App` vs `Thư mục OCR + Backup`), opens whichever copy has the newer `updated_at`/`mtime` (falling back to the app backup if the external folder is missing), and deletes both checkpoint copies on confirmed deletion without touching images or `.txt` files.
2. **Portable opening across any folder:** Support 3 entry points from any folder:
   - Drag-and-drop of checkpoint `.json`, `.txt`, or a folder containing them.
   - "Mở từ file .txt / checkpoint" picker in `SavedChaptersModal` accepting both `.txt` and `.json`.
   - `SetupPanel` "Mở lại Edit Mode" automatically detecting `obyg_checkpoint.json` in the loaded image folder.
   When images exist in the current folder, bind them automatically instead of failing on stale `meta.source_dir`.
3. **Text-only Edit Mode & attaching a custom image folder:** When a checkpoint (or `.txt`) is opened from a folder with no images, open Edit Mode in text-only mode (placeholder in `ImageViewer`, disable **Vùng khoanh**, **Re-OCR trang**, zoom, and box overlay; save checkpoint and default `.txt` export into the current folder). Provide a "Chọn thư mục ảnh..." action in text-only mode that matches pages by relative path/filename first, falls back to page order when image count equals checkpoint page count, preserves unmatched pages' text without data loss, and updates `meta.source_dir` on next save.
4. **Reverse `.txt` parser & checkpoint source-of-truth:** Keep checkpoint `.json` as the canonical source of truth (preserving furigana, `box_2d`, and bilingual fields). Add a reverse `.txt` parser supporting ObyG's 3 export formats (monolingual `/<page_label>`, paired `<stem>_<lang>.txt` + `<stem>_vi.txt`, and interleaved `<stem>_bilingual.txt`). When opening `.txt` alongside a checkpoint: load the checkpoint; if `.txt` has a newer `mtime`, sync text onto pages with matching line counts (preserving `box_2d`) and warn on line-count mismatch without overwriting. When no checkpoint exists, reconstruct a new **Chương đã lưu** from `.txt`.

## Considered Options

- **Storing only in `<ocr_folder>/obyg_checkpoint.json` without an app backup:** Rejected because moving/cleaning the OCR folder or detaching external storage would risk losing unsaved or recent progress.
- **Treating `.txt` as a lookup key only without reverse parsing:** Rejected because it fails when users only have `.txt` or edited `.txt` externally.

## Consequences

- Backend checkpoint path validation must allow explicitly opened/dropped external `.json` files (strictly validated as `.json` + valid checkpoint schema) rather than hard-requiring `is_relative_to(ObyG_Data/checkpoints)`.
- `EditService` and `ImageViewer` must support virtual/image-less page lists so text-only Edit Mode never throws `FileNotFoundError` or breaks rendering.
