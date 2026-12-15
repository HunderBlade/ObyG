# Kiến trúc hệ thống ObyG

## 1. Tổng quan kiến trúc

**ObyG** là ứng dụng desktop Windows (Python 3.11+ & React 19 / TypeScript) hỗ trợ OCR và dịch hàng loạt trang truyện tranh manga bằng **Google Gemini**, kết hợp nhận diện vùng chữ cục bộ bằng **ONNX** (RT-DETR-v2 + YOLO11s).

- **Desktop Shell (`src/ObyG/desktop.py`)**: Chạy một cửa sổ đơn qua `pywebview` (backend Edge WebView2 `edgechromium` trên Windows), nhúng giao diện SPA được phục vụ từ loopback `ThreadingHTTPServer` nội bộ (`127.0.0.1:0` trong `src/ObyG/server/http_server.py`).
- **Dual Bridge (HTTP/SSE + `JsBridge`)**:
  - Kênh dữ liệu chính dùng REST (`/api/*`) và Server-Sent Events (`/api/events`), xác thực bằng session token 256-bit do server sinh mỗi phiên và tiêm trực tiếp vào `index.html` qua `window.__OBYG_BOOTSTRAP__`.
  - Kênh hệ điều hành (`JsBridge` tại `window.pywebview.api`) phụ trách hộp thoại chọn thư mục/tệp gốc OS, kéo-thả tệp qua `pywebviewFullPath`, và luồng xác nhận đóng cửa sổ trong app (`obyg:request-close` / `confirm_close()`).
- **Domain Backend (`src/ObyG/`)**: Chia theo 5 gói miền (`ocr/`, `translation/`, `editor/`, `workspace/`, `infra/`) và lớp bridge `server/` gồm facade `ServerAppState` (`server/state.py`) ủy quyền cho 5 dịch vụ chuyên trách (`media_cache.py`, `ocr_service.py`, `translation_service.py`, `edit_service.py`, `update_service.py`) theo `docs/adr/0002-domain-package-layout.md`.
- **Đóng gói & CI (`packaging/`, `.github/workflows/`)**: `packaging/ObyG.spec` nhúng `desktop/dist` vào bản PyInstaller `--onedir`; `packaging/ObyG.iss` tạo `ObyG-Setup.exe`; `ci.yml` và `release-latest.yml` kiểm tra cả Python (`pytest`) lẫn Frontend (`tsc`, `vitest`, `vite build`).

---

## 2. Sơ đồ kiến trúc tổng quan

```mermaid
flowchart TD
    subgraph Shell["Desktop Shell (Python / pywebview)"]
        Main["src/ObyG/__main__.py"] --> Desktop["src/ObyG/desktop.py (Edge WebView2 + JsBridge)"]
    end

    subgraph Frontend["Frontend SPA (desktop/src/)"]
        ReactApp["App.tsx + hooks/ + features/{layout,setup,editor,modals}"]
        ApiClient["api/api.ts (REST + EventSource + pywebview.api)"]
        ReactApp --> ApiClient
    end

    subgraph Bridge["Local HTTP/SSE Bridge (src/ObyG/server/)"]
        HttpSrv["http_server.py (ObyGLocalServer / ThreadingHTTPServer 127.0.0.1:0)"]
        AppState["state.py (ServerAppState facade + 5 services)"]
        HttpSrv --> AppState
    end

    subgraph Domain["Domain Packages (src/ObyG/)"]
        Workspace["workspace/ (state.py, config.py, checkpoints.py)"]
        OcrPipe["ocr/ (batch_runner, onnx_detector, local_ocr_pipeline, prompts, text_boxes, reading_layout, furigana)"]
        TransPipe["translation/ (translator.py, policy.py)"]
        Editor["editor/ (state.py, session.py, export.py)"]
        Infra["infra/ (gemini_client, key_pool, rate_limiter, api_errors, image_utils, error_log, updater)"]
    end

    subgraph External["Dịch vụ ngoài & Lưu trữ cục bộ"]
        Gemini["Google Gemini API (AI Studio / Vertex AI Express)"]
        HF["HuggingFace Hub (ONNX models cache)"]
        GH["GitHub Releases (HunderBlade/ObyG)"]
        DataDir["ObyG_Data/ (config.json, checkpoints/, logs/, updates/, models/)"]
    end

    Desktop -- "JsBridge (dialogs, drag-drop, confirm_close)" --> ReactApp
    Desktop -- "khởi chạy & điều khiển" --> HttpSrv
    ApiClient -- "REST /api/* + SSE /api/events" --> HttpSrv
    AppState --> Workspace
    AppState --> OcrPipe
    AppState --> TransPipe
    AppState --> Editor
    AppState --> Infra
    OcrPipe --> Gemini
    OcrPipe --> HF
    TransPipe --> Gemini
    Infra --> Gemini
    Workspace --> DataDir
    Infra --> GH
```

