import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, Plus, RefreshCw, Undo2, X } from "lucide-react";
import type {
  SourceLanguage,
  TargetLanguage,
  TranslationViewMode,
} from "../../api/types";
import type { EditSession } from "../../hooks/useEditSession";
import { useI18n } from "../../lib/i18n";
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
import { useConfirmOpen } from "../layout/ConfirmDialog";
import { AutoGrowTextarea } from "./AutoGrowTextarea";
import { EditToolbar } from "./EditToolbar";

interface Props {
  pageIndex: number;
  session: EditSession;
  shortcutsDisabled?: boolean;
  isBusy: boolean;
  isReocring?: boolean;
  canReocr?: boolean;
  hasAnyTranslation: boolean;
  translationEnabled?: boolean;
  sourceLanguage?: SourceLanguage;
  targetLanguage?: TargetLanguage;
  fontPx: number;
  viewMode: TranslationViewMode;
  onOpenTranslateModal: () => void;
  isTranslating?: boolean;
  statusText?: string;
  onCancelTranslate?: () => void;
  onCancelReocr?: () => void;
  onChangeFontPx: (px: number) => void;
  onChangeViewMode: (mode: TranslationViewMode) => void;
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

export function resolveAutoFocusTarget(params: {
  hasAnyTranslation: boolean;
  viewMode: TranslationViewMode;
  showViInToggle: boolean;
  sourceLanguage: SourceLanguage;
  rubyVisible: boolean;
}): { field: "text" | "vi_text"; target: "textarea" | "ruby" } {
  const effView: TranslationViewMode = params.hasAnyTranslation ? params.viewMode : "toggle";
  const field: "text" | "vi_text" =
    effView === "toggle"
      ? params.showViInToggle
        ? "vi_text"
        : "text"
      : params.hasAnyTranslation
        ? "vi_text"
        : "text";
  const target: "textarea" | "ruby" =
    field === "text" && params.sourceLanguage === "jp" && params.rubyVisible
      ? "ruby"
      : "textarea";
  return { field, target };
}

function isEditableElement(node: unknown): boolean {
  if (!node || typeof node !== "object") return false;
  const tag = (node as { tagName?: unknown }).tagName;
  if (typeof tag === "string") {
    const upper = tag.toUpperCase();
    return upper === "TEXTAREA" || upper === "INPUT" || upper === "SELECT";
  }
  return false;
}

export function shouldIgnoreWindowRowShortcut(
  event: { defaultPrevented: boolean; target: EventTarget | null },
  activeElement: Element | null,
): boolean {
  if (event.defaultPrevented) return true;
  return isEditableElement(event.target) || isEditableElement(activeElement);
}

const DRAG_THRESHOLD_PX = 4;
const AUTO_SCROLL_EDGE_PX = 44;
const AUTO_SCROLL_MAX_STEP = 10;

export function EditPanel({
  pageIndex,
  session,
  shortcutsDisabled = false,
  isBusy,
  isReocring = false,
  canReocr = true,
  hasAnyTranslation,
  translationEnabled = true,
  sourceLanguage = "jp",
  targetLanguage = "vi",
  fontPx,
  viewMode,
  onOpenTranslateModal,
  isTranslating = false,
  statusText = "",
  onCancelTranslate,
  onCancelReocr,
  onChangeFontPx,
  onChangeViewMode,
  onOpenExportSettings,
}: Props) {
  const {
    editPage,
    selectedRowIndex,
    selectedRowIndices,
    showViInToggle,
    rubyVisible,
    lastError,
    pageLoadError,
    pageLoadToken,
    clearError,
    retryLoadPage,
    selectRow: onSelectRow,
    scheduleTypingCommit,
    commitItems: onItemsChange,
    undo,
    reocrPage,
  } = session;
  const { t } = useI18n();
  const items = editPage?.items ?? [];
  const confirmOpen = useConfirmOpen();
  const canUndo = editPage?.can_undo ?? false;
  const canRedo = editPage?.can_redo ?? false;

  const [dragState, setDragState] = useState<DragState>({ kind: "idle" });
  const [focusField, setFocusField] = useState<"text" | "vi_text">("text");
  const [editingJpRow, setEditingJpRow] = useState<number | null>(null);
  const [toast, setToast] = useState<{ message: string; canUndo: boolean } | null>(null);
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingFocusRef = useRef<{ row: number; field: "text" | "vi_text" } | null>(null);
  const lastAutoFocusedTokenRef = useRef(0);

  const cellRefs = useRef<Record<string, HTMLTextAreaElement | null>>({});
  const rubyCellRefs = useRef<Record<number, HTMLDivElement | null>>({});
  const listRef = useRef<HTMLDivElement>(null);
  const rowRefs = useRef<Record<number, HTMLDivElement | null>>({});

  const srcLabel = sourceLanguage === "auto" ? t("edit.srcLabel") : sourceLanguage.toUpperCase();
  const tgtLabel = targetLanguage.toUpperCase();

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

  const showToast = useCallback((message: string, withUndo = true) => {
    if (toastTimerRef.current !== null) {
      clearTimeout(toastTimerRef.current);
    }
    setToast({ message, canUndo: withUndo });
    toastTimerRef.current = setTimeout(() => {
      toastTimerRef.current = null;
      setToast(null);
    }, 3500);
  }, []);

  useEffect(() => {
    return () => {
      if (toastTimerRef.current !== null) {
        clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    setDragState({ kind: "idle" });
    if (toastTimerRef.current !== null) {
      clearTimeout(toastTimerRef.current);
      toastTimerRef.current = null;
    }
    setToast(null);
  }, [pageIndex]);

  useEffect(() => {
    if (pageLoadToken === 0 || lastAutoFocusedTokenRef.current === pageLoadToken) return;
    if (!editPage || editPage.index !== pageIndex || items.length === 0) return;
    if (shortcutsDisabled || confirmOpen || isBusy) {
      lastAutoFocusedTokenRef.current = pageLoadToken;
      return;
    }

    const { field: targetField, target: focusKind } = resolveAutoFocusTarget({
      hasAnyTranslation,
      viewMode,
      showViInToggle,
      sourceLanguage,
      rubyVisible,
    });
    setFocusField(targetField);

    const raf = window.requestAnimationFrame(() => {
      lastAutoFocusedTokenRef.current = pageLoadToken;
      if (focusKind === "ruby") {
        rubyCellRefs.current[0]?.focus();
        return;
      }
      const el = cellRefs.current[`0-${targetField}`];
      if (el) {
        el.focus();
        el.setSelectionRange(0, 0);
      }
    });
    return () => window.cancelAnimationFrame(raf);
  }, [
    pageLoadToken,
    shortcutsDisabled,
    confirmOpen,
    isBusy,
    editPage,
    pageIndex,
    items.length,
    hasAnyTranslation,
    viewMode,
    showViInToggle,
    sourceLanguage,
    rubyVisible,
  ]);

  useEffect(() => {
    setEditingJpRow(null);
  }, [pageIndex, rubyVisible]);

  useEffect(() => {
    const intent = pendingFocusRef.current;
    if (!intent || dragState.kind !== "idle") return;
    pendingFocusRef.current = null;
    const effView: TranslationViewMode = hasAnyTranslation ? viewMode : "toggle";
    const resolvedField: "text" | "vi_text" =
      effView === "toggle" ? (showViInToggle ? "vi_text" : "text") : intent.field;
    if (
      resolvedField === "text" &&
      sourceLanguage === "jp" &&
      rubyVisible &&
      editingJpRow !== intent.row
    ) {
      rubyCellRefs.current[intent.row]?.focus();
      return;
    }
    cellRefs.current[`${intent.row}-${resolvedField}`]?.focus();
  }, [selectedRowIndex, editingJpRow, dragState.kind, hasAnyTranslation, viewMode, showViInToggle, sourceLanguage, rubyVisible]);

  const commitRows = async (edit: RowEdit | null): Promise<boolean> => {
    if (!edit) return false;
    const nextSel = edit.items.length > 0 ? [edit.selected] : [];
    const nextPrimary = edit.items.length > 0 ? edit.selected : -1;
    return onItemsChange(edit.items, nextPrimary, nextSel);
  };

  const commitMultiRows = async (edit: MultiRowEdit | null): Promise<boolean> => {
    if (!edit) return false;
    return onItemsChange(edit.items, edit.primaryIndex, edit.selectedIndices);
  };
  const commitMultiRowsRef = useRef(commitMultiRows);
  commitMultiRowsRef.current = commitMultiRows;

  const handleMove = (delta: -1 | 1) => {
    if (!activeSelection.length) return;
    const edit = stepMoveRows(items, activeSelection, delta, selectedRowIndex);
    if (edit) {
      pendingFocusRef.current = { row: edit.primaryIndex, field: focusField };
      if (rubyVisible && editingJpRow !== null) {
        setEditingJpRow(edit.primaryIndex);
      }
    }
    void commitMultiRows(edit);
  };

  const handleAddRow = () => {
    const edit = insertRowAfter(items, selectedRowIndex);
    if (edit) {
      pendingFocusRef.current = { row: edit.selected, field: focusField };
    }
    void commitRows(edit);
  };

  const handleDeleteRow = () => {
    if (!activeSelection.length) return;
    const count = activeSelection.length;
    const edit = deleteRows(items, activeSelection);
    if (edit && edit.primaryIndex >= 0) {
      pendingFocusRef.current = { row: edit.primaryIndex, field: focusField };
    }
    void commitMultiRows(edit).then((ok) => {
      if (ok) {
        showToast(t("edit.toast.deleted", { count }), true);
      }
    });
  };

  const actionStateRef = useRef({ handleMove, handleDeleteRow, isBusy });
  actionStateRef.current = { handleMove, handleDeleteRow, isBusy };

  useEffect(() => {
    if (shortcutsDisabled || confirmOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (shouldIgnoreWindowRowShortcut(e, document.activeElement)) {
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
  }, [shortcutsDisabled, confirmOpen]);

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
    scheduleTypingCommit(pageIndex, copy, idx);
  };

  const handleCellKeyDown = (
    e: React.KeyboardEvent<HTMLTextAreaElement>,
    idx: number,
    field: "text" | "vi_text"
  ) => {
    if (e.nativeEvent.isComposing || e.key === "Process" || e.keyCode === 229) return;
    if (e.key === "ArrowUp" && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) {
      if (idx > 0) {
        e.preventDefault();
        pendingFocusRef.current = { row: idx - 1, field };
        onSelectRow(idx - 1);
      }
      return;
    }
    if (e.key === "ArrowDown" && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) {
      if (idx < items.length - 1) {
        e.preventDefault();
        pendingFocusRef.current = { row: idx + 1, field };
        onSelectRow(idx + 1);
      }
      return;
    }
    if (e.key === "ArrowUp" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      e.stopPropagation();
      if (!isBusy) handleMove(-1);
      return;
    }
    if (e.key === "ArrowDown" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      e.stopPropagation();
      if (!isBusy) handleMove(1);
      return;
    }
    if (e.key === "Enter" && e.shiftKey) {
      e.preventDefault();
      return;
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!isBusy) {
        const edit = splitRow(items, idx, field, e.currentTarget.selectionStart ?? 0);
        if (edit) pendingFocusRef.current = { row: edit.selected, field };
        void commitRows(edit).then((ok) => {
          if (ok) showToast(t("edit.toast.split"), true);
        });
      }
      return;
    }
    if ((e.ctrlKey || e.metaKey) && (e.key === "Delete" || e.key === "Backspace")) {
      e.preventDefault();
      e.stopPropagation();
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
      if (!isBusy) {
        const edit = mergeWithPrevious(items, idx);
        if (edit) pendingFocusRef.current = { row: edit.selected, field };
        void commitRows(edit).then((ok) => {
          if (ok) showToast(t("edit.toast.merged"), true);
        });
      }
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "t") {
      e.preventDefault();
      session.toggleLanguage();
    }
  };

  const effectiveView: TranslationViewMode = hasAnyTranslation ? viewMode : "toggle";
  const dragging = dragState.kind === "dragging";
  const draggedSet = new Set(dragging ? dragState.draggedIndices : []);
  const activeDropSlot = dragging ? dragState.dropSlot : null;

  const pillX =
    dragging && typeof window !== "undefined"
      ? Math.min(dragState.clientX + 14, Math.max(8, window.innerWidth - 296))
      : dragging
        ? dragState.clientX + 14
        : 0;
  const pillY =
    dragging && typeof window !== "undefined"
      ? Math.min(dragState.clientY + 14, Math.max(8, window.innerHeight - 56))
      : dragging
        ? dragState.clientY + 14
        : 0;

  return (
    <div className={`relative flex-1 min-h-0 flex flex-col ${dragging ? "select-none" : ""}`}>
      <EditToolbar
        session={session}
        itemCount={items.length}
        selectedRowIndices={activeSelection}
        canUndo={canUndo}
        canRedo={canRedo}
        isBusy={isBusy}
        isReocring={isReocring}
        canReocr={canReocr}
        hasAnyTranslation={hasAnyTranslation}
        translationEnabled={translationEnabled}
        sourceLanguage={sourceLanguage}
        targetLanguage={targetLanguage}
        fontPx={fontPx}
        viewMode={viewMode}
        isTranslating={isTranslating}
        onMove={handleMove}
        onAddRow={handleAddRow}
        onDeleteRow={handleDeleteRow}
        onOpenTranslateModal={onOpenTranslateModal}
        onCancelTranslate={onCancelTranslate}
        onCancelReocr={onCancelReocr}
        onChangeFontPx={onChangeFontPx}
        onChangeViewMode={onChangeViewMode}
        onOpenExportSettings={onOpenExportSettings}
      />

      {(isTranslating || isReocring) && (
        <div
          role="status"
          aria-live="polite"
          className="px-3 py-2 border-b flex items-center justify-between gap-2 text-xs shrink-0"
          style={{ borderColor: "var(--accent)", background: "var(--row-selected)", color: "var(--text-main)" }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <RefreshCw className="w-3.5 h-3.5 animate-spin shrink-0" style={{ color: "var(--accent)" }} />
            <span className="truncate">
              {statusText || (isTranslating ? t("edit.statusTranslating") : t("edit.statusReocring"))}
            </span>
          </div>
          {(isTranslating ? onCancelTranslate : onCancelReocr) && (
            <button
              type="button"
              onClick={isTranslating ? onCancelTranslate : onCancelReocr}
              className="px-2.5 py-1 rounded-lg border text-xs font-semibold cursor-pointer flex items-center gap-1 shrink-0 transition-colors"
              style={{ borderColor: "var(--danger)", color: "var(--danger)", background: "var(--bg-input)" }}
            >
              <X className="w-3.5 h-3.5" /> {t("edit.cancelJob")}
            </button>
          )}
        </div>
      )}

      {lastError && (
        <div
          role="alert"
          aria-live="assertive"
          className="px-3 py-2 border-b flex items-center justify-between gap-2 text-xs shrink-0"
          style={{ borderColor: "var(--danger)", background: "var(--bg-panel)", color: "var(--danger)" }}
        >
          <div className="flex items-start gap-2 min-w-0">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span className="break-words whitespace-pre-wrap">{lastError}</span>
          </div>
          <button
            type="button"
            onClick={clearError}
            aria-label={t("edit.dismiss")}
            className="obyg-btn p-1 rounded-lg cursor-pointer shrink-0"
            style={{ color: "var(--danger)" }}
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Body: Sticky Header + Editable Rows */}
      <div
        ref={listRef}
        className="flex-1 min-h-0 overflow-y-auto relative"
        style={{ background: "var(--bg-panel)" }}
      >
        {pageLoadError ? (
          <div className="py-16 px-6 flex flex-col items-center justify-center gap-3 text-center">
            <AlertCircle className="w-7 h-7" style={{ color: "var(--danger)" }} />
            <div className="space-y-1 max-w-sm">
              <div className="text-sm font-semibold" style={{ color: "var(--text-main)" }}>
                {t("edit.loadErrorTitle")}
              </div>
              <div className="text-xs" style={{ color: "var(--text-muted)" }}>
                {pageLoadError}
              </div>
            </div>
            <button
              type="button"
              onClick={() => void retryLoadPage()}
              className="px-3.5 py-2 rounded-lg text-xs font-semibold cursor-pointer flex items-center gap-1.5"
              style={{ background: "var(--accent)", color: "var(--on-accent)" }}
            >
              <RefreshCw className="w-3.5 h-3.5" /> {t("edit.retry")}
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="py-16 px-6 flex flex-col items-center justify-center gap-4 text-center">
            <p className="text-sm" style={{ color: "var(--text-muted)" }}>
              {t("edit.emptyPage")}
            </p>
            <div className="flex items-center gap-2 flex-wrap justify-center">
              <button
                type="button"
                disabled={isBusy}
                onClick={handleAddRow}
                className="px-3.5 py-2 rounded-lg text-xs font-semibold cursor-pointer flex items-center gap-1.5 disabled:opacity-40"
                style={{ background: "var(--accent)", color: "var(--on-accent)" }}
              >
                <Plus className="w-3.5 h-3.5" /> {t("edit.addRow")}
              </button>
              {canReocr && (
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => void reocrPage()}
                  className="obyg-btn px-3.5 py-2 rounded-lg border text-xs font-medium cursor-pointer flex items-center gap-1.5 disabled:opacity-40"
                  style={{ borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-main)" }}
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${isReocring ? "animate-spin" : ""}`} />
                  {t("edit.reocr")}
                </button>
              )}
            </div>
          </div>
        ) : (
          <>
            {/* Sticky Column Header */}
            <div
              className={
                effectiveView === "split3"
                  ? "sticky top-0 z-10 px-2.5 py-1.5 border-b grid grid-cols-[44px_1fr_1fr] gap-2 text-xs font-medium"
                  : "sticky top-0 z-10 px-2.5 py-1.5 border-b flex items-center gap-2 text-xs font-medium"
              }
              style={{
                background: "var(--bg-input)",
                borderColor: "var(--border)",
                color: "var(--text-muted)",
              }}
            >
              <div className="w-11 shrink-0 text-center">{t("edit.col.no")}</div>
              {effectiveView === "split3" ? (
                <>
                  <div className="px-1.5">{t("edit.col.source", { src: srcLabel })}</div>
                  <div className="px-1.5">{t("edit.col.target", { tgt: tgtLabel })}</div>
                </>
              ) : effectiveView === "interleaved" ? (
                <div className="flex-1 px-1.5">
                  {t("edit.col.interleaved", { src: srcLabel, tgt: tgtLabel })}
                </div>
              ) : (
                <div className="flex-1 px-1.5">
                  {showViInToggle
                    ? t("edit.col.target", { tgt: tgtLabel })
                    : t("edit.col.source", { src: srcLabel })}
                </div>
              )}
            </div>

            <div>
              {items.map((item, idx) => {
                const isSelected = selectedSet.has(idx);
                const isPrimary = idx === selectedRowIndex;
                const isDragged = draggedSet.has(idx);
                const showRubyHere = sourceLanguage === "jp" && rubyVisible && editingJpRow !== idx;
                const showTopBar = activeDropSlot === idx;
                const showBottomBar = idx === items.length - 1 && activeDropSlot === items.length;
                const missingBox = !item.box_2d;
                const missingTrans = hasAnyTranslation && !item.vi_text?.trim();
                const rowKey = `${pageIndex}-${idx}`;

                const renderJpCell = (extraClass: string, mutedText = false) =>
                  showRubyHere ? (
                    <div
                      ref={(el) => {
                        rubyCellRefs.current[idx] = el;
                      }}
                      tabIndex={0}
                      role="button"
                      aria-label={t("edit.rowAria", {
                        id: item.id,
                        field: t("edit.col.source", { src: srcLabel }),
                      })}
                      onClick={(e) => {
                        e.stopPropagation();
                        setFocusField("text");
                        onSelectRow(idx, {
                          ctrlKey: e.ctrlKey || e.metaKey,
                          shiftKey: e.shiftKey,
                        });
                        if (!e.ctrlKey && !e.metaKey && !e.shiftKey) {
                          pendingFocusRef.current = { row: idx, field: "text" };
                          setEditingJpRow(idx);
                        }
                      }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setFocusField("text");
                          pendingFocusRef.current = { row: idx, field: "text" };
                          setEditingJpRow(idx);
                        } else if (
                          e.key === "ArrowUp" &&
                          !e.ctrlKey &&
                          !e.metaKey &&
                          !e.shiftKey &&
                          !e.altKey &&
                          idx > 0
                        ) {
                          e.preventDefault();
                          pendingFocusRef.current = { row: idx - 1, field: "text" };
                          onSelectRow(idx - 1);
                        } else if (
                          e.key === "ArrowDown" &&
                          !e.ctrlKey &&
                          !e.metaKey &&
                          !e.shiftKey &&
                          !e.altKey &&
                          idx < items.length - 1
                        ) {
                          e.preventDefault();
                          pendingFocusRef.current = { row: idx + 1, field: "text" };
                          onSelectRow(idx + 1);
                        } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "t") {
                          e.preventDefault();
                          session.toggleLanguage();
                        }
                      }}
                      className={`cursor-text break-words rounded-lg selectable ${extraClass}`}
                      style={{
                        fontSize: `${fontPx}px`,
                        lineHeight: 1.55,
                        ...(mutedText ? { color: "var(--text-muted)" } : {}),
                      }}
                      title={t("edit.rubyClickTitle")}
                    >
                      {item.ruby_text || item.text ? (
                        renderRubySegments(item.ruby_text || item.text || "")
                      ) : (
                        <span style={{ color: "var(--text-muted)" }}>{t("edit.srcPlaceholder")}</span>
                      )}
                    </div>
                  ) : (
                    <div className="flex flex-col gap-0.5 min-w-0 flex-1">
                      <AutoGrowTextarea
                        inputRef={(el) => {
                          cellRefs.current[`${idx}-text`] = el;
                        }}
                        fontPx={fontPx}
                        viewMode={effectiveView}
                        value={item.text}
                        aria-label={t("edit.rowAria", {
                          id: item.id,
                          field: t("edit.col.source", { src: srcLabel }),
                        })}
                        placeholder={t("edit.srcPlaceholder")}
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
                        className={`bg-transparent selectable rounded-lg ${extraClass}`}
                        style={mutedText ? { color: "var(--text-muted)" } : undefined}
                      />
                      {editingJpRow === idx && item.ruby_text && (
                        <span className="px-1.5 text-xs" style={{ color: "var(--warning)" }}>
                          {t("edit.rubyEditWarning")}
                        </span>
                      )}
                    </div>
                  );

                return (
                  <div
                    key={rowKey}
                    ref={(el) => {
                      rowRefs.current[idx] = el;
                    }}
                    onClick={(e) =>
                      onSelectRow(idx, {
                        ctrlKey: e.ctrlKey || e.metaKey,
                        shiftKey: e.shiftKey,
                      })
                    }
                    data-selected={isSelected ? "true" : undefined}
                    className={`obyg-row relative px-2.5 py-1.5 gap-2 border-b transition-colors ${
                      effectiveView === "split3" ? "grid grid-cols-[44px_1fr_1fr] items-start" : "flex items-start"
                    } ${isDragged ? "opacity-40 border border-dashed rounded-lg" : ""}`}
                    style={{
                      background: isSelected ? "var(--row-selected)" : undefined,
                      borderColor: isDragged ? "var(--accent)" : "var(--border)",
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
                      role="button"
                      tabIndex={0}
                      aria-label={t("edit.rowSelectAria", { id: item.id })}
                      aria-pressed={isSelected}
                      onClick={(e) => e.stopPropagation()}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          onSelectRow(idx, { ctrlKey: e.ctrlKey || e.metaKey, shiftKey: e.shiftKey });
                        } else if ((e.ctrlKey || e.metaKey) && e.key === "ArrowUp" && !isBusy) {
                          e.preventDefault();
                          e.stopPropagation();
                          handleMove(-1);
                        } else if ((e.ctrlKey || e.metaKey) && e.key === "ArrowDown" && !isBusy) {
                          e.preventDefault();
                          e.stopPropagation();
                          handleMove(1);
                        }
                      }}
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
                      className={`w-11 shrink-0 text-center text-xs font-semibold py-0.5 rounded-lg border select-none transition-colors tabular-nums flex flex-col items-center gap-0.5 ${
                        isBusy ? "cursor-not-allowed opacity-60" : dragging ? "cursor-grabbing" : "cursor-grab"
                      }`}
                      style={{
                        borderColor: isPrimary ? "var(--accent)" : isSelected ? "var(--border)" : "transparent",
                        background:
                          isSelected && activeSelection.length > 1
                            ? "var(--accent)"
                            : isPrimary
                              ? "var(--bg-panel)"
                              : "transparent",
                        color:
                          isSelected && activeSelection.length > 1
                            ? "var(--on-accent)"
                            : isSelected
                              ? "var(--accent)"
                              : "var(--text-muted)",
                      }}
                      title={t("edit.rowSelectTitle")}
                    >
                      <span>{item.id}</span>
                      {(missingBox || missingTrans) && (
                        <span className="flex items-center gap-1">
                          {missingBox && (
                            <span
                              role="img"
                              aria-label={t("edit.noBoxTitle")}
                              className="w-1.5 h-1.5 rounded-full"
                              style={{ background: "var(--warning)" }}
                              title={t("edit.noBoxTitle")}
                            />
                          )}
                          {missingTrans && (
                            <span
                              role="img"
                              aria-label={t("edit.missingTransTitle")}
                              className="w-1.5 h-1.5 rounded-full border"
                              style={{ borderColor: "var(--text-muted)" }}
                              title={t("edit.missingTransTitle")}
                            />
                          )}
                        </span>
                      )}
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
                          aria-label={t("edit.rowAria", {
                            id: item.id,
                            field: t("edit.col.target", { tgt: tgtLabel }),
                          })}
                          placeholder={t("edit.tgtPlaceholder")}
                          onFocus={() => {
                            setFocusField("vi_text");
                            if (activeSelection.length > 1 || !isPrimary) onSelectRow(idx);
                          }}
                          onChange={(e) => handleTextChange(idx, "vi_text", e.target.value)}
                          onKeyDown={(e) => handleCellKeyDown(e, idx, "vi_text")}
                          className="w-full bg-transparent selectable py-0.5 px-1.5 rounded-lg"
                        />
                      </>
                    ) : effectiveView === "interleaved" ? (
                      <div className="flex-1 min-w-0 flex flex-col gap-0.5">
                        {renderJpCell("w-full min-w-0 py-0.5 px-1.5", true)}
                        <AutoGrowTextarea
                          inputRef={(el) => {
                            cellRefs.current[`${idx}-vi_text`] = el;
                          }}
                          fontPx={fontPx}
                          viewMode={effectiveView}
                          value={item.vi_text || ""}
                          aria-label={t("edit.rowAria", {
                            id: item.id,
                            field: t("edit.col.target", { tgt: tgtLabel }),
                          })}
                          placeholder={t("edit.tgtPlaceholder")}
                          onFocus={() => {
                            setFocusField("vi_text");
                            if (activeSelection.length > 1 || !isPrimary) onSelectRow(idx);
                          }}
                          onChange={(e) => handleTextChange(idx, "vi_text", e.target.value)}
                          onKeyDown={(e) => handleCellKeyDown(e, idx, "vi_text")}
                          className="w-full min-w-0 bg-transparent selectable py-0.5 px-1.5 rounded-lg"
                          style={{ color: "var(--text-main)" }}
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
                        aria-label={t("edit.rowAria", {
                          id: item.id,
                          field: t("edit.col.target", { tgt: tgtLabel }),
                        })}
                        placeholder={t("edit.tgtPlaceholder")}
                        onFocus={() => {
                          setFocusField("vi_text");
                          if (activeSelection.length > 1 || !isPrimary) onSelectRow(idx);
                        }}
                        onChange={(e) => handleTextChange(idx, "vi_text", e.target.value)}
                        onKeyDown={(e) => handleCellKeyDown(e, idx, "vi_text")}
                        className="flex-1 min-w-0 bg-transparent selectable py-0.5 px-1.5 rounded-lg"
                      />
                    ) : (
                      renderJpCell("w-full min-w-0 py-0.5 px-1.5")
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
              })}
            </div>
          </>
        )}
      </div>

      {/* Subtle shortcut footer */}
      <div
        className="px-3 py-1.5 border-t flex items-center justify-between gap-2 text-xs shrink-0"
        style={{ borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-muted)" }}
      >
        <span
          className="truncate"
          title={hasAnyTranslation && effectiveView === "toggle" ? t("edit.shortcutHintToggle") : t("edit.shortcutHint")}
        >
          {hasAnyTranslation && effectiveView === "toggle" ? t("edit.shortcutHintToggle") : t("edit.shortcutHint")}
        </span>
        <span className="shrink-0 tabular-nums">{items.length}</span>
      </div>

      {/* Transient Undoable Toast */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="absolute bottom-10 right-3 z-30 px-3 py-2 rounded-xl border shadow-lg flex items-center gap-2.5 text-xs"
          style={{
            background: "var(--bg-panel)",
            borderColor: "var(--border)",
            color: "var(--text-main)",
          }}
        >
          <span>{toast.message}</span>
          {toast.canUndo && (
            <button
              type="button"
              disabled={isBusy || !canUndo}
              onClick={() => {
                if (toastTimerRef.current !== null) {
                  clearTimeout(toastTimerRef.current);
                  toastTimerRef.current = null;
                }
                setToast(null);
                void undo();
              }}
              className="px-2 py-0.5 rounded-lg font-semibold flex items-center gap-1 cursor-pointer disabled:opacity-40"
              style={{ background: "var(--row-selected)", color: "var(--accent)" }}
            >
              <Undo2 className="w-3 h-3" /> {t("edit.toast.undo")}
            </button>
          )}
        </div>
      )}

      {/* Floating Drag Preview Pill (clamped to viewport) */}
      {dragging && (
        <div
          className="fixed top-0 left-0 z-50 pointer-events-none px-2.5 py-1.5 rounded-lg border shadow-lg text-xs flex items-center gap-2 max-w-[280px]"
          style={{
            transform: `translate3d(${pillX}px, ${pillY}px, 0)`,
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
                  <span className="font-semibold shrink-0 tabular-nums" style={{ color: "var(--accent)" }}>
                    {t("edit.dragSingle", { id: rowItem?.id ?? rowIdx + 1 })}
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
                {t("edit.dragMulti", { count: dragState.draggedIndices.length })}
              </span>
              <span className="flex items-center gap-1">
                {dragState.draggedIndices.slice(0, 4).map((idx) => (
                  <span
                    key={idx}
                    className="px-1.5 py-0.5 rounded text-xs font-semibold tabular-nums"
                    style={{ background: "var(--row-selected)", color: "var(--accent)" }}
                  >
                    #{items[idx]?.id ?? idx + 1}
                  </span>
                ))}
                {dragState.draggedIndices.length > 4 && (
                  <span className="text-xs tabular-nums" style={{ color: "var(--text-muted)" }}>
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
