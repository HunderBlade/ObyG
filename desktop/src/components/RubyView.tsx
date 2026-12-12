import { useEffect, useState, type ReactNode } from "react";
import type { BilingualLineItem, TranslationViewMode } from "../types";

interface Props {
  items: BilingualLineItem[];
  selectedRowIndex: number;
  fontPx: number;
  viewMode: TranslationViewMode;
  onSelectRow: (index: number) => void;
  onDoubleClickEdit: (index: number, field: "text" | "vi_text") => void;
  onReorderRow: (fromIndex: number, toIndex: number) => void;
}

const RUBY_RE =
  /[｜|]\s*([^《》｜|]+)《([^《》]+)》|([\u3400-\u4dbf\u4e00-\u9fff々〆ヵヶ]+)《([^《》]+)》/g;

export function stripRuby(text: string): string {
  return text.replace(RUBY_RE, (_m, b1, _r1, b2) => b1 || b2 || "");
}

export function renderRubySegments(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  const re = new RegExp(RUBY_RE.source, "g");
  let key = 0;
  while ((match = re.exec(text)) !== null) {
    if (match.index > last) {
      nodes.push(<span key={key++}>{text.slice(last, match.index)}</span>);
    }
    const base = match[1] || match[3];
    const reading = match[2] || match[4];
    nodes.push(
      <ruby key={key++}>
        {base}
        <rt>{reading}</rt>
      </ruby>
    );
    last = re.lastIndex;
  }
  if (last < text.length) {
    nodes.push(<span key={key++}>{text.slice(last)}</span>);
  }
  return nodes;
}

export function RubyView({
  items,
  selectedRowIndex,
  fontPx,
  viewMode,
  onSelectRow,
  onDoubleClickEdit,
  onReorderRow,
}: Props) {
  const [dragFrom, setDragFrom] = useState<number | null>(null);
  const [selectAll, setSelectAll] = useState(false);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a") {
        const tag = (e.target as HTMLElement)?.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA") return;
        e.preventDefault();
        setSelectAll(true);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "c") {
        const sel = window.getSelection()?.toString();
        if (sel && !selectAll) return;
        if (selectAll) {
          e.preventDefault();
          const txt = items.map((it) => it.text).join("\n");
          navigator.clipboard.writeText(txt);
        } else if (0 <= selectedRowIndex && selectedRowIndex < items.length) {
          e.preventDefault();
          navigator.clipboard.writeText(items[selectedRowIndex].text);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [items, selectedRowIndex, selectAll]);

  return (
    <div
      className="flex-1 min-h-0 overflow-y-auto divide-y selectable"
      style={{ borderColor: "var(--border)" }}
      onClick={() => setSelectAll(false)}
    >
      {items.length === 0 ? (
        <div className="py-16 text-center text-xs" style={{ color: "var(--text-muted)" }}>
          Không có dòng văn bản nào trên trang này.
        </div>
      ) : (
        items.map((item, idx) => {
          const active = idx === selectedRowIndex || selectAll;
          return (
            <div
              key={`${idx}-${item.id}`}
              onClick={() => {
                setSelectAll(false);
                onSelectRow(idx);
              }}
              onDragOver={(e) => e.preventDefault()}
              onDrop={() => {
                if (dragFrom !== null && dragFrom !== idx) {
                  onReorderRow(dragFrom, idx);
                }
                setDragFrom(null);
              }}
              className={`px-2 py-1 flex items-start gap-2 transition-colors ${
                viewMode === "split3" ? "grid grid-cols-[36px_1fr_1fr]" : ""
              }`}
              style={{
                background: active ? "var(--row-selected)" : "transparent",
                borderColor: "var(--border)",
              }}
            >
              <div
                draggable
                onDragStart={() => setDragFrom(idx)}
                onDragEnd={() => setDragFrom(null)}
                className="w-8 shrink-0 text-center text-xs font-semibold py-0.5 rounded cursor-grab select-none"
                style={{ color: "var(--text-muted)" }}
                title="Kéo để sắp xếp lại thứ tự"
              >
                {item.id}
              </div>

              <div className="flex-1 min-w-0 flex flex-col gap-0">
                <div
                  onDoubleClick={() => onDoubleClickEdit(idx, "text")}
                  className="cursor-text break-words"
                  style={{ fontSize: `${fontPx}px`, lineHeight: 1.65 }}
                  title={`Double-click để sửa (${stripRuby(item.text).slice(0, 24)})`}
                >
                  {renderRubySegments(item.text || "")}
                </div>
                {viewMode === "interleaved" && (
                  <div
                    onDoubleClick={() => onDoubleClickEdit(idx, "vi_text")}
                    className="cursor-text pl-2.5 break-words"
                    style={{
                      fontSize: `${fontPx}px`,
                      lineHeight: 1.35,
                      color: item.vi_text ? "var(--text-main)" : "var(--text-muted)",
                      opacity: item.vi_text ? 0.82 : 1,
                    }}
                  >
                    {item.vi_text || "Bản dịch tiếng Việt..."}
                  </div>
                )}
              </div>

              {viewMode === "split3" && (
                <div
                  onDoubleClick={() => onDoubleClickEdit(idx, "vi_text")}
                  className="cursor-text break-words"
                  style={{ fontSize: `${fontPx}px`, lineHeight: 1.35 }}
                >
                  {item.vi_text || ""}
                </div>
              )}
            </div>
          );
        })
      )}
    </div>
  );
}
