import { useEffect, useMemo, useRef, useState, type DragEvent as ReactDragEvent, type HTMLAttributes } from "react";
import { useConfirm } from "../features/layout/ConfirmDialog";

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
}

export interface DesktopBridgeResult {
  isDragOver: boolean;
  dropzoneProps: HTMLAttributes<HTMLDivElement>;
}

export function useDesktopBridge({
  isBusy,
  onLoadDroppedPaths,
}: UseDesktopBridgeOptions): DesktopBridgeResult {
  const confirm = useConfirm();
  const [isDragOver, setIsDragOver] = useState(false);
  const dragDepthRef = useRef(0);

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
    window.addEventListener(REQUEST_CLOSE_EVENT, onRequestClose);
    return () => window.removeEventListener(REQUEST_CLOSE_EVENT, onRequestClose);
  }, [confirm]);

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
        title: "Thay thế chương đang chỉnh sửa?",
        message: "Bạn đang ở Edit Mode. Mở tệp hoặc thư mục vừa thả sẽ thay thế chương hiện tại.",
        confirmText: "Mở và thay thế",
        cancelText: "Hủy",
        variant: "danger",
      }).then(async (ok) => {
        if (!ok) return;
        await onLoadDroppedPaths(paths);
      }).catch(() => {});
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
  }, [confirm, onLoadDroppedPaths]);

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