---

## 3. Sơ đồ phụ thuộc module cốt lõi

Toàn bộ cây import không có vòng lặp (0 import cycles).

```mermaid
flowchart LR
    Main["__main__.py"] --> Desktop["desktop.py"]
    Desktop --> Http["server/http_server.py"]
    Desktop --> State["server/state.py"]
    Desktop --> ImgUtils["infra/image_utils.py"]

    Http --> State
    Http --> WsState["workspace/state.py"]

    State --> MediaSvc["server/media_cache.py"]
    State --> OcrSvc["server/ocr_service.py"]
    State --> TransSvc["server/translation_service.py"]
    State --> EditSvc["server/edit_service.py"]
    State --> UpdSvc["server/update_service.py"]

    OcrSvc --> Onnx["ocr/onnx_detector.py"]
    OcrSvc --> LocalOcr["ocr/local_ocr_pipeline.py"]
    OcrSvc --> Runner["ocr/batch_runner.py"]
    OcrSvc --> TextBox["ocr/text_boxes.py"]
    OcrSvc --> Prompts["ocr/prompts.py"]
    OcrSvc --> Furigana["ocr/furigana.py"]

    Onnx --> Layout["ocr/reading_layout.py"]
    Onnx --> Config["workspace/config.py"]
    LocalOcr --> Onnx
    LocalOcr --> Prompts
    LocalOcr --> Furigana
    LocalOcr --> ImgUtils

    Runner --> KeyPool["infra/key_pool.py"]
    Runner --> RateLim["infra/rate_limiter.py"]
    Runner --> ApiErr["infra/api_errors.py"]
    Runner --> Checkpoints["workspace/checkpoints.py"]
    Runner --> Config

    TransSvc --> Trans["translation/translator.py"]
    Trans --> Policy["translation/policy.py"]
    Trans --> KeyPool
    Trans --> Gemini["infra/gemini_client.py"]
    Trans --> Prompts

    EditSvc --> EdSess["editor/session.py"]
    EditSvc --> EdState["editor/state.py"]
    EditSvc --> Export["editor/export.py"]
    EditSvc --> Checkpoints
    Checkpoints --> Config

    UpdSvc --> Updater["infra/updater.py"]
    Updater --> BuildInfo["build_info.py"]
    Updater --> Config
```

---

## 4. Trách nhiệm từng module

### 4.1 Entrypoint, Shell & Build Metadata

| Đường dẫn | Thành phần chính | Trách nhiệm | Trạng thái |
|---|---|---|---|
| `src/ObyG/__main__.py` | `main()` | Điểm vào CLI/executable gọi `ObyG.desktop:main()`. | Ổn định |
| `src/ObyG/desktop.py` | `JsBridge`, `main()`, `_on_closing()`, `_on_drop()` | Khởi tạo `ServerAppState`, `ObyGLocalServer`, cửa sổ `pywebview` (`1360x860`, tối thiểu `1020x660`), đăng ký kéo-thả tệp, native file dialogs và close guard (`confirm_close()`). | Ổn định |
| `src/ObyG/build_info.py` | `APP_VERSION`, `BUILD_SHA`, `BUILT_AT`, `GITHUB_REPO`, `RELEASE_TAG`, `ASSET_NAME`, `MANIFEST_NAME` | Lưu metadata bản dựng mặc định (`0.5.6`, `"dev"`); được ghi đè khi chạy release workflow trên CI. | Ổn định |

### 4.2 Local HTTP/SSE Bridge (`src/ObyG/server/`)

