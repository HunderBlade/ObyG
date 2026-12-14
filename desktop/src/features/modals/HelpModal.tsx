import { useState } from "react";
import { BookOpen, Edit3, FileOutput, Keyboard, Rocket, X } from "lucide-react";

interface Props {
  open: boolean;
  onClose: () => void;
}

type HelpTab = "start" | "edit" | "export" | "shortcuts";

const TABS: { id: HelpTab; label: string; icon: typeof Rocket }[] = [
  { id: "start", label: "Bắt đầu nhanh", icon: Rocket },
  { id: "edit", label: "Biên tập", icon: Edit3 },
  { id: "export", label: "Lưu & Xuất file", icon: FileOutput },
  { id: "shortcuts", label: "Phím tắt & Mẹo", icon: Keyboard },
];

const SHORTCUTS: [string, string][] = [
  ["F1", "Mở Hướng dẫn sử dụng"],
  ["Esc", "Đóng hộp thoại hiện tại / hủy Nhóm chọn / hủy kéo dòng"],
  ["Ctrl + G", "Mở hộp chọn trang nhanh"],
  ["Ctrl + ← / →", "Chuyển trang trước / sau (Edit Mode)"],
  ["Ctrl + S", "Lưu nháp (cập nhật Chương đã lưu + file nháp)"],
  ["Ctrl + Shift + S", "Xuất file .txt và chọn nơi lưu"],
  ["Ctrl + Z / Ctrl + Y", "Hoàn tác / Làm lại (hoặc Ctrl + Shift + Z)"],
  ["↑ / ↓", "Chuyển chọn Dòng thoại trên / dưới (trong ô nhập)"],
  ["Ctrl + ↑ / ↓", "Di chuyển Dòng thoại / Nhóm chọn lên / xuống"],
  ["Ctrl + Delete", "Xóa Dòng thoại / Nhóm chọn (hoặc Ctrl + Backspace)"],
  ["Enter", "Tách Dòng thoại tại vị trí con trỏ (trong ô nhập)"],
  ["Backspace (đầu dòng)", "Gộp Dòng thoại hiện tại với dòng trên"],
  ["Ctrl + T", "Đổi nhanh hiển thị Nhật / Việt (chế độ Đổi JP/VI)"],
  ["Ctrl+Click / Shift+Click", "Chọn nhiều Dòng thoại (Nhóm chọn) theo dòng hoặc khoảng"],
];

