import { useEffect, useRef, useState } from "react";
import type {
  BilingualLineItem,
  EditSyncStatus,
  SourceLanguage,
  TranslationViewMode,
} from "../../api/types";
import { renderRubySegments } from "../../lib/ruby";
import {
  deleteRows,
  insertRowAfter,
  mergeWithPrevious,
  moveRowsToSlot,
  splitRow,
  stepMoveRows,
  type MultiRowEdit,
  type RowEdit,
} from "../../lib/rowOps";
import { AutoGrowTextarea } from "./AutoGrowTextarea";
import { EditToolbar } from "./EditToolbar";

interface Props {
  pageIndex: number;
  items: BilingualLineItem[];
  selectedRowIndex: number;
  selectedRowIndices: number[];
  shortcutsDisabled?: boolean;
  canUndo: boolean;
  canRedo: boolean;
  isBusy: boolean;
  canReocr?: boolean;
  hasAnyTranslation: boolean;
  translationEnabled?: boolean;
  sourceLanguage?: SourceLanguage;
  fontPx: number;
  viewMode: TranslationViewMode;
  showViInToggle: boolean;
  rubyVisible: boolean;
  editSync: EditSyncStatus;
  onEditSyncChange: (status: EditSyncStatus) => void;
  flushRef: React.MutableRefObject<(() => Promise<void>) | null>;
  onSelectRow: (index: number, modifiers?: { ctrlKey?: boolean; shiftKey?: boolean }) => void;
  onClearMultiSelect: () => void;
  onItemsChange: (
    items: BilingualLineItem[],
    recordHistory?: boolean,
    selectedRow?: number,
    selectedIndices?: number[]
  ) => void | Promise<void>;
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

type DragState =
  | { kind: "idle" }
  | {
      kind: "pending";
      pointerId: number;
      rowIndex: number;
      startX: number;
      startY: number;
      ctrlKey: boolean;
      shiftKey: boolean;
    }
  | {
      kind: "dragging";
      pointerId: number;
      draggedIndices: number[];
      dropSlot: number | null;
      clientX: number;
      clientY: number;
    };

const DRAG_THRESHOLD_PX = 4;
const AUTO_SCROLL_EDGE_PX = 44;
const AUTO_SCROLL_MAX_STEP = 10;

export function EditPanel({
  pageIndex,
  items,
  selectedRowIndex,
  selectedRowIndices,
  shortcutsDisabled = false,
  canUndo,
  canRedo,
  isBusy,
  canReocr = true,
  hasAnyTranslation,
  translationEnabled = true,
  sourceLanguage = "jp",
  fontPx,
  viewMode,
  showViInToggle,
  rubyVisible,
  editSync,
  onEditSyncChange,
  flushRef,
  onSelectRow,
  onClearMultiSelect,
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
  const [dragState, setDragState] = useState<DragState>({ kind: "idle" });
  const [focusField, setFocusField] = useState<"text" | "vi_text">("text");
  const [editingJpRow, setEditingJpRow] = useState<number | null>(null);
  const typingTimerRef = useRef<number | null>(null);
  const pendingEditRef = useRef<{
    pageIndex: number;
    items: BilingualLineItem[];
    selectedRow: number;
    selectedIndices: number[];
  } | null>(null);
  const cellRefs = useRef<Record<string, HTMLTextAreaElement | null>>({});
  const listRef = useRef<HTMLDivElement>(null);
  const rowRefs = useRef<Record<number, HTMLDivElement | null>>({});

  const activeSelection =
    selectedRowIndices.length > 0
      ? selectedRowIndices
      : selectedRowIndex >= 0
        ? [selectedRowIndex]
        : [];
  const selectedSet = new Set(activeSelection);

  const dragStateRef = useRef(dragState);
  dragStateRef.current = dragState;
  const itemsRef = useRef(items);
  itemsRef.current = items;
  const selectionRef = useRef(activeSelection);
  selectionRef.current = activeSelection;
  const primaryRef = useRef(selectedRowIndex);
  primaryRef.current = selectedRowIndex;
  const onSelectRowRef = useRef(onSelectRow);
  onSelectRowRef.current = onSelectRow;
  const lastPointerRef = useRef<{ x: number; y: number } | null>(null);

  const flushPendingTyping = async () => {
    if (typingTimerRef.current !== null) {
      window.clearTimeout(typingTimerRef.current);
      typingTimerRef.current = null;
    }
    const pending = pendingEditRef.current;
    pendingEditRef.current = null;
    if (pending && pending.pageIndex === pageIndex) {
      await onItemsChange(pending.items, true, pending.selectedRow, pending.selectedIndices);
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
    setDragState({ kind: "idle" });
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
    if (activeSelection.length !== 1 || dragState.kind !== "idle") return;
    const el = cellRefs.current[`${selectedRowIndex}-${focusField}`];
    if (el && document.activeElement !== el) {
      el.focus();
    }
  }, [selectedRowIndex, activeSelection.length, focusField, editingJpRow, dragState.kind]);

  const commitRows = async (edit: RowEdit | null) => {
    if (!edit) return;
    await flushPendingTyping();
    const nextSel = edit.items.length > 0 ? [edit.selected] : [];
    const nextPrimary = edit.items.length > 0 ? edit.selected : -1;
    await onItemsChange(edit.items, true, nextPrimary, nextSel);
    onEditSyncChange("dirty");
  };

  const commitMultiRows = async (edit: MultiRowEdit | null) => {
    if (!edit) return;
    await flushPendingTyping();
    await onItemsChange(edit.items, true, edit.primaryIndex, edit.selectedIndices);
    onEditSyncChange("dirty");
  };
  const commitMultiRowsRef = useRef(commitMultiRows);
  commitMultiRowsRef.current = commitMultiRows;

  const handleMove = (delta: -1 | 1) => {
    if (!activeSelection.length) return;
    void commitMultiRows(stepMoveRows(items, activeSelection, delta, selectedRowIndex));
  };

  const handleAddRow = () => {
    void commitRows(insertRowAfter(items, selectedRowIndex));
  };

  const handleDeleteRow = () => {
    if (!activeSelection.length) return;
    void commitMultiRows(deleteRows(items, activeSelection));
  };

  const actionStateRef = useRef({ handleMove, handleDeleteRow, isBusy });
  actionStateRef.current = { handleMove, handleDeleteRow, isBusy };

  // Global EditPanel keyboard shortcuts when focus is outside text inputs (e.g. after Ctrl+Clicking No. or image boxes)
  useEffect(() => {
    if (shortcutsDisabled) return;
    const onKeyDown = (e: KeyboardEvent) => {
      const active = document.activeElement;
      if (
        active instanceof HTMLTextAreaElement ||
        active instanceof HTMLInputElement ||
        active instanceof HTMLSelectElement
      ) {
        return;
      }
      if (!(e.ctrlKey || e.metaKey) || actionStateRef.current.isBusy) return;
      if (e.key === "ArrowUp") {
        e.preventDefault();
        actionStateRef.current.handleMove(-1);
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        actionStateRef.current.handleMove(1);
      } else if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        actionStateRef.current.handleDeleteRow();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [shortcutsDisabled]);

  // Pointer drag lifecycle + auto-scroll
  const isDragActive = dragState.kind !== "idle";
  useEffect(() => {
    if (!isDragActive) return;

    const computeValidDropSlot = (clientY: number, draggedIndices: number[]): number | null => {
      const list = itemsRef.current;
      let candidate = list.length;
      for (let i = 0; i < list.length; i += 1) {
        const el = rowRefs.current[i];
        if (!el) continue;
        const rect = el.getBoundingClientRect();
        if (clientY < rect.top + rect.height / 2) {
          candidate = i;
          break;
        }
      }
      return moveRowsToSlot(list, draggedIndices, candidate) !== null ? candidate : null;
    };

    let rafId = 0;
    const stepScroll = () => {
      const cur = dragStateRef.current;
      const listEl = listRef.current;
      const ptr = lastPointerRef.current;
      if (cur.kind === "dragging" && listEl && ptr) {
        const rect = listEl.getBoundingClientRect();
        let dy = 0;
        if (ptr.y < rect.top + AUTO_SCROLL_EDGE_PX) {
          const ratio = Math.min(1, (rect.top + AUTO_SCROLL_EDGE_PX - ptr.y) / AUTO_SCROLL_EDGE_PX);
          dy = -Math.max(1, Math.round(ratio * AUTO_SCROLL_MAX_STEP));
        } else if (ptr.y > rect.bottom - AUTO_SCROLL_EDGE_PX) {
          const ratio = Math.min(1, (ptr.y - (rect.bottom - AUTO_SCROLL_EDGE_PX)) / AUTO_SCROLL_EDGE_PX);
          dy = Math.max(1, Math.round(ratio * AUTO_SCROLL_MAX_STEP));
        }
        if (dy !== 0) {
          const prevTop = listEl.scrollTop;
          listEl.scrollTop += dy;
          if (listEl.scrollTop !== prevTop) {
            const nextSlot = computeValidDropSlot(ptr.y, cur.draggedIndices);
            if (nextSlot !== cur.dropSlot) {
              setDragState((prev) =>
                prev.kind === "dragging" ? { ...prev, dropSlot: nextSlot } : prev
              );
            }
          }
        }
        rafId = window.requestAnimationFrame(stepScroll);
      }
    };

    const onMove = (e: PointerEvent) => {
      const cur = dragStateRef.current;
      if (cur.kind === "idle" || e.pointerId !== cur.pointerId) return;
      lastPointerRef.current = { x: e.clientX, y: e.clientY };

      if (cur.kind === "pending") {
        if (Math.hypot(e.clientX - cur.startX, e.clientY - cur.startY) < DRAG_THRESHOLD_PX) {
          return;
        }
        const currentSel = selectionRef.current;
        let draggedIndices: number[];
        if (currentSel.includes(cur.rowIndex)) {
          draggedIndices = currentSel;
        } else {
          onSelectRowRef.current(cur.rowIndex);
          draggedIndices = [cur.rowIndex];
        }
        const dropSlot = computeValidDropSlot(e.clientY, draggedIndices);
        setDragState({
          kind: "dragging",
          pointerId: cur.pointerId,
          draggedIndices,
          dropSlot,
          clientX: e.clientX,
          clientY: e.clientY,
        });
        rafId = window.requestAnimationFrame(stepScroll);
        return;
      }

      const dropSlot = computeValidDropSlot(e.clientY, cur.draggedIndices);
      setDragState({
        ...cur,
        dropSlot,
        clientX: e.clientX,
        clientY: e.clientY,
      });
    };

    const onUp = (e: PointerEvent) => {
      const cur = dragStateRef.current;
      if (cur.kind === "idle" || e.pointerId !== cur.pointerId) return;
      lastPointerRef.current = null;
      setDragState({ kind: "idle" });

      if (cur.kind === "pending") {
        onSelectRowRef.current(cur.rowIndex, {
          ctrlKey: cur.ctrlKey,
          shiftKey: cur.shiftKey,
        });
        return;
      }

      if (cur.dropSlot !== null) {
        const edit = moveRowsToSlot(itemsRef.current, cur.draggedIndices, cur.dropSlot);
        if (edit) {
          void commitMultiRowsRef.current(edit);
        }
      }
    };

    const onCancel = () => {
      lastPointerRef.current = null;
      setDragState({ kind: "idle" });
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && dragStateRef.current.kind === "dragging") {
        e.preventDefault();
        e.stopPropagation();
        onCancel();
      }
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
    window.addEventListener("blur", onCancel);
    window.addEventListener("keydown", onKeyDown, true);
    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      window.removeEventListener("blur", onCancel);
      window.removeEventListener("keydown", onKeyDown, true);
    };
  }, [isDragActive]);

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
    pendingEditRef.current = { pageIndex, items: copy, selectedRow: idx, selectedIndices: [idx] };
    onItemsChange(copy, false, idx, [idx]);
    if (typingTimerRef.current !== null) {
      window.clearTimeout(typingTimerRef.current);
    }
    typingTimerRef.current = window.setTimeout(async () => {
      typingTimerRef.current = null;
      const pending = pendingEditRef.current;
      pendingEditRef.current = null;
      if (pending && pending.pageIndex === pageIndex) {
        onEditSyncChange("saving");
        await onItemsChange(pending.items, true, pending.selectedRow, pending.selectedIndices);
        onEditSyncChange("dirty");
      }
    }, 450);
  };

  const handleCellKeyDown = (
    e: React.KeyboardEvent<HTMLTextAreaElement>,
    idx: number,
    field: "text" | "vi_text"
  ) => {
    if (e.key === "ArrowUp" && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      if (idx > 0) onSelectRow(idx - 1);
      return;
    }
    if (e.key === "ArrowDown" && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      if (idx < items.length - 1) onSelectRow(idx + 1);
      return;
    }
    if (e.key === "ArrowUp" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      if (!isBusy) handleMove(-1);
      return;
    }
    if (e.key === "ArrowDown" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      if (!isBusy) handleMove(1);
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
    if (
      e.key === "Backspace" &&
      !e.ctrlKey &&
      !e.metaKey &&
      e.currentTarget.selectionStart === 0 &&
      e.currentTarget.selectionEnd === 0 &&
      idx > 0
    ) {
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
  const dragging = dragState.kind === "dragging";
  const draggedSet = new Set(dragging ? dragState.draggedIndices : []);
  const activeDropSlot = dragging ? dragState.dropSlot : null;

  return (
    <div className={`flex-1 min-h-0 flex flex-col ${dragging ? "select-none" : ""}`}>
      <EditToolbar
        itemCount={items.length}
        selectedRowIndex={selectedRowIndex}
        selectedRowIndices={activeSelection}
        canUndo={canUndo}
        canRedo={canRedo}
        isBusy={isBusy}
        canReocr={canReocr}
        hasAnyTranslation={hasAnyTranslation}
        translationEnabled={translationEnabled}
        sourceLanguage={sourceLanguage}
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
        onClearMultiSelect={onClearMultiSelect}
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
      <div
        ref={listRef}
        className="flex-1 min-h-0 overflow-y-auto divide-y relative"
        style={{ borderColor: "var(--border)" }}
      >
        {items.length === 0 ? (
          <div className="py-16 text-center text-xs" style={{ color: "var(--text-muted)" }}>
            Chưa có dòng thoại nào. Bấm + để thêm hoặc Khoanh vùng Re-OCR.
          </div>
        ) : (
          items.map((item, idx) => {
            const isSelected = selectedSet.has(idx);
            const isPrimary = idx === selectedRowIndex;
            const isDragged = draggedSet.has(idx);
            const showRubyHere = sourceLanguage === "jp" && rubyVisible && editingJpRow !== idx;
            const showTopBar = activeDropSlot === idx;
            const showBottomBar = idx === items.length - 1 && activeDropSlot === items.length;

            const renderJpCell = (extraClass: string) =>
              showRubyHere ? (
                <div
                  onClick={(e) => {
                    e.stopPropagation();
                    setFocusField("text");
                    onSelectRow(idx, {
                      ctrlKey: e.ctrlKey || e.metaKey,
                      shiftKey: e.shiftKey,
                    });
                    if (!e.ctrlKey && !e.metaKey && !e.shiftKey) {
                      setEditingJpRow(idx);
                    }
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
                    if (activeSelection.length > 1 || !isPrimary) onSelectRow(idx);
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
                ref={(el) => {
                  rowRefs.current[idx] = el;
                }}
                onClick={(e) =>
                  onSelectRow(idx, {
                    ctrlKey: e.ctrlKey || e.metaKey,
                    shiftKey: e.shiftKey,
                  })
                }
                className={`relative px-2 py-1 flex items-start gap-2 transition-colors ${
                  effectiveView === "split3" ? "grid grid-cols-[36px_1fr_1fr]" : ""
                } ${isDragged ? "opacity-40 border border-dashed" : ""}`}
                style={{
                  background: isSelected ? "var(--row-selected)" : "transparent",
                  borderColor: isDragged ? "var(--accent)" : "var(--border)",
                  boxShadow: isPrimary
                    ? "inset 3px 0 0 var(--accent)"
                    : isSelected
                      ? "inset 2px 0 0 var(--accent)"
                      : undefined,
                }}
              >
                {showTopBar && (
                  <div
                    className="pointer-events-none absolute -top-[1.5px] left-1 right-1 h-[2.5px] z-20 rounded-full"
                    style={{ background: "var(--accent)" }}
                  >
                    <div
                      className="absolute -left-0.5 -top-[3px] w-2 h-2 rounded-full"
                      style={{ background: "var(--accent)" }}
                    />
                  </div>
                )}

                <div
                  onClick={(e) => e.stopPropagation()}
                  onPointerDown={(e) => {
                    if (e.button !== 0 || isBusy) return;
                    e.stopPropagation();
                    e.preventDefault();
                    lastPointerRef.current = { x: e.clientX, y: e.clientY };
                    setDragState({
                      kind: "pending",
                      pointerId: e.pointerId,
                      rowIndex: idx,
                      startX: e.clientX,
                      startY: e.clientY,
                      ctrlKey: e.ctrlKey || e.metaKey,
                      shiftKey: e.shiftKey,
                    });
                  }}
                  className={`w-8 shrink-0 text-center text-xs font-semibold py-0.5 rounded select-none transition-colors ${
                    isBusy ? "cursor-not-allowed opacity-60" : dragging ? "cursor-grabbing" : "cursor-grab"
                  }`}
                  style={{
                    background:
                      isSelected && activeSelection.length > 1 ? "var(--accent)" : "transparent",
                    color:
                      isSelected && activeSelection.length > 1
                        ? "var(--on-accent)"
                        : isSelected
                          ? "var(--accent)"
                          : "var(--text-muted)",
                  }}
                  title="Kéo để sắp xếp • Ctrl+Click chọn nhiều • Shift+Click chọn dải"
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
                        if (activeSelection.length > 1 || !isPrimary) onSelectRow(idx);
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
                        if (activeSelection.length > 1 || !isPrimary) onSelectRow(idx);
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
                      if (activeSelection.length > 1 || !isPrimary) onSelectRow(idx);
                    }}
                    onChange={(e) => handleTextChange(idx, "vi_text", e.target.value)}
                    onKeyDown={(e) => handleCellKeyDown(e, idx, "vi_text")}
                    className="flex-1 min-w-0 bg-transparent outline-none selectable py-0.5 px-1.5 rounded"
                  />
                ) : (
                  renderJpCell("flex-1 min-w-0 py-0.5 px-1.5")
                )}

                {showBottomBar && (
                  <div
                    className="pointer-events-none absolute -bottom-[1.5px] left-1 right-1 h-[2.5px] z-20 rounded-full"
                    style={{ background: "var(--accent)" }}
                  >
                    <div
                      className="absolute -left-0.5 -top-[3px] w-2 h-2 rounded-full"
                      style={{ background: "var(--accent)" }}
                    />
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Floating Drag Preview Pill */}
      {dragging && (
        <div
          className="fixed top-0 left-0 z-50 pointer-events-none px-2.5 py-1.5 rounded-lg border shadow-lg text-xs flex items-center gap-2 max-w-[280px]"
          style={{
            transform: `translate3d(${dragState.clientX + 14}px, ${dragState.clientY + 14}px, 0)`,
            background: "var(--bg-panel)",
            borderColor: "var(--accent)",
            color: "var(--text-main)",
          }}
        >
          {dragState.draggedIndices.length === 1 ? (
            (() => {
              const rowIdx = dragState.draggedIndices[0];
              const rowItem = items[rowIdx];
              const preview = (rowItem?.text || rowItem?.vi_text || "").trim();
              const shortPreview = preview.length > 24 ? `${preview.slice(0, 24)}…` : preview;
              return (
                <>
                  <span className="font-semibold shrink-0" style={{ color: "var(--accent)" }}>
                    Di chuyển dòng thoại #{rowItem?.id ?? rowIdx + 1}
                  </span>
                  {shortPreview && (
                    <span className="truncate" style={{ color: "var(--text-muted)" }}>
                      {shortPreview}
                    </span>
                  )}
                </>
              );
            })()
          ) : (
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="font-semibold" style={{ color: "var(--accent)" }}>
                Di chuyển {dragState.draggedIndices.length} dòng thoại
              </span>
              <span className="flex items-center gap-1">
                {dragState.draggedIndices.slice(0, 4).map((idx) => (
                  <span
                    key={idx}
                    className="px-1 py-0.2 rounded text-[10px] font-semibold"
                    style={{ background: "var(--row-selected)", color: "var(--accent)" }}
                  >
                    #{items[idx]?.id ?? idx + 1}
                  </span>
                ))}
                {dragState.draggedIndices.length > 4 && (
                  <span className="text-[10px]" style={{ color: "var(--text-muted)" }}>
                    +{dragState.draggedIndices.length - 4}
                  </span>
                )}
              </span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
