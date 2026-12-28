import { useEffect, useMemo, useRef, useState, type DragEvent as ReactDragEvent, type HTMLAttributes } from "react";
import { useConfirm } from "../features/layout/ConfirmDialog";
import { useI18n } from "../lib/i18n";

const DROP_CONFIRM_EVENT = "obyg:drop-confirm";
const DROP_END_EVENT = "obyg:drop-end";
const REQUEST_CLOSE_EVENT = "obyg:request-close";

interface DropBridgeWindow {
  __obygLeftDropActive?: boolean;
}

function hasDraggedFiles(dataTransfer: DataTransfer | null | undefined): boolean {
  return Array.from(dataTransfer?.types ?? []).includes("Files");
}

function setLeftDropActive(active: boolean): void {
  (window as unknown as DropBridgeWindow).__obygLeftDropActive = active;
}

interface UseDesktopBridgeOptions {
  isBusy: boolean;
  onLoadDroppedPaths: (paths: string[]) => Promise<void>;
  onDropError?: (message: string) => void;
}

export interface DesktopBridgeResult {
  isDragOver: boolean;
  dropzoneProps: HTMLAttributes<HTMLDivElement>;
}

export function useDesktopBridge({
  isBusy,
  onLoadDroppedPaths,
  onDropError,
}: UseDesktopBridgeOptions): DesktopBridgeResult {
  const confirm = useConfirm();
  const { t } = useI18n();
  const [isDragOver, setIsDragOver] = useState(false);
  const dragDepthRef = useRef(0);

  useEffect(() => {
    const onRequestClose = async () => {
      const ok = await confirm({
        title: t("desktop.closeTitle"),
        message: t("desktop.closeMessage"),
        confirmText: t("desktop.closeConfirm"),
        cancelText: t("common.stay"),
        variant: "warning",
      });
      if (ok) {
        await window.pywebview?.api?.confirm_close?.();
      }
    };
    window.addEventListener(REQUEST_CLOSE_EVENT, onRequestClose);
    return () => window.removeEventListener(REQUEST_CLOSE_EVENT, onRequestClose);
  }, [confirm, t]);

  useEffect(() => {
    const isInLeftDropzone = (target: EventTarget | null) =>
      target instanceof Element && Boolean(target.closest('[data-obyg-dropzone="left"]'));

    const onWindowDragOver = (e: DragEvent) => {
      if (!hasDraggedFiles(e.dataTransfer)) return;
      if (!isInLeftDropzone(e.target)) {
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "none";
        setLeftDropActive(false);
      }
    };

    const onWindowDrop = (e: DragEvent) => {
      if (!hasDraggedFiles(e.dataTransfer)) return;
      if (!isInLeftDropzone(e.target)) {
        e.preventDefault();
        setLeftDropActive(false);
      }
    };

    const onDropConfirm = (e: Event) => {
      const detail = (e as CustomEvent<{ paths?: string[] }>).detail;
      const paths = detail?.paths;
      if (!paths?.length) return;
      void confirm({
        title: t("desktop.dropTitle"),
        message: t("desktop.dropMessage"),
        confirmText: t("desktop.dropConfirm"),
        cancelText: t("common.cancel"),
        variant: "danger",
      }).then(async (ok) => {
        if (!ok) return;
        await onLoadDroppedPaths(paths);
      }).catch((err) => {
        onDropError?.(err instanceof Error ? err.message : String(err));
      });
    };

    const onDropEnd = () => {
      dragDepthRef.current = 0;
      setIsDragOver(false);
      setLeftDropActive(false);
    };

    window.addEventListener("dragover", onWindowDragOver);
    window.addEventListener("drop", onWindowDrop);
    window.addEventListener(DROP_CONFIRM_EVENT, onDropConfirm);
    window.addEventListener(DROP_END_EVENT, onDropEnd);
    return () => {
      window.removeEventListener("dragover", onWindowDragOver);
      window.removeEventListener("drop", onWindowDrop);
      window.removeEventListener(DROP_CONFIRM_EVENT, onDropConfirm);
      window.removeEventListener(DROP_END_EVENT, onDropEnd);
    };
  }, [confirm, onDropError, onLoadDroppedPaths, t]);

  const dropzoneProps = useMemo<HTMLAttributes<HTMLDivElement>>(
    () => ({
      "data-obyg-dropzone": "left",
      onDragEnter: (e: ReactDragEvent<HTMLDivElement>) => {
        if (!hasDraggedFiles(e.dataTransfer)) return;
        e.preventDefault();
        dragDepthRef.current += 1;
        setIsDragOver(true);
        setLeftDropActive(true);
      },
      onDragOver: (e: ReactDragEvent<HTMLDivElement>) => {
        if (!hasDraggedFiles(e.dataTransfer)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = isBusy ? "none" : "copy";
        setLeftDropActive(true);
      },
      onDragLeave: (e: ReactDragEvent<HTMLDivElement>) => {
        if (!hasDraggedFiles(e.dataTransfer)) return;
        dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
        if (dragDepthRef.current === 0) {
          setIsDragOver(false);
          setLeftDropActive(false);
        }
      },
      onDrop: (e: ReactDragEvent<HTMLDivElement>) => {
        if (!hasDraggedFiles(e.dataTransfer)) return;
        e.preventDefault();
        dragDepthRef.current = 0;
        setIsDragOver(false);
      },
    } as HTMLAttributes<HTMLDivElement>),
    [isBusy],
  );

  return { isDragOver, dropzoneProps };
}
