import { useState } from "react";
import { FileText, Languages, X } from "lucide-react";

interface Props {
  open: boolean;
  currentPageIndex: number;
  honorificsMode: string;
  defaultContext: string;
  onClose: () => void;
  onStart: (params: {
    scope: "chapter" | "page";
    page_index?: number;
    context_text: string;
    honorifics_mode: string;
  }) => void;
}

const HONORIFIC_OPTIONS = [
  { value: "keep", label: "Giữ nguyên (-san, -kun, -chan...)" },
  { value: "localize", label: "Việt hóa tự nhiên (anh, cậu, bé...)" },
];

export function TranslateModal({ open, currentPageIndex, honorificsMode, defaultContext, onClose, onStart }: Props) {
  const [scope, setScope] = useState<"chapter" | "page">("chapter");
  const [honorifics, setHonorifics] = useState(honorificsMode || "keep");
  const [contextText, setContextText] = useState(defaultContext || "");
  const [contextName, setContextName] = useState("");

  if (!open) return null;

  const handlePickContext = async () => {
    const res = await window.pywebview?.api?.pick_context_file();
    if (res && res.content) {
      setContextText(res.content);
      setContextName(res.name);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4">
      <div
        className="w-full max-w-md rounded-xl border shadow-2xl flex flex-col"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div className="px-4 py-3 border-b flex items-center justify-between" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center gap-2 font-semibold text-sm">
            <Languages className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span>Dịch sang tiếng Việt</span>
          </div>
          <button type="button" onClick={onClose} className="p-1 rounded hover:opacity-75 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3 text-xs">
          <div>
            <label className="block font-medium mb-1">Phạm vi dịch</label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setScope("chapter")}
                className="py-2 rounded-lg border font-medium cursor-pointer"
                style={{
                  borderColor: scope === "chapter" ? "var(--accent)" : "var(--border)",
                  background: scope === "chapter" ? "var(--row-selected)" : "var(--bg-input)",
                }}
              >
                Toàn bộ chương
              </button>
              <button
                type="button"
                onClick={() => setScope("page")}
                className="py-2 rounded-lg border font-medium cursor-pointer"
                style={{
                  borderColor: scope === "page" ? "var(--accent)" : "var(--border)",
                  background: scope === "page" ? "var(--row-selected)" : "var(--bg-input)",
                }}
              >
                Chỉ trang {currentPageIndex + 1}
              </button>
            </div>
          </div>

          <div>
            <label className="block font-medium mb-1">Cách xưng hô / Kính ngữ</label>
            <select
              value={honorifics}
              onChange={(e) => setHonorifics(e.target.value)}
              className="w-full px-2.5 py-2 rounded-lg border outline-none"
              style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
            >
              {HONORIFIC_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="font-medium">Ngữ cảnh / Tên nhân vật (tùy chọn)</label>
              <button
                type="button"
                onClick={handlePickContext}
                className="flex items-center gap-1 text-[11px] cursor-pointer"
                style={{ color: "var(--accent)" }}
              >
                <FileText className="w-3 h-3" /> {contextName || "Nạp file .txt"}
              </button>
            </div>
            <textarea
              rows={3}
              value={contextText}
              onChange={(e) => setContextText(e.target.value)}
              placeholder="Ví dụ: A gọi B là tiền bối, giọng hài hước..."
              className="w-full p-2 rounded-lg border outline-none selectable resize-none"
              style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
            />
          </div>
        </div>

        <div className="px-4 py-3 border-t flex justify-end gap-2" style={{ borderColor: "var(--border)" }}>
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 rounded-lg border text-xs cursor-pointer"
            style={{ borderColor: "var(--border)" }}
          >
            Hủy
          </button>
          <button
            type="button"
            onClick={() => {
              onStart({
                scope,
                page_index: scope === "page" ? currentPageIndex : undefined,
                context_text: contextText,
                honorifics_mode: honorifics,
              });
              onClose();
            }}
            className="px-4 py-1.5 rounded-lg text-xs font-semibold cursor-pointer"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            Bắt đầu dịch
          </button>
        </div>
      </div>
    </div>
  );
}
