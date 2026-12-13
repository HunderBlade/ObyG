import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Crop,
  Eye,
  EyeOff,
  FolderOpen,
  Grid3X3,
  Maximize2,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { imageUrl } from "../../api/api";
import type { BilingualLineItem, ImageFileEntry } from "../../api/types";
import {
  buildImageCacheKey,
  computeFitZoom,
  EMPTY_LOADED_IMAGE,
  recordLoadedImageSize,
  resolveActiveNaturalSize,
  type LoadedImageSize,
} from "./imageViewerState";

interface Props {
  files: ImageFileEntry[];
  currentIndex: number;
  mediaRevision?: number;
  isEditMode: boolean;
  isBusy: boolean;
  items: BilingualLineItem[];
  selectedRowIndex: number;
  selectedRowIndices?: number[];
  showBoxOverlay: boolean;
  onToggleBoxOverlay: () => void;
  onSelectRow: (index: number, modifiers?: { ctrlKey?: boolean; shiftKey?: boolean }) => void;
  onDeleteRow: (index: number) => void;
  onGoToPage: (index: number) => void;
  onOpenPagePicker: () => void;
  onConfirmCropRegions: (regions: number[][]) => void;
  onAttachImageFolder?: () => void;
}

export function ImageViewer({
  files,
  currentIndex,
  mediaRevision = 0,
  isEditMode,
  isBusy,
  items,
  selectedRowIndex,
  selectedRowIndices,
  showBoxOverlay,
  onToggleBoxOverlay,
  onSelectRow,
  onDeleteRow,
  onGoToPage,
  onOpenPagePicker,
  onConfirmCropRegions,
  onAttachImageFolder,
}: Props) {
  const viewportRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [loadedImage, setLoadedImage] = useState<LoadedImageSize>(EMPTY_LOADED_IMAGE);
  const [zoom, setZoom] = useState<number>(1);
  const [zoomMode, setZoomMode] = useState<"fit" | "manual">("fit");
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });

  type ViewerTool =
    | { mode: "pan"; dragging: { sx: number; sy: number; px: number; py: number } | null }
    | { mode: "crop"; pending: number[][]; draft: { x1: number; y1: number; x2: number; y2: number } | null };

  const [tool, setTool] = useState<ViewerTool>({ mode: "pan", dragging: null });
  const [isDragOver, setIsDragOver] = useState(false);
  const dragDepthRef = useRef(0);

  useEffect(() => {
    const resetDrop = () => {
      dragDepthRef.current = 0;
      setIsDragOver(false);
      (window as unknown as { __obygLeftDropActive?: boolean }).__obygLeftDropActive = false;
    };
    window.addEventListener("obyg:drop-end", resetDrop);
    return () => window.removeEventListener("obyg:drop-end", resetDrop);
  }, []);

  const cropMode = tool.mode === "crop";
  const panning = tool.mode === "pan" ? tool.dragging : null;
  const pendingCrops = tool.mode === "crop" ? tool.pending : [];
  const draftCrop = tool.mode === "crop" ? tool.draft : null;

  const currentFilePath = files[currentIndex]?.path ?? "";
  const imageCacheKey = buildImageCacheKey(mediaRevision, currentIndex, currentFilePath);
  const naturalSize = resolveActiveNaturalSize(loadedImage, imageCacheKey);

  const effectiveSelectedIndices =
    selectedRowIndices && selectedRowIndices.length > 0
      ? selectedRowIndices
      : selectedRowIndex >= 0
        ? [selectedRowIndex]
        : [];
  const selectedSet = new Set(effectiveSelectedIndices);

  const removeCropAt = (index: number) => {
    setTool((t) =>
      t.mode === "crop" ? { ...t, pending: t.pending.filter((_, idx) => idx !== index) } : t
    );
  };

  const syncImageSize = useCallback((img: HTMLImageElement | null, key: string) => {
    if (!img || !img.complete || img.naturalWidth <= 0 || img.naturalHeight <= 0) return;
    const w = img.naturalWidth;
    const h = img.naturalHeight;
    setLoadedImage((prev) => recordLoadedImageSize(prev, key, w, h));
  }, []);

  const fitZoom = useCallback(() => {
    const vp = viewportRef.current;
    if (!vp) return;
    const next = computeFitZoom(naturalSize, { w: vp.clientWidth, h: vp.clientHeight });
    if (next === null) return;
    setZoom((prev) => (Math.abs(prev - next) < 1e-4 ? prev : next));
    setPan((prev) => (prev.x === 0 && prev.y === 0 ? prev : { x: 0, y: 0 }));
  }, [naturalSize.w, naturalSize.h]);

  useLayoutEffect(() => {
    setZoomMode("fit");
    setPan({ x: 0, y: 0 });
    setTool({ mode: "pan", dragging: null });
    syncImageSize(imgRef.current, imageCacheKey);
  }, [currentIndex, imageCacheKey, syncImageSize]);

  useEffect(() => {
    if (!isEditMode) {
      setTool((t) => (t.mode === "crop" ? { mode: "pan", dragging: null } : t));
    }
  }, [isEditMode]);

  useLayoutEffect(() => {
    if (zoomMode !== "fit" || !naturalSize.w || !naturalSize.h) return;
    fitZoom();
    const vp = viewportRef.current;
    if (!vp || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => fitZoom());
    ro.observe(vp);
    return () => ro.disconnect();
  }, [zoomMode, naturalSize.w, naturalSize.h, fitZoom]);

  const clientToNormalized = (clientX: number, clientY: number): [number, number] | null => {
    const vp = viewportRef.current;
    if (!vp || !naturalSize.w || !naturalSize.h) return null;
    const rect = vp.getBoundingClientRect();
    const cx = rect.left + rect.width / 2 + pan.x;
    const cy = rect.top + rect.height / 2 + pan.y;
    const dispW = naturalSize.w * zoom;
    const dispH = naturalSize.h * zoom;
    const left = cx - dispW / 2;
    const top = cy - dispH / 2;
    const nx = Math.max(0, Math.min(1000, Math.round(((clientX - left) / dispW) * 1000)));
    const ny = Math.max(0, Math.min(1000, Math.round(((clientY - top) / dispH) * 1000)));
    return [ny, nx];
  };

  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    const factor = Math.pow(1.14, -e.deltaY / 120);
    setZoomMode("manual");
    setZoom((z) => Math.max(0.1, Math.min(5.0, z * factor)));
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!files.length) return;
    if (tool.mode === "crop" && e.button === 0) {
      const pt = clientToNormalized(e.clientX, e.clientY);
      if (!pt) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      setTool({ mode: "crop", pending: tool.pending, draft: { y1: pt[0], x1: pt[1], y2: pt[0], x2: pt[1] } });
      return;
    }
    if (tool.mode === "pan" && (e.button === 0 || e.button === 1)) {
      e.currentTarget.setPointerCapture(e.pointerId);
      setTool({ mode: "pan", dragging: { sx: e.clientX, sy: e.clientY, px: pan.x, py: pan.y } });
    }
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (tool.mode === "crop" && tool.draft) {
      const pt = clientToNormalized(e.clientX, e.clientY);
      if (!pt) return;
      const d = tool.draft;
      setTool({ mode: "crop", pending: tool.pending, draft: { ...d, y2: pt[0], x2: pt[1] } });
      return;
    }
    if (tool.mode === "pan" && tool.dragging) {
      const d = tool.dragging;
      setPan({ x: d.px + (e.clientX - d.sx), y: d.py + (e.clientY - d.sy) });
    }
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    if (tool.mode === "crop" && tool.draft) {
      const d = tool.draft;
      const ymin = Math.min(d.y1, d.y2);
      const xmin = Math.min(d.x1, d.x2);
      const ymax = Math.max(d.y1, d.y2);
      const xmax = Math.max(d.x1, d.x2);
      const nextPending =
        ymax - ymin >= 12 && xmax - xmin >= 12
          ? [...tool.pending, [ymin, xmin, ymax, xmax]]
          : tool.pending;
      setTool({ mode: "crop", pending: nextPending, draft: null });
      return;
    }
    if (tool.mode === "pan" && tool.dragging) {
      setTool({ mode: "pan", dragging: null });
    }
  };

  const hasFiles = files.length > 0;
  const zoomPct = Math.round(zoom * 100);
  const currentHasImage = hasFiles && files[currentIndex]?.has_image !== false;
  const isTextOnlyMode = hasFiles && files.every((f) => f.has_image === false);
  const noImageTitle = "Không có ảnh gốc (chế độ chỉ văn bản)";

  const hasDraggedFiles = (e: React.DragEvent) =>
    Array.from(e.dataTransfer?.types ?? []).includes("Files");

  return (
    <div
      data-obyg-dropzone="left"
      onDragEnter={(e) => {
        if (!hasDraggedFiles(e)) return;
        e.preventDefault();
        dragDepthRef.current += 1;
        setIsDragOver(true);
        (window as unknown as { __obygLeftDropActive?: boolean }).__obygLeftDropActive = true;
      }}
      onDragOver={(e) => {
        if (!hasDraggedFiles(e)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = isBusy ? "none" : "copy";
        (window as unknown as { __obygLeftDropActive?: boolean }).__obygLeftDropActive = true;
      }}
      onDragLeave={(e) => {
        if (!hasDraggedFiles(e)) return;
        dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
        if (dragDepthRef.current === 0) {
          setIsDragOver(false);
          (window as unknown as { __obygLeftDropActive?: boolean }).__obygLeftDropActive = false;
        }
      }}
      onDrop={(e) => {
        if (!hasDraggedFiles(e)) return;
        e.preventDefault();
        dragDepthRef.current = 0;
        setIsDragOver(false);
      }}
      className="flex-1 min-h-0 flex flex-col relative"
    >
      {isDragOver && !isBusy && (
        <div
          className="absolute inset-2 z-40 rounded-xl border-2 border-dashed flex flex-col items-center justify-center pointer-events-none backdrop-blur-[1px]"
          style={{
            borderColor: "var(--accent)",
            background: "rgba(59, 130, 246, 0.12)",
            color: "var(--text-main)",
          }}
        >
          <FolderOpen className="w-8 h-8 mb-2" style={{ color: "var(--accent)" }} />
          <p className="text-sm font-semibold">
            {isTextOnlyMode
              ? "Thả thư mục ảnh để gắn vào chương hiện tại"
              : "Thả ảnh, thư mục, checkpoint (.json) hoặc .txt vào đây"}
          </p>
        </div>
      )}
      {/* Top Viewer Toolbar */}
      <div
        className="h-10 px-2.5 border-b flex items-center justify-between gap-2 shrink-0"
        style={{ borderColor: "var(--border)", background: "var(--bg-panel)" }}
      >
        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={!currentHasImage}
            onClick={() => {
              setZoomMode("manual");
              setZoom((z) => Math.max(0.1, z - 0.15));
            }}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={currentHasImage ? "Thu nhỏ" : noImageTitle}
          >
            <ZoomOut className="w-3.5 h-3.5" />
          </button>
          <span className="text-xs font-medium w-11 text-center">{zoomPct}%</span>
          <button
            type="button"
            disabled={!currentHasImage}
            onClick={() => {
              setZoomMode("manual");
              setZoom((z) => Math.min(5.0, z + 0.15));
            }}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={currentHasImage ? "Phóng to" : noImageTitle}
          >
            <ZoomIn className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            disabled={!currentHasImage}
            onClick={() => {
              setZoomMode("fit");
              fitZoom();
            }}
            className="px-2 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={currentHasImage ? "Vừa khung" : noImageTitle}
          >
            <Maximize2 className="w-3 h-3" /> Fit
          </button>

          {isEditMode && (
            <>
              <button
                type="button"
                disabled={!currentHasImage}
                onClick={onToggleBoxOverlay}
                className="ml-1 px-2 py-1 rounded-md border text-[11px] font-medium cursor-pointer flex items-center gap-1 disabled:opacity-40"
                style={{
                  borderColor: showBoxOverlay ? "var(--accent)" : "var(--border)",
                  background: showBoxOverlay ? "var(--accent)" : "var(--bg-input)",
                  color: showBoxOverlay ? "var(--on-accent)" : "var(--text-main)",
                }}
                title={currentHasImage ? "Hiện/ẩn khung box" : noImageTitle}
              >
                {showBoxOverlay ? <Eye className="w-3 h-3" /> : <EyeOff className="w-3 h-3" />}
                Box
              </button>
              <button
                type="button"
                disabled={!currentHasImage || isBusy}
                onClick={() => {
                  setTool((t) =>
                    t.mode === "crop"
                      ? { mode: "pan", dragging: null }
                      : { mode: "crop", pending: [], draft: null }
                  );
                }}
                className="px-2 py-1 rounded-md border text-[11px] font-medium cursor-pointer flex items-center gap-1 disabled:opacity-40"
                style={{
                  borderColor: cropMode ? "var(--accent)" : "var(--border)",
                  background: cropMode ? "var(--row-selected)" : "var(--bg-input)",
                  color: cropMode ? "var(--accent)" : "var(--text-main)",
                }}
                title={currentHasImage ? "Khoanh vùng Re-OCR" : noImageTitle}
              >
                <Crop className="w-3 h-3" /> Khoanh vùng
              </button>
            </>
          )}
        </div>

        {/* Page Navigation */}
        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={!hasFiles || currentIndex <= 0 || isBusy}
            onClick={() => onGoToPage(currentIndex - 1)}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <ChevronLeft className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            disabled={!hasFiles}
            onClick={onOpenPagePicker}
            className="px-2.5 py-1 rounded-md border text-xs font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1.5"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Chọn trang (Ctrl+G)"
          >
            <Grid3X3 className="w-3.5 h-3.5" />
            <span>{hasFiles ? `${currentIndex + 1} / ${files.length}` : "0 / 0"}</span>
          </button>
          <button
            type="button"
            disabled={!hasFiles || currentIndex >= files.length - 1 || isBusy}
            onClick={() => onGoToPage(currentIndex + 1)}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <ChevronRight className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Canvas Viewport */}
      <div
        ref={viewportRef}
        onWheel={handleWheel}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        className={`flex-1 min-h-0 relative overflow-hidden flex items-center justify-center ${
          cropMode ? "cursor-crosshair" : panning ? "cursor-grabbing" : "cursor-grab"
        }`}
        style={{ background: "var(--bg-input)" }}
      >
        {!hasFiles ? (
          <div className="text-center px-6" style={{ color: "var(--text-muted)" }}>
            <p className="text-sm font-medium">Kéo thả ảnh hoặc thư mục manga vào đây</p>
            <p className="text-xs mt-1">Hỗ trợ PNG, JPG, WebP, BMP, checkpoint (.json) và .txt</p>
          </div>
        ) : files[currentIndex]?.has_image === false ? (
          <div className="text-center px-6 space-y-3" style={{ color: "var(--text-muted)" }}>
            <div>
              <p className="text-sm font-medium" style={{ color: "var(--text-main)" }}>
                Chế độ chỉ văn bản (không có ảnh gốc)
              </p>
              <p className="text-xs mt-1">
                Trang hiện tại: <span className="font-mono">{files[currentIndex]?.name}</span>
              </p>
            </div>
            {onAttachImageFolder && (
              <button
                type="button"
                disabled={isBusy}
                onClick={onAttachImageFolder}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-50"
                style={{ background: "var(--accent)", color: "var(--on-accent)" }}
              >
                <FolderOpen className="w-3.5 h-3.5" /> Chọn thư mục ảnh...
              </button>
            )}
          </div>
        ) : (
          <div
            className="relative shrink-0 will-change-transform"
            style={{
              width: naturalSize.w ? naturalSize.w * zoom : "auto",
              height: naturalSize.h ? naturalSize.h * zoom : "auto",
              transform: `translate3d(${pan.x}px, ${pan.y}px, 0)`,
            }}
          >
            <img
              ref={imgRef}
              key={imageCacheKey}
              src={imageUrl(currentIndex, imageCacheKey)}
              alt={files[currentIndex]?.name || "Page"}
              draggable={false}
              onLoad={(e) => {
                if (e.currentTarget !== imgRef.current) return;
                syncImageSize(e.currentTarget, imageCacheKey);
              }}
              className="w-full h-full block select-none"
            />

            {/* Delete button only when a single box/Dòng thoại is selected */}
            {isEditMode &&
              showBoxOverlay &&
              !cropMode &&
              naturalSize.w > 0 &&
              effectiveSelectedIndices.length === 1 &&
              (() => {
                const targetIdx = effectiveSelectedIndices[0];
                const b = items[targetIdx]?.box_2d;
                if (!b || b.length !== 4) return null;
                return (
                  <button
                    type="button"
                    disabled={isBusy}
                    title="Xóa box và dòng thoại này"
                    onPointerDown={(e) => e.stopPropagation()}
                    onClick={(e) => {
                      e.stopPropagation();
                      onDeleteRow(targetIdx);
                    }}
                    className="absolute z-10 w-5 h-5 rounded-full flex items-center justify-center cursor-pointer disabled:opacity-40 shadow"
                    style={{
                      left: `${b[3] / 10}%`,
                      top: `${b[0] / 10}%`,
                      transform: "translate(-50%, -50%)",
                      background: "#EF4444",
                      color: "#fff",
                    }}
                  >
                    <X className="w-3 h-3" />
                  </button>
                );
              })()}

            {/* Crisp SVG Box Overlay */}
            {isEditMode && (showBoxOverlay || cropMode) && naturalSize.w > 0 && (
              <svg
                viewBox="0 0 1000 1000"
                preserveAspectRatio="none"
                className="absolute inset-0 w-full h-full pointer-events-none"
              >
                {showBoxOverlay &&
                  items.map((item, idx) => {
                    const b = item.box_2d;
                    if (!b || b.length !== 4) return null;
                    const [ymin, xmin, ymax, xmax] = b;
                    const sel = selectedSet.has(idx);
                    const isPrimary = idx === selectedRowIndex;
                    const color = sel ? "#3B82F6" : "#22C55E";
                    return (
                      <g
                        key={`${idx}-${item.id}`}
                        className={cropMode ? "pointer-events-none" : "pointer-events-auto cursor-pointer"}
                        onPointerDown={(e) => {
                          if (!cropMode) e.stopPropagation();
                        }}
                        onClick={(e) => {
                          if (cropMode) return;
                          e.stopPropagation();
                          onSelectRow(idx, {
                            ctrlKey: e.ctrlKey || e.metaKey,
                            shiftKey: e.shiftKey,
                          });
                        }}
                      >
                        <rect
                          x={xmin}
                          y={ymin}
                          width={Math.max(1, xmax - xmin)}
                          height={Math.max(1, ymax - ymin)}
                          fill={
                            isPrimary
                              ? "rgba(59,130,246,0.18)"
                              : sel
                                ? "rgba(59,130,246,0.12)"
                                : "rgba(34,197,94,0.08)"
                          }
                          stroke={color}
                          strokeWidth={isPrimary ? 4 : sel ? 3 : 2.5}
                          vectorEffect="non-scaling-stroke"
                        />
                      </g>
                    );
                  })}

                {cropMode &&
                  pendingCrops.map((b, i) => (
                    <rect
                      key={`crop-${i}`}
                      x={b[1]}
                      y={b[0]}
                      width={b[3] - b[1]}
                      height={b[2] - b[0]}
                      fill="rgba(245,158,11,0.18)"
                      stroke="#F59E0B"
                      strokeWidth={3}
                      strokeDasharray="6 4"
                      vectorEffect="non-scaling-stroke"
                      className="pointer-events-auto cursor-pointer"
                      onContextMenu={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        removeCropAt(i);
                      }}
                    />
                  ))}

                {cropMode && draftCrop && (
                  <rect
                    x={Math.min(draftCrop.x1, draftCrop.x2)}
                    y={Math.min(draftCrop.y1, draftCrop.y2)}
                    width={Math.abs(draftCrop.x2 - draftCrop.x1)}
                    height={Math.abs(draftCrop.y2 - draftCrop.y1)}
                    fill="rgba(245,158,11,0.22)"
                    stroke="#F59E0B"
                    strokeWidth={3}
                    vectorEffect="non-scaling-stroke"
                  />
                )}
              </svg>
            )}

            {/* HTML crisp box number badges & crop deletion badges */}
            {isEditMode && (showBoxOverlay || cropMode) && naturalSize.w > 0 && (
              <div className="absolute inset-0 pointer-events-none">
                {showBoxOverlay &&
                  items.map((item, idx) => {
                    const b = item.box_2d;
                    if (!b || b.length !== 4) return null;
                    const sel = selectedSet.has(idx);
                    const isPrimary = idx === selectedRowIndex;
                    return (
                      <button
                        key={`badge-${idx}-${item.id}`}
                        type="button"
                        onPointerDown={(e) => {
                          if (!cropMode) e.stopPropagation();
                        }}
                        onClick={(e) => {
                          if (cropMode) return;
                          e.stopPropagation();
                          onSelectRow(idx, {
                            ctrlKey: e.ctrlKey || e.metaKey,
                            shiftKey: e.shiftKey,
                          });
                        }}
                        style={{
                          left: `${b[1] / 10}%`,
                          top: `${Math.max(0, b[0] / 10)}%`,
                          transform: b[0] > 35 ? "translateY(-100%)" : "none",
                          background: sel ? "#2563EB" : "#16A34A",
                        }}
                        className={`absolute px-1.5 py-0.5 text-[10px] font-bold text-white rounded-t rounded-br leading-none shadow ${
                          cropMode ? "pointer-events-none opacity-60" : "pointer-events-auto cursor-pointer"
                        } ${isPrimary && effectiveSelectedIndices.length > 1 ? "ring-1 ring-white/90" : ""}`}
                        title="Click chọn dòng thoại • Ctrl+Click chọn nhiều • Shift+Click chọn dải"
                      >
                        {item.id}
                      </button>
                    );
                  })}

                {cropMode &&
                  pendingCrops.map((b, i) => (
                    <div
                      key={`crop-badge-${i}`}
                      onPointerDown={(e) => e.stopPropagation()}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        removeCropAt(i);
                      }}
                      style={{
                        left: `${b[1] / 10}%`,
                        top: `${Math.max(0, b[0] / 10)}%`,
                        transform: b[0] > 35 ? "translateY(-100%)" : "none",
                        background: "#D97706",
                      }}
                      className="absolute pointer-events-auto flex items-center gap-1 px-1.5 py-0.5 text-[10px] font-bold text-white rounded-t rounded-br leading-none shadow"
                    >
                      <span>#{i + 1}</span>
                      <button
                        type="button"
                        onPointerDown={(e) => e.stopPropagation()}
                        onClick={(e) => {
                          e.stopPropagation();
                          removeCropAt(i);
                        }}
                        className="hover:text-red-200 cursor-pointer leading-none px-0.5"
                        title={`Xóa vùng #${i + 1} (hoặc chuột phải)`}
                      >
                        ×
                      </button>
                    </div>
                  ))}
              </div>
            )}
          </div>
        )}

        {/* Crop Confirm Floating Bar */}
        {cropMode && (
          <div
            onPointerDown={(e) => e.stopPropagation()}
            className="absolute bottom-3 left-1/2 -translate-x-1/2 px-3 py-2 rounded-xl border shadow-xl flex items-center gap-2 text-xs whitespace-nowrap"
            style={{ background: "var(--bg-panel)", borderColor: "var(--accent)" }}
          >
            <span className="font-medium">Đã chọn {pendingCrops.length} vùng</span>
            <button
              type="button"
              disabled={pendingCrops.length === 0 || isBusy}
              onClick={() =>
                setTool((t) =>
                  t.mode === "crop" ? { ...t, pending: t.pending.slice(0, -1) } : t
                )
              }
              className="px-2 py-1 rounded-md border disabled:opacity-40 cursor-pointer"
              style={{ borderColor: "var(--border)" }}
              title="Xóa vùng vừa khoanh"
            >
              Hoàn tác
            </button>
            <button
              type="button"
              disabled={pendingCrops.length === 0 || isBusy}
              onClick={() =>
                setTool((t) => (t.mode === "crop" ? { ...t, pending: [] } : t))
              }
              className="px-2 py-1 rounded-md border disabled:opacity-40 cursor-pointer"
              style={{ borderColor: "var(--border)", color: "var(--danger)" }}
              title="Xóa tất cả vùng đã khoanh"
            >
              Xóa hết
            </button>
            <button
              type="button"
              disabled={pendingCrops.length === 0 || isBusy}
              onClick={() => {
                const copy = [...pendingCrops];
                setTool({ mode: "pan", dragging: null });
                onConfirmCropRegions(copy);
              }}
              className="px-2.5 py-1 rounded-md font-semibold disabled:opacity-40 cursor-pointer"
              style={{ background: "var(--accent)", color: "var(--on-accent)" }}
            >
              OCR vùng này
            </button>
            <button
              type="button"
              onClick={() => {
                setTool({ mode: "pan", dragging: null });
              }}
              className="px-2 py-1 rounded-md border cursor-pointer"
              style={{ borderColor: "var(--border)" }}
            >
              Hủy
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
