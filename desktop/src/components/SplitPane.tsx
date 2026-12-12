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

export function SplitPane({ ratio, resizable, onRatioCommit, left, right }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [liveRatio, setLiveRatio] = useState(ratio);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    if (!dragging) {
      setLiveRatio(ratio);
    }
  }, [ratio, dragging]);

  const clampRatio = (clientX: number): number => {
    const el = containerRef.current;
    if (!el) return liveRatio;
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
    if (!dragging) return;
    const onMove = (e: PointerEvent) => {
      setLiveRatio(clampRatio(e.clientX));
    };
    const onUp = (e: PointerEvent) => {
      setDragging(false);
      const finalRatio = clampRatio(e.clientX);
      setLiveRatio(finalRatio);
      onRatioCommit(finalRatio);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("blur", () => setDragging(false));
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, [dragging, onRatioCommit]);

  const activeRatio = resizable ? liveRatio : 0.52;

  return (
    <div ref={containerRef} className="flex-1 min-h-0 flex p-3 gap-0 overflow-hidden">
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
          if (!resizable) return;
          e.preventDefault();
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
