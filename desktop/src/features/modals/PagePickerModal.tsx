import { Grid3X3, X } from "lucide-react";
import { thumbnailUrl } from "../../api/api";
import type { ImageFileEntry } from "../../api/types";
import { useI18n } from "../../lib/i18n";

interface Props {
  open: boolean;
  files: ImageFileEntry[];
  currentIndex: number;
  mediaRevision?: number;
  isEditMode: boolean;
  showBoxOverlay: boolean;
  pagesLineCounts: Record<string, number>;
  locked: boolean;
  onClose: () => void;
  onSelectPage: (index: number) => void;
}

export function PagePickerModal({
  open,
  files,
  currentIndex,
  mediaRevision = 0,
  isEditMode,
  showBoxOverlay,
  pagesLineCounts,
  locked,
  onClose,
  onSelectPage,
}: Props) {
  const { t } = useI18n();
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
      <div
        className="w-full max-w-4xl h-[82vh] rounded-xl border shadow-2xl flex flex-col"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div className="px-4 py-3 border-b flex items-center justify-between" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center gap-2 font-semibold text-sm">
            <Grid3X3 className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span>
              {t("pagePicker.title", { count: files.length })}
            </span>
          </div>
          <button type="button" onClick={onClose} className="p-1 rounded hover:opacity-75 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-3 overflow-y-auto flex-1 grid grid-cols-2 sm:grid-cols-4 md:grid-cols-5 gap-2.5">
          {files.map((f) => {
            const active = f.index === currentIndex;
            const lines = pagesLineCounts[String(f.index)];
            return (
              <button
                key={`${mediaRevision}-${f.index}-${f.path}`}
                type="button"
                onClick={() => {
                  if (locked) return;
                  onSelectPage(f.index);
                  onClose();
                }}
                className="p-2 rounded-lg border flex flex-col items-center gap-1.5 text-center transition-all cursor-pointer"
                style={{
                  borderColor: active ? "var(--accent)" : "var(--border)",
                  background: active ? "var(--row-selected)" : "var(--bg-input)",
                }}
              >
                <div className="w-full aspect-[140/198] rounded overflow-hidden bg-black/10 flex items-center justify-center">
                  <img
                    src={thumbnailUrl(
                      f.index,
                      isEditMode && showBoxOverlay,
                      `${mediaRevision}:${f.path}`
                    )}
                    alt={f.name}
                    loading="lazy"
                    className="w-full h-full object-contain"
                  />
                </div>
                <div className="w-full text-[11px] font-medium truncate">
                  {f.index + 1}. {f.name}
                </div>
                {lines !== undefined && (
                  <div className="text-[10px]" style={{ color: "var(--text-muted)" }}>
                    {t("pagePicker.lines", { count: lines })}
                  </div>
                )}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
