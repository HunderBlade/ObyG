import { useEffect, useRef, useState } from "react";
import type {
  BilingualLineItem,
  EditSyncStatus,
  TranslationViewMode,
} from "../../api/types";
import { renderRubySegments } from "../../lib/ruby";
import {
  deleteRow,
  insertRowAfter,
  mergeWithPrevious,
  moveRow,
  splitRow,
  type RowEdit,
} from "../../lib/rowOps";
import { AutoGrowTextarea } from "./AutoGrowTextarea";
import { EditToolbar } from "./EditToolbar";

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
  isTranslating?: boolean;
  onCancelTranslate?: () => void;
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
  isTranslating = false,
  onCancelTranslate,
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
  const typingTimerRef = useRef<number | null>(null);
  const pendingEditRef = useRef<{
    pageIndex: number;
    items: BilingualLineItem[];
    selectedRow: number;
  } | null>(null);
  const cellRefs = useRef<Record<string, HTMLTextAreaElement | null>>({});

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

  const commitRows = async (edit: RowEdit | null) => {
    if (!edit) return;
    await flushPendingTyping();
    await onItemsChange(edit.items, true, edit.selected);
    onEditSyncChange("dirty");
  };

  const handleMove = (delta: number) => {
    if (selectedRowIndex < 0) return;
    void commitRows(moveRow(items, selectedRowIndex, selectedRowIndex + delta));
  };

  const handleReorder = (from: number, to: number) => {
    void commitRows(moveRow(items, from, to));
  };

  const handleAddRow = () => {
    void commitRows(insertRowAfter(items, selectedRowIndex));
  };

  const handleDeleteRow = () => {
    void commitRows(deleteRow(items, selectedRowIndex));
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
      void commitRows(splitRow(items, idx, field, e.currentTarget.selectionStart ?? 0));
      return;
    }
    if ((e.ctrlKey || e.metaKey) && (e.key === "Delete" || e.key === "Backspace")) {
      e.preventDefault();
      if (!isBusy) handleDeleteRow();
      return;
    }
    if (e.key === "Backspace" && !e.ctrlKey && !e.metaKey && e.currentTarget.selectionStart === 0 && e.currentTarget.selectionEnd === 0 && idx > 0) {
      e.preventDefault();
      void commitRows(mergeWithPrevious(items, idx));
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
      <EditToolbar
        itemCount={items.length}
        selectedRowIndex={selectedRowIndex}
        canUndo={canUndo}
        canRedo={canRedo}
        isBusy={isBusy}
        hasAnyTranslation={hasAnyTranslation}
        translationEnabled={translationEnabled}
        fontPx={fontPx}
        viewMode={viewMode}
        showViInToggle={showViInToggle}
        rubyVisible={rubyVisible}
        editSync={editSync}
        isTranslating={isTranslating}
        flushPendingTyping={flushPendingTyping}
        onMove={handleMove}
        onAddRow={handleAddRow}
        onDeleteRow={handleDeleteRow}
        onUndo={onUndo}
        onRedo={onRedo}
        onResetPage={onResetPage}
        onReocrPage={onReocrPage}
        onOpenTranslateModal={onOpenTranslateModal}
        onCancelTranslate={onCancelTranslate}
        onToggleRuby={onToggleRuby}
        onChangeFontPx={onChangeFontPx}
        onChangeViewMode={onChangeViewMode}
        onToggleLanguage={onToggleLanguage}
        onSaveDraft={onSaveDraft}
        onSaveAndClose={onSaveAndClose}
        onCancelEdit={onCancelEdit}
        onOpenExportSettings={onOpenExportSettings}
      />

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
