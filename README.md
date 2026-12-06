# ObyG

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![uv](https://img.shields.io/badge/uv-package%20manager-DE5FE9?logo=uv&logoColor=white)
![Google Gemini](https://img.shields.io/badge/Google-Gemini%20API-4285F4?logo=google&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

Ứng dụng desktop (GUI) hỗ trợ OCR hàng loạt trang truyện tranh bằng **Google Gemini**, tối ưu cho quy trình dịch thuật/biên tập manga với xử lý đa luồng, lưu tiến trình chống mất dữ liệu và trình duyệt chỉnh sửa từng dòng văn bản trực tiếp bên cạnh ảnh gốc.

---

## Tính năng chính

- **Xử lý đa luồng (`Threads: 1–4`, mặc định `2`)**: Chạy song song nhiều trang ảnh trong một chương nhưng luôn đảm bảo tệp xuất `<tên_thư_mục>.txt` (mặc định theo tên thư mục chương, dự phòng `chapter_ocr.txt`) và màn hình chỉnh sửa giữ đúng thứ tự tự nhiên `1 → N` (natural sort).
- **Hỗ trợ lô lớn `<= 200` ảnh**: Vận hành ổn định tới 200 ảnh/lô (hiển thị hộp thoại xác nhận nếu nạp `> 200` ảnh). Trong lúc đang OCR, ảnh xem trước tự theo trang đang xử lý và khoá chuyển trang (Pause thì mở khoá; `Ctrl+G` vẫn xem được toàn bộ trang); vùng nhật ký giới hạn tối đa `500` dòng để giữ giao diện mượt.
- **Hỗ trợ hai chế độ API & tải model động**:
  - Hỗ trợ cả **Google AI Studio** (`AIza...`, mặc định) và **Vertex AI Express** (`AQ.`) qua dropdown chọn chế độ.
  - Nút **↻ Tải Model** nạp động danh sách model Gemini hỗ trợ tạo nội dung ở luồng nền (có danh sách mặc định dự phòng khi ngoại tuyến hoặc không liệt kê được).
  - **Thinking Level**: Tự động đồng bộ theo năng lực model — đủ 5 mức `minimal`, `low`, `medium`, `high`, `xhigh` (mặc định `high`) cho model hỗ trợ suy luận, hoặc tự khóa ở `none` cho model không hỗ trợ.
- **Chế độ Prompt (`Prompt Mode`)**: Chọn giữa **Manga (JP / EN)** (mặc định) và **Manga Tiếng Việt (VI)** (đọc đúng trình tự Phải → Trái, Trên → Dưới, tách bóng ghép, giữ chính xác dấu tiếng Việt, chuẩn hóa `ALL CAPS` về sentence case, loại bỏ SFX tiếng Việt & credit nhóm dịch; tự động lưu vào `config.json`, đổi được khi `Pause` và đồng bộ cả Khoanh vùng OCR).
- **Checkpoint Resume (`ObyG_Data/checkpoints/<slug>_<hash8>.json`)**: Tự động lưu tiến trình từng trang (tách biệt theo dấu vân tay đường dẫn, hỗ trợ thư mục nhiều chương lồng nhau theo đường dẫn tương đối và không chứa API key), giữ sạch hoàn toàn thư mục ảnh manga và không xóa hay ghi đè tệp `.txt` hiện có cho tới khi bạn lưu/xuất tường minh. Khi mở lại thư mục có tiến trình dở dang, ứng dụng hỏi **Tiếp tục từ chỗ dừng**, **Chạy lại từ đầu**, hoặc **Hủy**; chỉ xóa checkpoint sau khi đã xuất file thành công (`Lưu & Đóng`).
- **Re-OCR & Khoanh vùng OCR (Region OCR)**: Nút **Re-OCR** chạy lại 1 click cho trang hiện tại (kèm menu `▾`/chuột phải chọn tạm Model & Thinking Level); nút **✂** (hoặc `Shift + kéo` trên ảnh) cho phép khoanh vùng cắt ảnh gốc full-res, xác nhận rồi nối kết quả vào cuối danh sách `No.`.
- **Xuất file linh hoạt (`Lưu`, `Lưu & Đóng`, `Hủy`)**: Mở cả thư mục thì `Lưu` / `Lưu & Đóng` ghi thẳng vào `<tên_thư_mục>.txt` trong thư mục chương (nếu file đã có từ trước sẽ hỏi trước khi ghi đè); chọn ảnh lẻ thì hỏi nơi lưu (phân tách các trang bằng 2 dòng trống `\n\n\n`), hỗ trợ lưu giữa chừng bằng `Lưu` (`Ctrl+S`; `Ctrl+Shift+S` để chọn tên khác) không thoát Edit Mode và nút `Hủy` với hộp thoại 3 lựa chọn.
- **Pause / Resume linh hoạt & ETA**: Hiển thị số trang đã xong, `%` hoàn thành, số luồng và thời gian dự kiến còn lại (`ETA`, loại trừ hoàn toàn thời gian tạm dừng). Khi nhấn **Pause**, có thể chỉnh lại **API Key**, **Chế độ API**, **Model**, **Thinking Level**, **Prompt Mode** hoặc **Threads** (tăng/giảm luồng an toàn không treo lô) rồi nhấn **Resume**; tự động lưu nguyên tử cấu hình vào `config.json`. Mọi phiên kết nối API đều được đóng sạch sau mỗi lượt gọi. Nút **Stop** dừng lô và mở các trang đã xong để xem/sửa, giữ checkpoint để chạy tiếp. Khi xong cả lô mà bạn đang ở cửa sổ khác, app phát âm báo.
- **Xử lý lỗi thông minh**: Các lỗi xác thực/cấu hình cố định (`400/401/403/404`) dừng lô ngay lập tức và ẩn API key khỏi nhật ký; lỗi tạm thời (`429`, `5xx`, mạng) tự động retry lùi thời gian.
- **Trình duyệt & chỉnh sửa văn bản sau OCR**:
  - Hỗ trợ kéo-thả thư mục/ảnh (`tkinterdnd2`). Ảnh xem trước: lăn chuột để zoom quanh con trỏ, pinch trên touchpad để zoom, kéo chuột trái/chuột giữa hoặc vuốt 2 ngón để di chuyển ảnh; click vào ô `%` để trở về vừa khung.
  - **Furigana (luôn đọc ở chế độ Manga JP / EN)**: dòng sửa là chữ thuần; bật nút **ふりがな** để xem chữ nhỏ phía trên, bôi đen và copy (`Ctrl+C` giữ `漢字《かんじ》`). Cạnh nút lưu chọn **Xuất chữ thuần** hoặc **Xuất kèm furigana** cho file `.txt` (app nhớ lựa chọn).
  - **Đánh số khung (luôn dùng ở chế độ Manga JP / EN)**: app tự tìm các cột chữ, đánh số lên một bản sao của trang và gửi kèm ảnh gốc; Gemini đọc chữ rồi chỉ ra số khung của từng câu, nên khung lấy từ nét chữ thật. Mỗi trang vẫn 1 lượt gọi. Mục được model nhận là SFX hoặc chữ lặt vặt thuộc đồ vật trong tranh (điểm số, chữ trên bài kiểm tra…) sẽ bị loại. Việc gộp/tách thoại do code quyết định theo khoảng cách giữa các cột, và thứ tự đọc theo khung tranh (trên → dưới, phải → trái).
  - **Trang lỗi không chặn cả lô**: lỗi tạm thời (503, 429, mạng) được thử lại tối đa 10 lần trên cùng model; quá số đó thì bỏ qua trang, liệt kê trong nhật ký và hộp thoại để Re-OCR thủ công.
  - **Khung chữ chính xác hơn**: Gemini đọc chữ tốt nhưng đặt khung lỏng (chỉ phủ 1 cột, lệch vài % trang). Sau mỗi lần OCR, app dò các cụm nét mực chữ thật trên ảnh gốc bằng xử lý ảnh (OpenCV, không dùng model AI nào, không tốn thêm lượt API) và "hút" khung của từng dòng vào đúng cụm chữ đó — gồm đủ các cột, furigana và dấu `…！？` cuối câu. Chỗ không chắc chắn thì giữ nguyên khung của Gemini.
  - **Hiển thị khung OCR (`box_2d`) & tương tác 2 chiều**: Mặc định bật lớp phủ bán trong suốt (khung thường xanh lá, khung đang chọn xanh dương, nhãn số góc trên-trái khớp số `No.`) kèm nút **Box** bật/tắt nhanh. Chọn dòng ở bảng Edit tự highlight & cuộn ảnh tới khung; click vào khung trên ảnh (khi không bật Crop) tự cuộn bảng Edit, chọn & đặt con trỏ ở đầu dòng.
  - Tự động chọn dòng đầu tiên (`No. 1`), hỗ trợ điều hướng phím `↑` / `↓` với con trỏ ở đầu dòng (giữ nguyên vị trí nhấp chuột khi click trực tiếp vào văn bản).
  - Nhấn `Enter` tại bất kỳ vị trí con trỏ nào để tách thành ô mới ngay bên dưới; dán văn bản nhiều dòng tự gộp thành một dòng.
  - Sắp xếp thứ tự dòng (kéo-thả trên cột `No.`, `↑` / `↓`), số `No.` luôn theo vị trí trong bảng, Undo/Redo, gộp dòng thông minh (Smart Merge), thêm/xóa/khôi phục (`+`, `🗑`, `↺ Reset All`), tự động bỏ qua các ô trống khi xuất tệp `.txt`.
- **Định dạng ảnh hỗ trợ**: `.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tiff`, `.tif`.
- **Tự động phát hành & Tự cập nhật (`.exe`)**:
  - Mỗi lần push lên nhánh `main`, GitHub Actions (`.github/workflows/release-latest.yml`) tự động chạy unit test, đóng gói `ObyG.exe` và cập nhật vào bản phát hành `latest` duy nhất trên GitHub kèm `update_manifest.json` (`sha256`).
  - Bản đóng gói `ObyG.exe` tự kiểm tra ngầm khi khởi động (im lặng nếu mất mạng) và có nút **`↻ Cập nhật`** trên giao diện; khi có bản mới sẽ hỏi **Cập nhật ngay / Để sau**, tải có tiến trình, xác thực `sha256`, tự thay thế (hỗ trợ đường dẫn Unicode tiếng Việt và ký tự `%`) rồi mở lại app mà vẫn giữ nguyên `%LOCALAPPDATA%\ObyG\ObyG_Data\`.

---

## Yêu cầu & Cài đặt

- Python `>= 3.11`
- [`uv`](https://docs.astral.sh/uv/)

```powershell
uv sync
```

> **Lưu ý bảo mật:** API key và cấu hình người dùng được lưu cục bộ tại `ObyG_Data/config.json` (đã nằm trong `.gitignore`), không lưu trong mã nguồn.

---

## Chạy ứng dụng & Quy trình sử dụng

```powershell
uv run ObyG
```

*(Hoặc chạy tương đương bằng `uv run python -m ObyG`)*

1. Nhập **API Key** (`AIza...` hoặc `AQ.`), chọn **Chế độ API** (`Google AI Studio` hoặc `Vertex AI Express`), nhấn **↻ Tải Model** nếu muốn làm mới danh sách model, rồi chọn **Model**, **Thinking Level**, **Prompt Mode** và **Threads**.
2. Kéo-thả thư mục chứa ảnh chương truyện (hoặc chọn **Chọn Thư Mục** / **Chọn File Ảnh**).
3. Nhấn **Start OCR** để chạy; có thể **Pause**, điều chỉnh cấu hình và **Resume** bất kỳ lúc nào.
4. Sau khi hoàn tất, ứng dụng tự mở màn hình **Edit Mode** để rà soát từng dòng văn bản bên cạnh ảnh gốc.
5. Nhấn **Lưu & Đóng** để xuất kết quả sạch ra tệp `<tên_thư_mục>.txt` trong thư mục chương truyện (hoặc dùng **Lưu** / `Ctrl+S` để lưu mà không thoát Edit Mode).

### Thao tác nhanh trong màn hình chỉnh sửa

| Thao tác / Phím tắt | Chức năng |
| :--- | :--- |
| `↑` / `↓` (phím mũi tên) | Di chuyển giữa các dòng văn bản (đặt con trỏ ở đầu dòng) |
| Click vào cột `No.` | Chọn dòng và đặt con trỏ về đầu dòng |
| Click trực tiếp vào ô chữ | Chọn dòng và giữ con trỏ tại đúng vị trí nhấp chuột |
| `Enter` | Tách nội dung từ vị trí con trỏ sang một dòng mới ngay bên dưới |
| `Backspace` (đầu dòng) / `Delete` (cuối dòng) | Gộp dòng thông minh (Smart Merge) khi không bôi đen: nối liền CJK/rỗng/khoảng trắng, tự thêm dấu cách với Latin/số hoặc sau `, . ! ? : ;` |
| `Ctrl+V` (dán nhiều dòng) | Tự động gộp các dòng thành một dòng duy nhất |
| `Ctrl+Z` / nút `↶` | Hoàn tác (Undo) trên trang hiện tại (tối đa 50 bước/trang) |
| `Ctrl+Y` / `Ctrl+Shift+Z` / nút `↷` | Làm lại (Redo) trên trang hiện tại |
| `Ctrl+↑` / `Ctrl+↓` hoặc nút `↑` / `↓` | Đổi thứ tự dòng đang chọn lên/xuống |
| Kéo-thả trên cột `No.` | Kéo (`>= 5px`) để di chuyển dòng tới vị trí bất kỳ (click `< 5px` giữ nguyên chọn dòng) |
| `Ctrl+←` / `Ctrl+→` | Chuyển sang trang trước / trang sau (tự lưu văn bản & chốt lịch sử gõ) |
| `Re-OCR` / `▾` | OCR lại trang hiện tại (mũi tên `▾` hoặc chuột phải để đổi tạm Model/Thinking) |
| Khoanh vùng chữ nhỏ | Mảnh cắt nhỏ được phóng to trước khi gửi; bật furigana thì kết quả có `漢字《かんじ》` |
| `✂` hoặc `Shift + kéo` trên ảnh | Khoanh vùng ảnh gốc full-res để OCR bổ sung, gắn `box_2d` từ vùng khoanh và nối vào cuối danh sách `No.` |
| Lăn chuột / pinch touchpad trên ảnh | Zoom quanh vị trí con trỏ (10–500%); click ô `%` để về vừa khung |
| Kéo chuột trái / chuột giữa / vuốt 2 ngón | Di chuyển ảnh đang zoom (click không kéo vẫn chọn khung như cũ) |
| Click số trang `3 / 19 ▾` | Xổ danh sách trang để nhảy tới (khoá khi đang chạy OCR; preview tự theo trang đang xử lý) |
| `Ctrl+G` (hoặc nút `▦` cạnh số trang) | Mở bảng ảnh thu nhỏ; trong Edit Mode có vẽ khung chữ khi nút **Box** đang bật |
| Nút `ふりがな` | Hiện cách đọc ngay trên bảng sửa, bố cục giữ nguyên (chế độ xem: kéo chuột để bôi đen, chuột phải để copy; double-click một dòng để quay lại sửa). Chế độ được nhớ qua các trang; trang không có furigana thì nút mờ đi |
| `Box` (trên thanh điều khiển ảnh) | Bật/tắt lớp phủ khung `box_2d` trên ảnh xem trước (mặc định bật, giữ xuyên suốt phiên Edit Mode) |
| `Lưu` (`Ctrl+S`) / `Ctrl+Shift+S` | Lưu nháp mà vẫn ở lại Edit Mode (thư mục: ghi vào file của thư mục; ảnh lẻ: lần đầu hỏi nơi lưu) / Save As |
| `Lưu & Đóng` / `Hủy` | Xuất file `<tên_thư_mục>.txt`, xóa checkpoint & thoát / Hộp thoại 3 lựa chọn (`Lưu & Đóng`, `Thoát không xuất`, `Quay lại`) |
| `+` / `🗑` (`Ctrl+Backspace` / `Ctrl+Del`) / `↺ Reset All` | Thêm dòng mới / Xóa dòng đang chọn / Khôi phục kết quả OCR gốc |
| Số `No.` | Luôn là vị trí của dòng trong bảng; bấm vào số để chọn dòng (con trỏ ở cuối chữ), nhấn `Del` để xóa dòng đó |

---

## Đóng gói file thực thi Windows (`.exe`)

Cài đặt dependency nhóm `build` và đóng gói bằng PyInstaller:

```powershell
uv sync --extra build
uv run pyinstaller ObyG.spec --clean --noconfirm
```

Tệp thực thi độc lập sau khi build sẽ nằm tại `dist/ObyG.exe` (đã được loại trừ khỏi Git qua `.gitignore`, phù hợp để đính kèm vào **GitHub Releases**). Khi chạy từ `ObyG.exe`, ứng dụng lưu cấu hình và checkpoint tại `%LOCALAPPDATA%\ObyG\ObyG_Data\` (khi chạy từ mã nguồn sẽ lưu tại `ObyG_Data/` trong thư mục làm việc hiện tại).

---

## Cấu trúc dự án

```text
ObyG/
├── src/
│   └── ObyG/
│       ├── __init__.py       # Khai báo package ObyG
│       ├── __main__.py       # Entrypoint cho `python -m ObyG` & PyInstaller
│       ├── app.py            # Lớp vỏ ObyGApp (kế thừa Mixins)
│       ├── build_info.py     # Thông tin phiên bản & build SHA cho auto-update
│       ├── core/             # Tầng logic thuần (không phụ thuộc Tkinter)
│       │   ├── config.py
│       │   ├── gemini_client.py
│       │   ├── prompts.py
│       │   ├── image_utils.py
│       │   ├── export.py
│       │   ├── editor_state.py
│       │   ├── batch_runner.py
│       │   ├── set_of_mark.py     # Điều phối Set-of-Mark OCR
│       │   ├── som_types.py       # Kiểu dữ liệu, hằng số & regex dùng chung cho SoM
│       │   ├── som_candidates.py  # Dò cột chữ, vẽ số khung & lưu debug
│       │   ├── som_grouping.py    # Lọc khung, tách/gộp thoại & phân tích JSON SoM
│       │   ├── som_box_repair.py  # Tinh chỉnh khung chữ theo nét mực
│       │   ├── text_boxes.py      # Dò cụm nét chữ bằng OpenCV
│       │   ├── reading_layout.py  # Khung tranh, thứ tự đọc, khoảng cách cột
│       │   ├── furigana.py        # Ký hiệu 漢字《かんじ》
│       │   └── updater.py         # Kiểm tra manifest, tải SHA-256 & script thay thế .exe
│       └── ui/               # Tầng giao diện CustomTkinter / Tkinter (Theme & Mixins)
│           ├── theme.py
│           ├── settings_panel.py
│           ├── preview_crop.py
│           ├── editor_panel.py
│           ├── ocr_workflow.py
│           ├── page_picker.py     # Danh sách trang & ảnh thu nhỏ
│           ├── ruby_view.py       # Chế độ xem furigana
│           ├── updater_ui.py      # Giao diện kiểm tra & tiến trình tự cập nhật
│           └── notify.py          # Âm báo khi xong lô
├── ObyG.spec           # Cấu hình đóng gói PyInstaller cho Windows
├── pyproject.toml      # Khai báo metadata & dependencies (uv)
├── uv.lock             # Lockfile phiên bản thư viện
├── tests/              # Bộ kiểm thử tự động (unittest)
├── README.md
└── LICENSE
```

---

## Kiểm thử tự động

```powershell
uv run python -m unittest discover -s tests -v
```

---

## Giấy phép

Phát hành theo giấy phép [MIT License](LICENSE).
