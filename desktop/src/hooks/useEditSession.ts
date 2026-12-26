import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/api";
import type {
  BilingualLineItem,
  EditPagePayload,
  EditSyncStatus,
  WorkspaceSnapshot,
} from "../api/types";
import {
  deleteRow,
  selectRowRange,
  selectSingleRow,
  toggleRowSelection,
} from "../lib/rowOps";
import { playNotificationSound } from "../lib/sound";

export interface EditSessionTransport {
  getEditPage: (idx: number) => Promise<EditPagePayload>;
  updateEditPage: (
    idx: number,
    items: BilingualLineItem[],
    recordHistory?: boolean,
    selectedRow?: number,
    cursorPos?: number,
  ) => Promise<EditPagePayload>;
  undoPage: (idx: number) => Promise<EditPagePayload>;
  redoPage: (idx: number) => Promise<EditPagePayload>;
  resetPage: (idx: number) => Promise<EditPagePayload>;
  reocrPage: (
    idx: number,
    regions?: number[][],
  ) => Promise<{ index: number; items: BilingualLineItem[] }>;
  saveDraft: () => Promise<unknown>;
  exportFinal: (dest: string) => Promise<unknown>;
  exitEditMode: () => Promise<WorkspaceSnapshot>;
  pickSaveTxt: () => Promise<string | null | undefined>;
}

const DEFAULT_TRANSPORT: EditSessionTransport = {
  getEditPage: api.getEditPage,
  updateEditPage: api.updateEditPage,
  undoPage: api.undoPage,
  redoPage: api.redoPage,
  resetPage: api.resetPage,
  reocrPage: api.reocrPage,
  saveDraft: api.saveDraft,
  exportFinal: api.exportFinal,
  exitEditMode: api.exitEditMode,
  pickSaveTxt: async () => window.pywebview?.api?.pick_save_txt?.(),
};

export interface PendingTypingEdit {
  pageIndex: number;
  items: BilingualLineItem[];
  selectedRow: number;
  selectedIndices: number[];
}

export class EditSessionController {
  pendingEdit: PendingTypingEdit | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private inflight: Promise<void> | null = null;
  private readonly debounceMs: number;

  constructor(debounceMs = 450) {
    this.debounceMs = debounceMs;
  }

  scheduleTyping(
    pending: PendingTypingEdit,
    onFire: (entry: PendingTypingEdit) => Promise<void>,
  ): void {
    this.pendingEdit = pending;
    if (this.timer !== null) {
      clearTimeout(this.timer);
    }
    this.timer = setTimeout(() => {
      this.timer = null;
      const entry = this.pendingEdit;
      this.pendingEdit = null;
      if (entry) {
        const p = Promise.resolve(onFire(entry))
          .catch(() => {})
          .finally(() => {
            if (this.inflight === p) {
              this.inflight = null;
            }
          });
        this.inflight = p;
      }
    }, this.debounceMs);
  }

  async flushTyping(
    activePageIndex: number,
    onCommit: (entry: PendingTypingEdit) => Promise<void>,
  ): Promise<void> {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    if (this.inflight) {
      await this.inflight;
    }
    const entry = this.pendingEdit;
    this.pendingEdit = null;
    if (entry && entry.pageIndex === activePageIndex) {
      await onCommit(entry);
    }
  }

  cancelTyping(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.pendingEdit = null;
  }
}

export interface EditSession {
  editPage: EditPagePayload | null;
  selectedRowIndex: number;
  selectedRowIndices: number[];
  showBoxOverlay: boolean;
  rubyVisible: boolean;
  showViInToggle: boolean;
  editSync: EditSyncStatus;
  setEditSync: (status: EditSyncStatus) => void;
  loadEditPage: (idx: number) => Promise<void>;
  goToPage: (idx: number) => Promise<void>;
  selectRow: (index: number, modifiers?: { ctrlKey?: boolean; shiftKey?: boolean }) => void;
  clearMultiSelect: () => void;
  scheduleTypingCommit: (pageIndex: number, items: BilingualLineItem[], rowIndex: number) => void;
  commitItems: (
    items: BilingualLineItem[],
    selectedRow?: number,
    selectedIndices?: number[],
  ) => Promise<void>;
  deleteRowAt: (index: number) => Promise<void>;
  undo: () => Promise<void>;
  redo: () => Promise<void>;
  resetPage: () => Promise<void>;
  reocrPage: () => Promise<void>;
  reocrRegions: (regions: number[][]) => Promise<void>;
  saveDraft: () => Promise<void>;
  exportFinal: () => Promise<boolean>;
  saveAndClose: () => Promise<void>;
  cancelEdit: () => Promise<void>;
  toggleBoxOverlay: () => void;
  toggleRuby: () => void;
  toggleLanguage: () => void;
}

