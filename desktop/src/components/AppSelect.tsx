import { Check, ChevronDown } from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { createPortal } from "react-dom";

export interface AppSelectOption {
  value: string;
  label: string;
  disabled?: boolean;
  badge?: string;
}

export interface AppSelectProps {
  id?: string;
  value: string;
  options: AppSelectOption[];
  onChange: (value: string) => void;
  disabled?: boolean;
  ariaLabel?: string;
  title?: string;
  className?: string;
  menuClassName?: string;
  size?: "sm" | "md";
  surface?: "input" | "panel";
  placeholder?: string;
}

export interface MenuRectInput {
  left: number;
  top: number;
  bottom: number;
  width: number;
}

export interface MenuPosition {
  left: number;
  top: number;
  width: number;
  maxHeight: number;
  placement: "bottom" | "top";
}

const MENU_GAP = 6;
const VIEWPORT_PAD = 8;
const MAX_MENU_HEIGHT = 260;

export function computeMenuPosition(
  triggerRect: MenuRectInput,
  viewport: { width: number; height: number },
  estimatedHeight: number,
  minWidth?: number,
): MenuPosition {
  const desiredWidth = Math.max(triggerRect.width, minWidth ?? triggerRect.width);
  const width = Math.min(desiredWidth, Math.max(120, viewport.width - VIEWPORT_PAD * 2));
  const rawLeft = triggerRect.left;
  const maxLeft = Math.max(VIEWPORT_PAD, viewport.width - width - VIEWPORT_PAD);
  const left = Math.min(Math.max(VIEWPORT_PAD, rawLeft), maxLeft);

  const spaceBelow = Math.max(0, viewport.height - triggerRect.bottom - MENU_GAP - VIEWPORT_PAD);
  const spaceAbove = Math.max(0, triggerRect.top - MENU_GAP - VIEWPORT_PAD);
  const cappedEstimate = Math.min(Math.max(estimatedHeight, 44), MAX_MENU_HEIGHT);
  const flipUp = spaceBelow < cappedEstimate && spaceAbove > spaceBelow;

  if (flipUp) {
    const maxHeight = Math.min(MAX_MENU_HEIGHT, Math.max(88, spaceAbove));
    const renderedH = Math.min(cappedEstimate, maxHeight);
    return {
      left,
      top: Math.max(VIEWPORT_PAD, triggerRect.top - MENU_GAP - renderedH),
      width,
      maxHeight,
      placement: "top",
    };
  }

  const maxHeight = Math.min(MAX_MENU_HEIGHT, Math.max(88, spaceBelow));
  return {
    left,
    top: triggerRect.bottom + MENU_GAP,
    width,
    maxHeight,
    placement: "bottom",
  };
}

export function findNextEnabledIndex(
  options: readonly Pick<AppSelectOption, "disabled">[],
  startIndex: number,
  delta: 1 | -1,
): number {
  const n = options.length;
  if (n === 0) return -1;
  let idx = startIndex;
  for (let step = 0; step < n; step++) {
    idx = (idx + delta + n) % n;
    if (!options[idx]?.disabled) return idx;
  }
  return -1;
}

