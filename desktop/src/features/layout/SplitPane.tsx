import { useEffect, useRef, useState, type ReactNode } from "react";

interface Props {
  ratio: number;
  resizable: boolean;
  onRatioCommit: (ratio: number) => void;
  left: ReactNode;
  right: ReactNode;
}

const MIN_PANE_PX = 320;
const MIN_RATIO = 0.25;
const MAX_RATIO = 0.75;
const RATIO_EPSILON = 1e-4;

export function SplitPane({ ratio, resizable, onRatioCommit, left, right }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [liveRatio, setLiveRatio] = useState(ratio);
  const [dragging, setDragging] = useState(false);

  const draggingRef = useRef(false);
  const liveRatioRef = useRef(ratio);
  const pendingCommitRef = useRef<number | null>(null);
  const onRatioCommitRef = useRef(onRatioCommit);
  onRatioCommitRef.current = onRatioCommit;

  useEffect(() => {
    if (draggingRef.current) return;
    if (pendingCommitRef.current !== null) {
      if (Math.abs(ratio - pendingCommitRef.current) < RATIO_EPSILON) {
        pendingCommitRef.current = null;
      }
      return;
    }
    liveRatioRef.current = ratio;
    setLiveRatio(ratio);
  }, [ratio]);

  const clampRatio = (clientX: number): number => {
    const el = containerRef.current;
    if (!el) return liveRatioRef.current;
    const rect = el.getBoundingClientRect();
    const avail = rect.width - 12;
    if (avail <= 2 * MIN_PANE_PX) return 0.5;
    const pxMin = MIN_PANE_PX / avail;
    const low = Math.max(MIN_RATIO, pxMin);
    const high = Math.min(MAX_RATIO, 1 - pxMin);
    const raw = (clientX - rect.left - 6) / avail;
    return Math.round(Math.max(low, Math.min(high, raw)) * 10000) / 10000;
  };

  useEffect(() => {
    draggingRef.current = dragging;
    if (!dragging) return;

    const onMove = (e: PointerEvent) => {
      const next = clampRatio(e.clientX);
      liveRatioRef.current = next;
      setLiveRatio(next);
    };
    const onUp = (e: PointerEvent) => {
      const finalRatio = clampRatio(e.clientX);
      liveRatioRef.current = finalRatio;
      pendingCommitRef.current = finalRatio;
      draggingRef.current = false;
      setLiveRatio(finalRatio);
      setDragging(false);
      onRatioCommitRef.current(finalRatio);
    };
    const onCancel = () => {
      draggingRef.current = false;
      setDragging(false);
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
    window.addEventListener("blur", onCancel);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      window.removeEventListener("blur", onCancel);
    };
  }, [dragging]);

  const activeRatio = resizable ? liveRatio : 0.52;

  return (
    <div
      ref={containerRef}
      className={`flex-1 min-h-0 flex p-3 gap-0 overflow-hidden ${dragging ? "select-none" : ""}`}
    >
      <div
        className="min-w-0 min-h-0 flex flex-col rounded-xl border overflow-hidden"
        style={{
          width: `calc(${(activeRatio * 100).toFixed(3)}% - 6px)`,
          background: "var(--bg-panel)",
          borderColor: "var(--border)",
        }}
      >
        {left}
      </div>

      <div
        role={resizable ? "separator" : undefined}
        onPointerDown={(e) => {
          if (!resizable || e.button !== 0) return;
          e.preventDefault();
          draggingRef.current = true;
          setDragging(true);
        }}
        className={`w-3 shrink-0 flex items-center justify-center ${
          resizable ? "cursor-col-resize group" : ""
        }`}
      >
        {resizable && (
          <div
            className="w-1 h-14 rounded-full transition-colors"
            style={{
              background: dragging ? "var(--accent)" : "var(--border)",
            }}
          />
        )}
      </div>

      <div
        className="flex-1 min-w-0 min-h-0 flex flex-col rounded-xl border overflow-hidden"
        style={{
          background: "var(--bg-panel)",
          borderColor: "var(--border)",
        }}
      >
        {right}
      </div>
    </div>
  );
}