interface UseEditSessionOptions {
  snapshot: WorkspaceSnapshot | null;
  setSnapshot: React.Dispatch<React.SetStateAction<WorkspaceSnapshot | null>>;
  isBusy: boolean;
  transport?: EditSessionTransport;
}

export function isStaleEditAction(
  targetPage: number,
  currentPage: number,
  seq: number,
  latestSeq: number,
): boolean {
  return currentPage !== targetPage || latestSeq !== seq;
}

export function useEditSession({
  snapshot,
  setSnapshot,
  isBusy,
  transport = DEFAULT_TRANSPORT,
}: UseEditSessionOptions): EditSession {
  const [editPage, setEditPage] = useState<EditPagePayload | null>(null);
  const [selectedRowIndex, setSelectedRowIndex] = useState(0);
  const [selectedRowIndices, setSelectedRowIndices] = useState<number[]>([0]);
  const [selectionAnchorIndex, setSelectionAnchorIndex] = useState(0);
  const [showBoxOverlay, setShowBoxOverlay] = useState(true);
  const [rubyVisible, setRubyVisible] = useState(false);
  const [showViInToggle, setShowViInToggle] = useState(false);
  const [editSync, setEditSync] = useState<EditSyncStatus>("clean");

  const controllerRef = useRef<EditSessionController | null>(null);
  if (controllerRef.current === null) {
    controllerRef.current = new EditSessionController(450);
  }

  const currentPageIdx = snapshot?.current_img_index ?? 0;
  const currentPageIdxRef = useRef(currentPageIdx);
  currentPageIdxRef.current = currentPageIdx;
  const editSeqRef = useRef(0);
  const loadSeqRef = useRef(0);

  useEffect(() => {
    const ctrl = controllerRef.current;
    return () => {
      ctrl?.cancelTyping();
    };
  }, [currentPageIdx]);

  const applySingleSelection = useCallback((length: number, index: number) => {
    const next = selectSingleRow(length, index);
    setSelectedRowIndex(next.primaryIndex);
    setSelectedRowIndices(next.selectedIndices);
    setSelectionAnchorIndex(next.anchorIndex);
  }, []);

  const syncSelectionAfterEdit = useCallback(
    (itemsLength: number, nextSelected: number, nextSelectedIndices?: number[]) => {
      const resolvedIndices =
        nextSelectedIndices ??
        (itemsLength === 0 ? [] : nextSelected >= 0 ? [nextSelected] : [0]);
      setSelectedRowIndex(nextSelected);
      setSelectedRowIndices(resolvedIndices);
      if (resolvedIndices.length <= 1) {
        setSelectionAnchorIndex(nextSelected);
      }
    },
    [],
  );

  const commitItems = useCallback(
    async (
      items: BilingualLineItem[],
      nextSelected = selectedRowIndex,
      nextSelectedIndices?: number[],
    ) => {
      const seq = ++editSeqRef.current;
      controllerRef.current?.cancelTyping();
      setEditPage((prev) => (prev ? { ...prev, items } : prev));
      syncSelectionAfterEdit(items.length, nextSelected, nextSelectedIndices);
      const targetPage = currentPageIdxRef.current;
      try {
        const updated = await transport.updateEditPage(
          targetPage,
          items,
          true,
          nextSelected,
          0,
        );
        if (seq === editSeqRef.current && currentPageIdxRef.current === targetPage) {
          setEditPage(updated);
          setEditSync("dirty");
        }
      } catch {
        if (seq === editSeqRef.current) {
          setEditSync("dirty");
        }
      }
    },
    [selectedRowIndex, syncSelectionAfterEdit, transport],
  );

  const flushTyping = useCallback(async () => {
    await controllerRef.current?.flushTyping(currentPageIdx, async (entry) => {
      await commitItems(entry.items, entry.selectedRow, entry.selectedIndices);
    });
  }, [commitItems, currentPageIdx]);

  const scheduleTypingCommit = useCallback(
    (pageIndex: number, items: BilingualLineItem[], rowIndex: number) => {
      const seq = ++editSeqRef.current;
      setEditSync("typing");
      setEditPage((prev) => (prev ? { ...prev, items } : prev));
      syncSelectionAfterEdit(items.length, rowIndex, [rowIndex]);
      controllerRef.current?.scheduleTyping(
        { pageIndex, items, selectedRow: rowIndex, selectedIndices: [rowIndex] },
        async (entry) => {
          if (seq === editSeqRef.current) {
            setEditSync("saving");
          }
          try {
            const updated = await transport.updateEditPage(
              entry.pageIndex,
              entry.items,
              true,
              entry.selectedRow,
              0,
            );
            if (seq === editSeqRef.current && currentPageIdxRef.current === entry.pageIndex) {
              setEditPage(updated);
            }
          } catch {
            // Keep dirty state so the user is prompted before discarding edits.
          } finally {
            if (seq === editSeqRef.current) {
              setEditSync("dirty");
            }
          }
        },
      );
    },
    [syncSelectionAfterEdit, transport],
  );

  const loadEditPage = useCallback(
    async (idx: number) => {
      const seq = ++loadSeqRef.current;
      editSeqRef.current += 1;
      try {
        const data = await transport.getEditPage(idx);
        if (seq !== loadSeqRef.current) return;
        setEditPage(data);
        applySingleSelection(data.items.length, 0);
      } catch {
        if (seq !== loadSeqRef.current) return;
        setEditPage(null);
      }
    },
    [applySingleSelection, transport],
  );

  const goToPage = useCallback(
    async (idx: number) => {
      if (!snapshot) return;
      if (snapshot.is_edit_mode) {
        await flushTyping();
        await loadEditPage(idx);
      }
      setSnapshot((prev) => (prev ? { ...prev, current_img_index: idx } : prev));
    },
    [flushTyping, loadEditPage, setSnapshot, snapshot],
  );

  const selectRow = useCallback(
    (index: number, modifiers?: { ctrlKey?: boolean; shiftKey?: boolean }) => {
      const len = editPage?.items.length ?? 0;
      const next = modifiers?.shiftKey
        ? selectRowRange(
            len,
            selectionAnchorIndex,
            index,
            Boolean(modifiers.ctrlKey),
            selectedRowIndices,
          )
        : modifiers?.ctrlKey
          ? toggleRowSelection(len, selectedRowIndices, selectedRowIndex, index)
          : selectSingleRow(len, index);
      setSelectedRowIndex(next.primaryIndex);
      setSelectedRowIndices(next.selectedIndices);
      setSelectionAnchorIndex(next.anchorIndex);
    },
    [editPage?.items.length, selectionAnchorIndex, selectedRowIndices, selectedRowIndex],
  );

  const clearMultiSelect = useCallback(() => {
    const len = editPage?.items.length ?? 0;
    applySingleSelection(len, selectedRowIndex >= 0 ? selectedRowIndex : 0);
  }, [applySingleSelection, editPage?.items.length, selectedRowIndex]);

  const deleteRowAt = useCallback(
    async (index: number) => {
      if (isBusy) return;
      const edit = deleteRow(editPage?.items ?? [], index);
      if (!edit) return;
      await flushTyping();
      const nextPrimary = edit.items.length > 0 ? edit.selected : -1;
      const nextIndices = edit.items.length > 0 ? [edit.selected] : [];
      await commitItems(edit.items, nextPrimary, nextIndices);
    },
    [commitItems, editPage?.items, flushTyping, isBusy],
  );

  const undo = useCallback(async () => {
    await flushTyping();
    const targetPage = currentPageIdxRef.current;
    const seq = ++editSeqRef.current;
    try {
      const p = await transport.undoPage(targetPage);
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      setEditPage(p);
      applySingleSelection(p.items.length, p.selected_row ?? 0);
      setEditSync("dirty");
    } catch {
      playNotificationSound("error");
    }
  }, [applySingleSelection, flushTyping, transport]);

  const redo = useCallback(async () => {
    await flushTyping();
    const targetPage = currentPageIdxRef.current;
    const seq = ++editSeqRef.current;
    try {
      const p = await transport.redoPage(targetPage);
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      setEditPage(p);
      applySingleSelection(p.items.length, p.selected_row ?? 0);
      setEditSync("dirty");
    } catch {
      playNotificationSound("error");
    }
  }, [applySingleSelection, flushTyping, transport]);

  const resetPage = useCallback(async () => {
    await flushTyping();
    const targetPage = currentPageIdxRef.current;
    const seq = ++editSeqRef.current;
    try {
      const p = await transport.resetPage(targetPage);
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      setEditPage(p);
      applySingleSelection(p.items.length, 0);
      setEditSync("dirty");
    } catch {
      playNotificationSound("error");
    }
  }, [applySingleSelection, flushTyping, transport]);

  const reocrPage = useCallback(async () => {
    await flushTyping();
    const targetPage = currentPageIdxRef.current;
    const seq = ++editSeqRef.current;
    try {
      const res = await transport.reocrPage(targetPage);
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      setEditPage((prev) => (prev ? { ...prev, items: res.items } : prev));
      applySingleSelection(res.items.length, 0);
      setEditSync("dirty");
      playNotificationSound("success");
    } catch {
      playNotificationSound("error");
    }
  }, [applySingleSelection, flushTyping, transport]);

  const reocrRegions = useCallback(
    async (regions: number[][]) => {
      await flushTyping();
      const targetPage = currentPageIdxRef.current;
      const seq = ++editSeqRef.current;
      try {
        const res = await transport.reocrPage(targetPage, regions);
        if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
        setEditPage((prev) => (prev ? { ...prev, items: res.items } : prev));
        setEditSync("dirty");
        playNotificationSound("success");
      } catch {
        playNotificationSound("error");
      }
    },
    [flushTyping, transport],
  );

  const saveDraft = useCallback(async () => {
    await flushTyping();
    await transport.saveDraft();
    setEditSync("clean");
  }, [flushTyping, transport]);

  const exportFinal = useCallback(async () => {
    await flushTyping();
    const dest = await transport.pickSaveTxt();
    if (!dest) return false;
    await transport.exportFinal(dest);
    setEditSync("clean");
    return true;
  }, [flushTyping, transport]);

  const saveAndClose = useCallback(async () => {
    const exported = await exportFinal();
    if (exported) {
      const snap = await transport.exitEditMode();
      setSnapshot(snap);
    }
  }, [exportFinal, setSnapshot, transport]);

  const cancelEdit = useCallback(async () => {
    await flushTyping();
    setEditSync("clean");
    const snap = await transport.exitEditMode();
    setSnapshot(snap);
  }, [flushTyping, setSnapshot, transport]);

  const toggleBoxOverlay = useCallback(() => setShowBoxOverlay((v) => !v), []);
  const toggleRuby = useCallback(() => setRubyVisible((v) => !v), []);
  const toggleLanguage = useCallback(() => setShowViInToggle((v) => !v), []);

  return useMemo(
    () => ({
      editPage,
      selectedRowIndex,
      selectedRowIndices,
      showBoxOverlay,
      rubyVisible,
      showViInToggle,
      editSync,
      setEditSync,
      loadEditPage,
      goToPage,
      selectRow,
      clearMultiSelect,
      scheduleTypingCommit,
      commitItems,
      deleteRowAt,
      undo,
      redo,
      resetPage,
      reocrPage,
      reocrRegions,
      saveDraft,
      exportFinal,
      saveAndClose,
      cancelEdit,
      toggleBoxOverlay,
      toggleRuby,
      toggleLanguage,
    }),
    [
      editPage,
      selectedRowIndex,
      selectedRowIndices,
      showBoxOverlay,
      rubyVisible,
      showViInToggle,
      editSync,
      loadEditPage,
      goToPage,
      selectRow,
      clearMultiSelect,
      scheduleTypingCommit,
      commitItems,
      deleteRowAt,
      undo,
      redo,
      resetPage,
      reocrPage,
      reocrRegions,
      saveDraft,
      exportFinal,
      saveAndClose,
      cancelEdit,
      toggleBoxOverlay,
      toggleRuby,
      toggleLanguage,
    ],
  );
}
