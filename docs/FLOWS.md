# Luồng hoạt động chính (Flows)

> Tài liệu mô tả chính xác các luồng thực thi đang tồn tại trong mã nguồn hiện tại. Những đoạn gắn nhãn `[WIP]` phản ánh các điểm tồn đọng kiến trúc được ghi trong `docs/IMPLEMENTATION.md`.

---

## 1. Khởi động ứng dụng, Bootstrap SSE/REST & Close Guard

### Đường dẫn & Hàm chính
- `src/ObyG/__main__.py`: `main()` → gọi `src/ObyG/desktop.py:main()`.
- `src/ObyG/desktop.py`: `ServerAppState()`, `ObyGLocalServer(state=state).start()`, `JsBridge(state)`, `webview.create_window(...)`, `_on_loaded()`, `_on_drop()`, `_on_closing()`, `JsBridge.confirm_close()`.
- `src/ObyG/server/http_server.py`: `_ObyGRequestHandler._serve_static()`, `_handle_sse()`.
- `desktop/src/hooks/useWorkspaceStream.ts`: mở `EventSource` (`eventsUrl()`) + timer dự phòng 800ms gọi `api.getState()`.
- `desktop/src/hooks/useGlobalShortcuts.ts` + `desktop/src/features/layout/ConfirmDialog.tsx`: listener `obyg:request-close`, `ConfirmProvider`, `useConfirm()`.

```mermaid
sequenceDiagram
    autonumber
    participant Py as "desktop.py:main()"
    participant Srv as "http_server.py:ObyGLocalServer"
    participant St as "state.py:ServerAppState"
    participant WV as "pywebview (Edge WebView2)"
    participant UI as "desktop/src/hooks/useWorkspaceStream.ts"

    Py->>St: Khoi tao ServerAppState()
    Py->>Srv: start() tren 127.0.0.1:0
    Py->>WV: create_window(url=base_url, js_api=JsBridge)
    WV->>Srv: GET / (index.html)
    Srv-->>WV: index.html + window.__OBYG_BOOTSTRAP__ (session token)
    WV->>UI: Mount React (ConfirmProvider -> App)
    UI->>Srv: GET /api/events?token=... (EventSource)
    Srv-->>UI: event: state (snapshot dau tien)
    Note over UI: Timer 800ms goi GET /api/state neu chua nhan event state tu SSE
    loop Moi 15s khi hang doi rong
        Srv-->>UI: ": heartbeat"
    end

    Note over WV,UI: Close Guard khi dang co tac vu
    WV->>Py: window.events.closing -> _on_closing()
    alt not should_force_close and state.has_active_job()
        Py->>UI: evaluate_js("dispatchEvent('obyg:request-close')")
        Py-->>WV: return False (chan dong cua so)
        UI->>UI: ConfirmDialog.confirm(...)
        UI->>Py: window.pywebview.api.confirm_close()
        Py->>WV: window.destroy()
    else Khong co job hoac da force close
        Py->>Srv: server.stop()
        Py-->>WV: return True
    end
```

### Kênh sự kiện SSE (`GET /api/events`) & Kéo-thả tệp
- Backend `ServerAppState.publish()` (`src/ObyG/server/state.py`) đẩy vào hàng đợi `queue.Queue(maxsize=256)` của từng client (khi đầy thì bỏ sự kiện cũ nhất). Tổng cộng backend phát **9 loại event**: `state`, `log`, `config`, `models`, `progress`, `page_started`, `page_updated`, `job_done`, `update_state`.
- Frontend `desktop/src/hooks/useWorkspaceStream.ts` hiện đăng ký **6 loại**: `state`, `progress`, `page_started`, `log`, `job_done`, `update_state` (3 event `config`, `models`, `page_updated` chưa có listener `[WIP]`).
- **Kéo-thả tệp**: Sau `window.events.loaded`, `desktop.py:_on_loaded()` gắn `DOMEventHandler(_on_drop)` đọc `pywebviewFullPath` từ `dataTransfer.files` và gọi thẳng `ServerAppState.load_paths(paths)` nếu không có job đang chạy.

---

## 2. Vòng đời State Machine (`WorkspaceMachine` & `OcrBatchRunner`)

Theo `docs/adr/0001-explicit-state-machines.md`, toàn bộ vòng đời ứng dụng được điều phối bởi 2 trục trực giao trong `src/ObyG/workspace/state.py`: `WorkspacePhase` (`empty` | `ready` | `editing`) và `JobKind`.

