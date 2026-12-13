import { useEffect, type MutableRefObject } from "react";
import { api } from "../api/api";
import type {
  EditPagePayload,
  EditSyncStatus,
  WorkspaceSnapshot,
} from "../api/types";
import { useConfirm } from "../features/layout/ConfirmDialog";

interface UseGlobalShortcutsOptions {
  snapshot: WorkspaceSnapshot | null;
  modalOpen: boolean;
  hasMultiSelection?: boolean;
  flushEditRef: MutableRefObject<(() => Promise<void>) | null>;
  onCloseModal: () => void;
  onClearMultiSelect?: () => void;
  onOpenPagePicker: () => void;
  onOpenHelp?: () => void;
  onGoToPage: (idx: number) => Promise<void>;
  onSetEditPage: (page: EditPagePayload | null) => void;
  onSetSelectedRowIndex: (index: number) => void;
  onSetEditSync: (status: EditSyncStatus) => void;
}

export function useGlobalShortcuts({
  snapshot,
  modalOpen,
  hasMultiSelection = false,
  flushEditRef,
  onCloseModal,
  onClearMultiSelect,
  onOpenPagePicker,
  onOpenHelp,
  onGoToPage,
  onSetEditPage,
  onSetSelectedRowIndex,
  onSetEditSync,
}: UseGlobalShortcutsOptions) {
  const confirm = useConfirm();

  useEffect(() => {
    const onRequestClose = async () => {
      const ok = await confirm({
        title: "Xác nhận thoát ObyG",
        message: "Đang có tác vụ OCR hoặc dịch đang chạy. Bạn có chắc muốn hủy và thoát?",
        confirmText: "Hủy tác vụ & Thoát",
        cancelText: "Ở lại",
        variant: "warning",
      });
      if (ok) {
        await window.pywebview?.api?.confirm_close?.();
      }
    };
    window.addEventListener("obyg:request-close", onRequestClose);
    return () => window.removeEventListener("obyg:request-close", onRequestClose);
  }, [confirm]);

  useEffect(() => {
    const onKeyDown = async (e: KeyboardEvent) => {
      if (e.key === "F1") {
        e.preventDefault();
        if (!modalOpen) {
          onOpenHelp?.();
        }
        return;
      }
      if (e.key === "Escape") {
        if (modalOpen) {
          e.preventDefault();
          onCloseModal();
          return;
        }
        if (hasMultiSelection && onClearMultiSelect) {
          e.preventDefault();
          onClearMultiSelect();
          return;
        }
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "g") {
        if (!modalOpen && snapshot?.files.length) {
          e.preventDefault();
          onOpenPagePicker();
        }
      } else if (!modalOpen && snapshot?.is_edit_mode && (e.ctrlKey || e.metaKey)) {
        const k = e.key.toLowerCase();
        if (k === "s" && !e.shiftKey) {
          e.preventDefault();
          await flushEditRef.current?.();
          await api.saveDraft();
          onSetEditSync("clean");
        } else if (k === "s" && e.shiftKey) {
          e.preventDefault();
          await flushEditRef.current?.();
          const dest = await window.pywebview?.api?.pick_save_txt();
          if (dest) {
            await api.exportFinal(dest);
            onSetEditSync("clean");
          }
        } else if (k === "z" && !e.shiftKey) {
          e.preventDefault();
          await flushEditRef.current?.();
          const p = await api.undoPage(snapshot.current_img_index);
          onSetEditPage(p);
          onSetSelectedRowIndex(p.items.length ? (p.selected_row ?? 0) : -1);
          onSetEditSync("dirty");
        } else if (k === "y" || (k === "z" && e.shiftKey)) {
          e.preventDefault();
          await flushEditRef.current?.();
          const p = await api.redoPage(snapshot.current_img_index);
          onSetEditPage(p);
          onSetSelectedRowIndex(p.items.length ? (p.selected_row ?? 0) : -1);
          onSetEditSync("dirty");
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          if (snapshot.current_img_index > 0) await onGoToPage(snapshot.current_img_index - 1);
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          if (snapshot.current_img_index < snapshot.files.length - 1)
            await onGoToPage(snapshot.current_img_index + 1);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    snapshot,
    modalOpen,
    hasMultiSelection,
    flushEditRef,
    onCloseModal,
    onClearMultiSelect,
    onOpenPagePicker,
    onOpenHelp,
    onGoToPage,
    onSetEditPage,
    onSetSelectedRowIndex,
    onSetEditSync,
  ]);
}
