import { useMemo, useState } from "react";
import { FileOutput, X } from "lucide-react";
import type { AppConfig, BilingualLineItem } from "../../api/types";
import { useI18n } from "../../lib/i18n";

interface Props {
  config: AppConfig;
  sampleItems: BilingualLineItem[];
  currentPageName?: string;
  onClose: () => void;
  onSave: (patch: Partial<AppConfig>) => Promise<void>;
}

const SOURCE_SUFFIX_BY_LANG: Record<string, string> = {
  jp: "_jap",
  en: "_en",
  zh: "_zh",
  ko: "_ko",
  vi: "_vi",
  auto: "_src",
};

function resolveInitialExportFlags(config: AppConfig): {
  source: boolean;
  vi: boolean;
  bilingual: boolean;
} {
  const hasExplicit =
    typeof config.export_include_source === "boolean" ||
    typeof config.export_include_vi === "boolean" ||
    typeof config.export_include_bilingual === "boolean";
  if (hasExplicit) {
    const source = config.export_include_source ?? true;
    const vi = config.export_include_vi ?? true;
    const bilingual = config.export_include_bilingual ?? true;
    if (source || vi || bilingual) {
      return { source, vi, bilingual };
    }
    return { source: true, vi: true, bilingual: true };
  }
  const mode = config.bilingual_export_mode || "all";
  if (mode === "separate") return { source: true, vi: true, bilingual: false };
  if (mode === "interleaved") return { source: false, vi: false, bilingual: true };
  return { source: true, vi: true, bilingual: true };
}

const FALLBACK_SAMPLE: BilingualLineItem[] = [
  {
    id: 1,
    text: "まあちょっと男前だとは思うけど",
    ruby_text: "まあちょっと男前《おとこまえ》だとは思うけど",
    vi_text: "Ừ thì thấy cũng nam tính đấy",
  },
  { id: 2, text: "おじさんは？", vi_text: "Còn ông chú thì sao?" },
];

