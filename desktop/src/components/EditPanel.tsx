import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Check,
  Languages,
  Minus,
  Plus,
  Redo2,
  RefreshCw,
  RotateCcw,
  Save,
  Settings,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import type {
  BilingualLineItem,
  EditSyncStatus,
  TranslationViewMode,
} from "../types";
import { renderRubySegments } from "./RubyView";

const MIN_FONT_PX = 10;
const MAX_FONT_PX = 32;
const DEFAULT_FONT_PX = 14;

function clampFontPx(val: number): number {
  if (!Number.isFinite(val)) return DEFAULT_FONT_PX;
  return Math.max(MIN_FONT_PX, Math.min(MAX_FONT_PX, Math.round(val)));
}

interface AutoGrowTextareaProps
  extends Omit<React.TextareaHTMLAttributes<HTMLTextAreaElement>, "rows"> {
  inputRef?: (el: HTMLTextAreaElement | null) => void;
  fontPx: number;
  viewMode: TranslationViewMode;
}

function AutoGrowTextarea({
  inputRef,
  fontPx,
  viewMode,
  value,
  className = "",
  style,
  ...rest
}: AutoGrowTextareaProps) {
  const localRef = useRef<HTMLTextAreaElement | null>(null);

  const syncHeight = useCallback(() => {
    const el = localRef.current;
    if (!el) return;
    el.style.height = "0px";
    el.style.height = `${el.scrollHeight}px`;
  }, []);

  useLayoutEffect(() => {
    syncHeight();
  }, [value, fontPx, viewMode, syncHeight]);

  useEffect(() => {
    const el = localRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => syncHeight());
    ro.observe(el);
    return () => ro.disconnect();
  }, [syncHeight]);

  return (
    <textarea
      ref={(el) => {
        localRef.current = el;
        inputRef?.(el);
      }}
      rows={1}
      value={value}
      className={`overflow-hidden resize-none ${className}`}
      style={{ fontSize: `${fontPx}px`, lineHeight: 1.35, ...style }}
      {...rest}
    />
  );
}

interface Props {
  pageIndex: number;
  items: BilingualLineItem[];
  selectedRowIndex: number;
  canUndo: boolean;
  canRedo: boolean;
  isBusy: boolean;
  hasAnyTranslation: boolean;
  translationEnabled?: boolean;
  fontPx: number;
  viewMode: TranslationViewMode;
  showViInToggle: boolean;
  rubyVisible: boolean;
  editSync: EditSyncStatus;
  onEditSyncChange: (status: EditSyncStatus) => void;
  flushRef: React.MutableRefObject<(() => Promise<void>) | null>;
  onSelectRow: (index: number) => void;
  onItemsChange: (items: BilingualLineItem[], recordHistory?: boolean, selectedRow?: number) => void | Promise<void>;
  onUndo: () => void;
  onRedo: () => void;
  onResetPage: () => void;
  onReocrPage: () => void;
  onOpenTranslateModal: () => void;
  onToggleRuby: () => void;
  onChangeFontPx: (px: number) => void;
  onChangeViewMode: (mode: TranslationViewMode) => void;
  onToggleLanguage: () => void;
  onSaveDraft: () => void;
  onSaveAndClose: () => void;
  onCancelEdit: () => void;
  onOpenExportSettings: () => void;
}