```mermaid
stateDiagram-v2
    [*] --> empty_idle : "Khoi tao"
    empty_idle --> ready_idle : "load_paths() -> on_files_loaded(true)"
    ready_idle --> editing_idle : "enter_edit() / finish_ocr(enter_edit=true)"
    editing_idle --> ready_idle : "exit_edit()"
    empty_idle --> editing_idle : "open_checkpoint()"
    ready_idle --> editing_idle : "open_checkpoint()"

    state ready_idle {
        [*] --> idle
    }

    ready_idle --> ready_ocr : "start_ocr() -> ocr_running"
    ready_ocr --> ready_paused : "pause_ocr() -> ocr_paused"
    ready_paused --> ready_ocr : "resume_ocr() -> ocr_running"
    ready_ocr --> editing_idle : "finish_ocr(enter_edit=true)"
    ready_ocr --> ready_idle : "cancel_ocr() / finish_ocr(enter_edit=false)"

    editing_idle --> editing_reocr : "start_reocr() -> reocr_page"
    editing_reocr --> editing_idle : "finish_reocr()"

    ready_idle --> translating : "start_translation() (auto sau OCR)"
    editing_idle --> translating : "start_translation() (tu Edit Mode)"
    translating --> editing_idle : "finish_translation(enter_edit=true) / cancel_translation()"
    translating --> ready_idle : "finish_translation(enter_edit=false)"
```

### Quy tắc chuyển trạng thái & Hợp đồng HTTP 409
- `WorkspaceMachine` bảo đảm tại một thời điểm chỉ có tối đa 1 `JobKind != idle`.
- Các lệnh xung đột ném `InvalidStateTransitionError` (`src/ObyG/workspace/state.py`), bị `http_server.py` chuyển thành **HTTP 409 Conflict** kèm `code: "INVALID_STATE_TRANSITION"`, `phase`, `job`, `allowed_actions`.
- Các lệnh idempotent (`pause_ocr` khi đã `ocr_paused`, `resume_ocr` khi đã `ocr_running`, `cancel_ocr`/`cancel_translation` khi `idle`) trả về no-op an toàn (**HTTP 200**).
- **`[WIP]` Điểm chưa khớp ADR 0001**: `JobKind.ocr_preflight` chưa từng được gọi; `JobKind.ocr_stopping` và `JobKind.translate_cancelling` bị xóa về `idle` ngay trong cùng khối lock nên client không quan sát được; phía frontend `App.tsx` chưa đọc `snapshot.phase` và `snapshot.job` mà vẫn dùng các cờ boolean tương thích (`is_edit_mode`, `is_running`, `is_translating`, `is_reocr_running`).

---

## 3. Luồng Batch OCR & Pipeline nhận diện chữ

### Đường dẫn & Hàm chính
- Frontend: `desktop/src/features/setup/SetupPanel.tsx` → `api.startOcr()` (`POST /api/ocr/start`).
- Điều phối: `src/ObyG/server/ocr_service.py` (`OcrService.start_batch_ocr()`, `prepare_page_request()`, `ocr_single_page()`, callbacks `_on_page_started`, `_on_page_completed`, `_on_complete`, `_on_fatal`).
- Batch Engine: `src/ObyG/ocr/batch_runner.py` (`OcrBatchRunner`, `_worker_loop()`, `_run_with_retries()`, `_persist_checkpoint_async()`).
- Nhánh Local ONNX + 2 ảnh: `src/ObyG/ocr/onnx_detector.py` (`detect_page_boxes()`, `merge_and_group_detections()`, `sort_boxes_reading_order()`, `pad_box_for_furigana()`) + `src/ObyG/ocr/reading_layout.py` (`panels_in_reading_order()`, `panel_index()`) + `src/ObyG/ocr/local_ocr_pipeline.py` (`build_local_ocr_request()`, `_draw_numbered_boxes()`, `_place_label_rect()`, `_parse_crop_response()`).
- Nhánh Plain Gemini Fallback: `src/ObyG/infra/image_utils.py` (`prepare_image_bytes()`) + `src/ObyG/ocr/prompts.py` (`get_ocr_prompt()`, `OcrBoxItem`) + `src/ObyG/ocr/text_boxes.py` (`refine_boxes_with_ink()`).
- Tách Furigana & Chính sách dịch: `src/ObyG/ocr/furigana.py` (`PageRuby.take()`, `annotate()`) + `src/ObyG/translation/policy.py` (`resolve_translation_policy()`).

