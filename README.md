# ObyG

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![uv](https://img.shields.io/badge/uv-package%20manager-DE5FE9?logo=uv&logoColor=white)
![Google Gemini](https://img.shields.io/badge/Google-Gemini%20API-4285F4?logo=google&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

Ứng dụng desktop (GUI) hỗ trợ OCR hàng loạt trang truyện tranh bằng **Google Gemini**, tối ưu cho quy trình dịch thuật/biên tập manga với xử lý đa luồng, tự lưu checkpoint và trình chỉnh sửa từng dòng trực tiếp bên cạnh ảnh gốc.

---

## Tính năng chính

- **OCR đa luồng (`1–4` luồng)**: Xử lý song song tới `200` ảnh/lô (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tiff`), giữ đúng thứ tự trang `1 → N` (natural sort).
- **Linh hoạt API & Model**: Hỗ trợ **Google AI Studio** (`AIza...`) và **Vertex AI Express** (`AQ.`), nạp danh sách model động và tự đồng bộ **Thinking Level** (`minimal` → `xhigh`, hoặc `none`).
- **Tối ưu cho Manga JP/EN & VI**:
  - **Manga (JP / EN)**: Kết hợp Set-of-Mark + OpenCV tinh chỉnh khung chữ theo nét mực, tự loại SFX/chữ nền và hỗ trợ Furigana (`漢字《かんじ》`).
  - **Manga Tiếng Việt (VI)**: Đọc đúng thứ tự Phải → Trái, Trên → Dưới, giữ dấu chuẩn và chuẩn hóa `ALL CAPS`.
- **Chỉnh sửa 2 chiều kèm ảnh gốc**: Hiển thị khung `box_2d` (click qua lại giữa ảnh và bảng chữ), zoom/pan mượt, **Re-OCR** từng trang, khoanh vùng OCR (`Shift + kéo`), Undo/Redo và gộp dòng thông minh (Smart Merge).
- **Checkpoint & Pause/Resume**: Tự lưu tiến trình nguyên tử sau mỗi trang để chạy tiếp khi mở lại; tự dừng sớm nếu 3 trang liên tiếp lỗi/hết hạn mức mà vẫn giữ nguyên checkpoint; hỗ trợ tạm dừng để đổi API key, model, prompt hoặc số luồng mà không mất dữ liệu.
- **Giao diện Sáng / Tối & Bộ cài Windows**: Hỗ trợ chuyển đổi chế độ **Light / Dark** trực tiếp; đóng gói bằng Inno Setup (`ObyG-Setup.exe`), tự kiểm tra bản mới trên GitHub Releases, xác thực SHA-256 trước khi tải và trước khi chạy bộ cài, giữ nguyên cấu hình `ObyG_Data`.

---

## Cài đặt & Sử dụng

### Cách 1: Dành cho người dùng Windows (Khuyên dùng)
1. Tải `ObyG-Setup.exe` tại [GitHub Releases (Latest)](https://github.com/HunderBlade/ObyG/releases/latest) và cài đặt (mặc định vào `C:\Program Files\ObyG`).
2. Các bản cập nhật sau có thể bấm **`↻ Cập nhật`** ngay trong ứng dụng.

### Cách 2: Chạy từ mã nguồn
Yêu cầu **Python `>= 3.11`** và **[`uv`](https://docs.astral.sh/uv/)**:

```powershell
uv sync
uv run ObyG
```

### Quy trình sử dụng nhanh
1. Nhập **API Key**, chọn **Chế độ API**, **Model**, **Thinking Level**, **Prompt Mode** và **Threads**.
2. Kéo-thả thư mục/ảnh chương truyện vào cửa sổ (hoặc bấm **Chọn Thư Mục** / **Chọn File Ảnh**).
3. Bấm **Start OCR** (có thể **Pause** để chỉnh cấu hình và **Resume** bất cứ lúc nào).
4. Kiểm tra, sửa văn bản ở **Edit Mode** rồi bấm **Lưu & Đóng** để xuất `<tên_thư_mục>.txt`.

> **Nơi lưu dữ liệu & API key:** Bản cài đặt lưu tại `%LOCALAPPDATA%\ObyG\ObyG_Data\` (chỉ lưu cục bộ, giữ nguyên khi nâng cấp hoặc gỡ cài đặt). Bản chạy từ mã nguồn lưu tại `ObyG_Data/` (đã nằm trong `.gitignore`).

---

## Phím tắt hay dùng (Edit Mode)

| Phím tắt / Thao tác | Chức năng |
| :--- | :--- |
| `↑` / `↓` | Di chuyển giữa các dòng văn bản |
| `Enter` | Tách phần sau con trỏ thành dòng mới bên dưới |
| `Backspace` (đầu dòng) / `Delete` (cuối dòng) | Gộp dòng thông minh (Smart Merge) |
| `Ctrl+Z` / `Ctrl+Y` (hoặc `Ctrl+Shift+Z`) | Hoàn tác / Làm lại (tối đa 50 bước/trang) |
| `Ctrl+↑` / `Ctrl+↓` hoặc kéo-thả cột `No.` | Đổi thứ tự dòng |
| `Ctrl+←` / `Ctrl+→` | Chuyển trang trước / sau |
| `Ctrl+G` (hoặc nút `▦`) | Mở lưới ảnh thu nhỏ để nhảy nhanh tới trang |
| `Shift + kéo` trên ảnh (hoặc nút `✂`) | Khoanh vùng cắt ảnh full-res để OCR bổ sung |
| Lăn chuột / pinch touchpad | Zoom quanh con trỏ (click ô `%` để vừa khung) |
| Kéo chuột trên ảnh | Di chuyển ảnh đang zoom |
| Nút `ふりがな` / `Box` | Bật/tắt xem Furigana / lớp phủ khung chữ |
| `Ctrl+S` / `Ctrl+Shift+S` | Lưu nháp (không thoát Edit Mode) / Save As |

---

## Phát triển, Kiểm thử & Đóng gói

```powershell
# Chạy toàn bộ unit test
uv run python -m unittest discover -s tests -v

# Đóng gói thư mục ứng dụng (--onedir) -> dist/ObyG/
uv sync --extra build
uv run pyinstaller ObyG.spec --clean --noconfirm

# Tạo bộ cài Windows -> dist/ObyG-Setup.exe (cần Inno Setup 6)
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\ObyG.iss
```

- **CI/CD**: `.github/workflows/ci.yml` tự động chạy test trên mọi nhánh/PR; `.github/workflows/release-latest.yml` build `ObyG-Setup.exe`, tạo `update_manifest.json` và phát hành lên tag `latest` khi push vào `main`.

---

## Cấu trúc dự án

```text
ObyG/
├── src/ObyG/
│   ├── app.py            # Entrypoint & ghép nối giao diện (Mixins)
│   ├── build_info.py     # Phiên bản & build SHA cho auto-update
│   ├── core/             # Logic OCR, Gemini client, SoM/OpenCV, export, updater
│   └── ui/               # Giao diện CustomTkinter, editor, preview, ruby view
├── installer/ObyG.iss    # Script Inno Setup 6 tạo ObyG-Setup.exe
├── ObyG.spec             # Cấu hình PyInstaller (--onedir)
├── .github/workflows/    # CI test & CD phát hành bản latest
└── tests/                # Bộ kiểm thử tự động (unittest)
```

---

## Log lỗi API & giới hạn tốc độ

- Lỗi API được phân loại riêng (429 rate limit, hết quota ngày, 503 quá tải, key sai...) và ghi vào `ObyG_Data/logs/obyg.log` (xoay vòng, đã che API key).
- Ứng dụng tự giới hạn RPM theo model (mặc định ~80% hạn mức: Flash Lite 12, Flash 4). Có thể ghi đè trong `config.json`: `"rpm_overrides": {"gemini-3.5-flash-lite": 10}`.

## Giấy phép

Phát hành theo [MIT License](LICENSE).
