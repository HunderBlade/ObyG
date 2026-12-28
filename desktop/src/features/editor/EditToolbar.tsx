import { useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Check,
  ChevronDown,
  FileOutput,
  History,
  Languages,
  Minus,
  Plus,
  Redo2,
  RefreshCw,
  RotateCcw,
  Save,
  Settings,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import type { SourceLanguage, TargetLanguage, TranslationViewMode } from "../../api/types";
import type { EditSession } from "../../hooks/useEditSession";
import { useI18n } from "../../lib/i18n";
import { canStepMoveRows } from "../../lib/rowOps";
import { useConfirm } from "../layout/ConfirmDialog";

const MIN_FONT_PX = 12;
const MAX_FONT_PX = 32;
const DEFAULT_FONT_PX = 14;

function clampFontPx(val: number): number {
  if (!Number.isFinite(val)) return DEFAULT_FONT_PX;
  return Math.max(MIN_FONT_PX, Math.min(MAX_FONT_PX, Math.round(val)));
}

interface EditToolbarProps {
  session: EditSession;
  itemCount: number;
  selectedRowIndices: number[];
  canUndo: boolean;
  canRedo: boolean;
  isBusy: boolean;
  isReocring?: boolean;
  canReocr?: boolean;
  hasAnyTranslation: boolean;
  translationEnabled: boolean;
  sourceLanguage?: SourceLanguage;
  targetLanguage?: TargetLanguage;
  fontPx: number;
  viewMode: TranslationViewMode;
  isTranslating: boolean;
  onMove: (delta: -1 | 1) => void;
  onAddRow: () => void;
  onDeleteRow: () => void;
  onOpenTranslateModal: () => void;
  onCancelTranslate?: () => void;
  onCancelReocr?: () => void;
  onChangeFontPx: (px: number) => void;
  onChangeViewMode: (mode: TranslationViewMode) => void;
  onOpenExportSettings: () => void;
}

export function EditToolbar({
  session,
  itemCount,
  selectedRowIndices,
  canUndo,
  canRedo,
  isBusy,
  isReocring = false,
  canReocr = true,
  hasAnyTranslation,
  translationEnabled,
  sourceLanguage = "jp",
  targetLanguage = "vi",
  fontPx,
  viewMode,
  isTranslating,
  onMove,
  onAddRow,
  onDeleteRow,
  onOpenTranslateModal,
  onCancelTranslate,
  onCancelReocr,
  onChangeFontPx,
  onChangeViewMode,
  onOpenExportSettings,
}: EditToolbarProps) {
  const {
    selectedRowIndex,
    showViInToggle,
    rubyVisible,
    editSync,
    savedNotice,
    clearMultiSelect,
    undo,
    redo,
    resetPage,
    reocrPage,
    toggleRuby,
    toggleLanguage,
    saveDraft,
    exportFinal,
    cancelEdit,
  } = session;
  const { t } = useI18n();
  const confirm = useConfirm();
  const [fontDraft, setFontDraft] = useState<string>(String(fontPx));
  const [pageMenuOpen, setPageMenuOpen] = useState(false);
  const pageMenuRef = useRef<HTMLDivElement>(null);
  const pageMenuTriggerRef = useRef<HTMLButtonElement>(null);
  const pageMenuItemsRef = useRef<Array<HTMLButtonElement | null>>([]);

  const srcLabel = sourceLanguage === "auto" ? t("edit.srcLabel") : sourceLanguage.toUpperCase();
  const tgtLabel = targetLanguage.toUpperCase();

  useEffect(() => {
    setFontDraft(String(fontPx));
  }, [fontPx]);

  useEffect(() => {
    if (!pageMenuOpen) return;
    const focusFirst = () => {
      const first = pageMenuItemsRef.current.find((el) => el && !el.disabled);
      first?.focus();
    };
    const raf = window.requestAnimationFrame(focusFirst);
    const onPointerDown = (e: MouseEvent) => {
      if (pageMenuRef.current && !pageMenuRef.current.contains(e.target as Node)) {
        setPageMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setPageMenuOpen(false);
        pageMenuTriggerRef.current?.focus();
      } else if (e.key === "Tab") {
        setPageMenuOpen(false);
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Home" || e.key === "End") {
        const enabled = pageMenuItemsRef.current.filter((el): el is HTMLButtonElement => Boolean(el && !el.disabled));
        if (!enabled.length) return;
        e.preventDefault();
        const curIdx = enabled.indexOf(document.activeElement as HTMLButtonElement);
        let nextIdx = 0;
        if (e.key === "ArrowDown") nextIdx = (curIdx + 1) % enabled.length;
        else if (e.key === "ArrowUp") nextIdx = curIdx <= 0 ? enabled.length - 1 : curIdx - 1;
        else if (e.key === "End") nextIdx = enabled.length - 1;
        enabled[nextIdx]?.focus();
      }
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown, true);
    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown, true);
    };
  }, [pageMenuOpen]);

  const commitFontPx = (raw: string) => {
    const parsed = Number(raw);
    const next = clampFontPx(raw.trim() === "" ? fontPx : parsed);
    setFontDraft(String(next));
    if (next !== fontPx) {
      onChangeFontPx(next);
    }
  };

  const handleConfirmResetPage = async () => {
    setPageMenuOpen(false);
    const ok = await confirm({
      title: t("edit.resetConfirmTitle"),
      message: t("edit.resetConfirmMessage"),
      confirmText: t("edit.resetConfirmBtn"),
      cancelText: t("common.cancel"),
      variant: "danger",
    });
    if (ok) {
      await resetPage();
    }
  };

  const handleConfirmReocrPage = async () => {
    setPageMenuOpen(false);
    if (itemCount > 0) {
      const ok = await confirm({
        title: t("edit.reocrConfirmTitle"),
        message: t("edit.reocrConfirmMessage"),
        confirmText: t("edit.reocrConfirmBtn"),
        cancelText: t("common.cancel"),
        variant: "danger",
      });
      if (!ok) return;
    }
    await reocrPage();
  };

  const canMoveUp = canStepMoveRows(itemCount, selectedRowIndices, -1);
  const canMoveDown = canStepMoveRows(itemCount, selectedRowIndices, 1);
  const multiCount = selectedRowIndices.length;

  const primaryCta: "translate" | "save" | "export" =
    translationEnabled && !hasAnyTranslation && itemCount > 0 && !isTranslating
      ? "translate"
      : editSync === "dirty" || editSync === "error"
      ? "save"
      : "export";

  const showStatusPill = editSync !== "clean" || savedNotice;

  return (
    <>
      {/* Primary Toolbar: grouped <=4 controls per cluster */}
      <div
        className="px-3 py-2 border-b flex items-center justify-between gap-2 flex-wrap shrink-0"
        style={{ borderColor: "var(--border)", background: "var(--bg-panel)" }}
      >
        <div className="flex items-center gap-2 flex-wrap">
          {/* Group 1: History & Row CRUD */}
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => void undo()}
              disabled={!canUndo || isBusy}
              className="obyg-btn p-1.5 rounded-lg border disabled:opacity-40 cursor-pointer transition-colors"
              style={{ borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-main)" }}
              title={t("edit.undo")}
              aria-label={t("edit.undo")}
            >
              <Undo2 className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => void redo()}
              disabled={!canRedo || isBusy}
              className="obyg-btn p-1.5 rounded-lg border disabled:opacity-40 cursor-pointer transition-colors"
              style={{ borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-main)" }}
              title={t("edit.redo")}
              aria-label={t("edit.redo")}
            >
              <Redo2 className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={onAddRow}
              disabled={isBusy}
              className="obyg-btn p-1.5 rounded-lg border disabled:opacity-40 cursor-pointer transition-colors"
              style={{ borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-main)" }}
              title={t("edit.addRow")}
              aria-label={t("edit.addRow")}
            >
              <Plus className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={onDeleteRow}
              disabled={(multiCount === 0 && selectedRowIndex < 0) || isBusy}
              className="obyg-btn p-1.5 rounded-lg border disabled:opacity-40 cursor-pointer transition-colors"
              style={{ borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--danger)" }}
              title={
                multiCount > 1
                  ? t("edit.deleteMulti", { count: multiCount })
                  : t("edit.deleteRow")
              }
              aria-label={
                multiCount > 1
                  ? t("edit.deleteMulti", { count: multiCount })
                  : t("edit.deleteRow")
              }
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="h-4 w-px shrink-0" style={{ background: "var(--border)" }} aria-hidden="true" />

          {/* Group 2: Translate & Page Overflow Menu */}
          <div className="flex items-center gap-1.5">
            {isTranslating && onCancelTranslate ? (
              <button
                type="button"
                onClick={onCancelTranslate}
                className="px-2.5 py-1.5 rounded-lg border text-xs font-semibold cursor-pointer flex items-center gap-1.5 transition-colors"
                style={{ borderColor: "var(--danger)", color: "var(--danger)", background: "var(--bg-input)" }}
              >
                <X className="w-3.5 h-3.5" /> {t("edit.cancelTranslate")}
              </button>
            ) : (
              translationEnabled && (
                <button
                  type="button"
                  onClick={onOpenTranslateModal}
                  disabled={isBusy}
                  className="px-2.5 py-1.5 rounded-lg border text-xs font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1.5 transition-colors"
                  style={
                    primaryCta === "translate"
                      ? { background: "var(--accent)", borderColor: "var(--accent)", color: "var(--on-accent)" }
                      : { borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-main)" }
                  }
                >
                  <Languages className="w-3.5 h-3.5" /> {t("edit.translate")}
                </button>
              )
            )}

            {isReocring && onCancelReocr ? (
              <button
                type="button"
                onClick={onCancelReocr}
                className="px-2.5 py-1.5 rounded-lg border text-xs font-semibold cursor-pointer flex items-center gap-1.5 transition-colors"
                style={{ borderColor: "var(--danger)", color: "var(--danger)", background: "var(--bg-input)" }}
              >
                <X className="w-3.5 h-3.5" /> {t("edit.cancelReocr")}
              </button>
            ) : (
            <div className="relative" ref={pageMenuRef}>
              <button
                ref={pageMenuTriggerRef}
                type="button"
                onClick={() => setPageMenuOpen((v) => !v)}
                aria-haspopup="menu"
                aria-expanded={pageMenuOpen}
                aria-label={t("edit.pageMenuTitle")}
                title={t("edit.pageMenuTitle")}
                className="obyg-btn px-2.5 py-1.5 rounded-lg border text-xs font-medium cursor-pointer flex items-center gap-1 transition-colors"
                style={{ borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-main)" }}
              >
                {isReocring && <RefreshCw className="w-3.5 h-3.5 animate-spin" />}
                <span>{t("edit.pageMenu")}</span>
                <ChevronDown className="w-3.5 h-3.5 opacity-70" />
              </button>

              {pageMenuOpen && (
                <div
                  role="menu"
                  className="absolute left-0 top-full mt-1.5 z-40 min-w-[210px] rounded-xl border shadow-lg p-1.5 flex flex-col gap-0.5"
                  style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
                >
                  <button
                    ref={(el) => {
                      pageMenuItemsRef.current[0] = el;
                    }}
                    type="button"
                    role="menuitem"
                    disabled={isBusy || !canReocr}
                    onClick={() => void handleConfirmReocrPage()}
                    title={canReocr ? t("edit.reocrTitle") : t("edit.reocrDisabled")}
                    className="obyg-btn w-full px-2.5 py-2 rounded-lg text-xs font-medium text-left flex items-center gap-2 disabled:opacity-40 cursor-pointer transition-colors"
                    style={{ color: "var(--text-main)" }}
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${isReocring ? "animate-spin" : ""}`} />
                    <span>{t("edit.reocr")}</span>
                  </button>
                  <button
                    ref={(el) => {
                      pageMenuItemsRef.current[1] = el;
                    }}
                    type="button"
                    role="menuitem"
                    disabled={isBusy}
                    onClick={() => {
                      setPageMenuOpen(false);
                      onOpenExportSettings();
                    }}
                    className="obyg-btn w-full px-2.5 py-2 rounded-lg text-xs font-medium text-left flex items-center gap-2 disabled:opacity-40 cursor-pointer transition-colors"
                    style={{ color: "var(--text-main)" }}
                  >
                    <Settings className="w-3.5 h-3.5" />
                    <span>{t("edit.exportSettings")}</span>
                  </button>
                  <div className="my-1 h-px" style={{ background: "var(--border)" }} aria-hidden="true" />
                  <button
                    ref={(el) => {
                      pageMenuItemsRef.current[2] = el;
                    }}
                    type="button"
                    role="menuitem"
                    disabled={isBusy}
                    onClick={() => void handleConfirmResetPage()}
                    className="obyg-btn w-full px-2.5 py-2 rounded-lg text-xs font-medium text-left flex items-center gap-2 disabled:opacity-40 cursor-pointer transition-colors"
                    style={{ color: "var(--danger)" }}
                  >
                    <History className="w-3.5 h-3.5" />
                    <span>{t("edit.resetPage")}</span>
                  </button>
                </div>
              )}
            </div>
            )}
          </div>
        </div>

        {/* Group 3: Sync Status, Save, Export & Close */}
        <div className="flex items-center gap-1.5">
          {showStatusPill && (
            <span
              role="status"
              aria-live="polite"
              className="text-xs px-2 py-0.5 rounded-full font-medium flex items-center gap-1"
              style={{
                color:
                  editSync === "error"
                    ? "var(--danger)"
                    : editSync === "dirty"
                    ? "var(--warning)"
                    : editSync === "clean" && savedNotice
                    ? "var(--success)"
                    : "var(--text-muted)",
                background: "var(--bg-input)",
              }}
            >
              {editSync === "clean" && savedNotice && <Check className="w-3 h-3" />}
              {editSync === "typing"
                ? t("edit.sync.typing")
                : editSync === "saving"
                ? t("edit.sync.saving")
                : editSync === "error"
                ? t("edit.sync.error")
                : editSync === "dirty"
                ? t("edit.sync.dirty")
                : t("edit.sync.saved")}
            </span>
          )}
          <button
            type="button"
            onClick={() => void saveDraft()}
            disabled={isBusy}
            className="px-2.5 py-1.5 rounded-lg border text-xs font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1.5 transition-colors"
            style={
              primaryCta === "save"
                ? { background: "var(--accent)", borderColor: "var(--accent)", color: "var(--on-accent)" }
                : { borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-main)" }
            }
            title={t("edit.saveDraftTitle")}
          >
            <Save className="w-3.5 h-3.5" /> {t("edit.saveDraft")}
          </button>
          <button
            type="button"
            onClick={() => void exportFinal()}
            disabled={isBusy}
            className="px-2.5 py-1.5 rounded-lg border text-xs font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1.5 transition-colors"
            style={
              primaryCta === "export"
                ? { background: "var(--accent)", borderColor: "var(--accent)", color: "var(--on-accent)" }
                : { borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-main)" }
            }
            title={t("edit.exportAsTitle")}
          >
            <FileOutput className="w-3.5 h-3.5" /> {t("edit.exportAs")}
          </button>
          <button
            type="button"
            onClick={async () => {
              if (editSync === "error") {
                const ok = await confirm({
                  title: t("edit.exitErrorTitle"),
                  message: t("edit.exitErrorMessage"),
                  confirmText: t("edit.exitErrorBtn"),
                  cancelText: t("common.stay"),
                  variant: "danger",
                });
                if (!ok) {
                  return;
                }
              } else if (editSync === "dirty" || editSync === "typing" || editSync === "saving") {
                const ok = await confirm({
                  title: t("edit.exitConfirmTitle"),
                  message: t("edit.exitConfirmMessage"),
                  confirmText: t("edit.exitConfirmBtn"),
                  cancelText: t("common.stay"),
                  variant: "warning",
                });
                if (!ok) {
                  return;
                }
              }
              await cancelEdit(editSync === "error");
            }}
            disabled={isBusy}
            className="obyg-btn px-2.5 py-1.5 rounded-lg border text-xs font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1 transition-colors"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-main)" }}
          >
            <X className="w-3.5 h-3.5" /> {t("edit.close")}
          </button>
        </div>
      </div>

      {/* Contextual Multi-Select Bar (Nhóm chọn) */}
      {multiCount > 1 && (
        <div
          className="px-3 py-1.5 border-b flex items-center justify-between gap-2 text-xs shrink-0"
          style={{ borderColor: "var(--border)", background: "var(--row-selected)" }}
        >
          <span className="font-semibold" style={{ color: "var(--accent)" }}>
            {t("edit.selectedMulti", { count: multiCount })}
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => onMove(-1)}
              disabled={!canMoveUp || isBusy}
              className="obyg-btn p-1 rounded-lg border disabled:opacity-40 cursor-pointer"
              style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-main)" }}
              title={t("edit.moveUp")}
              aria-label={t("edit.moveUp")}
            >
              <ArrowUp className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => onMove(1)}
              disabled={!canMoveDown || isBusy}
              className="obyg-btn p-1 rounded-lg border disabled:opacity-40 cursor-pointer"
              style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-main)" }}
              title={t("edit.moveDown")}
              aria-label={t("edit.moveDown")}
            >
              <ArrowDown className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={onDeleteRow}
              disabled={isBusy}
              className="obyg-btn px-2 py-1 rounded-lg border text-xs font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
              style={{ borderColor: "var(--danger)", background: "var(--bg-panel)", color: "var(--danger)" }}
            >
              <Trash2 className="w-3.5 h-3.5" /> {t("common.delete")}
            </button>
            <button
              type="button"
              onClick={clearMultiSelect}
              className="obyg-btn p-1 rounded-lg border cursor-pointer"
              style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-muted)" }}
              title={t("edit.collapseMulti")}
              aria-label={t("edit.collapseMulti")}
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}

      {/* View Options Sub-bar */}
      <div
        className="px-3 py-1.5 border-b flex items-center justify-between gap-2 text-xs shrink-0 flex-wrap"
        style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
      >
        <div className="flex items-center gap-1.5">
          <span style={{ color: "var(--text-muted)" }}>{t("edit.fontSize")}</span>
          <div
            className="flex items-center rounded-lg border overflow-hidden"
            style={{ borderColor: "var(--border)", background: "var(--bg-panel)" }}
          >
            <button
              type="button"
              disabled={fontPx <= MIN_FONT_PX}
              onClick={() => onChangeFontPx(clampFontPx(fontPx - 1))}
              className="obyg-btn px-1.5 py-1 disabled:opacity-35 cursor-pointer"
              title={t("edit.fontDecrease")}
              aria-label={t("edit.fontDecrease")}
            >
              <Minus className="w-3 h-3" />
            </button>
            <input
              type="number"
              min={MIN_FONT_PX}
              max={MAX_FONT_PX}
              step={1}
              value={fontDraft}
              aria-label={t("edit.fontRangeTitle", { min: MIN_FONT_PX, max: MAX_FONT_PX })}
              onChange={(e) => {
                setFontDraft(e.target.value);
                const parsed = Number(e.target.value);
                if (Number.isFinite(parsed) && parsed >= MIN_FONT_PX && parsed <= MAX_FONT_PX) {
                  onChangeFontPx(Math.round(parsed));
                }
              }}
              onBlur={() => commitFontPx(fontDraft)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  commitFontPx(fontDraft);
                  e.currentTarget.blur();
                }
              }}
              className="w-9 text-center bg-transparent font-semibold selectable tabular-nums [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
              style={{ color: "var(--text-main)" }}
              title={t("edit.fontRangeTitle", { min: MIN_FONT_PX, max: MAX_FONT_PX })}
            />
            <span className="pr-1.5 text-xs" style={{ color: "var(--text-muted)" }}>
              px
            </span>
            <button
              type="button"
              disabled={fontPx >= MAX_FONT_PX}
              onClick={() => onChangeFontPx(clampFontPx(fontPx + 1))}
              className="obyg-btn px-1.5 py-1 disabled:opacity-35 cursor-pointer"
              title={t("edit.fontIncrease")}
              aria-label={t("edit.fontIncrease")}
            >
              <Plus className="w-3 h-3" />
            </button>
          </div>
          <button
            type="button"
            disabled={fontPx === DEFAULT_FONT_PX}
            onClick={() => onChangeFontPx(DEFAULT_FONT_PX)}
            className="obyg-btn p-1 rounded-lg border disabled:opacity-35 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-muted)" }}
            title={t("edit.fontReset", { px: DEFAULT_FONT_PX })}
            aria-label={t("edit.fontReset", { px: DEFAULT_FONT_PX })}
          >
            <RotateCcw className="w-3 h-3" />
          </button>
        </div>

        <div className="flex items-center gap-2">
          {sourceLanguage === "jp" && (
            <button
              type="button"
              onClick={toggleRuby}
              aria-pressed={rubyVisible}
              className="px-2.5 py-1 rounded-lg border text-xs font-medium cursor-pointer transition-colors"
              style={{
                borderColor: rubyVisible ? "var(--accent)" : "var(--border)",
                background: rubyVisible ? "var(--accent)" : "var(--bg-panel)",
                color: rubyVisible ? "var(--on-accent)" : "var(--text-main)",
              }}
              title={t("edit.rubyToggle")}
            >
              {t("edit.rubyLabel")}
            </button>
          )}
          {hasAnyTranslation && (
            <>
              <select
                value={viewMode}
                aria-label={t("edit.viewModeLabel")}
                onChange={(e) => onChangeViewMode(e.target.value as TranslationViewMode)}
                className="px-2 py-1 rounded-lg border text-xs"
                style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
              >
                <option value="toggle">
                  {t("edit.view.toggle", { src: srcLabel, tgt: tgtLabel })}
                </option>
                <option value="split3">{t("edit.view.split3")}</option>
                <option value="interleaved">{t("edit.view.interleaved")}</option>
              </select>
              {viewMode === "toggle" && (
                <button
                  type="button"
                  onClick={toggleLanguage}
                  aria-pressed={showViInToggle}
                  className="px-2.5 py-1 rounded-lg border text-xs font-semibold cursor-pointer transition-colors"
                  style={{
                    borderColor: "var(--accent)",
                    background: "var(--row-selected)",
                    color: "var(--accent)",
                  }}
                  title={t("edit.toggleLangTitle")}
                >
                  {showViInToggle ? tgtLabel : srcLabel}
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </>
  );
}
