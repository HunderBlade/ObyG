# ObyG

Công cụ OCR và dịch truyện manga: đọc chữ Nhật từ ảnh, cho người dùng sửa trong Edit Mode, dịch sang tiếng Việt và xuất file.

## Language

**Dòng thoại**:
Một mục văn bản trên một trang, gồm số thứ tự (No.), text gốc, bản dịch và vị trí box trên ảnh. Box và **Dòng thoại** luôn đi cùng nhau.
_Avoid_: item, line item, bubble row

**Chế độ dịch**:
Lựa chọn của người dùng về thời điểm dịch: `after` (Dịch sau: vào Edit Mode rồi bấm dịch) hoặc `before` (Dịch trước: tự dịch ngay sau OCR).
_Avoid_: translation mode (khi nói với người dùng), Không dịch

**Chính sách dịch**:
Quy tắc quyết định khi nào hệ thống dịch và khi nào hiện cột bản Việt, dựa trên **Chế độ dịch**, chế độ OCR và nội dung đã OCR. Prompt Manga VI tắt việc dịch bất kể **Chế độ dịch**.
_Avoid_: translation flag, NONE

**Chương đã lưu**:
Bản lưu checkpoint cục bộ của một lô ảnh trong quá trình OCR và biên tập, phân biệt với tệp `.txt` đã xuất ra ngoài.
_Avoid_: session file, backup

**Vùng khoanh**:
Vùng chữ do người dùng khoanh thủ công trên ảnh để Re-OCR, khác với khung `box_2d` do bộ nhận diện tự động sinh ra.
_Avoid_: crop box, marquee
