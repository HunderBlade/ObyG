# Cấu trúc triển khai, Quy ước & Current WIP / Gaps

---

## 1. Cấu trúc thư mục thực tế

```text
ObyG/
├── .github/workflows/
│   ├── ci.yml                         # Python (pytest) + Frontend (tsc, vitest, vite build)
│   └── release-latest.yml             # Build desktop/, chạy pytest, đóng gói PyInstaller + Inno Setup
├── desktop/                           # Frontend SPA (React 19 + TypeScript + Tailwind v4 + Vite 6)
│   ├── package.json
│   ├── tsconfig.json
│   ├── vite.config.ts
│   └── src/
│       ├── App.tsx                    # Shell giao diện, modal state & nối features/
│       ├── index.css                  # Tailwind v4 + biến CSS theme + <ruby> styling
│       ├── main.tsx                   # Mount ConfirmProvider -> App
│       ├── noNativeDialogs.test.ts    # Vitest kiểm tra cấm alert/confirm/prompt
│       ├── api/
│       │   ├── api.ts                 # REST client + SSE/Image URL builders + pywebview.api types
│       │   └── types.ts               # TypeScript types đồng bộ payload backend
│       ├── hooks/
│       │   ├── useGlobalShortcuts.ts  # Phím tắt toàn cục + listener obyg:request-close
│       │   └── useWorkspaceStream.ts  # SSE EventSource + 800ms fallback bootstrap
│       ├── lib/
│       │   ├── rowOps.test.ts         # Unit test phép biến đổi dòng thoại
│       │   ├── rowOps.ts              # Phép biến đổi thuần cho dòng thoại
│       │   ├── ruby.tsx               # renderRubySegments() cho furigana
│       │   └── sound.ts               # Web Audio synthesizer cho âm báo success/error
│       └── features/
│           ├── layout/
│           │   ├── ConfirmDialog.tsx  # Hộp thoại xác nhận in-app (ConfirmProvider/useConfirm)
│           │   ├── HeaderBar.tsx      # Thanh đầu trang + nút bật/tắt âm thanh
│           │   └── SplitPane.tsx      # Chia đôi màn hình Edit Mode
│           ├── setup/
│           │   └── SetupPanel.tsx     # Chọn ảnh, API key, cấu hình OCR, log
│           ├── editor/
│           │   ├── AutoGrowTextarea.tsx
│           │   ├── EditPanel.tsx      # Bảng biên tập dòng thoại + debounce 450ms
│           │   ├── EditToolbar.tsx    # Thanh công cụ chỉnh sửa, cỡ chữ, chế độ xem & xuất file
│           │   └── ImageViewer.tsx    # Hiển thị ảnh, zoom/pan, overlay box_2d & vùng khoanh
│           └── modals/
│               ├── ApiKeysModal.tsx
│               ├── ExportSettingsModal.tsx
│               ├── PagePickerModal.tsx
│               ├── SavedChaptersModal.tsx
│               ├── TranslateModal.tsx
│               └── UpdateModal.tsx
├── docs/
│   ├── adr/
│   │   ├── 0001-explicit-state-machines.md
│   │   └── 0002-domain-package-layout.md
│   ├── ARCHITECTURE.md
│   ├── FLOWS.md
│   └── IMPLEMENTATION.md
├── packaging/
│   ├── ObyG.iss                       # Inno Setup 6 (MyAppVersion 0.5.0)
│   └── ObyG.spec                      # PyInstaller (--onedir, nhúng desktop/dist)
├── src/ObyG/
│   ├── __init__.py
│   ├── __main__.py                    # Entrypoint -> ObyG.desktop:main
│   ├── build_info.py                  # APP_VERSION="0.5.0", BUILD_SHA="dev"
│   ├── desktop.py                     # Edge WebView2 + JsBridge + close guard
│   ├── ocr/
│   │   ├── __init__.py
│   │   ├── batch_runner.py            # OcrBatchRunner đa luồng + checkpoint tuần tự
│   │   ├── furigana.py                # PageRuby tách/khôi phục Aozora furigana
│   │   ├── local_ocr_pipeline.py      # Ảnh kép sạch + đánh số nhãn thông minh
│   │   ├── onnx_detector.py           # RT-DETR-v2 + YOLO11s + Kahn reading order
│   │   ├── prompts.py                 # OCR prompts & lazy Pydantic schemas
│   │   ├── reading_layout.py          # XY-cut panel reading order
│   │   └── text_boxes.py              # OpenCV ink-snapping cho nhánh plain fallback
│   ├── translation/
│   │   ├── __init__.py
│   │   ├── policy.py                  # Chính sách dịch
│   │   └── translator.py              # Dịch JP -> VI theo chunk + context
│   ├── editor/
│   │   ├── __init__.py
│   │   ├── export.py                  # Xuất đơn ngữ & song ngữ so le
│   │   ├── session.py                 # [WIP] EditorSession
│   │   └── state.py                   # EditPageHistory, EditSnapshot, phép biến đổi dòng thoại
│   ├── workspace/
│   │   ├── __init__.py
│   │   ├── checkpoints.py             # BatchCheckpoint, CheckpointSummary, metadata cache & I/O
│   │   ├── config.py                  # AppConfig, RuntimeBatchConfig, normalizers, patcher
│   │   └── state.py                   # WorkspaceMachine, JobKind, InvalidStateTransitionError
│   ├── infra/
│   │   ├── __init__.py
│   │   ├── api_errors.py
│   │   ├── error_log.py
│   │   ├── gemini_client.py
│   │   ├── image_utils.py
│   │   ├── key_pool.py
│   │   ├── rate_limiter.py
│   │   └── updater.py
│   └── server/
│       ├── __init__.py
│       ├── edit_service.py            # Edit Mode, export & checkpoint service
│       ├── http_server.py             # ThreadingHTTPServer + SSE + token bootstrap
│       ├── media_cache.py             # LRU cache preview & thumbnail
│       ├── ocr_service.py             # Batch OCR & Re-OCR service
│       ├── state.py                   # ServerAppState facade
│       ├── translation_service.py     # Translation & cancellation service
│       └── update_service.py          # Auto-update check & download service
├── tests/                             # Bộ kiểm thử Python (pytest + test_repo_hygiene.py)
├── GLOSSARY.md
└── pyproject.toml
```

