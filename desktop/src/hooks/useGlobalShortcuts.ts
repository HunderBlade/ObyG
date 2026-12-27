import { useEffect, useRef } from "react";
import type { WorkspaceSnapshot } from "../api/types";
import { useConfirmOpen } from "../features/layout/ConfirmDialog";
import type { EditSession } from "./useEditSession";

interface UseGlobalShortcutsOptions {
  snapshot: WorkspaceSnapshot | null;
  modalOpen: boolean;
  isBusy?: boolean;
  edit: Pick<
    EditSession,
    | "selectedRowIndices"
    | "clearMultiSelect"
    | "goToPage"
    | "saveDraft"
    | "exportFinal"
    | "undo"
    | "redo"
  >;
  onCloseModal: () => void;
  onOpenPagePicker: () => void;
  onOpenHelp?: () => void;
}

export function useGlobalShortcuts({
  snapshot,
  modalOpen,
  isBusy = false,
  edit,
  onCloseModal,
  onOpenPagePicker,
  onOpenHelp,
}: UseGlobalShortcutsOptions) {
  const confirmOpen = useConfirmOpen();
  const hasMultiSelection = edit.selectedRowIndices.length > 1;
  const latestRef = useRef({
    snapshot,
    modalOpen,
    confirmOpen,
    isBusy,
    hasMultiSelection,
    edit,
    onCloseModal,
    onOpenPagePicker,
    onOpenHelp,
  });
  latestRef.current = {
    snapshot,
    modalOpen,
    confirmOpen,
    isBusy,
    hasMultiSelection,
    edit,
    onCloseModal,
    onOpenPagePicker,
    onOpenHelp,
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const cur = latestRef.current;
      if (cur.confirmOpen) return;
      if (e.key === "F1") {
        e.preventDefault();
        if (!cur.modalOpen) {
          cur.onOpenHelp?.();
        }
        return;
      }
      if (e.key === "Escape") {
        if (cur.modalOpen) {
          e.preventDefault();
          cur.onCloseModal();
          return;
        }
        if (cur.hasMultiSelection) {
          e.preventDefault();
          cur.edit.clearMultiSelect();
          return;
        }
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "g") {
        if (!cur.modalOpen && cur.snapshot?.files.length) {
          e.preventDefault();
          cur.onOpenPagePicker();
        }
      } else if (!cur.modalOpen && !cur.isBusy && cur.snapshot?.is_edit_mode && (e.ctrlKey || e.metaKey)) {
        const k = e.key.toLowerCase();
        if (k === "s" && !e.shiftKey) {
          e.preventDefault();
          void cur.edit.saveDraft().catch(() => {});
        } else if (k === "s" && e.shiftKey) {
          e.preventDefault();
          void cur.edit.exportFinal().catch(() => {});
        } else if (k === "z" && !e.shiftKey) {
          e.preventDefault();
          void cur.edit.undo().catch(() => {});
        } else if (k === "y" || (k === "z" && e.shiftKey)) {
          e.preventDefault();
          void cur.edit.redo().catch(() => {});
        } else if (e.key === "ArrowLeft" && !e.shiftKey) {
          e.preventDefault();
          if (cur.snapshot.current_img_index > 0)
            void cur.edit.goToPage(cur.snapshot.current_img_index - 1).catch(() => {});
        } else if (e.key === "ArrowRight" && !e.shiftKey) {
          e.preventDefault();
          if (cur.snapshot.current_img_index < cur.snapshot.files.length - 1)
            void cur.edit.goToPage(cur.snapshot.current_img_index + 1).catch(() => {});
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
}
