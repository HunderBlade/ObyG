<p align="left">
  <img src="desktop/public/icon.png" alt="ObyG" width="72" />
</p>

# ObyG

[English](README.md) | **Tiếng Việt**

[![Release](https://img.shields.io/github/v/release/HunderBlade/ObyG?label=Release)](https://github.com/HunderBlade/ObyG/releases/latest)
[![Download Windows](https://img.shields.io/badge/T%E1%BA%A3i%20v%E1%BB%81-Windows%20Installer-0078D6?logo=windows&logoColor=white)](https://github.com/HunderBlade/ObyG/releases/latest/download/ObyG-Setup.exe)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)
![Google Gemini](https://img.shields.io/badge/Google-Gemini%20API-4285F4?logo=google&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

Ứng dụng desktop (Windows) hỗ trợ OCR và dịch hàng loạt trang truyện tranh bằng **Google Gemini**. Giao diện song ngữ **Anh / Việt** (**React + TypeScript + Edge WebView2 `pywebview`**) kết nối với local HTTP/SSE bridge, tối ưu cho quy trình biên tập truyện: nhận diện vùng chữ cục bộ bằng ONNX, xử lý đa luồng, tự lưu **Chương đã lưu** và chỉnh sửa song ngữ trực tiếp bên cạnh ảnh gốc.

---

## Tải về & Cài đặt (Windows)

> **Tải nhanh:** **[Tải `ObyG-Setup.exe` (Mới nhất)](https://github.com/HunderBlade/ObyG/releases/latest/download/ObyG-Setup.exe)** · **[Bản phát hành mới nhất](https://github.com/HunderBlade/ObyG/releases/latest)** · **[Tất cả phiên bản (Releases)](https://github.com/HunderBlade/ObyG/releases)**

### Yêu cầu
- **Windows 10 / 11 (64-bit)** (đã có sẵn Microsoft Edge WebView2 Runtime).
- **Google Gemini API key** (tạo miễn phí hoặc trả phí tại [Google AI Studio](https://aistudio.google.com/apikey) hoặc Vertex AI Express).

### Các bước cài đặt
1. Truy cập trang **[GitHub Releases](https://github.com/HunderBlade/ObyG/releases)** (hoặc mở thẳng **[Bản phát hành mới nhất](https://github.com/HunderBlade/ObyG/releases/latest)**).
2. Trong mục **Assets**, tải file **`ObyG-Setup.exe`** (bản mới nhất) — hoặc chọn một bản `vX.Y.Z` cố định nếu cần.
3. Chạy **`ObyG-Setup.exe`** và làm theo hướng dẫn cài đặt.
   - Nếu Windows SmartScreen hiện cảnh báo *"Windows protected your PC"* (do bộ cài chưa ký chứng chỉ), bấm **More info** → **Run anyway**.
4. Mở **ObyG** từ Start Menu hoặc shortcut trên Desktop, sau đó nhập Gemini API key ở màn hình Setup để bắt đầu sử dụng.

### Cập nhật
- Ứng dụng hỗ trợ kiểm tra, tải và cài bản cập nhật mới trực tiếp bên trong giao diện.
- Dữ liệu chương đã lưu và API key đã mã hóa tại `%LOCALAPPDATA%\ObyG\ObyG_Data\` được giữ nguyên khi cập nhật.

---

## Tính năng chính

- **Giao diện song ngữ (`VI / EN`)**: Chuyển nhanh giao diện Tiếng Việt / Tiếng Anh qua nút `VI / EN` trên thanh tiêu đề (lưu vào cấu hình).
- **OCR đa luồng (`1–16` luồng) & Multi-Key Pool**: Xử lý song song tới `200` ảnh/lô (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tiff`), giữ đúng thứ tự trang `1 → N`, kiểm tra sức khỏe nhiều API key theo **Nhà cung cấp API** (`Google AI Studio` / `Vertex AI Express`) và tự xoay vòng toàn bộ API key (kể cả tối đa 3 vòng thử lại khi **Re-OCR**).
- **OCR đa ngôn ngữ & ONNX Complementary Fusion**:
  - Cấu hình độc lập 3 trục: **Ngôn ngữ nguồn** (`jp`, `en`, `zh`, `ko`, `vi`, `auto`), **Chiều đọc** (`Phải → Trái` mặc định cho Nhật/Anh/Việt, `Trái → Phải` cho Trung/Hàn/Khác) và bật/tắt **Giữ SFX** (`[SFX]`).
  - Nhận diện vùng chữ cục bộ kết hợp song song `RT-DETR-v2` + `YOLO11s` bằng WBF + agreement boost (ADR-0007, fallback OpenCV khi cần), gắn số thứ tự trực tiếp lên ảnh gửi Gemini và hỗ trợ Furigana (`漢字《かんじ》` hiển thị `<ruby>`).
- **Dịch sang Tiếng Việt hoặc Tiếng Anh**:
  - Chọn **Ngôn ngữ đích** (`vi` Tiếng Việt / `en` Tiếng Anh) ở màn hình Setup hoặc hộp thoại **Dịch**; tự tắt dịch khi **Ngôn ngữ nguồn** trùng **Ngôn ngữ đích**.
  - 2 **Chế độ dịch**: **Dịch sau** (vào Edit Mode sửa **Dòng thoại** rồi bấm **Dịch**) và **Dịch trước** (tự động dịch ngay sau khi OCR xong).
  - Chọn **Model OCR** và **Model dịch** riêng (kèm mức Thinking), **Context dịch** (soạn trực tiếp hoặc nạp `.txt`), tùy chọn **Kính ngữ** (`jp`, `ko`), tự dịch riêng **Vùng khoanh** theo ngữ cảnh khi chương đã có bản dịch, mặc định chọn **Chỉ trang hiện tại** khi mở hộp thoại **Dịch** ở chương đã dịch, và **Hủy dịch** tức thì.
- **Edit Mode 2 chiều kèm ảnh gốc**:
  - Khung `box_2d` đồng bộ hai chiều với **Dòng thoại**, hỗ trợ **Nhóm chọn** nhiều dòng để di chuyển/xóa hàng loạt, **xóa box trực tiếp trên ảnh** (`✕`), và tắt gạch chân kiểm tra chính tả khi biên tập.
  - Zoom/pan mượt, **Re-OCR** toàn trang hoặc nhiều **Vùng khoanh** cùng lúc, Undo/Redo, kéo-thả sắp xếp dòng, tách/gộp dòng, 3 chế độ xem (`Đổi Gốc/Đích` / `3 cột` / `So le`), chỉnh cỡ chữ (`10–32px`).
- **Chương đã lưu, Xuất file & Bảo mật**:
  - Tự lưu **Chương đã lưu** sau mỗi trang (lưu trong app hoặc ngay thư mục ảnh OCR kèm bản sao dự phòng trong app), mở lại từ danh sách (có xác nhận 2 bước khi xóa) hoặc từ file `.txt` đã xuất, hỗ trợ chế độ chỉ văn bản và gắn lại thư mục ảnh.
  - Tự chọn các file cần xuất qua 3 checkbox độc lập (**File gốc**, **File bản dịch `_vi.txt` / `_en.txt`**, **File so le `_bilingual.txt`**) với ký hiệu tùy biến; chương chưa dịch xuất đồng bộ `<tên>_<ngôn_ngữ>.txt`; tùy chọn **Mở thư mục chứa file sau khi đóng Edit Mode**.
  - API key lưu trên máy được mã hóa bằng **Windows DPAPI** (fallback `PBKDF2-HMAC` ngoài Windows).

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

> **Nơi lưu dữ liệu & API key:** Bản cài đặt lưu tại `%LOCALAPPDATA%\ObyG\ObyG_Data\`. Bản chạy từ mã nguồn lưu tại `ObyG_Data/` (đã nằm trong `.gitignore`). API key được mã hóa bằng Windows DPAPI trước khi ghi ra `config.json`.

---

## Phím tắt hay dùng (Edit Mode)

| Phím tắt / Thao tác | Chức năng |
| :--- | :--- |
| `↑` / `↓` | Di chuyển giữa các **Dòng thoại** |
| `Enter` | Tách phần sau con trỏ thành dòng mới bên dưới |
| `Backspace` (ở đầu dòng) | Gộp với dòng phía trên |
| `Ctrl+Delete` / `Ctrl+Backspace` | Xóa dòng hoặc **Nhóm chọn** đang chọn |
| `Esc` | Thu gọn **Nhóm chọn** về 1 dòng |
| `Ctrl+↑` / `Ctrl+↓` hoặc kéo-thả cột `No.` | Đổi thứ tự dòng / nhóm chọn |
| `Ctrl+Z` / `Ctrl+Y` (hoặc `Ctrl+Shift+Z`) | Hoàn tác / Làm lại |
| `Ctrl+T` | Đổi hiển thị Gốc / Đích (chế độ `Đổi Gốc/Đích`) |
| `←` / `→` (ngoài ô nhập) | Chuyển trang trước / sau |
| `Ctrl+G` | Mở lưới chọn trang nhanh |
| `Ctrl+S` / `Ctrl+Shift+S` | **Lưu** (xuất nhanh `.txt`) / **Xuất ra...** (chọn nơi lưu mới, ở lại Edit Mode) |
| Lăn chuột / Kéo ảnh | Zoom quanh con trỏ / Di chuyển ảnh |

---

## Kiểm thử & Đóng gói

```powershell
# Python unit tests & lint
uv run pytest -q
uv run ruff check src tests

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
│       ├── hooks/          # useEditSession, useDesktopBridge, useWorkspaceStream, useGlobalShortcuts
│       └── lib/            # i18n, rowOps, ruby, sound
├── src/ObyG/
│   ├── __main__.py         # Entrypoint -> ObyG.desktop:main
│   ├── desktop.py          # Cửa sổ pywebview Edge WebView2 + JsBridge
│   ├── build_info.py       # Phiên bản & build SHA
│   ├── ocr/                # onnx_detector, local_ocr_pipeline, page_ocr, prompts, layout, furigana, batch_runner
│   ├── translation/        # Translator & translation policy (VI / EN)
│   ├── editor/             # EditorState, ChapterDocument, export, txt_import
│   ├── workspace/          # WorkspaceMachine, config, CheckpointStore
│   ├── infra/              # Gemini client, key pool, rate limiter, error log, image utils, updater
│   └── server/             # Local HTTP/SSE bridge + ServerAppState facade & 5 services
├── packaging/
│   ├── ObyG.spec           # Cấu hình PyInstaller (--onedir, nhúng desktop/dist)
│   └── ObyG.iss            # Script Inno Setup 6 tạo ObyG-Setup.exe
├── docs/                   # Tài liệu kiến trúc, flows & ADR
├── GLOSSARY.md             # Thuật ngữ miền
└── tests/                  # Bộ kiểm thử Python (pytest)
```

---

## Chính sách ký mã (Code Signing Policy)

Dự án hướng tới sử dụng dịch vụ ký mã miễn phí của [SignPath.io](https://about.signpath.io/), chứng chỉ do [SignPath Foundation](https://signpath.org/) cấp (đang chờ nộp/duyệt hồ sơ).

- **Người đóng góp & duyệt mã (Committers & Reviewers):** `HunderBlade`
- **Người phê duyệt ký (Approvers):** `HunderBlade`
- **Toàn vẹn bản build:** Mọi bản phát hành Windows (`ObyG.exe` và `ObyG-Setup.exe`) đều được build hoàn toàn trên GitHub-hosted runner từ repository công khai này qua [`.github/workflows/release-latest.yml`](.github/workflows/release-latest.yml).
- **Chính sách quyền riêng tư:** ObyG chạy cục bộ trên máy người dùng, không thu thập telemetry, và chỉ gửi ảnh/văn bản trực tiếp tới endpoint Google Gemini API bằng API key do chính người dùng cung cấp.