| Đường dẫn | Thành phần chính | Trách nhiệm | Trạng thái |
|---|---|---|---|
| `src/ObyG/server/http_server.py` | `ObyGLocalServer`, `_ObyGRequestHandler` | HTTP/1.1 đa luồng tại `127.0.0.1:0`, phục vụ SPA tĩnh từ `desktop/dist` (tiêm `window.__OBYG_BOOTSTRAP__` vào `index.html`), định tuyến `/api/*`, xác thực token qua `X-ObyG-Token` hoặc `?token=`, phát luồng SSE `/api/events` với heartbeat 15s. | Ổn định |
| `src/ObyG/server/state.py` | `ServerAppState` | Facade thread-safe giữ lock, `WorkspaceMachine`, `EditorSession`, pub/sub SSE, snapshot/config/models/keys và ủy quyền cho 5 service. | Ổn định |
| `src/ObyG/server/media_cache.py` | `MediaCacheService` | Cache LRU cho ảnh preview (5 trang) và thumbnail có/không overlay (250 trang). | Ổn định |
| `src/ObyG/server/ocr_service.py` | `OcrService`, `_box_2d_to_pixel_crop()` | Batch OCR, single-page OCR, Re-OCR toàn trang/vùng khoanh, tách/ghép furigana. | Ổn định |
| `src/ObyG/server/translation_service.py` | `TranslationService` | Điều phối dịch JP→VI chạy nền và hủy dịch tức thì bằng detachment token. | Ổn định |
| `src/ObyG/server/edit_service.py` | `EditService` | Edit Mode page CRUD, Undo/Redo/Reset, xuất đơn ngữ/song ngữ và mở/xóa checkpoint. | Ổn định |
| `src/ObyG/server/update_service.py` | `UpdateService` | Kiểm tra, tải nền có progress SSE và khởi chạy bộ cài Windows. | Ổn định |

### 4.3 OCR & Vision (`src/ObyG/ocr/`)

| Đường dẫn | Thành phần chính | Trách nhiệm | Trạng thái |
|---|---|---|---|
| `src/ObyG/ocr/onnx_detector.py` | `DetectedBox`, `detect_page_boxes()`, `merge_and_group_detections()`, `sort_boxes_reading_order()`, `pad_box_for_furigana()` | Suy luận 2 model ONNX (RT-DETR-v2 `640px` + YOLO11s `1024px`), hợp nhất NMS (`0.45`) + IoS (`0.70`), gắn `bubble_box`, sắp thứ tự đọc bằng Kahn topological sort + `heapq`. | Ổn định |
| `src/ObyG/ocr/local_ocr_pipeline.py` | `LocalOcrRequest`, `build_local_ocr_requests()`, `_draw_numbered_boxes()`, `_place_label_rect()` | Chuẩn bị 2 ảnh gửi Gemini (Ảnh 1 sạch `>=1024px`, Ảnh 2 đánh số tránh che chữ `<=768px`), parse JSON, lọc `[SFX]`, ghép ruby. | Ổn định |
| `src/ObyG/ocr/page_ocr.py` | `ocr_page()`, `ocr_regions()`, `box_2d_to_pixel_crop()`, `build_edit_items_from_parsed()` | Thực thi OCR trang đơn (1 pass ONNX trước khi fallback plain) và **Vùng khoanh** multi-region qua adapter Gemini. | Ổn định |
| `src/ObyG/ocr/prompts.py` | `get_ocr_prompt()`, `CROP_OCR_PROMPT`, `OcrBoxItem`, `CropOcrItem`, `MultiRegionCropEntry`, `SAFETY_SETTINGS`, `parse_ocr_response_items()`, `build_multi_region_crop_prompt()` | Định nghĩa prompt cho 3 chế độ OCR (`manga_jp_en`, `manga_jp_sfx`, `manga_vi`), lazy-load Pydantic schemas, cấu hình an toàn `BLOCK_NONE`. | Ổn định |
| `src/ObyG/ocr/text_boxes.py` | `find_text_clusters()`, `refine_boxes_on_gray()`, `refine_boxes_with_ink()` | Lazy-load `cv2`/`numpy`; tinh chỉnh `box_2d` theo nét mực khi chạy plain fallback. | Ổn định |
| `src/ObyG/ocr/reading_layout.py` | `panels_in_reading_order()`, `panel_index()` | Cắt XY-cut đệ quy tìm khung panel manga theo thứ tự Phải → Trái, Trên → Dưới. | Ổn định |
| `src/ObyG/ocr/furigana.py` | `PageRuby`, `parse_segments()`, `strip_ruby()`, `annotate()`, `join_segments()` | Tách và khôi phục ruby Aozora (`漢字《かんじ》` / `｜base《reading》`). | Ổn định |
| `src/ObyG/ocr/batch_runner.py` | `OcrBatchRunner`, `RunnerState`, `PageTask`, `PageResult`, `ProgressSnapshot` | Bộ điều phối OCR đa luồng dùng `ThreadPoolExecutor`, hỗ trợ pause/resume, stop, ETA, circuit breaker (`MAX_CONSECUTIVE_SKIPS = 3`), tuần tự hóa checkpoint theo `_cp_seq`. | Ổn định |

