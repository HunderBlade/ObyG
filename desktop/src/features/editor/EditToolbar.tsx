import { useEffect, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Check,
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
import type { EditSyncStatus, SourceLanguage, TranslationViewMode } from "../../api/types";
import { canStepMoveRows } from "../../lib/rowOps";
import { useConfirm } from "../layout/ConfirmDialog";

export const MIN_FONT_PX = 10;
export const MAX_FONT_PX = 32;
export const DEFAULT_FONT_PX = 14;

export function clampFontPx(val: number): number {
  if (!Number.isFinite(val)) return DEFAULT_FONT_PX;
  return Math.max(MIN_FONT_PX, Math.min(MAX_FONT_PX, Math.round(val)));
}

interface EditToolbarProps {
  itemCount: number;
  selectedRowIndex: number;
  selectedRowIndices: number[];
  canUndo: boolean;
  canRedo: boolean;
  isBusy: boolean;
  canReocr?: boolean;
  hasAnyTranslation: boolean;
  translationEnabled: boolean;
  sourceLanguage?: SourceLanguage;
  fontPx: number;
  viewMode: TranslationViewMode;
  showViInToggle: boolean;
  rubyVisible: boolean;
  editSync: EditSyncStatus;
  isTranslating: boolean;
  flushPendingTyping: () => Promise<void>;
  onMove: (delta: -1 | 1) => void;
  onAddRow: () => void;
  onDeleteRow: () => void;
  onClearMultiSelect: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onResetPage: () => void;
  onReocrPage: () => void;
  onOpenTranslateModal: () => void;
  onCancelTranslate?: () => void;
  onToggleRuby: () => void;
  onChangeFontPx: (px: number) => void;
  onChangeViewMode: (mode: TranslationViewMode) => void;
  onToggleLanguage: () => void;
  onSaveDraft: () => void;
  onSaveAndClose: () => void;
  onCancelEdit: () => void;
  onOpenExportSettings: () => void;
}

export function EditToolbar({
  itemCount,
  selectedRowIndex,
  selectedRowIndices,
  canUndo,
  canRedo,
  isBusy,
  canReocr = true,
  hasAnyTranslation,
  translationEnabled,
  sourceLanguage = "jp",
  fontPx,
  viewMode,
  showViInToggle,
  rubyVisible,
  editSync,
  isTranslating,
  flushPendingTyping,
  onMove,
  onAddRow,
  onDeleteRow,
  onClearMultiSelect,
  onUndo,
  onRedo,
  onResetPage,
  onReocrPage,
  onOpenTranslateModal,
  onCancelTranslate,
  onToggleRuby,
  onChangeFontPx,
  onChangeViewMode,
  onToggleLanguage,
  onSaveDraft,
  onSaveAndClose,
  onCancelEdit,
  onOpenExportSettings,
}: EditToolbarProps) {
  const confirm = useConfirm();
  const [fontDraft, setFontDraft] = useState<string>(String(fontPx));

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
            title="Chuyển dòng thoại lên (Ctrl+Up)"
          >
            <ArrowUp className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => onMove(1)}
            disabled={!canMoveDown || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Chuyển dòng thoại xuống (Ctrl+Down)"
          >
            <ArrowDown className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={async () => {
              await flushPendingTyping();
              onUndo();
            }}
            disabled={!canUndo || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Hoàn tác (Ctrl+Z)"
          >
            <Undo2 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={async () => {
              await flushPendingTyping();
              onRedo();
            }}
            disabled={!canRedo || isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Làm lại (Ctrl+Y)"
          >
            <Redo2 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={onAddRow}
            disabled={isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Thêm dòng thoại"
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
                ? `Xóa ${multiCount} dòng thoại (Ctrl+Delete)`
                : "Xóa dòng thoại (Ctrl+Delete)"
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
              <span>Đã chọn {multiCount} dòng thoại</span>
              <button
                type="button"
                onClick={onClearMultiSelect}
                className="hover:opacity-75 cursor-pointer leading-none"
                title="Thu gọn chọn 1 dòng thoại (Esc)"
              >
                <X className="w-3 h-3" />
              </button>
            </span>
          )}
          <button
            type="button"
            onClick={onResetPage}
            disabled={isBusy}
            className="px-2 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <RotateCcw className="w-3 h-3" /> Đặt lại
          </button>
          <button
            type="button"
            onClick={onReocrPage}
            disabled={isBusy || !canReocr}
            className="px-2 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title={canReocr ? "Re-OCR trang hiện tại" : "Không có ảnh gốc (chế độ chỉ văn bản)"}
          >
            <RefreshCw className={`w-3 h-3 ${isBusy ? "animate-spin" : ""}`} /> Re-OCR
          </button>
          {isTranslating && onCancelTranslate && (
            <button
              type="button"
              onClick={onCancelTranslate}
              className="px-2 py-1 rounded-md border text-[11px] font-semibold cursor-pointer flex items-center gap-1"
              style={{ borderColor: "var(--danger)", color: "var(--danger)" }}
            >
              <X className="w-3 h-3" /> Hủy dịch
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
              <Languages className="w-3 h-3" /> Dịch
            </button>
          )}
          {sourceLanguage === "jp" && (
            <button
              type="button"
              onClick={onToggleRuby}
              className="px-2 py-1 rounded-md border text-[11px] font-medium cursor-pointer"
              style={{
                borderColor: rubyVisible ? "var(--accent)" : "var(--border)",
                background: rubyVisible ? "var(--accent)" : "var(--bg-input)",
                color: rubyVisible ? "var(--on-accent)" : "var(--text-main)",
              }}
              title="Hiện/ẩn furigana khi xem trong Edit Mode (không ảnh hưởng file xuất)"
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
                ? "Đang gõ..."
                : editSync === "saving"
                ? "Đang lưu..."
                : "Chưa xuất .txt"}
            </span>
          )}
          <button
            type="button"
            onClick={onOpenExportSettings}
            disabled={isBusy}
            className="p-1.5 rounded-md border disabled:opacity-40 cursor-pointer"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Cài đặt xuất file so le / typeset"
          >
            <Settings className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={async () => {
              await flushPendingTyping();
              onSaveDraft();
            }}
            disabled={isBusy}
            className="px-2.5 py-1 rounded-md border text-[11px] font-medium disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            title="Lưu nháp (Ctrl+S)"
          >
            <Save className="w-3 h-3" /> Lưu
          </button>
          <button
            type="button"
            onClick={async () => {
              await flushPendingTyping();
              onSaveAndClose();
            }}
            disabled={isBusy}
            className="px-2.5 py-1 rounded-md text-[11px] font-semibold disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            <Check className="w-3 h-3" /> Lưu &amp; Đóng
          </button>
          <button
            type="button"
            onClick={async () => {
              await flushPendingTyping();
              if (editSync === "dirty" || editSync === "typing") {
                const ok = await confirm({
                  title: "Thoát Edit Mode?",
                  message:
                    "Bạn có chỉnh sửa chưa xuất ra file .txt (checkpoint vẫn được tự động lưu). Bạn có chắc muốn thoát Edit Mode?",
                  confirmText: "Thoát Edit Mode",
                  cancelText: "Ở lại",
                  variant: "warning",
                });
                if (!ok) {
                  return;
                }
              }
              onCancelEdit();
            }}
            disabled={isBusy}
            className="px-2 py-1 rounded-md border text-[11px] disabled:opacity-40 cursor-pointer flex items-center gap-1"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <X className="w-3 h-3" /> Hủy
          </button>
        </div>
      </div>

      {/* View Options Sub-bar */}
      <div
        className="px-3 py-1.5 border-b flex items-center justify-between gap-2 text-[11px] shrink-0"
        style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
      >
        <div className="flex items-center gap-1.5">
          <span style={{ color: "var(--text-muted)" }}>Cỡ chữ:</span>
          <div
            className="flex items-center rounded-md border overflow-hidden"
            style={{ borderColor: "var(--border)", background: "var(--bg-panel)" }}
          >
            <button
              type="button"
              disabled={fontPx <= MIN_FONT_PX}
              onClick={() => onChangeFontPx(clampFontPx(fontPx - 1))}
              className="px-1.5 py-1 hover:opacity-80 disabled:opacity-35 cursor-pointer"
              title="Giảm 1px"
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
              title={`Cỡ chữ (${MIN_FONT_PX}–${MAX_FONT_PX}px)`}
            />
            <span className="pr-1 text-[10px]" style={{ color: "var(--text-muted)" }}>
              px
            </span>
            <button
              type="button"
              disabled={fontPx >= MAX_FONT_PX}
              onClick={() => onChangeFontPx(clampFontPx(fontPx + 1))}
              className="px-1.5 py-1 hover:opacity-80 disabled:opacity-35 cursor-pointer"
              title="Tăng 1px"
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
            title={`Đặt lại ${DEFAULT_FONT_PX}px`}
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
                  Đổi {sourceLanguage === "auto" ? "Gốc" : sourceLanguage.toUpperCase()}/VI
                </option>
                <option value="split3">3 cột</option>
                <option value="interleaved">So le</option>
              </select>
              {viewMode === "toggle" && (
                <button
                  type="button"
                  onClick={onToggleLanguage}
                  className="px-2 py-0.5 rounded-md border font-semibold cursor-pointer"
                  style={{
                    borderColor: "var(--accent)",
                    background: "var(--row-selected)",
                    color: "var(--accent)",
                  }}
                  title="Đổi ngôn ngữ (Ctrl+T)"
                >
                  {showViInToggle
                    ? "VI"
                    : sourceLanguage === "auto"
                      ? "Gốc"
                      : sourceLanguage.toUpperCase()}
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </>
  );
}
