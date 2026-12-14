import { useEffect } from "react";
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

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (confirmOpen) return;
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
        if (hasMultiSelection) {
          e.preventDefault();
          edit.clearMultiSelect();
          return;
        }
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "g") {
        if (!modalOpen && snapshot?.files.length) {
          e.preventDefault();
          onOpenPagePicker();
        }
      } else if (!modalOpen && !isBusy && snapshot?.is_edit_mode && (e.ctrlKey || e.metaKey)) {
        const k = e.key.toLowerCase();
        if (k === "s" && !e.shiftKey) {
          e.preventDefault();
          void edit.saveDraft().catch(() => {});
        } else if (k === "s" && e.shiftKey) {
          e.preventDefault();
          void edit.exportFinal().catch(() => {});
        } else if (k === "z" && !e.shiftKey) {
          e.preventDefault();
          void edit.undo().catch(() => {});
        } else if (k === "y" || (k === "z" && e.shiftKey)) {
          e.preventDefault();
          void edit.redo().catch(() => {});
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          if (snapshot.current_img_index > 0) void edit.goToPage(snapshot.current_img_index - 1).catch(() => {});
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          if (snapshot.current_img_index < snapshot.files.length - 1)
            void edit.goToPage(snapshot.current_img_index + 1).catch(() => {});
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    snapshot,
    modalOpen,
    confirmOpen,
    isBusy,
    hasMultiSelection,
    edit,
    onCloseModal,
    onOpenPagePicker,
    onOpenHelp,
  ]);
}