### 4.4 Translation, Editor, Workspace & Infra

| Đường dẫn | Thành phần chính | Trách nhiệm | Trạng thái |
|---|---|---|---|
| `src/ObyG/translation/translator.py` | `translate_chapter()`, `TranslationResult`, `build_translation_chunks()`, `reconcile_page_translations()` | Dịch JP→VI theo chunk ≤40 trang, `global_brief` + `context_tail` 15 cặp, đối khớp 1-1 **Dòng thoại**, giữ `[SFX] `. | Thiếu retry khi `key_pool is None`. |
| `src/ObyG/translation/policy.py` | `TranslationPolicy`, `resolve_translation_policy()`, `normalize_translation_mode()` | Thực thi **Chính sách dịch** (`enabled`, `auto_after_ocr`). | Ổn định |
| `src/ObyG/editor/state.py` | `EditSnapshot`, `EditPageHistory`, `split_edit_item()`, `merge_edit_item_with_previous()`, `delete_edit_items()`, `reorder_edit_items()` | Phép biến đổi thuần cho danh sách **Dòng thoại** và stack Undo/Redo tối đa 50 bước. | Ổn định |
| `src/ObyG/editor/document.py` | `ChapterDocument` | Chủ sở hữu duy nhất của trang, **Dòng thoại**, `PageRuby`, `EditPageHistory`, và `attach_image_folder()`. | Ổn định |
| `src/ObyG/editor/export.py` | `format_chapter_export_text()`, `format_chapter_interleaved_export_text()`, `derive_bilingual_export_paths()`, `build_default_export_path()` | Định dạng & xuất đơn ngữ / song ngữ so le. | Ổn định |
| `src/ObyG/workspace/state.py` | `WorkspaceMachine`, `WorkspacePhase`, `JobKind`, `JobSnapshot`, `InvalidStateTransitionError` | Máy trạng thái hai trục (`phase × job`), cờ `allowed_actions`, lỗi HTTP 409. | Có sai lệch nhẹ giữa guard và `allowed_actions()`. |
| `src/ObyG/workspace/config.py` | `AppConfig`, `RuntimeBatchConfig`, `resolve_data_dir()`, `load_config()`, `apply_config_patch()`, `save_config()`, `write_text_atomic()` | Chuẩn hóa cấu hình (`config.json`), xác định thư mục dữ liệu, ghi file nguyên tử. | Ổn định |
| `src/ObyG/workspace/checkpoints.py` | `CheckpointStore`, `OpenedCheckpoint`, `BatchCheckpoint`, `CheckpointSummary`, `load_checkpoint()`, `save_checkpoint()` | Lưu/mở/dò thư mục/đổi tên/xóa **Chương đã lưu** (kèm bản sao dự phòng & đồng bộ `.txt` theo mtime). | Ổn định |
| `src/ObyG/infra/gemini_client.py` | `ModelOption`, `create_genai_client()`, `fetch_available_models()`, `probe_api_key()`, `build_thinking_config_kwargs()` | Khởi tạo `genai.Client` (AI Studio / Vertex Express), lọc model, kiểm tra key. | Ổn định |
| `src/ObyG/infra/key_pool.py` | `ApiKeyPool`, `KeySlot`, `KeySlotState`, `check_api_keys_health()`, `promote_healthy_primary()` | Round-robin nhiều key với cửa sổ RPM 60s độc lập, cooldown 429, failover & đôn key khỏe. | Ổn định |
| `src/ObyG/infra/rate_limiter.py` | `RateLimiter`, `default_rpm_for_model()` | Cửa sổ trượt RPM 60s dùng chung / đơn key. | Ổn định |
| `src/ObyG/infra/api_errors.py` | `ApiErrorKind`, `ClassifiedError`, `classify_api_error()`, `redact_secrets()` | Phân loại 9 loại lỗi Gemini và che API key. | Ổn định |
| `src/ObyG/infra/image_utils.py` | `collect_image_files()`, `prepare_image_bytes()`, `prepare_cropped_image_bytes()`, `enlarge_small_crop()`, `render_boxes_overlay()` | Thu thập ảnh tự nhiên, EXIF/alpha, cắt/nén vùng khoanh, vẽ overlay thumbnail. | Ổn định |
| `src/ObyG/infra/updater.py` | `UpdateStatus`, `BuildIdentity`, `UpdateManifest`, `check_for_update()`, `download_update_file()`, `launch_windows_installer()` | Tự cập nhật từ GitHub Releases (chống hạ cấp, SHA-256, Inno Setup silent). | Ổn định |
| `src/ObyG/infra/error_log.py` | `configure_error_log()`, `log_event()` | Ghi log xoay vòng `obyg.log` (1MB × 3), tự che bí mật. | Ổn định |

