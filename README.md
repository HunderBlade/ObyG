<p align="left">
  <img src="desktop/public/icon.png" alt="ObyG" width="72" />
</p>

# ObyG

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)
![Google Gemini](https://img.shields.io/badge/Google-Gemini%20API-4285F4?logo=google&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

Ứng dụng desktop (Windows) hỗ trợ OCR và dịch hàng loạt trang truyện tranh bằng **Google Gemini**. Giao diện **React + TypeScript + Edge WebView2 (`pywebview`)** kết nối với local HTTP/SSE bridge, tối ưu cho quy trình biên tập manga: nhận diện vùng chữ cục bộ bằng ONNX, xử lý đa luồng, tự lưu checkpoint và chỉnh sửa song ngữ trực tiếp bên cạnh ảnh gốc.

---

## Tính năng chính

- **OCR đa luồng (`1–16` luồng) & Multi-Key Pool**: Xử lý song song tới `200` ảnh/lô (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tiff`), giữ đúng thứ tự trang `1 → N`, kiểm tra sức khỏe nhiều API key theo **Nhà cung cấp API** (`Google AI Studio` / `Vertex AI Express`) và tự chuyển key khi gặp lỗi/giới hạn.
- **3 chế độ OCR**:
  - **Manga JP / EN**: Nhận diện vùng chữ cục bộ bằng ONNX (RT-DETR-v2 + YOLO11s) kết hợp ảnh kép gửi Gemini (fallback OpenCV khi cần), hỗ trợ Furigana (`漢字《かんじ》` hiển thị `<ruby>`).
  - **Manga JP + SFX**: Giữ và gắn nhãn hiệu ứng âm thanh `[SFX]`.
  - **Manga Tiếng Việt (VI)**: OCR trực tiếp sang tiếng Việt theo thứ tự đọc Phải → Trái, Trên → Dưới.
- **Dịch JP → VI linh hoạt**:
  - 2 chế độ: **Dịch sau** (vào Edit Mode sửa thoại rồi bấm **Dịch**) và **Dịch trước** (tự động dịch ngay sau khi OCR xong).
  - Hỗ trợ **Context dịch** (bật/tắt, soạn trực tiếp hoặc nạp `.txt`, lưu bền vào cấu hình), chọn **Kính ngữ** mặc định (`Bỏ hậu tố (Việt hóa)` / `Giữ hậu tố`), chọn model/thinking riêng cho từng lần dịch, và **Hủy dịch** tức thì.
- **Edit Mode 2 chiều kèm ảnh gốc**:
  - Hiển thị khung `box_2d` trên ảnh (click chọn qua lại giữa ảnh và dòng thoại), **xóa box trực tiếp trên ảnh** (nút `✕` ở góc box đang chọn, tự xóa dòng thoại tương ứng).
  - Zoom/pan mượt, **Re-OCR** trang hoặc **Vùng khoanh** nhiều vùng cùng lúc, Undo/Redo, kéo-thả sắp xếp dòng, tách/gộp dòng, chế độ xem `Đổi JP/VI` / `3 cột` / `So le`, chỉnh cỡ chữ (`10–32px`).
- **Checkpoint & Xuất file**: Tự lưu tiến trình sau mỗi trang, mở lại chương từ danh sách **Chương đã lưu** hoặc từ file `.txt` đã xuất; xuất riêng hoặc xuất so le (`_bilingual.txt`) tùy biến ký hiệu.

---

## Cài đặt & Chạy từ mã nguồn

### Yêu cầu
- **Python `>= 3.11`** + **[`uv`](https://docs.astral.sh/uv/)**
- **Node.js `>= 20`** + `npm` (để build giao diện `desktop/`)
- Windows 10/11 (có sẵn Edge WebView2 Runtime)

### Chạy phát triển

```powershell
# 1. Cài đặt Python dependencies
uv sync

# 2. Build giao diện desktop (React -> desktop/dist)
cd desktop
npm install
npm run build
cd ..

# 3. Chạy ứng dụng
uv run ObyG
```

> **Nơi lưu dữ liệu & API key:** Bản cài đặt lưu tại `%LOCALAPPDATA%\ObyG\ObyG_Data\`. Bản chạy từ mã nguồn lưu tại `ObyG_Data/` (đã nằm trong `.gitignore`).

---

## Phím tắt hay dùng (Edit Mode)

| Phím tắt / Thao tác | Chức năng |
| :--- | :--- |
| `↑` / `↓` | Di chuyển giữa các dòng thoại |
| `Enter` | Tách phần sau con trỏ thành dòng mới bên dưới |
| `Backspace` (ở đầu dòng) | Gộp với dòng phía trên |
| `Ctrl+Delete` / `Ctrl+Backspace` | Xóa dòng đang chọn |
| `Ctrl+↑` / `Ctrl+↓` hoặc kéo-thả cột `No.` | Đổi thứ tự dòng |
| `Ctrl+Z` / `Ctrl+Y` (hoặc `Ctrl+Shift+Z`) | Hoàn tác / Làm lại |
| `Ctrl+T` | Đổi hiển thị JP / VI (chế độ `Đổi JP/VI`) |
| `←` / `→` (ngoài ô nhập) | Chuyển trang trước / sau |
| `Ctrl+G` | Mở lưới chọn trang nhanh |
| `Ctrl+S` / `Ctrl+Shift+S` | Lưu nháp / Lưu & Đóng (xuất `.txt`) |
| Lăn chuột / Kéo ảnh | Zoom quanh con trỏ / Di chuyển ảnh |

---

## Kiểm thử & Đóng gói

```powershell
# Python unit tests
$env:PYTHONPATH="src"; .\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider

# Frontend typecheck, unit tests & production build
cd desktop
npx tsc --noEmit
npm test
npm run build
cd ..

# Đóng gói PyInstaller (--onedir) -> dist/ObyG/
uv sync --extra build
uv run pyinstaller packaging/ObyG.spec --clean --noconfirm

# Tạo bộ cài Windows -> dist/ObyG-Setup.exe (cần Inno Setup 6)
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" packaging\ObyG.iss
```

---

## Cấu trúc dự án

```text
ObyG/
├── desktop/                # Frontend React 19 + TypeScript + Tailwind v4 + Vitest
│   └── src/
│       ├── api/            # REST/SSE client & TypeScript types
│       ├── features/       # layout/, setup/, editor/, modals/
│       ├── hooks/          # useWorkspaceStream, useGlobalShortcuts
│       └── lib/            # rowOps, ruby, sound
├── src/ObyG/
│   ├── __main__.py         # Entrypoint -> ObyG.desktop:main
│   ├── desktop.py          # Cửa sổ pywebview Edge WebView2 + JsBridge
│   ├── build_info.py     # Phiên bản & build SHA
│   ├── ocr/                # ONNX detector, local pipeline, prompts, layout, furigana, batch_runner
│   ├── translation/        # Translator & translation policy
│   ├── editor/             # EditorState, EditorSession, chapter export
│   ├── workspace/          # WorkspaceMachine, config, atomic checkpoints
│   ├── infra/              # Gemini client, key pool, rate limiter, error log, image utils, updater
│   └── server/             # Local HTTP/SSE bridge + ServerAppState facade & 5 services
├── packaging/
│   ├── ObyG.spec           # Cấu hình PyInstaller (--onedir, nhúng desktop/dist)
│   └── ObyG.iss            # Script Inno Setup 6 tạo ObyG-Setup.exe
├── docs/                   # Tài liệu kiến trúc, flows & ADR
├── GLOSSARY.md             # Thuật ngữ miền
└── tests/                  # Bộ kiểm thử Python (pytest)
```
