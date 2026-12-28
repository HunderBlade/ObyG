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
    model?: string,
    thinking?: string,
    signal?: AbortSignal,
  ) => Promise<{ index: number; items: BilingualLineItem[]; cancelled?: boolean }>;
  cancelReocr?: () => Promise<{ cancelling: boolean }>;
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
  cancelReocr: api.cancelReocr,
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
  private inflight: Promise<boolean> | null = null;
  private lastInflightOk = true;
  private readonly debounceMs: number;

  constructor(debounceMs = 450) {
    this.debounceMs = debounceMs;
  }

  scheduleTyping(
    pending: PendingTypingEdit,
    onFire: (entry: PendingTypingEdit) => Promise<boolean>,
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
        const p = Promise.resolve()
          .then(() => onFire(entry))
          .catch(() => false)
          .then((ok) => {
            this.lastInflightOk = ok;
            return ok;
          })
          .finally(() => {
            if (this.inflight === p) {
              this.inflight = null;
            }
          });
        this.inflight = p;
      }
    }, this.debounceMs);
  }

  async awaitInflight(): Promise<boolean> {
    if (this.inflight) {
      return this.inflight;
    }
    return this.lastInflightOk;
  }

  async flushTyping(
    activePageIndex: number,
    onCommit: (entry: PendingTypingEdit) => Promise<boolean>,
  ): Promise<boolean> {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    let inflightOk = this.lastInflightOk;
    if (this.inflight) {
      inflightOk = await this.inflight;
    }
    const entry = this.pendingEdit;
    this.pendingEdit = null;
    if (entry && entry.pageIndex === activePageIndex) {
      const ok = await onCommit(entry);
      this.lastInflightOk = ok;
      return ok;
    }
    return inflightOk;
  }

  cancelTyping(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.pendingEdit = null;
    this.lastInflightOk = true;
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
  lastError: string | null;
  pageLoadError: string | null;
  pageLoadToken: number;
  savedNotice: boolean;
  setEditSync: (status: EditSyncStatus) => void;
  reportError: (message: string) => void;
  clearError: () => void;
  retryLoadPage: () => Promise<void>;
  loadEditPage: (idx: number) => Promise<boolean>;
  goToPage: (idx: number) => Promise<void>;
  selectRow: (index: number, modifiers?: { ctrlKey?: boolean; shiftKey?: boolean }) => void;
  clearMultiSelect: () => void;
  flushTyping: () => Promise<boolean>;
  scheduleTypingCommit: (pageIndex: number, items: BilingualLineItem[], rowIndex: number) => void;
  commitItems: (
    items: BilingualLineItem[],
    selectedRow?: number,
    selectedIndices?: number[],
  ) => Promise<boolean>;
  deleteRowAt: (index: number) => Promise<void>;
  undo: () => Promise<void>;
  redo: () => Promise<void>;
  resetPage: () => Promise<void>;
  reocrPage: () => Promise<void>;
  reocrRegions: (regions: number[][]) => Promise<void>;
  cancelReocr: () => void;
  saveDraft: () => Promise<void>;
  exportFinal: () => Promise<boolean>;
  saveAndClose: () => Promise<void>;
  cancelEdit: (force?: boolean) => Promise<void>;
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

export interface PageLoadOutcome {
  stale: boolean;
  editPage: EditPagePayload | null;
  pageLoadError: string | null;
  incrementToken: boolean;
}

export async function executePageLoad(
  idx: number,
  seq: number,
  getLatestSeq: () => number,
  getEditPage: (idx: number) => Promise<EditPagePayload>,
): Promise<PageLoadOutcome> {
  try {
    const data = await getEditPage(idx);
    if (seq !== getLatestSeq()) {
      return { stale: true, editPage: null, pageLoadError: null, incrementToken: false };
    }
    return { stale: false, editPage: data, pageLoadError: null, incrementToken: true };
  } catch (err) {
    if (seq !== getLatestSeq()) {
      return { stale: true, editPage: null, pageLoadError: null, incrementToken: false };
    }
    return {
      stale: false,
      editPage: null,
      pageLoadError:
        (err instanceof Error ? err.message : String(err)) || "Failed to load page",
      incrementToken: false,
    };
  }
}

export async function executeGuardedSave(
  flushTyping: () => Promise<boolean>,
  persist: () => Promise<unknown>,
): Promise<{ ok: boolean; error: string | null; abortedOnFlush?: boolean }> {
  const flushed = await flushTyping();
  if (!flushed) {
    return { ok: false, error: null, abortedOnFlush: true };
  }
  try {
    await persist();
    return { ok: true, error: null };
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) };
  }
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
  const [lastError, setLastError] = useState<string | null>(null);
  const [pageLoadError, setPageLoadError] = useState<string | null>(null);
  const [pageLoadToken, setPageLoadToken] = useState(0);
  const [savedNotice, setSavedNotice] = useState(false);
  const savedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearSavedNotice = useCallback(() => {
    if (savedTimerRef.current !== null) {
      clearTimeout(savedTimerRef.current);
      savedTimerRef.current = null;
    }
    setSavedNotice(false);
  }, []);

  const flashSavedNotice = useCallback(() => {
    if (savedTimerRef.current !== null) {
      clearTimeout(savedTimerRef.current);
    }
    setSavedNotice(true);
    savedTimerRef.current = setTimeout(() => {
      savedTimerRef.current = null;
      setSavedNotice(false);
    }, 2500);
  }, []);

  const reportError = useCallback((message: string) => setLastError(message), []);
  const clearError = useCallback(() => setLastError(null), []);

  useEffect(() => {
    return () => {
      if (savedTimerRef.current !== null) {
        clearTimeout(savedTimerRef.current);
      }
    };
  }, []);

  const controllerRef = useRef<EditSessionController | null>(null);
  if (controllerRef.current === null) {
    controllerRef.current = new EditSessionController(450);
  }

  const currentPageIdx = snapshot?.current_img_index ?? 0;
  const currentPageIdxRef = useRef(currentPageIdx);
  currentPageIdxRef.current = currentPageIdx;
  const editSeqRef = useRef(0);
  const reocrAbortRef = useRef<AbortController | null>(null);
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
      const targetPage = currentPageIdxRef.current;
      controllerRef.current?.cancelTyping();
      await controllerRef.current?.awaitInflight();
      if (seq !== editSeqRef.current || currentPageIdxRef.current !== targetPage) {
        return false;
      }
      clearSavedNotice();
      setEditPage((prev) => (prev ? { ...prev, items } : prev));
      syncSelectionAfterEdit(items.length, nextSelected, nextSelectedIndices);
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
          setLastError(null);
          setEditSync("dirty");
          return true;
        }
        return false;
      } catch (err) {
        if (seq === editSeqRef.current) {
          setEditSync("error");
          setLastError(err instanceof Error ? err.message : String(err));
          playNotificationSound("error");
        }
        return false;
      }
    },
    [clearSavedNotice, selectedRowIndex, syncSelectionAfterEdit, transport],
  );

  const flushTyping = useCallback(async (): Promise<boolean> => {
    const ctrl = controllerRef.current;
    if (!ctrl) return true;
    return ctrl.flushTyping(currentPageIdx, async (entry) =>
      commitItems(entry.items, entry.selectedRow, entry.selectedIndices),
    );
  }, [commitItems, currentPageIdx]);

  const scheduleTypingCommit = useCallback(
    (pageIndex: number, items: BilingualLineItem[], rowIndex: number) => {
      const seq = ++editSeqRef.current;
      clearSavedNotice();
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
              setLastError(null);
              setEditSync("dirty");
              return true;
            }
            return true;
          } catch (err) {
            if (seq === editSeqRef.current) {
              setEditSync("error");
              setLastError(err instanceof Error ? err.message : String(err));
              playNotificationSound("error");
            }
            return false;
          }
        },
      );
    },
    [clearSavedNotice, syncSelectionAfterEdit, transport],
  );

  const loadEditPage = useCallback(
    async (idx: number): Promise<boolean> => {
      const seq = ++loadSeqRef.current;
      editSeqRef.current += 1;
      setPageLoadError(null);
      const outcome = await executePageLoad(
        idx,
        seq,
        () => loadSeqRef.current,
        transport.getEditPage,
      );
      if (outcome.stale) return false;
      setEditPage(outcome.editPage);
      setPageLoadError(outcome.pageLoadError);
      if (outcome.editPage) {
        applySingleSelection(outcome.editPage.items.length, 0);
      }
      if (outcome.incrementToken) {
        setPageLoadToken((n) => n + 1);
      }
      return true;
    },
    [applySingleSelection, transport],
  );

  const retryLoadPage = useCallback(async () => {
    await loadEditPage(currentPageIdxRef.current);
  }, [loadEditPage]);

  const goToPage = useCallback(
    async (idx: number) => {
      if (!snapshot) return;
      if (snapshot.is_edit_mode) {
        const ok = await flushTyping();
        if (!ok) return;
        const loaded = await loadEditPage(idx);
        if (!loaded) return;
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
      clearSavedNotice();
      setEditPage(p);
      setLastError(null);
      applySingleSelection(p.items.length, p.selected_row ?? 0);
      setEditSync("dirty");
    } catch (err) {
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      setLastError(err instanceof Error ? err.message : String(err));
      playNotificationSound("error");
    }
  }, [applySingleSelection, clearSavedNotice, flushTyping, transport]);

  const redo = useCallback(async () => {
    await flushTyping();
    const targetPage = currentPageIdxRef.current;
    const seq = ++editSeqRef.current;
    try {
      const p = await transport.redoPage(targetPage);
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      clearSavedNotice();
      setEditPage(p);
      setLastError(null);
      applySingleSelection(p.items.length, p.selected_row ?? 0);
      setEditSync("dirty");
    } catch (err) {
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      setLastError(err instanceof Error ? err.message : String(err));
      playNotificationSound("error");
    }
  }, [applySingleSelection, clearSavedNotice, flushTyping, transport]);

  const resetPage = useCallback(async () => {
    await flushTyping();
    const targetPage = currentPageIdxRef.current;
    const seq = ++editSeqRef.current;
    try {
      const p = await transport.resetPage(targetPage);
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      clearSavedNotice();
      setEditPage(p);
      setLastError(null);
      applySingleSelection(p.items.length, 0);
      setEditSync("dirty");
    } catch (err) {
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      setLastError(err instanceof Error ? err.message : String(err));
      playNotificationSound("error");
    }
  }, [applySingleSelection, clearSavedNotice, flushTyping, transport]);

  const reocrPage = useCallback(async () => {
    await flushTyping();
    const targetPage = currentPageIdxRef.current;
    const seq = ++editSeqRef.current;
    reocrAbortRef.current?.abort();
    const ac = new AbortController();
    reocrAbortRef.current = ac;
    try {
      const res = await transport.reocrPage(targetPage, undefined, undefined, undefined, ac.signal);
      if (res.cancelled || ac.signal.aborted) return;
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      clearSavedNotice();
      setEditPage((prev) => (prev ? { ...prev, items: res.items } : prev));
      setLastError(null);
      applySingleSelection(res.items.length, 0);
      setEditSync("dirty");
      playNotificationSound("success");
    } catch (err) {
      if (ac.signal.aborted || (err instanceof Error && err.name === "AbortError")) return;
      if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
      setLastError(err instanceof Error ? err.message : String(err));
      playNotificationSound("error");
    } finally {
      if (reocrAbortRef.current === ac) {
        reocrAbortRef.current = null;
      }
    }
  }, [applySingleSelection, clearSavedNotice, flushTyping, transport]);

  const reocrRegions = useCallback(
    async (regions: number[][]) => {
      await flushTyping();
      const targetPage = currentPageIdxRef.current;
      const seq = ++editSeqRef.current;
      reocrAbortRef.current?.abort();
      const ac = new AbortController();
      reocrAbortRef.current = ac;
      try {
        const res = await transport.reocrPage(targetPage, regions, undefined, undefined, ac.signal);
        if (res.cancelled || ac.signal.aborted) return;
        if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
        clearSavedNotice();
        setEditPage((prev) => (prev ? { ...prev, items: res.items } : prev));
        if (
          res.items.length === 0 ||
          selectedRowIndex >= res.items.length ||
          selectedRowIndices.some((i) => i < 0 || i >= res.items.length)
        ) {
          applySingleSelection(res.items.length, Math.max(0, res.items.length - 1));
        }
        setLastError(null);
        setEditSync("dirty");
        playNotificationSound("success");
      } catch (err) {
        if (ac.signal.aborted || (err instanceof Error && err.name === "AbortError")) return;
        if (isStaleEditAction(targetPage, currentPageIdxRef.current, seq, editSeqRef.current)) return;
        setLastError(err instanceof Error ? err.message : String(err));
        playNotificationSound("error");
      } finally {
        if (reocrAbortRef.current === ac) {
          reocrAbortRef.current = null;
        }
      }
    },
    [applySingleSelection, clearSavedNotice, flushTyping, selectedRowIndex, selectedRowIndices, transport],
  );

  const cancelReocr = useCallback(() => {
    editSeqRef.current += 1;
    const ac = reocrAbortRef.current;
    reocrAbortRef.current = null;
    ac?.abort();
    void (transport.cancelReocr?.() ?? Promise.resolve({ cancelling: false })).catch(() => {});
  }, [transport]);

  const saveDraft = useCallback(async () => {
    const result = await executeGuardedSave(flushTyping, transport.saveDraft);
    if (result.abortedOnFlush) return;
    if (result.ok) {
      setLastError(null);
      setEditSync("clean");
      flashSavedNotice();
    } else {
      setEditSync("error");
      setLastError(result.error);
      playNotificationSound("error");
    }
  }, [flashSavedNotice, flushTyping, transport]);

  const exportFinal = useCallback(async () => {
    try {
      const ok = await flushTyping();
      if (!ok) return false;
      const dest = await transport.pickSaveTxt();
      if (!dest) return false;
      await transport.exportFinal(dest);
      setLastError(null);
      setEditSync("clean");
      flashSavedNotice();
      return true;
    } catch (err) {
      setEditSync("error");
      setLastError(err instanceof Error ? err.message : String(err));
      playNotificationSound("error");
      return false;
    }
  }, [flashSavedNotice, flushTyping, transport]);

  const saveAndClose = useCallback(async () => {
    const exported = await exportFinal();
    if (exported) {
      try {
        const snap = await transport.exitEditMode();
        setSnapshot(snap);
      } catch (err) {
        setLastError(err instanceof Error ? err.message : String(err));
        playNotificationSound("error");
      }
    }
  }, [exportFinal, setSnapshot, transport]);

  const cancelEdit = useCallback(
    async (force = false) => {
      try {
        const ok = await flushTyping();
        if (!ok && !force) return;
        const snap = await transport.exitEditMode();
        clearSavedNotice();
        setLastError(null);
        setEditSync("clean");
        setSnapshot(snap);
      } catch (err) {
        setLastError(err instanceof Error ? err.message : String(err));
        playNotificationSound("error");
      }
    },
    [clearSavedNotice, flushTyping, setSnapshot, transport],
  );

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
      lastError,
      pageLoadError,
      pageLoadToken,
      savedNotice,
      setEditSync,
      reportError,
      clearError,
      retryLoadPage,
      loadEditPage,
      goToPage,
      selectRow,
      clearMultiSelect,
      flushTyping,
      scheduleTypingCommit,
      commitItems,
      deleteRowAt,
      undo,
      redo,
      resetPage,
      reocrPage,
      reocrRegions,
      cancelReocr,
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
      lastError,
      pageLoadError,
      pageLoadToken,
      savedNotice,
      reportError,
      clearError,
      retryLoadPage,
      loadEditPage,
      goToPage,
      selectRow,
      clearMultiSelect,
      flushTyping,
      scheduleTypingCommit,
      commitItems,
      deleteRowAt,
      undo,
      redo,
      resetPage,
      reocrPage,
      reocrRegions,
      cancelReocr,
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