### 4.5 Frontend SPA (`desktop/src/`)

| Đường dẫn | Thành phần chính | Trách nhiệm | Trạng thái |
|---|---|---|---|
| `desktop/src/main.tsx` | `createRoot` | Mount `App` trong `ConfirmProvider`. | Ổn định |
| `desktop/src/App.tsx` | `App()`, `ActiveModal` | Điều phối giao diện chính, modal, auto-check update và nối `useWorkspaceStream`, `useEditSession`, `useDesktopBridge`. | Ổn định |
| `desktop/src/hooks/useWorkspaceStream.ts` | `useWorkspaceStream()` | Kết nối SSE `EventSource`, fallback REST 800ms, cập nhật `snapshot`, `connState`, `updateState` và âm báo. | Ổn định |
| `desktop/src/hooks/useEditSession.ts` | `useEditSession()`, `EditSessionController` | Quản lý trạng thái Edit Mode, **Nhóm chọn**, debounce/flush khi gõ, và toàn bộ lệnh sửa/lưu/Re-OCR. | Ổn định |
| `desktop/src/hooks/useDesktopBridge.ts` | `useDesktopBridge()` | Giao thức WebView2 phía frontend: kéo-thả khung trái, xác nhận thay thế chương và xác nhận thoát khi bận. | Ổn định |
| `desktop/src/hooks/useGlobalShortcuts.ts` | `useGlobalShortcuts()` | Phím tắt toàn cục (`F1`, `Ctrl+G/S/Z/Y/←/→`, `Escape`) gọi qua `EditSession`. | Ổn định |
| `desktop/src/api/api.ts`, `desktop/src/api/types.ts` | `api`, `eventsUrl()`, `WorkspaceSnapshot`, `AppConfig`, `BilingualLineItem` | Client HTTP/SSE, bridge `window.pywebview.api` và định nghĩa kiểu TypeScript. | Đánh rơi chi tiết 409 khi throw `Error`. |
| `desktop/src/lib/` | `rowOps.ts`, `sound.ts`, `ruby.tsx` (`renderRubySegments`) | Phép biến đổi thuần **Dòng thoại**, Web Audio notification và render `<ruby><rt>`. | Ổn định |
| `desktop/src/features/layout/` | `HeaderBar.tsx`, `SplitPane.tsx`, `ConfirmDialog.tsx` | Thanh tiêu đề, chia đôi màn hình kéo giãn và hộp thoại xác nhận in-app. | `SplitPane` có rò listener `window.blur` khi kéo. |
| `desktop/src/features/setup/` | `SetupPanel.tsx` | Chọn thư mục/ảnh, API Key, model/thinking/luồng, ngôn ngữ nguồn, chiều đọc, **Chế độ dịch**, context và nhật ký. | Ổn định |
| `desktop/src/features/editor/` | `EditPanel.tsx`, `EditToolbar.tsx`, `AutoGrowTextarea.tsx`, `ImageViewer.tsx` | Biên tập **Dòng thoại** 2 chiều, thanh công cụ, textarea tự giãn, zoom/pan/overlay/vùng khoanh. | Thiếu `flushPendingTyping()` ở vài nút; `ImageViewer` thiếu `ResizeObserver` ở `fit`. |
| `desktop/src/features/modals/` | `ApiKeysModal`, `ExportSettingsModal`, `PagePickerModal`, `SavedChaptersModal`, `TranslateModal`, `UpdateModal` | Các hộp thoại quản lý key, xuất file, chọn trang, **Chương đã lưu**, dịch và cập nhật. | Chi tiết tồn đọng ở `docs/IMPLEMENTATION.md`. |

### 4.6 Đóng gói & CI/CD

