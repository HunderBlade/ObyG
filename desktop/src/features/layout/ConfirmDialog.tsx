import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, X } from "lucide-react";
import { useI18n } from "../../lib/i18n";

export interface ConfirmOptions {
  title: string;
  message: string;
  confirmText?: string;
  cancelText?: string;
  variant?: "warning" | "danger";
}

type ConfirmFn = (options: ConfirmOptions) => Promise<boolean>;

interface PendingConfirm {
  options: ConfirmOptions;
  resolve: (confirmed: boolean) => void;
}

const ConfirmContext = createContext<ConfirmFn | null>(null);
const ConfirmOpenContext = createContext<boolean>(false);

export function useConfirm(): ConfirmFn {
  const ctx = useContext(ConfirmContext);
  if (!ctx) {
    throw new Error("useConfirm must be used within ConfirmProvider");
  }
  return ctx;
}

export function useConfirmOpen(): boolean {
  return useContext(ConfirmOpenContext);
}

export function shouldConfirmOnEnter(
  key: string,
  target: { closest?: (selector: string) => unknown } | null | undefined,
): boolean {
  if (key !== "Enter") return false;
  return !target?.closest?.("button");
}

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const [pending, setPending] = useState<PendingConfirm | null>(null);
  const pendingRef = useRef<PendingConfirm | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const cancelBtnRef = useRef<HTMLButtonElement>(null);
  const confirmBtnRef = useRef<HTMLButtonElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  const settle = useCallback((confirmed: boolean) => {
    const current = pendingRef.current;
    if (!current) return;
    pendingRef.current = null;
    setPending(null);
    const prev = previousFocusRef.current;
    previousFocusRef.current = null;
    current.resolve(confirmed);
    if (prev && prev.isConnected) {
      window.requestAnimationFrame(() => prev.focus());
    }
  }, []);

  const confirm = useCallback<ConfirmFn>((options) => {
    if (pendingRef.current) {
      return Promise.resolve(false);
    }
    return new Promise<boolean>((resolve) => {
      const next: PendingConfirm = { options, resolve };
      pendingRef.current = next;
      setPending(next);
    });
  }, []);

  useEffect(() => {
    if (!pending) return;
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const targetBtn =
      pending.options.variant === "danger" ? cancelBtnRef.current : confirmBtnRef.current;
    const raf = window.requestAnimationFrame(() => {
      targetBtn?.focus();
    });
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        settle(false);
      } else if (e.key === "Enter") {
        const target = e.target instanceof HTMLElement ? e.target : document.activeElement;
        const inDialog =
          target instanceof Node && Boolean(dialogRef.current?.contains(target));
        if (!inDialog) {
          e.preventDefault();
          e.stopPropagation();
          return;
        }
        if (!shouldConfirmOnEnter(e.key, target instanceof HTMLElement ? target : null)) {
          return;
        }
        e.preventDefault();
        e.stopPropagation();
        settle(true);
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener("keydown", onKeyDown, true);
    };
  }, [pending, settle]);

  useEffect(() => {
    return () => {
      if (pendingRef.current) {
        pendingRef.current.resolve(false);
        pendingRef.current = null;
      }
    };
  }, []);

  const variant = pending?.options.variant ?? "warning";
  const isDanger = variant === "danger";

  return (
    <ConfirmContext.Provider value={confirm}>
      <ConfirmOpenContext.Provider value={Boolean(pending)}>
        {children}
      {pending && (
        <div
          className="fixed inset-0 z-[60] bg-black/55 flex items-center justify-center p-4"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) {
              settle(false);
            }
          }}
        >
          <div
            ref={dialogRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="confirm-dialog-title"
            className="w-full max-w-md rounded-xl border shadow-2xl overflow-hidden"
            style={{
              background: "var(--bg-panel)",
              borderColor: "var(--border)",
              color: "var(--text-main)",
            }}
          >
            <div
              className="px-4 py-3 border-b flex items-center justify-between gap-2"
              style={{ borderColor: "var(--border)" }}
            >
              <div className="flex items-center gap-2 font-semibold text-sm min-w-0">
                <AlertTriangle
                  className="w-4 h-4 shrink-0"
                  style={{ color: isDanger ? "var(--danger)" : "var(--warning)" }}
                />
                <span id="confirm-dialog-title" className="truncate">
                  {pending.options.title}
                </span>
              </div>
              <button
                ref={cancelBtnRef}
                type="button"
                onClick={() => settle(false)}
                className="p-1 rounded hover:opacity-75 cursor-pointer shrink-0"
                aria-label={t("common.close")}
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="px-4 py-4 text-xs leading-relaxed whitespace-pre-line" style={{ color: "var(--text-muted)" }}>
              {pending.options.message}
            </div>

            <div
              className="px-4 py-3 border-t flex items-center justify-end gap-2"
              style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            >
              <button
                ref={cancelBtnRef}
                type="button"
                onClick={() => settle(false)}
                className="px-3 py-1.5 rounded-lg border text-xs font-medium hover:opacity-85 cursor-pointer"
                style={{
                  borderColor: "var(--border)",
                  background: "var(--bg-panel)",
                  color: "var(--text-main)",
                }}
              >
                {pending.options.cancelText ?? t("common.cancel")}
              </button>
              <button
                ref={confirmBtnRef}
                type="button"
                onClick={() => settle(true)}
                className="px-3 py-1.5 rounded-lg text-xs font-semibold hover:opacity-90 cursor-pointer"
                style={{
                  background: isDanger ? "var(--danger)" : "var(--accent)",
                  color: "var(--on-accent)",
                }}
              >
                {pending.options.confirmText ?? t("common.confirm")}
              </button>
            </div>
          </div>
        </div>
      )}
      </ConfirmOpenContext.Provider>
    </ConfirmContext.Provider>
  );
}