```mermaid
flowchart TD
    Start["OcrService.start_batch_ocr() -> OcrBatchRunner.start()"] --> Prep["prepare_page_request(page_index)"]
    Prep --> CheckLocal{"local_detector_supported(prompt_mode)<br/>(JP mode + onnxruntime + huggingface_hub)?"}

    CheckLocal -- "Co" --> Onnx["onnx_detector.detect_page_boxes()<br/>RT-DETR-v2 (640) + YOLO11s (1024)"]
    Onnx --> Merge["merge_and_group_detections()<br/>NMS IoU=0.45 + IoS=0.70 + gan bubble_box"]
    Merge --> Sort["sort_boxes_reading_order()<br/>XY-cut panels + Kahn topological sort"]
    Sort --> HasBox{"So box > 0?"}

    HasBox -- "Co" --> DualImg["local_ocr_pipeline.build_local_ocr_request()<br/>Anh 1 sach >=1024px + Anh 2 danh so <=768px"]
    DualImg --> GemCrop["Gemini API (CropOcrItem schema + CROP_OCR_PROMPT)"]
    GemCrop --> ParseCrop["_parse_crop_response()<br/>Giu thu tu Gemini + loc SFX theo bubble_box + annotate ruby"]
    ParseCrop --> DonePage["PageResult.items"]

    CheckLocal -- "Khong (manga_vi hoac thieu ONNX)" --> PlainImg["image_utils.prepare_image_bytes() (target 900px)"]
    HasBox -- "0 box" --> PlainImg
    PlainImg --> GemPlain["Gemini API (OcrBoxItem: box_2d truoc text)"]
    GemPlain --> Ink["text_boxes.refine_boxes_with_ink() (OpenCV)"]
    Ink --> InvalidCheck{"has_invalid_box?"}
    InvalidCheck -- "Lan 1" --> GemPlain
    InvalidCheck -- "Khong / Da retry" --> DonePage

    DonePage --> Runner["OcrBatchRunner._on_page_completed()<br/>Ghi checkpoint tuan tu (_cp_seq)"]
    Runner --> Complete{"Hoan tat tat ca trang?"}
    Complete -- "Chua" --> Prep
    Complete -- "Roi" --> TakeRuby["_on_complete()<br/>take_furigana() -> page_ruby + ocr_results"]
    TakeRuby --> Policy{"resolve_translation_policy()<br/>auto_after_ocr?"}
    Policy -- "True (Che do dich = before)" --> AutoTrans["start_translation(scope='chapter') -> job_done(ocr_to_translate)"]
    Policy -- "False" --> EnterEdit["finish_ocr(enter_edit=True) -> page 0 -> job_done(ocr)"]
```

### Cơ chế Retry, Multi-Key Failover & Circuit Breaker
- Trong `OcrBatchRunner._run_with_retries()`:
  - Nếu có nhiều key (`len(all_ocr_keys) > 1`), runner dùng `ApiKeyPool` (round-robin từng key với cửa sổ trượt 60s độc lập); nếu 1 key, dùng `RateLimiter`.
  - `api_errors.classify_api_error()` phân loại lỗi: `KEY_INVALID` / `QUOTA_DAILY` (`PER_KEY_FATAL_KINDS`) sẽ vô hiệu hóa riêng key đó và chuyển sang key khác ngay nếu còn key khỏe; `MODEL_NOT_FOUND` / `BAD_REQUEST` (`BATCH_FATAL_KINDS`) hoặc hết key (`AllKeysExhaustedError`) làm dừng toàn lô.
  - Lỗi tạm thời (429 RPM/TPM, 503 `MAX_503_RETRIES=5`, lỗi mạng) thử lại tối đa `MAX_PAGE_RETRIES=10` lần với backoff `min(2**attempt, max_retry_delay)`.
  - Nếu `MAX_CONSECUTIVE_SKIPS=3` trang liên tiếp thất bại, runner ném `FatalOcrError` để ngắt lô.
  - Checkpoint chỉ lưu các trang thành công (`if not res.failed`) và không tự xóa nếu vẫn còn trang lỗi.

---

## 4. Luồng Dịch chương / trang & Hủy dịch tức thì