| Đường dẫn | Thành phần chính | Trách nhiệm | Trạng thái |
|---|---|---|---|
| `packaging/ObyG.spec` | `Analysis`, `EXE`, `COLLECT` | Cấu hình PyInstaller `--onedir` nhúng `desktop/dist` xuất `dist/ObyG/ObyG.exe`. | Đã đồng bộ |
| `packaging/ObyG.iss` | Inno Setup 6 script | Đóng gói `dist/ObyG/*` thành `dist/ObyG-Setup.exe` (`MyAppVersion` `0.5.6`). | Đã đồng bộ |
| `.github/workflows/ci.yml` | Jobs `test` & `frontend` | Chạy `pytest`, `tsc --noEmit`, `vitest`, và `vite build` trên mọi push/PR. | Đã đồng bộ |
| `.github/workflows/release-latest.yml` | Job `build-and-release` | Build React SPA, chạy `pytest`, stamp `build_info.py`, build PyInstaller + Inno Setup, tạo `update_manifest.json` và đẩy release `latest`. | Đã đồng bộ |

---

## 5. Dependencies chính

- **Python (`pyproject.toml`, yêu cầu `>=3.11`)**:
  - `google-genai >= 1.0.0`: Giao tiếp Gemini API (AI Studio & Vertex AI Express) với structured JSON output.
  - `onnxruntime >= 1.17.0` + `huggingface-hub >= 0.23.0` + `numpy >= 1.26`: Tải và suy luận 2 model ONNX (`ogkalu/comic-text-and-bubble-detector`, `lordtrilink/manga-text-detector-v0`) theo thứ tự provider `DmlExecutionProvider` → `CUDAExecutionProvider` → `CPUExecutionProvider`.
  - `opencv-python-headless >= 4.8` + `pillow >= 10.0.0`: Xử lý ảnh, cắt vùng, tinh chỉnh box theo nét mực (`ocr/text_boxes.py`), cắt panel (`ocr/reading_layout.py`), mã hóa JPEG/PNG.
  - `pywebview >= 6.2.1`: Cửa sổ desktop Edge WebView2 và cầu nối `JsBridge`.
  - `pyinstaller >= 6.0.0` (extra `build`): Đóng gói thư mục chạy Windows.
- **Frontend (`desktop/package.json`)**:
  - Runtime: `react ^19.1.0`, `react-dom ^19.1.0`, `lucide-react ^0.511.0`.
  - Build & Test: `vite ^6.3.0`, `@vitejs/plugin-react ^4.5.0`, `typescript ^5.8.0`, `tailwindcss ^4.1.0`, `@tailwindcss/vite ^4.1.0`, `vitest ^5.1.2`.
- **Nền tảng Windows**: Edge WebView2 Runtime (tích hợp sẵn trên Windows 10/11), Inno Setup 6 (`ISCC.exe`) cho bộ cài.

---

## 6. Ranh giới dữ liệu, bảo mật & lưu trữ

- **Phạm vi mạng**: `ObyGLocalServer` chỉ lắng nghe trên `127.0.0.1` với cổng ngẫu nhiên (`0`), tránh xung đột cổng và không mở ra mạng LAN.
- **Xác thực API cục bộ**: Mọi endpoint `/api/*` yêu cầu token ngẫu nhiên `secrets.token_urlsafe(32)` kiểm tra bằng `hmac.compare_digest` qua `X-ObyG-Token` hoặc `?token=`.
- **Phân tách thư mục dữ liệu (`resolve_data_dir()` trong `src/ObyG/workspace/config.py`)**:
  1. Nếu đặt biến môi trường `OBYG_DATA_DIR` → dùng đường dẫn đó (`tests/conftest.py` tự động gán thư mục tạm để cô lập test).
  2. Nếu chạy bản đóng gói (`sys.frozen`) → `%LOCALAPPDATA%\ObyG\ObyG_Data\`.
  3. Nếu chạy từ mã nguồn → `<cwd>/ObyG_Data/`.
- **Kiểm soát vệ sinh repo (`tests/test_repo_hygiene.py`)**: Ngăn lọt tệp cấu hình AI/tooling local, thư mục dữ liệu runtime và secret vào `git ls-files`.
- **Tính toàn vẹn tệp & cập nhật**: Ghi `config.json`, checkpoint và file xuất qua tệp `.tmp` cùng thư mục rồi `os.replace()` (`write_text_atomic`); file log `obyg.log` tự che API key trước khi ghi; bộ cài tự động cập nhật bị khóa vào tiền tố `https://github.com/HunderBlade/ObyG/` và kiểm tra SHA-256 trước khi chạy installer.
