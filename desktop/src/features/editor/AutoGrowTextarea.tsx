import { useCallback, useEffect, useLayoutEffect, useRef } from "react";
import type { TranslationViewMode } from "../../api/types";

interface AutoGrowTextareaProps
  extends Omit<React.TextareaHTMLAttributes<HTMLTextAreaElement>, "rows"> {
  inputRef?: (el: HTMLTextAreaElement | null) => void;
  fontPx: number;
  viewMode: TranslationViewMode;
}

export function AutoGrowTextarea({
  inputRef,
  fontPx,
  viewMode,
  value,
  className = "",
  style,
  ...rest
}: AutoGrowTextareaProps) {
  const localRef = useRef<HTMLTextAreaElement | null>(null);

  const syncHeight = useCallback(() => {
    const el = localRef.current;
    if (!el) return;
    el.style.height = "0px";
    el.style.height = `${el.scrollHeight}px`;
  }, []);

  useLayoutEffect(() => {
    syncHeight();
  }, [value, fontPx, viewMode, syncHeight]);

  useEffect(() => {
    const el = localRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => syncHeight());
    ro.observe(el);
    return () => ro.disconnect();
  }, [syncHeight]);

  return (
    <textarea
      ref={(el) => {
        localRef.current = el;
        inputRef?.(el);
      }}
      rows={1}
      spellCheck={false}
      value={value}
      className={`overflow-hidden resize-none ${className}`}
      style={{ fontSize: `${fontPx}px`, lineHeight: 1.35, ...style }}
      {...rest}
    />
  );
}