export function HelpModal({ open, onClose }: Props) {
  const [tab, setTab] = useState<HelpTab>("start");

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl rounded-xl border shadow-2xl flex flex-col max-h-[86vh]"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div
          className="px-4 py-3 border-b flex items-center justify-between shrink-0"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="flex items-center gap-2 font-semibold text-sm">
            <BookOpen className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span>Hướng dẫn sử dụng ObyG</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:opacity-75 cursor-pointer"
            title="Đóng (Esc)"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Tabs */}
        <div
          className="px-4 py-2 border-b flex flex-wrap gap-1.5 shrink-0"
          style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
        >
          {TABS.map((t) => {
            const Icon = t.icon;
            const active = tab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs font-medium cursor-pointer"
                style={{
                  borderColor: active ? "var(--accent)" : "var(--border)",
                  background: active ? "var(--accent)" : "var(--bg-panel)",
                  color: active ? "var(--on-accent)" : "var(--text-main)",
                }}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{t.label}</span>
              </button>
            );
          })}
        </div>

        {/* Body */}
        <div className="p-4 flex-1 overflow-y-auto space-y-3 text-xs leading-5">
          {tab === "start" && (
            <div className="space-y-3">
              <div
                className="p-3 rounded-lg border space-y-1.5"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="font-semibold">1. Cấu hình API Key &amp; Nhà cung cấp API</div>
                <p style={{ color: "var(--text-muted)" }}>
                  Mở <strong>API Keys</strong> ở bảng cấu hình bên phải để nhập key Gemini. Bạn có
                  thể chọn <strong>Google AI Studio</strong> hoặc <strong>Vertex AI Express</strong>{" "}
                  (ưu tiên tốc độ cao), và thêm nhiều key để tự động xoay vòng khi gặp giới hạn.
                </p>
              </div>

              <div
                className="p-3 rounded-lg border space-y-1.5"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="font-semibold">2. Nạp ảnh hoặc thư mục truyện</div>
                <p style={{ color: "var(--text-muted)" }}>
                  Kéo thả trực tiếp ảnh hoặc thư mục manga vào <strong>khung bên trái</strong>, hoặc
                  dùng nút <strong>Chọn thư mục</strong> / <strong>Chọn ảnh</strong>. Hỗ trợ PNG,
                  JPG, WebP, BMP, TIFF.
                </p>
              </div>

              <div
                className="p-3 rounded-lg border space-y-1.5"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="font-semibold">3. Thiết lập OCR &amp; Dịch</div>
                <ul className="list-disc pl-4 space-y-1" style={{ color: "var(--text-muted)" }}>
                  <li>
                    <strong>Ngôn ngữ nguồn &amp; Chiều đọc:</strong> chọn <code>jp</code> +{" "}
                    <code>RTL</code> cho manga Nhật; <code>en / zh / ko / auto</code> +{" "}
                    <code>LTR</code> cho manhwa, manhua, comic.
                  </li>
                  <li>
                    <strong>Giữ SFX:</strong> bật để đọc kèm chữ tượng thanh vẽ tay (kích hoạt cứu
                    SFX 2 tầng, có gắn tiền tố <code>[SFX]</code>).
                  </li>
                  <li>
                    <strong>Chế độ dịch:</strong> chọn <em>Dịch sau</em> (chỉnh câu xong rồi dịch)
                    hoặc <em>Dịch trước</em> (tự động dịch ngay sau khi OCR xong).
                  </li>
                  <li>
                    <strong>Model OCR &amp; Model dịch:</strong> tách riêng model đọc chữ (ưu tiên
                    nhanh) và model dịch tiếng Việt (ưu tiên chất lượng).
                  </li>
                </ul>
              </div>
            </div>
          )}

          {tab === "edit" && (
            <div className="space-y-3">
              <div
                className="p-3 rounded-lg border space-y-1.5"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="font-semibold">Sửa, tách &amp; gộp Dòng thoại</div>
                <p style={{ color: "var(--text-muted)" }}>
                  Bấm trực tiếp vào ô văn bản để sửa. Nhấn <strong>Enter</strong> tại vị trí con trỏ
                  để tách thành 2 <strong>Dòng thoại</strong>; nhấn <strong>Backspace</strong> ở đầu
                  dòng để gộp với dòng phía trên.
                </p>
              </div>

              <div
                className="p-3 rounded-lg border space-y-1.5"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="font-semibold">Nhóm chọn &amp; sắp xếp thứ tự</div>
                <p style={{ color: "var(--text-muted)" }}>
                  Giữ <strong>Ctrl+Click</strong> hoặc <strong>Shift+Click</strong> trên cột{" "}
                  <code>No.</code> (hoặc click box trên ảnh) để tạo <strong>Nhóm chọn</strong>. Kéo
                  thả cột <code>No.</code> hoặc nhấn <strong>Ctrl+↑/↓</strong> để đổi vị trí hàng
                  loạt; nhấn <strong>Ctrl+Delete</strong> để xóa.
                </p>
              </div>

              <div
                className="p-3 rounded-lg border space-y-1.5"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="font-semibold">Vùng khoanh &amp; xem ふりがな</div>
                <ul className="list-disc pl-4 space-y-1" style={{ color: "var(--text-muted)" }}>
                  <li>
                    <strong>Vùng khoanh:</strong> bấm nút <strong>Khoanh vùng</strong> trên thanh
                    ảnh, vẽ 1 hoặc nhiều khung lên vùng sót chữ/SFX rồi xác nhận để Re-OCR riêng
                    vùng đó (nếu chương đã có bản dịch sẽ tự động dịch luôn các dòng mới).
                  </li>
                  <li>
                    <strong>Nút ふりがな:</strong> chỉ bật/tắt hiển thị furigana khi xem trong Edit
                    Mode, không tự động bật xuất furigana ra file <code>.txt</code>.
                  </li>
                </ul>
              </div>
            </div>
          )}

          {tab === "export" && (
            <div className="space-y-3">
              <div
                className="p-3 rounded-lg border space-y-1.5"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="font-semibold">Chương đã lưu &amp; lưu tại thư mục OCR</div>
                <p style={{ color: "var(--text-muted)" }}>
                  Mở hộp thoại <strong>Chương đã lưu</strong> trên thanh tiêu đề để chọn nơi lưu mặc
                  định: <em>Trong ứng dụng</em> hoặc <em>Thư mục OCR (+ Dự phòng)</em> (lưu file{" "}
                  <code>obyg_checkpoint.json</code> ngay trong thư mục ảnh kèm bản sao dự phòng trong
                  ứng dụng).
                </p>
              </div>

              <div
                className="p-3 rounded-lg border space-y-1.5"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="font-semibold">Mở di động &amp; chế độ chỉ văn bản</div>
                <ul className="list-disc pl-4 space-y-1" style={{ color: "var(--text-muted)" }}>
                  <li>
                    Kéo thả file <code>.json</code> checkpoint, file <code>.txt</code> đã xuất hoặc
                    cả thư mục vào khung bên trái (hoặc dùng nút <strong>Mở .txt / checkpoint</strong>
                    ) để mở lại từ bất kỳ thư mục nào.
                  </li>
                  <li>
                    Nếu thư mục không có ảnh gốc, app tự mở ở <strong>chế độ chỉ văn bản</strong>{" "}
                    để bạn vẫn sửa, dịch và xuất file bình thường; có thể bấm{" "}
                    <strong>Chọn thư mục ảnh...</strong> (hoặc kéo thả thư mục ảnh vào khung bên
                    trái) để gắn lại ảnh.
                  </li>
                </ul>
              </div>

              <div
                className="p-3 rounded-lg border space-y-1.5"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="font-semibold">Cài đặt xuất file (.txt) &amp; Furigana</div>
                <p style={{ color: "var(--text-muted)" }}>
                  Bấm biểu tượng bánh răng trong Edit Mode để mở{" "}
                  <strong>Cài đặt xuất file</strong>: chọn kiểu xuất (3 file, chỉ file so le hoặc 2
                  file tách), ký hiệu dòng Nhật/Việt, đánh số bong bóng và bật/tắt checkbox{" "}
                  <strong>Xuất kèm Furigana (漢字《かんじ》)</strong> (mặc định tắt).
                </p>
              </div>
            </div>
          )}

          {tab === "shortcuts" && (
            <div className="space-y-3">
              <div
                className="rounded-lg border overflow-hidden"
                style={{ borderColor: "var(--border)" }}
              >
                <table className="w-full text-left border-collapse">
                  <tbody>
                    {SHORTCUTS.map(([keys, desc], idx) => (
                      <tr
                        key={keys}
                        style={{
                          background: idx % 2 === 0 ? "var(--bg-input)" : "var(--bg-panel)",
                        }}
                      >
                        <td className="px-3 py-1.5 font-mono font-semibold whitespace-nowrap w-48">
                          {keys}
                        </td>
                        <td className="px-3 py-1.5" style={{ color: "var(--text-muted)" }}>
                          {desc}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div
                className="p-3 rounded-lg border space-y-1.5"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="font-semibold">Xử lý nhanh sự cố thường gặp</div>
                <ul className="list-disc pl-4 space-y-1" style={{ color: "var(--text-muted)" }}>
                  <li>
                    <strong>Lỗi 429 / giới hạn tốc độ (RPM):</strong> thêm nhiều API Key trong hộp
                    thoại API Keys hoặc chuyển sang <strong>Vertex AI Express</strong>.
                  </li>
                  <li>
                    <strong>Bị sót chữ nhỏ hoặc SFX:</strong> bật <strong>Giữ SFX</strong> trước khi
                    chạy OCR hoặc dùng <strong>Vùng khoanh</strong> để Re-OCR nhanh vùng bị sót.
                  </li>
                  <li>
                    <strong>Thiếu ảnh khi mở Chương đã lưu đã di chuyển:</strong> mở ở chế độ chỉ
                    văn bản rồi bấm <strong>Chọn thư mục ảnh...</strong> (hoặc kéo thả thư mục ảnh
                    vào khung bên trái).
                  </li>
                </ul>
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div
          className="px-4 py-3 border-t flex justify-end shrink-0"
          style={{ borderColor: "var(--border)" }}
        >
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-1.5 rounded-lg text-xs font-semibold cursor-pointer"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            Đóng
          </button>
        </div>
      </div>
    </div>
  );
}
