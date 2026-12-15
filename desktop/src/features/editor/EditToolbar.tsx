import { useEffect, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  FileOutput,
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

const MIN_FONT_PX = 10;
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
  onChangeFontPx,
  onChangeViewMode,
  onOpenExportSettings,
}: EditToolbarProps) {
  const {
    selectedRowIndex,
    showViInToggle,
    rubyVisible,
    editSync,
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
  const srcLabel = sourceLanguage === "auto" ? t("edit.srcLabel") : sourceLanguage.toUpperCase();
  const tgtLabel = targetLanguage.toUpperCase();

  useEffect(() => {
    setFontDraft(String(fontPx));
  }, [fontPx]);

  const commitFontPx = (raw: string) => {
    const parsed = Number(raw);
    const next = clampFontPx(raw.trim() === "" ? fontPx : parsed);
    setFontDraft(String(next));
    if (next !== fontPx) {
      onChangeFontPx(next);
    }
  };

  const canMoveUp = canStepMoveRows(itemCount, selectedRowIndices, -1);
  const canMoveDown = canStepMoveRows(itemCount, selectedRowIndices, 1);
  const multiCount = selectedRowIndices.length;

  return (
    <>
      {/* Primary Toolbar */}
      <div
        className="px-2.5 py-2 border-b flex items-center justify-between gap-2 flex-wrap shrink-0"
        style={{ borderColor: "var(--border)", background: "var(--bg-panel)" }}
      >
        <div className="flex items-center gap-1 flex-wrap">
          <button
            type="button"
            onClick={() => onMove(-1)}
            disabled={!canMoveUp || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={t("edit.moveUp")}
          >
            <ArrowUp className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => onMove(1)}
            disabled={!canMoveDown || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={t("edit.moveDown")}
          >
            <ArrowDown className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => void undo().catch(() => {})}
            disabled={!canUndo || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={t("edit.undo")}
          >
            <Undo2 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => void redo().catch(() => {})}
            disabled={!canRedo || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={t("edit.redo")}
          >
            <Redo2 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={onAddRow}
            disabled={isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={t("edit.addRow")}
          >
            <Plus className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={onDeleteRow}
            disabled={(multiCount === 0 && selectedRowIndex < 0) || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={
              multiCount > 1
                ? t("edit.deleteMulti", { count: multiCount })
                : t("edit.deleteRow")
            }
          >
            <Trash2 className="w-3.5 h-3.5" />
          </button>
          {multiCount > 1 && (
            <span
              className="px-2 py-0.5 rounded-md border text-[11px] font-semibold flex items-center gap-1"
              style={{
                borderColor: "var(--accent)",
                background: "var(--row-selected)",
                color: "var(--accent)",
              }}
            >
              <span>{t("edit.selectedMulti", { count: multiCount })}</span>
              <button
                type="button"
                onClick={clearMultiSelect}
                className="hover:opacity-75 cursor-pointer leading-none"
                title={t("edit.collapseMulti")}
              >
                <X className="w-3 h-3" />
              </button>
            </span>
          )}
          <button
            type="button"
            onClick={() => void resetPage().catch(() => {})}
            disabled={isBusy}
            className="px-2 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <RotateCcw className="w-3 h-3" /> {t("edit.resetPage")}
          </button>
          <button
            type="button"
            onClick={() => void reocrPage().catch(() => {})}
            disabled={isBusy || !canReocr}
            className="px-2 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={canReocr ? t("edit.reocrTitle") : t("edit.reocrDisabled")}
          >
            <RefreshCw className={`w-3 h-3 ${isBusy ? "animate-spin" : ""}`} /> {t("edit.reocr")}
          </button>
          {isTranslating && onCancelTranslate && (
            <button
              type="button"
              onClick={onCancelTranslate}
              className="px-2 py-1 rounded-md border text-[11px] font-semibold cursor-pointer flex items-center gap-1"
              style={{ borderColor: "var(--danger)", color: "var(--danger)" }}
            >
              <X className="w-3 h-3" /> {t("edit.cancelTranslate")}
            </button>
          )}
          {translationEnabled && (
            <button
              type="button"
              onClick={onOpenTranslateModal}
              disabled={isBusy}
              className="px-2 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
              style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            >
              <Languages className="w-3 h-3" /> {t("edit.translate")}
            </button>
          )}
          {sourceLanguage === "jp" && (
            <button
              type="button"
              onClick={toggleRuby}
              className="px-2 py-1 rounded-md border text-[11px] font-medium cursor-pointer"
              style={{
                borderColor: rubyVisible ? "var(--accent)" : "var(--border)",
                background: rubyVisible ? "var(--accent)" : "var(--bg-input)",
                color: rubyVisible ? "var(--on-accent)" : "var(--text-main)",
              }}
              title={t("edit.rubyToggle")}
            >
              ふりがな
            </button>
          )}
        </div>

        {/* Save / Close */}
        <div className="flex items-center gap-1.5">
          {editSync !== "clean" && (
            <span
              className="text-[10px] px-1.5 py-0.5 rounded font-medium"
              style={{
                color: editSync === "dirty" ? "var(--warning)" : "var(--text-muted)",
                background: "var(--bg-input)",
              }}
            >
              {editSync === "typing"
                ? t("edit.sync.typing")
                : editSync === "saving"
                ? t("edit.sync.saving")
                : t("edit.sync.dirty")}
            </span>
          )}
          <button
            type="button"
            onClick={onOpenExportSettings}
            disabled={isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={t("edit.exportSettings")}
          >
            <Settings className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => void saveDraft().catch(() => {})}
            disabled={isBusy}
            className="px-2.5 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={t("edit.saveDraftTitle")}
          >
            <Save className="w-3 h-3" /> {t("edit.saveDraft")}
          </button>
          <button
            type="button"
            onClick={() => void exportFinal().catch(() => {})}
            disabled={isBusy}
            className="px-2.5 py-1 rounded-md text-[11px] font-semibold disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
            title={t("edit.exportAsTitle")}
          >
            <FileOutput className="w-3 h-3" /> {t("edit.exportAs")}
          </button>
          <button
            type="button"
            onClick={async () => {
              if (editSync !== "clean") {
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
              await cancelEdit().catch(() => {});
            }}
            disabled={isBusy}
            className="px-2 py-1 rounded-md border text-[11px] disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <X className="w-3 h-3" /> {t("edit.close")}
          </button>
        </div>
      </div>

      {/* View Options Sub-bar */}
      <div
        className="px-3 py-1.5 border-b flex items-center justify-between gap-2 text-[11px] shrink-0"
        style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
      >
        <div className="flex items-center gap-1.5">
          <span style={{ color: "var(--text-muted)" }}>{t("edit.fontSize")}</span>
          <div
            className="flex items-center rounded-md border overflow-hidden"
            style={{ borderColor: "var(--border)", background: "var(--bg-panel)" }}
          >
            <button
              type="button"
              disabled={fontPx <= MIN_FONT_PX}
              onClick={() => onChangeFontPx(clampFontPx(fontPx - 1))}
              className="px-1.5 py-1 hover:opacity-80 disabled:opacity-35 cursor-pointer"
              title={t("edit.fontDecrease")}
            >
              <Minus className="w-3 h-3" />
            </button>
            <input
              type="number"
              min={MIN_FONT_PX}
              max={MAX_FONT_PX}
              step={1}
              value={fontDraft}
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
              className="w-9 text-center bg-transparent outline-none font-semibold selectable [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
              style={{ color: "var(--text-main)" }}
              title={t("edit.fontRangeTitle", { min: MIN_FONT_PX, max: MAX_FONT_PX })}
            />
            <span className="pr-1 text-[10px]" style={{ color: "var(--text-muted)" }}>
              px
            </span>
            <button
              type="button"
              disabled={fontPx >= MAX_FONT_PX}
              onClick={() => onChangeFontPx(clampFontPx(fontPx + 1))}
              className="px-1.5 py-1 hover:opacity-80 disabled:opacity-35 cursor-pointer"
              title={t("edit.fontIncrease")}
            >
              <Plus className="w-3 h-3" />
            </button>
          </div>
          <button
            type="button"
            disabled={fontPx === DEFAULT_FONT_PX}
            onClick={() => onChangeFontPx(DEFAULT_FONT_PX)}
            className="p-1 rounded-md border hover:opacity-80 disabled:opacity-35 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-muted)" }}
            title={t("edit.fontReset", { px: DEFAULT_FONT_PX })}
          >
            <RotateCcw className="w-3 h-3" />
          </button>
        </div>

        <div className="flex items-center gap-2">
          {hasAnyTranslation && (
            <>
              <select
                value={viewMode}
                onChange={(e) => onChangeViewMode(e.target.value as TranslationViewMode)}
                className="px-2 py-0.5 rounded-md border outline-none"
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
                  className="px-2 py-0.5 rounded-md border font-semibold cursor-pointer"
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