### Đường dẫn & Hàm chính
- Kích hoạt tự động sau OCR (`OcrService`) hoặc thủ công từ `desktop/src/features/modals/TranslateModal.tsx` (`POST /api/translate/start`).
- Điều phối: `src/ObyG/server/translation_service.py` (`TranslationService.start_translation()`, `cancel_translation()`).
- Engine dịch: `src/ObyG/translation/translator.py` (`translate_chapter()`, `build_translation_chunks()`, `_summarize_full_chapter_context()`, `_build_chunk_prompt_payload()`, `_call_with_failover()`, `parse_translation_response()`, `reconcile_page_translations()`, `_preserve_sfx_prefixes()`).

```mermaid
sequenceDiagram
    autonumber
    participant UI as "TranslateModal / OcrService"
    participant Svc as "TranslationService"
    participant Tr as "translator.py:translate_chapter()"
    participant Pool as "ApiKeyPool"
    participant Gem as "Google Gemini API"

    UI->>Svc: start_translation(scope, model, thinking, honorifics, context)
    Svc->>Svc: _workspace.start_translation() + with_furigana()
    Svc->>Tr: Thread daemon worker
    Tr->>Tr: build_translation_chunks() (<=40 trang/chunk)
    opt enable_global_brief and total_chunks > 1
        Tr->>Pool: _summarize_full_chapter_context()
        Pool->>Gem: Tao global_brief (~400 tu tieng Viet)
        Gem-->>Tr: global_brief (bo qua neu loi non-fatal)
    end
    loop Tung chunk (page_indices)
        Tr->>Tr: _build_chunk_prompt_payload(global_brief, context_tail[15], user_context, honorifics)
        Tr->>Pool: _call_with_failover()
        Pool->>Gem: generate_content(TranslationBatchResponse JSON)
        Gem-->>Tr: TranslatedPagePayload[]
        Tr->>Tr: reconcile_page_translations() (khop 1-1 Dong thoai) + _preserve_sfx_prefixes()
        Tr->>Tr: Cap nhat context_tail (15 cap JP-VI gan nhat)
    end

    alt Hoan tat & van con owner (_translate_cancel_event is cancel_ev)
        Tr-->>Svc: TranslationResult
        Svc->>Svc: Ghi vi_text vao ocr_results + xoa edit_histories[p] + persist_checkpoint()
        Svc-->>UI: SSE job_done(kind="translate")
    else Nguoi dung bam Huy dich (cancel_translation)
        UI->>Svc: POST /api/translate/cancel
        Svc->>Svc: Dat _translate_cancel_event = None + cancel_ev.set() + finish_translation()
        Svc-->>UI: SSE job_done(kind="translate_cancelled")
        Note over Tr,Svc: Thread cu ket thuc muon se bi bo qua ket qua (owner = False)
    end
```

---

## 5. Luồng Edit Mode, Re-OCR, Furigana & Xuất / Mở lại chương

### Đường dẫn & Hàm chính
- Frontend: `desktop/src/App.tsx`, `desktop/src/features/editor/EditPanel.tsx`, `EditToolbar.tsx`, `AutoGrowTextarea.tsx`, `ImageViewer.tsx`, `desktop/src/lib/rowOps.ts`, `desktop/src/features/modals/SavedChaptersModal.tsx`, `ExportSettingsModal.tsx`.
- Backend: `src/ObyG/server/edit_service.py` (`EditService`) & `src/ObyG/server/ocr_service.py` (`reocr_page()`), `src/ObyG/editor/state.py` (`EditPageHistory`), `src/ObyG/ocr/furigana.py` (`PageRuby`), `src/ObyG/editor/export.py`, `src/ObyG/workspace/checkpoints.py` (`find_checkpoint_by_exported_path()`).

