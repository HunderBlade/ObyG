# ObyG

Công cụ OCR và dịch truyện manga: đọc chữ Nhật từ ảnh, cho người dùng sửa trong Edit Mode, dịch sang tiếng Việt và xuất file.

## Language

**Dòng thoại**:
Một mục văn bản trên một trang, gồm số thứ tự (No.), text gốc, bản dịch và vị trí box trên ảnh. Box và **Dòng thoại** luôn đi cùng nhau.
_Avoid_: item, line item, bubble row

**Nhóm chọn**:
Tập một hoặc nhiều **Dòng thoại** đang được chọn cùng lúc (qua cột `No.` hoặc khung box trên ảnh) để di chuyển hoặc xóa hàng loạt, gồm một dòng chính làm mốc. Tất cả box tương ứng trên ảnh luôn nổi bật đồng bộ với **Nhóm chọn**.
_Avoid_: multi-row buffer, selection bucket

**Chương đã lưu**:
Bản lưu tiến trình (checkpoint) của một lô ảnh trong quá trình OCR và biên tập, có thể lưu trong ứng dụng hoặc trực tiếp tại thư mục ảnh OCR (kèm bản sao dự phòng trong ứng dụng) và có thể đặt tên hiển thị tùy chỉnh mà không làm thay đổi thư mục ảnh hay quy tắc đặt tên tệp `.txt` xuất ra. **Chương đã lưu** mang tính di động theo thư mục: có thể mở lại từ bất kỳ vị trí nào (kể cả qua tệp `.txt` đã xuất), chạy ở chế độ chỉ văn bản khi thiếu ảnh gốc và gắn lại một thư mục ảnh tự chọn khi cần.
_Avoid_: project slot, bookmark, session file, backup

**Thư mục chương**:
Nhóm phân loại 1 cấp (ví dụ theo bộ truyện hoặc dự án) giúp sắp xếp các **Chương đã lưu** trong hộp thoại `Chương đã lưu`. Mỗi **Chương đã lưu** thuộc tối đa một **Thư mục chương** (hoặc ở mục *Chưa phân loại*); xóa **Thư mục chương** chỉ đưa các chương bên trong về *Chưa phân loại* chứ không xóa bản dịch.
_Avoid_: series tag, nested folder, disk folder

**Chế độ dịch**:
Lựa chọn của người dùng về thời điểm dịch: `after` (Dịch sau: vào Edit Mode rồi bấm dịch) hoặc `before` (Dịch trước: tự dịch ngay sau OCR).
_Avoid_: translation mode (khi nói với người dùng), Không dịch

**Ngôn ngữ nguồn**:
Ngôn ngữ chữ gốc trên ảnh truyện (`jp`, `en`, `zh`, `ko`, `vi`, `auto`), quyết định prompt OCR, bật/tắt tách furigana (chỉ `jp`), quy tắc kính ngữ khi dịch (`jp`, `ko`) và **Chính sách dịch**. Giá trị `auto` tự nhận diện các ngôn ngữ khác (Tây Ban Nha, Pháp, Nga, Thái...), tắt furigana và vẫn bật dịch sang tiếng Việt.
_Avoid_: ocr language, source lang

**Chiều đọc**:
Thứ tự đọc khung truyện và **Dòng thoại** trên trang: `rtl` (Phải → Trái cho manga Nhật/Anh/Việt) hoặc `ltr` (Trái → Phải cho comic, manhwa, manhua).
_Avoid_: reading flow, text direction

**Ngôn ngữ đích**:
Ngôn ngữ của bản dịch đầu ra (`vi` Tiếng Việt hoặc `en` Tiếng Anh), độc lập với **Ngôn ngữ giao diện**.
_Avoid_: output lang, translation lang

**Ngôn ngữ giao diện**:
Ngôn ngữ hiển thị của toàn bộ giao diện ứng dụng và tài liệu hướng dẫn (`vi` hoặc `en`), chuyển đổi qua nút `VI / EN` trên thanh tiêu đề.
_Avoid_: locale, i18n lang

**Chính sách dịch**:
Quy tắc quyết định khi nào hệ thống dịch và khi nào hiện cột bản dịch, dựa trên **Chế độ dịch**, **Ngôn ngữ nguồn**, **Ngôn ngữ đích**, chế độ OCR và nội dung đã OCR. Khi **Ngôn ngữ nguồn** trùng **Ngôn ngữ đích** (`vi → vi` hoặc `en → en`), hệ thống tắt việc dịch bất kể **Chế độ dịch**.
_Avoid_: translation flag, NONE

**Vùng khoanh**:
Vùng chữ do người dùng khoanh thủ công trên ảnh để Re-OCR, khác với khung `box_2d` do bộ nhận diện tự động sinh ra. Luôn trích xuất 100% chữ thấy được trong **Vùng khoanh** (bao gồm cả SFX/chữ cách điệu) ngay cả khi đang tắt `Giữ SFX`, và xuất dạng text thuần không gắn tiền tố `[SFX] ` trừ khi người dùng bật `Giữ SFX`. Nếu chương đang mở đã có bản dịch và **Chính sách dịch** đang bật, hệ thống tự động dịch riêng các dòng mới từ **Vùng khoanh** dựa trên ngữ cảnh các câu đã dịch mà không dịch lại các dòng cũ.
_Avoid_: crop box, marquee

**Model OCR**:
Model Gemini dùng để đọc chữ từ ảnh (Batch OCR, Re-OCR trang và **Vùng khoanh**), mặc định ưu tiên tốc độ (`flash-lite`).
_Avoid_: ocr engine, vision model

**Model dịch**:
Model AI (Gemini qua API OCR, hoặc Gemini/Claude qua Antigravity CLI) dùng cho mọi luồng dịch sang tiếng Việt (`Dịch trước`, `Dịch sau` và tự dịch **Vùng khoanh**); có thể chọn model mạnh hơn (như Flash/Pro) kèm mức Thinking riêng, hoặc để trống để dùng chung với **Model OCR**.
_Avoid_: translator model, llm

**Nhà cung cấp API**:
Dịch vụ đầu cuối dùng để gửi yêu cầu OCR và dịch: `Google AI Studio` (mặc định), `Vertex AI Express` (ưu tiên RPM cao, không độ trễ giữa các request), hoặc `Antigravity CLI` (chỉ dùng cho luồng dịch thông qua `agy` CLI chính thức trên máy, không cần API Key). Cấu hình OCR trong hộp thoại quản lý API Key; cấu hình dịch riêng trong `Model dịch` / `TranslateModal`.
_Avoid_: api_mode, provider mode