export function ExportSettingsModal({
  config,
  sampleItems,
  currentPageName,
  onClose,
  onSave,
}: Props) {
  const { t } = useI18n();
  const initialFlags = resolveInitialExportFlags(config);
  const sourceSuffix = SOURCE_SUFFIX_BY_LANG[config.source_language || "jp"] || "_jap";
  const targetSuffix = config.target_language === "en" ? "_en" : "_vi";
  const [includeSource, setIncludeSource] = useState<boolean>(initialFlags.source);
  const [includeVi, setIncludeVi] = useState<boolean>(initialFlags.vi);
  const [includeBilingual, setIncludeBilingual] = useState<boolean>(initialFlags.bilingual);
  const [jpPrefix, setJpPrefix] = useState<string>(config.export_jp_prefix ?? "// ");
  const [viPrefix, setViPrefix] = useState<string>(config.export_vi_prefix ?? "");
  const [pairSep, setPairSep] = useState<string>(config.export_pair_separator ?? "blank");
  const [includeNumbers, setIncludeNumbers] = useState<boolean>(
    Boolean(config.export_include_line_numbers)
  );
  const [exportFurigana, setExportFurigana] = useState<boolean>(
    Boolean(config.export_furigana)
  );
  const [openFolderOnClose, setOpenFolderOnClose] = useState<boolean>(
    Boolean(config.open_folder_on_close)
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const noneSelected = !includeSource && !includeVi && !includeBilingual;

  const previewText = useMemo(() => {
    const source = sampleItems.some((it) => it.text?.trim() || it.vi_text?.trim())
      ? sampleItems.slice(0, 3)
      : FALLBACK_SAMPLE;
    const pairs: string[] = [];
    let num = 0;
    for (const item of source) {
      const jp = ((exportFurigana ? item.ruby_text || item.text : item.text) || "").trim();
      const vi = (item.vi_text || "").trim() || t("exportModal.samplePlaceholder");
      if (!jp && !vi) continue;
      num += 1;
      const numPrefix = includeNumbers ? `${num}. ` : "";
      const lines: string[] = [];
      if (jp) lines.push(`${numPrefix}${jpPrefix}${jp}`);
      if (vi) lines.push(`${!jp ? numPrefix : ""}${viPrefix}${vi}`);
      pairs.push(lines.join("\n"));
    }
    const joiner =
      pairSep === "none" || pairSep === ""
        ? "\n"
        : pairSep === "blank"
        ? "\n\n"
        : `\n${pairSep}\n`;
    const header = `/${currentPageName || "001.png"}`;
    return pairs.length ? `${header}\n${pairs.join(joiner)}` : header;
  }, [sampleItems, currentPageName, jpPrefix, viPrefix, pairSep, includeNumbers, exportFurigana, t]);

  const handleSave = async () => {
    if (noneSelected) return;
    setSaving(true);
    setError("");
    try {
      await onSave({
        export_include_source: includeSource,
        export_include_vi: includeVi,
        export_include_bilingual: includeBilingual,
        export_jp_prefix: jpPrefix,
        export_vi_prefix: viPrefix,
        export_pair_separator: pairSep,
        export_include_line_numbers: includeNumbers,
        export_furigana: exportFurigana,
        open_folder_on_close: openFolderOnClose,
      });
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="export-settings-modal-title"
        className="w-full max-w-lg rounded-xl border shadow-2xl flex flex-col max-h-[88vh]"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div
          className="px-4 py-3 border-b flex items-center justify-between"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="flex items-center gap-2 font-semibold text-sm">
            <FileOutput className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span id="export-settings-modal-title">{t("exportModal.title")}</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={t("common.close")}
            className="obyg-btn p-1 rounded-lg cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3.5 overflow-y-auto text-xs">
          <div>
            <label className="block font-medium mb-1.5">{t("exportModal.filesLabel")}</label>
            <div className="grid grid-cols-3 gap-2">
              {[
                {
                  checked: includeSource,
                  onChange: setIncludeSource,
                  label: t("exportModal.sourceFile"),
                  desc: `${sourceSuffix}.txt`,
                },
                {
                  checked: includeVi,
                  onChange: setIncludeVi,
                  label: t("exportModal.targetFile"),
                  desc: `${targetSuffix}.txt`,
                },
                {
                  checked: includeBilingual,
                  onChange: setIncludeBilingual,
                  label: t("exportModal.bilingualFile"),
                  desc: "_bilingual.txt",
                },
              ].map((opt) => (
                <label
                  key={opt.desc}
                  className="p-2 rounded-lg border flex items-start gap-2 cursor-pointer select-none"
                  style={{
                    borderColor: opt.checked ? "var(--accent)" : "var(--border)",
                    background: opt.checked ? "var(--row-selected)" : "var(--bg-input)",
                  }}
                >
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={opt.checked}
                    onChange={(e) => opt.onChange(e.target.checked)}
                  />
                  <div>
                    <div className="font-semibold">{opt.label}</div>
                    <div className="text-[10px] mt-0.5 font-mono" style={{ color: "var(--text-muted)" }}>
                      {opt.desc}
                    </div>
                  </div>
                </label>
              ))}
            </div>
            {noneSelected && (
              <div className="text-[11px] mt-1.5" style={{ color: "var(--danger)" }}>
                {t("exportModal.noneError")}
              </div>
            )}
            <div className="text-[11px] mt-1.5" style={{ color: "var(--text-muted)" }}>
              {t("exportModal.note", { suffix: sourceSuffix })}
            </div>
          </div>

          <div className={!includeBilingual ? "opacity-50 space-y-3" : "space-y-3"}>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="font-medium">{t("exportModal.jpPrefix")}</label>
                  <div className="flex gap-1 text-[10px]">
                    {["// ", "[JP] ", ""].map((preset) => (
                      <button
                        key={preset || "empty"}
                        type="button"
                        onClick={() => setJpPrefix(preset)}
                        className="px-1.5 py-0.5 rounded border cursor-pointer"
                        style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
                      >
                        {preset || t("common.empty")}
                      </button>
                    ))}
                  </div>
                </div>
                <input
                  type="text"
                  value={jpPrefix}
                  onChange={(e) => setJpPrefix(e.target.value)}
                  placeholder={t("exportModal.prefixPlaceholder")}
                  className="w-full px-2.5 py-1.5 rounded-lg border outline-none selectable font-mono"
                  style={{
                    background: "var(--bg-input)",
                    borderColor: "var(--border)",
                    color: "var(--text-main)",
                  }}
                />
              </div>

              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="font-medium">{t("exportModal.viPrefix")}</label>
                  <div className="flex gap-1 text-[10px]">
                    {["", "-> ", "[VI] "].map((preset) => (
                      <button
                        key={preset || "empty"}
                        type="button"
                        onClick={() => setViPrefix(preset)}
                        className="px-1.5 py-0.5 rounded border cursor-pointer"
                        style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
                      >
                        {preset || t("common.empty")}
                      </button>
                    ))}
                  </div>
                </div>
                <input
                  type="text"
                  value={viPrefix}
                  onChange={(e) => setViPrefix(e.target.value)}
                  placeholder={`(${t("common.empty").toLowerCase()})`}
                  className="w-full px-2.5 py-1.5 rounded-lg border outline-none selectable font-mono"
                  style={{
                    background: "var(--bg-input)",
                    borderColor: "var(--border)",
                    color: "var(--text-main)",
                  }}
                />
              </div>
            </div>

            <div>
              <div className="flex items-center justify-between mb-1">
                <label className="font-medium">{t("exportModal.pairSep")}</label>
                <div className="flex gap-1 text-[10px]">
                  {[
                    { v: "blank", label: t("exportModal.sepBlank") },
                    { v: "none", label: t("exportModal.sepNone") },
                    { v: "---", label: "---" },
                    { v: "===", label: "===" },
                  ].map((opt) => (
                    <button
                      key={opt.v}
                      type="button"
                      onClick={() => setPairSep(opt.v)}
                      className="px-1.5 py-0.5 rounded border cursor-pointer"
                      style={{
                        borderColor: pairSep === opt.v ? "var(--accent)" : "var(--border)",
                        background: pairSep === opt.v ? "var(--row-selected)" : "var(--bg-input)",
                      }}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>
              <input
                type="text"
                value={pairSep}
                onChange={(e) => setPairSep(e.target.value)}
                placeholder={t("exportModal.sepPlaceholder")}
                className="w-full px-2.5 py-1.5 rounded-lg border outline-none selectable font-mono"
                style={{
                  background: "var(--bg-input)",
                  borderColor: "var(--border)",
                  color: "var(--text-main)",
                }}
              />
            </div>

            <label className="flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={includeNumbers}
                onChange={(e) => setIncludeNumbers(e.target.checked)}
              />
              <span>{t("exportModal.lineNumbers")}</span>
            </label>
          </div>

          <label
            className="flex items-start gap-2 p-2.5 rounded-lg border cursor-pointer select-none"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <input
              type="checkbox"
              className="mt-0.5"
              checked={exportFurigana}
              onChange={(e) => setExportFurigana(e.target.checked)}
            />
            <div>
              <div className="font-medium">{t("exportModal.furigana")}</div>
              <div className="text-[11px] mt-0.5" style={{ color: "var(--text-muted)" }}>
                {t("exportModal.furiganaDesc")}
              </div>
            </div>
          </label>

          <label
            className="flex items-start gap-2 p-2.5 rounded-lg border cursor-pointer select-none"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <input
              type="checkbox"
              className="mt-0.5"
              checked={openFolderOnClose}
              onChange={(e) => setOpenFolderOnClose(e.target.checked)}
            />
            <div>
              <div className="font-medium">{t("exportModal.openFolder")}</div>
              <div className="text-[11px] mt-0.5" style={{ color: "var(--text-muted)" }}>
                {t("exportModal.openFolderDesc")}
              </div>
            </div>
          </label>

          <div>
            <div className="font-medium mb-1" style={{ color: "var(--text-muted)" }}>
              {t("exportModal.preview")}
            </div>
            <pre
              className="p-2.5 rounded-lg border font-mono text-[11px] leading-5 overflow-x-auto max-h-40 whitespace-pre-wrap selectable"
              style={{
                background: "var(--bg-input)",
                borderColor: "var(--border)",
                color: "var(--text-main)",
              }}
            >
              {previewText}
            </pre>
          </div>
          {error && (
            <div role="alert" className="text-xs px-2.5 py-1.5 rounded-lg border" style={{ borderColor: "var(--danger)", color: "var(--danger)" }}>
              {error}
            </div>
          )}
        </div>

        <div
          className="px-4 py-3 border-t flex justify-end gap-2"
          style={{ borderColor: "var(--border)" }}
        >
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 rounded-lg border text-xs cursor-pointer"
            style={{ borderColor: "var(--border)" }}
          >
            {t("common.cancel")}
          </button>
          <button
            type="button"
            disabled={saving || noneSelected}
            onClick={handleSave}
            className="px-4 py-1.5 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-50"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            {saving ? t("common.saving") : t("exportModal.save")}
          </button>
        </div>
      </div>
    </div>
  );
}