```mermaid
sequenceDiagram
    autonumber
    participant IV as "ImageViewer.tsx"
    participant EP as "EditPanel.tsx"
    participant Svc as "EditService / OcrService"
    participant Core as "PageRuby / EditPageHistory / export.py"

    EP->>Svc: GET /api/edit/page/:idx
    Svc->>Core: attach_ruby_field() (PageRuby.restore)
    Svc-->>EP: items (co ruby_text), can_undo, can_redo

    Note over EP,Svc: Chinh sua & Debounce 450ms
    EP->>EP: handleTextChange() -> editSync="typing" (450ms timer)
    EP->>Svc: PUT /api/edit/page/:idx (record_history=true)
    Svc->>Core: strip_ruby -> renumber -> EditPageHistory.push(max 50)
    Svc-->>EP: editSync="dirty" (da luu server, chua xuat .txt)

    Note over IV,EP: Xoa box truc tiep tren anh
    IV->>EP: Nut X tren box dang chon -> rowOps.deleteRow()
    EP->>Svc: flushPendingTyping() + PUT /api/edit/page/:idx

    Note over IV,Svc: Vung khoanh Re-OCR (dong bo tren HTTP thread)
    IV->>EP: onConfirmCropRegions(regions) -> flushPendingTyping()
    EP->>Svc: POST /api/edit/page/:idx/reocr (regions)
    Svc->>Svc: Crop PNG goc + enlarge_small_crop()
    alt len(regions) > 1
        Svc->>Svc: 1 request Gemini (MultiRegionCropEntry) + fallback don le cho vung thieu
    else len(regions) == 1
        Svc->>Svc: 1 request Gemini (list[str])
    end
    Svc->>Core: Append Dong thoai moi + push EditSnapshot + persist_checkpoint()
    Svc-->>EP: items da cap nhat (khong ghi de original_ocr_results)

    Note over EP,Core: Xuat file & Mo lai tu .txt
    EP->>Svc: POST /api/export/final (dest_path)
    Svc->>Core: export_to_path() (separate / interleaved / all) + write_text_atomic()
    Svc->>Core: persist_checkpoint(exported_paths=[written[0]])
```

### Quy ước Furigana & Lịch sử trang
- `ServerAppState.ocr_results` luôn lưu văn bản tiếng Nhật **đã tách bỏ furigana** (`PageRuby.take()`), còn `page_ruby[idx]` giữ bản đồ `lines` (khớp chính xác dòng cũ) và kho `pairs` dự phòng (`PageRuby.restore()`) để tái tạo `ruby_text` dạng Aozora (`漢字《かんじ》` / `｜base《reading》`) ngay cả sau khi người dùng sửa một phần câu.
- **Mở lại chương**: `SavedChaptersModal.tsx` gọi `POST /api/checkpoints/open` (theo tệp checkpoint JSON) hoặc `POST /api/checkpoints/reopen-txt` (tra `find_checkpoint_by_exported_path()` theo `BatchCheckpoint.exported_paths`), nhảy thẳng vào `WorkspacePhase.editing`.

---

## 6. Luồng Auto-Update

### Đường dẫn & Hàm chính
- Frontend: `desktop/src/App.tsx` (tự kiểm tra khi khởi động nếu `config.check_update` bật), `desktop/src/features/layout/HeaderBar.tsx`, `desktop/src/features/modals/UpdateModal.tsx`.
- Backend: `src/ObyG/server/update_service.py` (`UpdateService`), `src/ObyG/infra/updater.py` (`check_for_update()`, `download_update_file()`, `launch_windows_installer()`).

```mermaid
sequenceDiagram
    autonumber
    participant UI as "App.tsx / UpdateModal.tsx"
    participant Svc as "UpdateService"
    participant Up as "infra/updater.py"
    participant GH as "GitHub Releases (latest)"
    participant Win as "Inno Setup (ObyG-Setup.exe)"

    UI->>Svc: POST /api/update/check
    Svc->>Up: cleanup_stale_installers() + check_for_update()
    alt Chua dong goi (not sys.frozen)
        Up-->>Svc: UpdateStatus.unsupported_in_dev
    else Ban cai dat (sys.frozen)
        Up->>GH: GET .../releases/download/latest/update_manifest.json
        GH-->>Up: manifest (version, build_sha, built_at, sha256, download_url)
        Up->>Up: is_update_available() (so sanh SHA & chong ha cap built_at)
    end
    Svc-->>UI: UpdateState + SSE update_state

    opt Nguoi dung bam "Cap nhat ngay"
        UI->>Svc: POST /api/update/install
        Svc->>Svc: Kiem tra has_active_job() (neu ban -> HTTP 409)
        Svc->>Up: Thread ObyG-UpdateDownload -> download_update_file()
        Up->>GH: Stream tai ve ObyG_Data/updates/*.part
        Note over Svc,UI: Throttle SSE update_state moi 100ms
        Up->>Up: Xac minh tien to URL GitHub repo + SHA-256 -> os.replace()
        Up->>Win: ShellExecuteW("runas", "/SILENT ... /CLOSEAPPLICATIONS")
        Svc->>Svc: Timer 0.4s -> window.destroy()
    end
```