---

## 2. Patterns & Quy ước đang áp dụng

- **State Machine hai trục & hợp đồng HTTP 409/200 (`docs/adr/0001-explicit-state-machines.md`)**: `WorkspaceMachine` (`src/ObyG/workspace/state.py`) tách trạng thái thành `WorkspacePhase` (`empty | ready | editing`) × `JobKind`, trả `InvalidStateTransitionError` (HTTP 409 kèm `allowed_actions`) cho lệnh xung đột và no-op HTTP 200 cho lệnh idempotent (`pause_ocr`, `resume_ocr`, `cancel_*`).
- **Phân miền backend & Facade (`docs/adr/0002-domain-package-layout.md`)**: Logic nghiệp vụ chia theo 5 miền (`ocr`, `translation`, `editor`, `workspace`, `infra`); `ServerAppState` giữ vai trò facade thread-safe ủy quyền cho 5 service trong `src/ObyG/server/`.
- **Lazy-load thư viện nặng**: `ocr/prompts.py`, `translation/translator.py` (trì hoãn import `google.genai` / `pydantic`) và `ocr/text_boxes.py` (trì hoãn `cv2` / `numpy`) tránh kéo chậm thời gian khởi động process. `ocr/onnx_detector.py` cache singleton `InferenceSession` theo model trong `_SESSIONS`.
- **Dataclass bất biến & Ghi tệp nguyên tử**: `AppConfig`, `RuntimeBatchConfig`, `BatchCheckpoint`, `DetectedBox`, `LocalOcrRequest`, `TranslationResult`, `EditSnapshot` đều dùng `@dataclass(frozen=True)`. Mọi thao tác ghi `config.json`, checkpoint và tệp xuất đi qua `write_text_atomic()` (`src/ObyG/workspace/config.py`) bằng `.tmp` + `os.replace()`.
- **Tuần tự hóa & Cache checkpoint**: `OcrBatchRunner` gán `_cp_seq` tăng đơn điệu và đợi `_checkpoint_done` trước khi xóa checkpoint khi hoàn thành. `workspace/checkpoints.py` cache metadata theo `(resolved_path, st_mtime_ns, st_size)` trong `_checkpoint_meta_cache`.
- **Tách Furigana bằng bảng phụ (`PageRuby`)**: `ServerAppState.ocr_results` giữ text Nhật sạch không kèm furigana; `PageRuby` (`src/ObyG/ocr/furigana.py`) giữ cặp `lines` và `pairs` để phục dựng `ruby_text` định dạng Aozora (`漢字《かんじ》` / `｜base《reading》`).
- **Quy ước tọa độ**: Tọa độ chuẩn hóa truyền API/JSON (`box_2d`) dùng `[ymin, xmin, ymax, xmax]` trong khoảng `0..1000`; tọa độ pixel nội bộ (`onnx_detector.py`, `text_boxes.py`, `reading_layout.py`, `image_utils.py`) dùng `(x1, y1, x2, y2)`.
- **Cô lập thư mục dữ liệu & Vệ sinh repo**: `resolve_data_dir()` (`src/ObyG/workspace/config.py`) ưu tiên `OBYG_DATA_DIR`, rồi `%LOCALAPPDATA%\ObyG\ObyG_Data` (khi `sys.frozen`), rồi `<cwd>/ObyG_Data`. `tests/conftest.py` ép `OBYG_DATA_DIR` sang thư mục tạm, và `tests/test_repo_hygiene.py` kiểm soát không lọt tệp AI tooling, dữ liệu runtime hoặc secret vào git.
- **Pattern Frontend React 19**:
  - Dùng discriminated unions (`ActiveModal` trong `App.tsx`, `ViewerTool` / `ZoomState` trong `ImageViewer.tsx`, `EditSyncStatus` trong `EditPanel.tsx`, `ConnectionState` trong `api/types.ts`).
  - Các phép biến đổi **Dòng thoại** tách thành hàm thuần trong `desktop/src/lib/rowOps.ts`.
  - Cấm hộp thoại OS xác nhận (`window.confirm` / `alert` / `create_confirmation_dialog`), kiểm tra tĩnh bằng `desktop/src/noNativeDialogs.test.ts` và `tests/test_no_native_dialogs.py`.
  - Giao diện dùng Tailwind v4 + CSS variables trong `desktop/src/index.css`.
