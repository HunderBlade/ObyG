import { useEffect, useState, type ReactNode } from "react";
import type { BilingualLineItem, EditorTextSize, TranslationViewMode } from "../types";

interface Props {
  items: BilingualLineItem[];
  selectedRowIndex: number;
  textSize: EditorTextSize;
  viewMode: TranslationViewMode;
  onSelectRow: (index: number) => void;
  onDoubleClickEdit: (index: number, field: "text" | "vi_text") => void;
  onReorderRow: (fromIndex: number, toIndex: number) => void;
}

const RUBY_RE = /([\u4e00-\u9fff々〆ヵヶ]+)《([^》]+)》/g;

function stripRuby(text: string): string {
  return text.replace(RUBY_RE, "$1");
}

function renderRubySegments(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  const re = new RegExp(RUBY_RE.source, "g");
  let key = 0;
  while ((match = re.exec(text)) !== null) {
    if (match.index > last) {
      nodes.push(<span key={key++}>{text.slice(last, match.index)}</span>);
    }
    nodes.push(
      <ruby key={key++}>
        {match[1]}
        <rt>{match[2]}</rt>
      </ruby>
    );
    last = re.lastIndex;
  }
  if (last < text.length) {
    nodes.push(<span key={key++}>{text.slice(last)}</span>);
  }
  return nodes;
}

const SIZE_CLASSES: Record<EditorTextSize, string> = {
  small: "text-xs leading-6",
  medium: "text-sm leading-7",
  large: "text-base leading-8",
};

export function RubyView({
  items,
  selectedRowIndex,
  textSize,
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
              className={`px-3 py-2 flex items-start gap-2.5 transition-colors ${
                viewMode === "split3" ? "grid grid-cols-[42px_1fr_1fr]" : ""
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
                className="w-10 shrink-0 text-center text-xs font-semibold py-1 rounded cursor-grab select-none"
                style={{ color: "var(--text-muted)" }}
                title="Kéo để sắp xếp lại thứ tự"
              >
                {item.id}
              </div>

              <div className="flex-1 min-w-0 space-y-1">
                <div
                  onDoubleClick={() => onDoubleClickEdit(idx, "text")}
                  className={`${SIZE_CLASSES[textSize]} cursor-text break-words`}
                  title={`Double-click để sửa (${stripRuby(item.text).slice(0, 24)})`}
                >
                  {renderRubySegments(item.text || "")}
                </div>
                {viewMode === "interleaved" && (
                  <div
                    onDoubleClick={() => onDoubleClickEdit(idx, "vi_text")}
                    className="text-xs cursor-text"
                    style={{ color: item.vi_text ? "var(--text-main)" : "var(--text-muted)" }}
                  >
                    {item.vi_text || "Bản dịch tiếng Việt..."}
                  </div>
                )}
              </div>

              {viewMode === "split3" && (
                <div
                  onDoubleClick={() => onDoubleClickEdit(idx, "vi_text")}
                  className={`${SIZE_CLASSES[textSize]} cursor-text break-words`}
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
