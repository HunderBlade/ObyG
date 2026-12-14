import { useEffect } from "react";
import type { WorkspaceSnapshot } from "../api/types";
import type { EditSession } from "./useEditSession";

interface UseGlobalShortcutsOptions {
  snapshot: WorkspaceSnapshot | null;
  modalOpen: boolean;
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
  edit,
  onCloseModal,
  onOpenPagePicker,
  onOpenHelp,
}: UseGlobalShortcutsOptions) {
  const hasMultiSelection = edit.selectedRowIndices.length > 1;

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
      } else if (!modalOpen && snapshot?.is_edit_mode && (e.ctrlKey || e.metaKey)) {
        const k = e.key.toLowerCase();
        if (k === "s" && !e.shiftKey) {
          e.preventDefault();
          await edit.saveDraft();
        } else if (k === "s" && e.shiftKey) {
          e.preventDefault();
          await edit.exportFinal();
        } else if (k === "z" && !e.shiftKey) {
          e.preventDefault();
          await edit.undo();
        } else if (k === "y" || (k === "z" && e.shiftKey)) {
          e.preventDefault();
          await edit.redo();
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          if (snapshot.current_img_index > 0) await edit.goToPage(snapshot.current_img_index - 1);
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          if (snapshot.current_img_index < snapshot.files.length - 1)
            await edit.goToPage(snapshot.current_img_index + 1);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    snapshot,
    modalOpen,
    hasMultiSelection,
    edit,
    onCloseModal,
    onOpenPagePicker,
    onOpenHelp,
  ]);
}