export function EditPanel({
  pageIndex,
  items,
  selectedRowIndex,
  canUndo,
  canRedo,
  isBusy,
  hasAnyTranslation,
  translationEnabled = true,
  fontPx,
  viewMode,
  showViInToggle,
  rubyVisible,
  editSync,
  onEditSyncChange,
  flushRef,
  onSelectRow,
  onItemsChange,
  onUndo,
  onRedo,
  onResetPage,
  onReocrPage,
  onOpenTranslateModal,
  onToggleRuby,
  onChangeFontPx,
  onChangeViewMode,
  onToggleLanguage,
  onSaveDraft,
  onSaveAndClose,
  onCancelEdit,
  onOpenExportSettings,
}: Props) {
  const [dragFrom, setDragFrom] = useState<number | null>(null);
  const [focusField, setFocusField] = useState<"text" | "vi_text">("text");
  const [editingJpRow, setEditingJpRow] = useState<number | null>(null);
  const [fontDraft, setFontDraft] = useState<string>(String(fontPx));
  const typingTimerRef = useRef<number | null>(null);
  const pendingEditRef = useRef<{
    pageIndex: number;
    items: BilingualLineItem[];
    selectedRow: number;
  } | null>(null);
  const cellRefs = useRef<Record<string, HTMLTextAreaElement | null>>({});

  useEffect(() => {
    setFontDraft(String(fontPx));
  }, [fontPx]);

  const commitFontPx = (raw: string) => {
    const parsed = Number(raw);
    const next = clampFontPx(raw.trim() === "" ? fontPx : parsed);
    setFontDraft(String(next));
    if (next !== fontPx) {
      onChangeFontPx(next);
    }
  };

  const flushPendingTyping = async () => {
    if (typingTimerRef.current !== null) {
      window.clearTimeout(typingTimerRef.current);
      typingTimerRef.current = null;
    }
    const pending = pendingEditRef.current;
    pendingEditRef.current = null;
    if (pending && pending.pageIndex === pageIndex) {
      await onItemsChange(pending.items, true, pending.selectedRow);
      onEditSyncChange("dirty");
    }
  };

  useEffect(() => {
    flushRef.current = flushPendingTyping;
    return () => {
      flushRef.current = null;
    };
  });

  useEffect(() => {
    return () => {
      if (typingTimerRef.current !== null) {
        window.clearTimeout(typingTimerRef.current);
        typingTimerRef.current = null;
      }
      pendingEditRef.current = null;
    };
  }, [pageIndex]);

  useEffect(() => {
    setEditingJpRow(null);
  }, [pageIndex, rubyVisible]);

  useEffect(() => {
    const el = cellRefs.current[`${selectedRowIndex}-${focusField}`];
    if (el && document.activeElement !== el) {
      el.focus();
    }
  }, [selectedRowIndex, focusField, editingJpRow]);

  const renumber = (list: BilingualLineItem[]): BilingualLineItem[] =>
    list.map((it, i) => ({ ...it, id: i + 1 }));

  const commitStructural = async (next: BilingualLineItem[], nextSel: number) => {
    await flushPendingTyping();
    const clean = renumber(next);
    await onItemsChange(clean, true, Math.max(0, Math.min(clean.length - 1, nextSel)));
    onEditSyncChange("dirty");
  };

  const handleMove = (delta: number) => {
    const target = selectedRowIndex + delta;
    if (selectedRowIndex < 0 || target < 0 || target >= items.length) return;
    const copy = [...items];
    const [moved] = copy.splice(selectedRowIndex, 1);
    copy.splice(target, 0, moved);
    commitStructural(copy, target);
  };

  const handleReorder = (from: number, to: number) => {
    if (from === to || from < 0 || to < 0 || from >= items.length || to >= items.length) return;
    const copy = [...items];
    const [moved] = copy.splice(from, 1);
    copy.splice(to, 0, moved);
    commitStructural(copy, to);
  };

  const handleAddRow = () => {
    const insertAt = selectedRowIndex >= 0 ? selectedRowIndex + 1 : items.length;
    const copy = [...items];
    copy.splice(insertAt, 0, { id: insertAt + 1, text: "", vi_text: "" });
    commitStructural(copy, insertAt);
  };

  const handleDeleteRow = () => {
    if (selectedRowIndex < 0 || selectedRowIndex >= items.length) return;
    const copy = items.filter((_, i) => i !== selectedRowIndex);
    commitStructural(copy, Math.min(selectedRowIndex, copy.length - 1));
  };

  const handleTextChange = (idx: number, field: "text" | "vi_text", val: string) => {
    const cleaned = val.replace(/[\r\n]+/g, " ");
    const copy = items.map((it, i) =>
      i === idx
        ? {
            ...it,
            [field]: cleaned,
            ...(field === "text" ? { ruby_text: undefined } : {}),
          }
        : it
    );
    onEditSyncChange("typing");
    pendingEditRef.current = { pageIndex, items: copy, selectedRow: idx };
    onItemsChange(copy, false, idx);
    if (typingTimerRef.current !== null) {
      window.clearTimeout(typingTimerRef.current);
    }
    typingTimerRef.current = window.setTimeout(async () => {
      typingTimerRef.current = null;
      const pending = pendingEditRef.current;
      pendingEditRef.current = null;
      if (pending && pending.pageIndex === pageIndex) {
        onEditSyncChange("saving");
        await onItemsChange(pending.items, true, pending.selectedRow);
        onEditSyncChange("dirty");
      }
    }, 450);
  };

  const handleCellKeyDown = (
    e: React.KeyboardEvent<HTMLTextAreaElement>,
    idx: number,
    field: "text" | "vi_text"
  ) => {
    if (e.key === "ArrowUp" && !e.ctrlKey) {
      e.preventDefault();
      if (idx > 0) onSelectRow(idx - 1);
      return;
    }
    if (e.key === "ArrowDown" && !e.ctrlKey) {
      e.preventDefault();
      if (idx < items.length - 1) onSelectRow(idx + 1);
      return;
    }
    if (e.key === "ArrowUp" && e.ctrlKey) {
      e.preventDefault();
      handleMove(-1);
      return;
    }
    if (e.key === "ArrowDown" && e.ctrlKey) {
      e.preventDefault();
      handleMove(1);
      return;
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      const pos = e.currentTarget.selectionStart ?? 0;
      const cur = items[idx];
      const val = (field === "vi_text" ? cur.vi_text : cur.text) || "";
      const left = val.slice(0, pos).trimEnd();
      const right = val.slice(pos).trimStart();
      const copy = [...items];
      copy[idx] = { ...cur, [field]: left };
      copy.splice(idx + 1, 0, {
        id: idx + 2,
        text: field === "text" ? right : "",
        vi_text: field === "vi_text" ? right : "",
      });
      commitStructural(copy, idx + 1);
      return;
    }
    if (e.key === "Backspace" && e.currentTarget.selectionStart === 0 && e.currentTarget.selectionEnd === 0 && idx > 0) {
      e.preventDefault();
      const prev = items[idx - 1];
      const cur = items[idx];
      const mergedText = [prev.text, cur.text].filter(Boolean).join(" ");
      const mergedVi = [prev.vi_text, cur.vi_text].filter(Boolean).join(" ");
      const copy = [...items];
      copy[idx - 1] = { ...prev, text: mergedText, vi_text: mergedVi };
      copy.splice(idx, 1);
      commitStructural(copy, idx - 1);
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "t") {
      e.preventDefault();
      onToggleLanguage();
    }
  };

  const effectiveView: TranslationViewMode = hasAnyTranslation ? viewMode : "toggle";

  return (
    <div className="flex-1 min-h-0 flex flex-col">
      {/* Primary Toolbar */}
      <div
        className="px-2.5 py-2 border-b flex items-center justify-between gap-2 flex-wrap shrink-0"
        style={{ borderColor: "var(--border)", background: "var(--bg-panel)" }}
      >
        <div className="flex items-center gap-1 flex-wrap">
          <button
            type="button"
            onClick={() => handleMove(-1)}
            disabled={selectedRowIndex <= 0 || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Chuyển dòng lên (Ctrl+Up)"
          >
            <ArrowUp className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => handleMove(1)}
            disabled={selectedRowIndex < 0 || selectedRowIndex >= items.length - 1 || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Chuyển dòng xuống (Ctrl+Down)"
          >
            <ArrowDown className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={async () => {
              await flushPendingTyping();
              onUndo();
            }}
            disabled={!canUndo || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Hoàn tác (Ctrl+Z)"
          >
            <Undo2 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={async () => {
              await flushPendingTyping();
              onRedo();
            }}
            disabled={!canRedo || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Làm lại (Ctrl+Y)"
          >
            <Redo2 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={handleAddRow}
            disabled={isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Thêm dòng"
          >
            <Plus className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={handleDeleteRow}
            disabled={selectedRowIndex < 0 || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Xóa dòng (Ctrl+Delete)"
          >
            <Trash2 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={onResetPage}
            disabled={isBusy}
            className="px-2 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <RotateCcw className="w-3 h-3" /> Đặt lại
          </button>
          <button
            type="button"
            onClick={onReocrPage}
            disabled={isBusy}
            className="px-2 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <RefreshCw className={`w-3 h-3 ${isBusy ? "animate-spin" : ""}`} /> Re-OCR
          </button>
          {translationEnabled && (
          <button
            type="button"
            onClick={onOpenTranslateModal}
            disabled={isBusy}
            className="px-2 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <Languages className="w-3 h-3" /> Dịch
          </button>
          )}
          <button
            type="button"
            onClick={onToggleRuby}
            className="px-2 py-1 rounded-md border text-[11px] font-medium cursor-pointer"
            style={{
              borderColor: rubyVisible ? "var(--accent)" : "var(--border)",
              background: rubyVisible ? "var(--accent)" : "var(--bg-input)",
              color: rubyVisible ? "var(--on-accent)" : "var(--text-main)",
            }}
          >
            ふりがな
          </button>
        </div>

        {/* Save / Close */}
        <div className="flex items-center gap-1.5">
          {editSync !== "clean" && (
            <span
              className="text-[10px] px-1.5 py-0.5 rounded font-medium"
              style={{
                color: editSync === "dirty" ? "var(--warning)" : "var(--text-muted)",
                background: "var(--bg-input)",
              }}
            >
              {editSync === "typing"
                ? "Đang gõ..."
                : editSync === "saving"
                ? "Đang lưu..."
                : "Chưa xuất .txt"}
            </span>
          )}
          <button
            type="button"
            onClick={onOpenExportSettings}
            disabled={isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Cài đặt xuất file so le / typeset"
          >
            <Settings className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={async () => {
              await flushPendingTyping();
              onSaveDraft();
            }}
            disabled={isBusy}
            className="px-2.5 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Lưu nháp (Ctrl+S)"
          >
            <Save className="w-3 h-3" /> Lưu
          </button>
          <button
            type="button"
            onClick={async () => {
              await flushPendingTyping();
              onSaveAndClose();
            }}
            disabled={isBusy}
            className="px-2.5 py-1 rounded-md text-[11px] font-semibold disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            <Check className="w-3 h-3" /> Lưu &amp; Đóng
          </button>
          <button
            type="button"
            onClick={async () => {
              await flushPendingTyping();
              if (
                (editSync === "dirty" || editSync === "typing") &&
                !window.confirm(
                  "Bạn có chỉnh sửa chưa xuất ra file .txt (checkpoint vẫn được tự động lưu). Bạn có chắc muốn thoát Edit Mode?"
                )
              ) {
                return;
              }
              onCancelEdit();
            }}
            disabled={isBusy}
            className="px-2 py-1 rounded-md border text-[11px] disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <X className="w-3 h-3" /> Hủy
          </button>
        </div>
      </div>

      {/* View Options Sub-bar */}
      <div
        className="px-3 py-1.5 border-b flex items-center justify-between gap-2 text-[11px] shrink-0"
        style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
      >
        <div className="flex items-center gap-1.5">
          <span style={{ color: "var(--text-muted)" }}>Cỡ chữ:</span>
          <div
            className="flex items-center rounded-md border overflow-hidden"
            style={{ borderColor: "var(--border)", background: "var(--bg-panel)" }}
          >
            <button
              type="button"
              disabled={fontPx <= MIN_FONT_PX}
              onClick={() => onChangeFontPx(clampFontPx(fontPx - 1))}
              className="px-1.5 py-1 hover:opacity-80 disabled:opacity-35 cursor-pointer"
              title="Giảm 1px"
            >
              <Minus className="w-3 h-3" />
            </button>
            <input
              type="number"
              min={MIN_FONT_PX}
              max={MAX_FONT_PX}
              step={1}
              value={fontDraft}
              onChange={(e) => {
                setFontDraft(e.target.value);
                const parsed = Number(e.target.value);
                if (Number.isFinite(parsed) && parsed >= MIN_FONT_PX && parsed <= MAX_FONT_PX) {
                  onChangeFontPx(Math.round(parsed));
                }
              }}
              onBlur={() => commitFontPx(fontDraft)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  commitFontPx(fontDraft);
                  e.currentTarget.blur();
                }
              }}
              className="w-9 text-center bg-transparent outline-none font-semibold selectable [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
              style={{ color: "var(--text-main)" }}
              title={`Cỡ chữ (${MIN_FONT_PX}–${MAX_FONT_PX}px)`}
            />
            <span className="pr-1 text-[10px]" style={{ color: "var(--text-muted)" }}>
              px
            </span>
            <button
              type="button"
              disabled={fontPx >= MAX_FONT_PX}
              onClick={() => onChangeFontPx(clampFontPx(fontPx + 1))}
              className="px-1.5 py-1 hover:opacity-80 disabled:opacity-35 cursor-pointer"
              title="Tăng 1px"
            >
              <Plus className="w-3 h-3" />
            </button>
          </div>
          <button
            type="button"
            disabled={fontPx === DEFAULT_FONT_PX}
            onClick={() => onChangeFontPx(DEFAULT_FONT_PX)}
            className="p-1 rounded-md border hover:opacity-80 disabled:opacity-35 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-muted)" }}
            title={`Đặt lại ${DEFAULT_FONT_PX}px`}
          >
            <RotateCcw className="w-3 h-3" />
          </button>
        </div>

        <div className="flex items-center gap-2">
          {hasAnyTranslation && (
            <>
              <select
                value={viewMode}
                onChange={(e) => onChangeViewMode(e.target.value as TranslationViewMode)}
                className="px-2 py-0.5 rounded-md border outline-none"
                style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
              >
                <option value="toggle">Đổi JP/VI</option>
                <option value="split3">3 cột</option>
                <option value="interleaved">Xen kẽ</option>
              </select>
              {viewMode === "toggle" && (
                <button
                  type="button"
                  onClick={onToggleLanguage}
                  className="px-2 py-0.5 rounded-md border font-semibold cursor-pointer"
                  style={{
                    borderColor: "var(--accent)",
                    background: "var(--row-selected)",
                    color: "var(--accent)",
                  }}
                  title="Đổi ngôn ngữ (Ctrl+T)"
                >
                  {showViInToggle ? "VI" : "JP"}
                </button>
              )}
            </>
          )}
        </div>
      </div>

      {/* Body: Editable Table (with inline Furigana when rubyVisible) */}
      <div className="flex-1 min-h-0 overflow-y-auto divide-y" style={{ borderColor: "var(--border)" }}>
        {items.length === 0 ? (
          <div className="py-16 text-center text-xs" style={{ color: "var(--text-muted)" }}>
            Chưa có dòng text nào. Bấm + để thêm hoặc Khoanh vùng Re-OCR.
          </div>
        ) : (
          items.map((item, idx) => {
            const active = idx === selectedRowIndex;
            const showRubyHere = rubyVisible && editingJpRow !== idx;

            const renderJpCell = (extraClass: string) =>
              showRubyHere ? (
                <div
                  onClick={(e) => {
                    e.stopPropagation();
                    setFocusField("text");
                    onSelectRow(idx);
                    setEditingJpRow(idx);
                  }}
                  className={`cursor-text break-words rounded selectable ${extraClass}`}
                  style={{ fontSize: `${fontPx}px`, lineHeight: 1.65 }}
                  title="Bấm để sửa văn bản tiếng Nhật"
                >
                  {item.ruby_text || item.text ? (
                    renderRubySegments(item.ruby_text || item.text || "")
                  ) : (
                    <span style={{ color: "var(--text-muted)" }}>Text mới...</span>
                  )}
                </div>
              ) : (
                <AutoGrowTextarea
                  inputRef={(el) => {
                    cellRefs.current[`${idx}-text`] = el;
                  }}
                  fontPx={fontPx}
                  viewMode={effectiveView}
                  value={item.text}
                  placeholder="Text mới..."
                  onFocus={() => {
                    setFocusField("text");
                    if (!active) onSelectRow(idx);
                  }}
                  onBlur={() => {
                    if (rubyVisible) {
                      setEditingJpRow((cur) => (cur === idx ? null : cur));
                    }
                  }}
                  onChange={(e) => handleTextChange(idx, "text", e.target.value)}
                  onKeyDown={(e) => handleCellKeyDown(e, idx, "text")}
                  className={`bg-transparent outline-none selectable rounded ${extraClass}`}
                />
              );

            return (
              <div
                key={`${idx}-${item.id}`}
                onClick={() => onSelectRow(idx)}
                onDragOver={(e) => e.preventDefault()}
                onDrop={() => {
                  if (dragFrom !== null && dragFrom !== idx) {
                    handleReorder(dragFrom, idx);
                  }
                  setDragFrom(null);
                }}
                className={`px-2 py-1 flex items-start gap-2 transition-colors ${
                  effectiveView === "split3" ? "grid grid-cols-[36px_1fr_1fr]" : ""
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
                  style={{ color: active ? "var(--accent)" : "var(--text-muted)" }}
                  title="Kéo để sắp xếp lại thứ tự"
                >
                  {item.id}
                </div>

                {effectiveView === "split3" ? (
                  <>
                    {renderJpCell("w-full py-0.5 px-1.5")}
                    <AutoGrowTextarea
                      inputRef={(el) => {
                        cellRefs.current[`${idx}-vi_text`] = el;
                      }}
                      fontPx={fontPx}
                      viewMode={effectiveView}
                      value={item.vi_text || ""}
                      placeholder="Bản dịch..."
                      onFocus={() => {
                        setFocusField("vi_text");
                        if (!active) onSelectRow(idx);
                      }}
                      onChange={(e) => handleTextChange(idx, "vi_text", e.target.value)}
                      onKeyDown={(e) => handleCellKeyDown(e, idx, "vi_text")}
                      className="w-full bg-transparent outline-none selectable py-0.5 px-1.5 rounded"
                    />
                  </>
                ) : effectiveView === "interleaved" ? (
                  <div className="flex-1 min-w-0 flex flex-col gap-0">
                    {renderJpCell("w-full py-0 px-1.5")}
                    <AutoGrowTextarea
                      inputRef={(el) => {
                        cellRefs.current[`${idx}-vi_text`] = el;
                      }}
                      fontPx={fontPx}
                      viewMode={effectiveView}
                      value={item.vi_text || ""}
                      placeholder="Bản dịch tiếng Việt..."
                      onFocus={() => {
                        setFocusField("vi_text");
                        if (!active) onSelectRow(idx);
                      }}
                      onChange={(e) => handleTextChange(idx, "vi_text", e.target.value)}
                      onKeyDown={(e) => handleCellKeyDown(e, idx, "vi_text")}
                      className="w-full bg-transparent outline-none selectable py-0 pl-3 pr-1.5 rounded"
                      style={{
                        color: item.vi_text ? "var(--text-main)" : "var(--text-muted)",
                        opacity: item.vi_text ? 0.82 : 1,
                      }}
                    />
                  </div>
                ) : showViInToggle ? (
                  <AutoGrowTextarea
                    inputRef={(el) => {
                      cellRefs.current[`${idx}-vi_text`] = el;
                    }}
                    fontPx={fontPx}
                    viewMode={effectiveView}
                    value={item.vi_text || ""}
                    placeholder="Bản dịch tiếng Việt..."
                    onFocus={() => {
                      setFocusField("vi_text");
                      if (!active) onSelectRow(idx);
                    }}
                    onChange={(e) => handleTextChange(idx, "vi_text", e.target.value)}
                    onKeyDown={(e) => handleCellKeyDown(e, idx, "vi_text")}
                    className="flex-1 min-w-0 bg-transparent outline-none selectable py-0.5 px-1.5 rounded"
                  />
                ) : (
                  renderJpCell("flex-1 min-w-0 py-0.5 px-1.5")
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