- **Lệnh kiểm thử**:
  - Python: `$env:PYTHONPATH="src"; .\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider` (hoặc `uv run --with pytest pytest tests -q -p no:cacheprovider`).
  - Frontend: `cd desktop && npx tsc --noEmit && npm test && npm run build`.

---

## 3. Current WIP & Gaps (`[WIP]`)

### 3.1 Lệch hợp đồng Frontend ↔ Backend & Bug thực tế `[WIP]`

- **Sai value chế độ OCR (`SetupPanel.tsx` vs `workspace/config.py`)**: `desktop/src/features/setup/SetupPanel.tsx` dùng `<option value="manga_jp">`, trong khi backend `workspace/config.py` định nghĩa `PROMPT_MODE_MANGA_JP_EN = "manga_jp_en"`.
- **Lỗi quản lý API Key (`ApiKeysModal.tsx` & `App.tsx`)**:
  - `App.tsx` chỉ truyền `snapshot.config.ocr_api_keys` vào `ApiKeysModal` (thiếu `api_key` chính), trong khi khi lưu lại ghi `api_key: keys[0] || "", ocr_api_keys: keys`.
  - `SetupPanel.tsx` đếm `{config.ocr_api_keys.length || (config.api_key ? 1 : 0)} Keys`, thiếu 1 khi có cả key chính lẫn key phụ.
  - `ApiKeysModal.tsx` cập nhật `setList(res.reordered_keys)` nhưng chưa sắp lại mảng `health` tương ứng.
- **Lệch `thinking_level` (`"off"` vs `"none"` / `"xhigh"`)**: `SetupPanel.tsx`, `TranslateModal.tsx` và `server/state.py` cho chọn `"off"`, trong khi `workspace/config.py:normalize_thinking_level()` chỉ nhận `("minimal", "low", "medium", "high", "xhigh")` và `THINKING_UNSUPPORTED_LABEL = "none"`.
- **Lệch số luồng OCR**: `SetupPanel.tsx` cho chọn `10` và `12` luồng, nhưng `workspace/config.py` giới hạn `MAX_THREADS = 8`.
- **Thiếu UI chọn `api_mode`**: Backend hỗ trợ `Google AI Studio` và `Vertex AI Express`, nhưng frontend chưa có control chỉnh `AppConfig.api_mode`.
- **Bug trong `apply_config_patch()` và `load_checkpoint_summary()`**:
  - Khi patch `api_key=""` lúc `ocr_api_keys` còn phần tử, `apply_config_patch()` gán cùng `keys[0]` vào cả `api_key` và `ocr_api_keys[0]` trong bộ nhớ.
  - `_PATCH_COERCERS["thinking_level"]` chưa gọi `normalize_thinking_level()`.
  - `CheckpointSummary.exported_paths` khai báo `tuple[str, ...]` nhưng `load_checkpoint_summary()` truyền `list[str]`.
  - `BASE_DIR`, `CONFIG_FILE`, `CHECKPOINTS_DIR`, `LOGS_DIR` gán cứng lúc import module `workspace/config.py`.
- **Thiếu `ApiKeyPool` & retry ở Re-OCR và dịch đơn key**:
  - `OcrService.reocr_page()` chỉ dùng `cfg.api_key`, bỏ qua `ocr_api_keys` và `ApiKeyPool`.
  - `translator.py:_call_with_failover()` bỏ qua retry/backoff khi `key_pool is None`.