export function AppSelect({
  id,
  value,
  options,
  onChange,
  disabled = false,
  ariaLabel,
  title,
  className = "",
  menuClassName = "",
  size = "md",
  surface = "input",
  placeholder = "",
}: AppSelectProps) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [menuPos, setMenuPos] = useState<MenuPosition | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const optionRefs = useRef<Array<HTMLDivElement | null>>([]);
  const listboxId = useId();

  const selectedIndex = options.findIndex((o) => o.value === value);
  const selectedOption = selectedIndex >= 0 ? options[selectedIndex] : undefined;
  const displayLabel = selectedOption?.label ?? (value || placeholder);

  const updatePosition = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const rowHeight = size === "sm" ? 28 : 32;
    const estimated = options.length * rowHeight + 12;
    setMenuPos(
      computeMenuPosition(
        { left: rect.left, top: rect.top, bottom: rect.bottom, width: rect.width },
        { width: window.innerWidth, height: window.innerHeight },
        estimated,
        Math.max(rect.width, size === "sm" ? 160 : 180),
      ),
    );
  }, [options.length, size]);

  const closeMenu = useCallback((restoreFocus: boolean) => {
    setOpen(false);
    setActiveIndex(-1);
    if (restoreFocus) {
      triggerRef.current?.focus();
    }
  }, []);

  const openMenu = useCallback(() => {
    if (disabled) return;
    const initial =
      selectedIndex >= 0 && !options[selectedIndex]?.disabled
        ? selectedIndex
        : findNextEnabledIndex(options, -1, 1);
    setActiveIndex(initial);
    updatePosition();
    setOpen(true);
  }, [disabled, options, selectedIndex, updatePosition]);

  useLayoutEffect(() => {
    if (!open) return;
    updatePosition();
  }, [open, updatePosition]);

  useEffect(() => {
    if (!open) return;
    const el = menuRef.current;
    if (!el) return;
    const actualH = el.scrollHeight;
    const trigger = triggerRef.current;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const nextPos = computeMenuPosition(
      { left: rect.left, top: rect.top, bottom: rect.bottom, width: rect.width },
      { width: window.innerWidth, height: window.innerHeight },
      actualH,
      Math.max(rect.width, size === "sm" ? 160 : 180),
    );
    setMenuPos((prev) =>
      prev &&
      prev.left === nextPos.left &&
      prev.top === nextPos.top &&
      prev.width === nextPos.width &&
      prev.maxHeight === nextPos.maxHeight &&
      prev.placement === nextPos.placement
        ? prev
        : nextPos,
    );
  }, [open, options.length, size]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) {
        return;
      }
      closeMenu(false);
    };
    const onResize = () => closeMenu(false);
    const onScroll = (e: Event) => {
      const target = e.target as Node | null;
      if (target && menuRef.current?.contains(target)) return;
      closeMenu(false);
    };
    document.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open, closeMenu]);

  useEffect(() => {
    if (!open || activeIndex < 0) return;
    optionRefs.current[activeIndex]?.scrollIntoView({ block: "nearest" });
  }, [open, activeIndex]);

  const commitIndex = useCallback(
    (idx: number) => {
      const opt = options[idx];
      if (!opt || opt.disabled) return;
      onChange(opt.value);
      closeMenu(true);
    },
    [options, onChange, closeMenu],
  );

  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return;
    if (!open) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openMenu();
      }
      return;
    }
    switch (e.key) {
      case "Escape":
        e.preventDefault();
        e.stopPropagation();
        closeMenu(true);
        break;
      case "Tab":
        closeMenu(false);
        break;
      case "ArrowDown":
        e.preventDefault();
        setActiveIndex((prev) => findNextEnabledIndex(options, prev < 0 ? -1 : prev, 1));
        break;
      case "ArrowUp":
        e.preventDefault();
        setActiveIndex((prev) =>
          findNextEnabledIndex(options, prev < 0 ? options.length : prev, -1),
        );
        break;
      case "Home":
        e.preventDefault();
        setActiveIndex(findNextEnabledIndex(options, -1, 1));
        break;
      case "End":
        e.preventDefault();
        setActiveIndex(findNextEnabledIndex(options, options.length, -1));
        break;
      case "Enter":
      case " ":
        e.preventDefault();
        if (activeIndex >= 0) commitIndex(activeIndex);
        break;
    }
  };

  const triggerPad = size === "sm" ? "px-2 py-1" : "px-2.5 py-1.5";
  const optionPad = size === "sm" ? "px-2 py-1" : "px-2.5 py-1.5";
  const bgVar = surface === "panel" ? "var(--bg-panel)" : "var(--bg-input)";

  return (
    <>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-activedescendant={
          open && activeIndex >= 0 ? `${listboxId}-opt-${activeIndex}` : undefined
        }
        aria-label={ariaLabel}
        title={title ?? displayLabel}
        disabled={disabled}
        data-open={open ? "true" : undefined}
        onClick={() => (open ? closeMenu(false) : openMenu())}
        onKeyDown={handleKeyDown}
        className={`obyg-select-trigger flex items-center justify-between gap-2 min-w-0 rounded-lg border text-xs text-left cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${triggerPad} ${className}`}
        style={{
          background: bgVar,
          borderColor: "var(--border)",
          color: "var(--text-main)",
        }}
      >
        <span className="truncate flex-1 min-w-0">{displayLabel}</span>
        <ChevronDown
          className={`w-3.5 h-3.5 shrink-0 transition-transform duration-150 ${open ? "rotate-180" : ""}`}
          style={{ color: "var(--text-muted)" }}
        />
      </button>

      {open &&
        menuPos &&
        createPortal(
          <div
            ref={menuRef}
            id={listboxId}
            role="listbox"
            className={`obyg-select-menu rounded-xl p-1.5 overflow-y-auto ${menuClassName}`}
            style={{
              position: "fixed",
              zIndex: 80,
              left: `${menuPos.left}px`,
              top: `${menuPos.top}px`,
              width: `${menuPos.width}px`,
              maxHeight: `${menuPos.maxHeight}px`,
            }}
            onPointerDown={(e) => e.stopPropagation()}
          >
            {options.map((opt, idx) => {
              const isSelected = opt.value === value;
              const isActive = idx === activeIndex;
              return (
                <div
                  key={`${opt.value}-${idx}`}
                  ref={(el) => {
                    optionRefs.current[idx] = el;
                  }}
                  id={`${listboxId}-opt-${idx}`}
                  role="option"
                  aria-selected={isSelected}
                  aria-disabled={opt.disabled || undefined}
                  data-selected={isSelected ? "true" : undefined}
                  data-active={isActive ? "true" : undefined}
                  data-disabled={opt.disabled ? "true" : undefined}
                  onMouseEnter={() => {
                    if (!opt.disabled) setActiveIndex(idx);
                  }}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    if (!opt.disabled) commitIndex(idx);
                  }}
                  className={`obyg-select-option flex items-center justify-between gap-2 rounded-lg text-xs select-none ${optionPad} ${
                    opt.disabled ? "opacity-45 cursor-not-allowed" : "cursor-pointer"
                  }`}
                >
                  <span className={`truncate flex-1 min-w-0 ${isSelected ? "font-medium" : ""}`}>
                    {opt.label}
                  </span>
                  {opt.badge && (
                    <span
                      className="text-[11px] px-1.5 py-0.5 rounded-full shrink-0 font-medium"
                      style={{
                        background: "var(--bg-hover)",
                        color: "var(--text-muted)",
                      }}
                    >
                      {opt.badge}
                    </span>
                  )}
                  {isSelected && (
                    <Check
                      className="w-3.5 h-3.5 shrink-0"
                      style={{ color: "var(--accent)" }}
                    />
                  )}
                </div>
              );
            })}
          </div>,
          document.body,
        )}
    </>
  );
}