- **Xuất song ngữ chỉ lưu 1 đường dẫn vào checkpoint**: `EditService.export_to_path()` và `persist_checkpoint()` chỉ ghi `written[0]` vào `BatchCheckpoint.exported_paths`.
- **Frontend bỏ qua 3 sự kiện SSE**: `useWorkspaceStream.ts` chưa lắng nghe `config`, `models`, `page_updated`.
- **Thiếu `flushPendingTyping()` & lỗi nhỏ trên UI**:
  - `EditToolbar.tsx` chưa gọi `flushPendingTyping()` trước khi bấm `Đặt lại`, `Re-OCR`, hoặc mở `TranslateModal`.
  - `SplitPane.tsx` gắn `window.addEventListener("blur", ...)` bằng hàm ẩn danh mới mỗi lần kéo và không gỡ khi cleanup.
  - `ImageViewer.tsx` chưa có `ResizeObserver` khi đang `zoomMode === "fit"`.
  - `ConfirmDialog.tsx` gắn `Enter` cả khi `variant === "danger"`, và `Escape` không dừng lan truyền tới handler của `useGlobalShortcuts.ts`.
  - `App.tsx` buộc trực tiếp nút `ふりがな` vào `config.export_furigana`, trong khi `ExportSettingsModal.tsx` thiếu tùy chọn này.
  - Âm thanh thông báo (`desktop/src/lib/sound.ts`) mới lưu ở `localStorage`, chưa đồng bộ vào `AppConfig`.

### 3.2 Sai lệch State Machine, ADR 0001 & `GLOSSARY.md` `[WIP]`

- **Frontend chưa dùng hợp đồng ADR 0001**: `App.tsx` chưa đọc `snapshot.phase` và `snapshot.job`; `api.ts` đánh rơi chi tiết lỗi HTTP 409; `SetupPanel.tsx` chỉ khóa input theo `is_running`; `HeaderBar.tsx` không chặn `Cập nhật` theo `allowed_actions.check_update`.
- **Backend chưa nhất quán hoàn toàn với ADR 0001**: `JobKind.ocr_preflight` chưa dùng; `JobKind.ocr_stopping` / `translate_cancelling` về `idle` trong cùng lock; `OcrService.start_batch_ocr()` gán trực tiếp `phase = WorkspacePhase.READY`; `WorkspaceMachine` còn vài lệch nhỏ giữa guard và `allowed_actions()`; `updater.py` truyền string literal thay vì `UpdateStatus`.
- **Sai lệch với `GLOSSARY.md`**: `TranslationService.start_translation()` không chặn `prompt_mode == "manga_vi"`; UI vẫn trộn một số nhãn như `dòng text`, `Dịch`, `Xen kẽ` thay cho **Dòng thoại**, **Chế độ dịch**, `So le`.

### 3.3 Pipeline OCR Edge Gaps, Code thừa/cũ & Hardening Local Server

- **Khoảng trống pipeline OCR**:
  - `CROP_OCR_NO_SFX_ADDON` (`ocr/prompts.py`) yêu cầu `"is_sfx": true` kèm `"text": ""`, làm cơ chế cứu chữ trong bong bóng ở `local_ocr_pipeline.py` không có tác dụng khi Gemini xóa trắng text.
  - `_parse_crop_response()` chưa bóc markdown fence và chưa đánh dấu `has_invalid=True` khi ID ngoài `1..N`; `_to_box_2d()` chưa chặn `ymin == ymax` / `xmin == xmax` sau làm tròn.
  - `OcrService.prepare_page_request()` chỉ nối `REGION_RUBY_PROMPT` khi `local_detector_supported()` là `True`; `reocr_page()` cho **Vùng khoanh** không nối `REGION_RUBY_PROMPT` nhưng vẫn gọi `PageRuby.take()`.
  - `infra/image_utils.py:prepare_cropped_image_bytes()` chưa trộn nền trắng cho ảnh có kênh alpha.
- **Code cũ nhỏ còn lại**: `furigana.clean_pairs()`, `_FATAL_*` trong `gemini_client.py`, `BATCH_FATAL_KINDS` trong `api_errors.py`, `ensure_directory_writable()` trong `updater.py`, vài helper Tk trong `editor/state.py` và `infra/image_utils.py`, trường thừa trong `desktop/src/api/types.ts`, và `EditorSession` gắn nửa vời trong `server/edit_service.py`.
- **Hardening & Concurrency của Local Server**:
  - `_serve_static()` kiểm tra đường dẫn bằng `str.startswith()` thay vì `Path.is_relative_to()`.
  - `delete_checkpoint()` nhận đường dẫn qua HTTP chưa ràng buộc nằm trong `_checkpoints_dir`.
  - `reocr_page()` chạy đồng bộ trên HTTP thread; `cancel_ocr()` chưa có cờ tách sở hữu như `cancel_translation()`.
