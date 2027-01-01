import { useEffect, useState } from "react";
import { FileText, Languages, RefreshCw, X } from "lucide-react";
import type {
  AgyModelsStatus,
  ModelOption,
  SourceLanguage,
  TargetLanguage,
  TranslationProvider,
} from "../../api/types";
import { useI18n } from "../../lib/i18n";

interface Props {
  open: boolean;
  currentPageIndex: number;
  defaultScope?: "chapter" | "page";
  sourceLanguage?: SourceLanguage;
  defaultTargetLanguage?: TargetLanguage;
  defaultProvider?: TranslationProvider;
  defaultAgyModel?: string;
  agyStatus: AgyModelsStatus | null;
  loadingAgyModels: boolean;
  onEnsureAgyModels: () => Promise<void>;
  onRefreshAgyModels: () => Promise<AgyModelsStatus>;
  honorificsMode: string;
  defaultContext: string;
  models: ModelOption[];
  defaultModel: string;
  defaultThinking: string;
  onClose: () => void;
  onStart: (params: {
    scope: "chapter" | "page";
    page_index?: number;
    target_language: TargetLanguage;
    context_text: string;
    honorifics_mode: string;
    model: string;
    thinking: string;
    translation_provider: TranslationProvider;
  }) => Promise<unknown> | void;
}

const THINKING_FALLBACK = ["minimal", "low", "medium", "high", "xhigh"];

export function TranslateModal({
  open,
  currentPageIndex,
  defaultScope = "chapter",
  sourceLanguage = "jp",
  defaultTargetLanguage = "vi",
  defaultProvider = "default",
  defaultAgyModel = "gemini-helium-high",
  agyStatus,
  loadingAgyModels,
  onEnsureAgyModels,
  onRefreshAgyModels,
  honorificsMode,
  defaultContext,
  models,
  defaultModel,
  defaultThinking,
  onClose,
  onStart,
}: Props) {
  const { t } = useI18n();
  const [scope, setScope] = useState<"chapter" | "page">(defaultScope);
  const [targetLanguage, setTargetLanguage] = useState<TargetLanguage>(defaultTargetLanguage);
  const [provider, setProvider] = useState<TranslationProvider>(defaultProvider);
  const [agyModel, setAgyModel] = useState(defaultAgyModel || "gemini-helium-high");
  const [honorifics, setHonorifics] = useState(honorificsMode || "drop");
  const [model, setModel] = useState(defaultModel);
  const [thinking, setThinking] = useState(defaultThinking);
  const [contextText, setContextText] = useState(defaultContext || "");
  const [contextName, setContextName] = useState("");
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");

  const isAgy = provider === "agy_cli";
  const agyModels = agyStatus?.models ?? [];

  useEffect(() => {
    if (!open || !isAgy) return;
    void onEnsureAgyModels();
  }, [open, isAgy, onEnsureAgyModels]);

  if (!open) return null;

  const activeModel = models.find((m) => m.name === model);
  const thinkingLevels = activeModel?.thinking_levels?.length ? activeModel.thinking_levels : THINKING_FALLBACK;
  const showHonorifics = sourceLanguage === "jp" || sourceLanguage === "ko";
  const sameLanguage = sourceLanguage === targetLanguage;
  const honorificOptions = [
    {
      value: "drop",
      label: targetLanguage === "en" ? t("setup.honorifics.dropEn") : t("setup.honorifics.dropVi"),
    },
    {
      value: "keep",
      label: sourceLanguage === "ko" ? t("setup.honorifics.keepKo") : t("setup.honorifics.keepJp"),
    },
  ];

  const handlePickContext = async () => {
    try {
      setError("");
      const res = await window.pywebview?.api?.pick_context_file();
      if (res?.error) {
        setError(res.error);
        return;
      }
      if (res && res.content) {
        setContextText(res.content);
        setContextName(res.name);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="translate-modal-title"
        className="w-full max-w-md rounded-xl border shadow-2xl flex flex-col"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div className="px-4 py-3 border-b flex items-center justify-between" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center gap-2 font-semibold text-sm">
            <Languages className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span id="translate-modal-title">
              {t("translateModal.title", {
                target: targetLanguage === "en" ? t("translateModal.target.en") : t("translateModal.target.vi"),
              })}
            </span>
          </div>
          <button type="button" onClick={onClose} aria-label={t("common.close")} className="p-1 rounded hover:opacity-75 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3 text-xs">
          <div>
            <label className="block font-medium mb-1">{t("translateModal.targetLang")}</label>
            <div className="grid grid-cols-2 gap-2">
              {(["vi", "en"] as const).map((tgt) => (
                <button
                  key={tgt}
                  type="button"
                  onClick={() => setTargetLanguage(tgt)}
                  className="py-1.5 rounded-lg border font-medium cursor-pointer"
                  style={{
                    borderColor: targetLanguage === tgt ? "var(--accent)" : "var(--border)",
                    background: targetLanguage === tgt ? "var(--row-selected)" : "var(--bg-input)",
                  }}
                >
                  {tgt === "vi" ? t("setup.targetLang.vi") : t("setup.targetLang.en")}
                </button>
              ))}
            </div>
            {sameLanguage && (
              <div className="text-[11px] mt-1" style={{ color: "var(--danger)" }}>
                {t("setup.translationDisabledTooltip")}
              </div>
            )}
          </div>

          <div>
            <label className="block font-medium mb-1">{t("translateModal.scope")}</label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setScope("chapter")}
                className="py-2 rounded-lg border font-medium cursor-pointer"
                style={{
                  borderColor: scope === "chapter" ? "var(--accent)" : "var(--border)",
                  background: scope === "chapter" ? "var(--row-selected)" : "var(--bg-input)",
                }}
              >
                {t("translateModal.scopeChapter")}
              </button>
              <button
                type="button"
                onClick={() => setScope("page")}
                className="py-2 rounded-lg border font-medium cursor-pointer"
                style={{
                  borderColor: scope === "page" ? "var(--accent)" : "var(--border)",
                  background: scope === "page" ? "var(--row-selected)" : "var(--bg-input)",
                }}
              >
                {t("translateModal.scopePage", { page: currentPageIndex + 1 })}
              </button>
            </div>
          </div>

          <div>
            <label className="block font-medium mb-1">{t("translateModal.provider")}</label>
            <div className="grid grid-cols-2 gap-2">
              {(["default", "agy_cli"] as const).map((prov) => (
                <button
                  key={prov}
                  type="button"
                  onClick={() => setProvider(prov)}
                  className="py-1.5 rounded-lg border font-medium cursor-pointer"
                  style={{
                    borderColor: provider === prov ? "var(--accent)" : "var(--border)",
                    background: provider === prov ? "var(--row-selected)" : "var(--bg-input)",
                  }}
                >
                  {prov === "agy_cli"
                    ? t("setup.translateProviderAgy")
                    : t("setup.translateProviderDefault")}
                </button>
              ))}
            </div>
            {isAgy && agyStatus && !agyStatus.available && (
              <div className="text-[11px] mt-1" style={{ color: "var(--warning)" }}>
                {t("setup.agyUnavailable")}
              </div>
            )}
          </div>

          {isAgy ? (
            <div>
              <label className="block font-medium mb-1">{t("translateModal.model")}</label>
              <div className="flex items-center gap-1.5">
                <select
                  value={agyModel}
                  onChange={(e) => setAgyModel(e.target.value)}
                  className="flex-1 min-w-0 px-2.5 py-2 rounded-lg border outline-none"
                  style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
                >
                  {loadingAgyModels && agyModels.length === 0 && (
                    <option value="" disabled>
                      {t("setup.agyLoadingModels")}
                    </option>
                  )}
                  {!agyModels.some((m) => m.name === agyModel) && (
                    <option value={agyModel}>{agyModel}</option>
                  )}
                  {agyModels.map((m) => (
                    <option key={m.name} value={m.name}>
                      {m.display_name || m.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={loadingAgyModels}
                  onClick={async () => {
                    try {
                      setError("");
                      await onRefreshAgyModels();
                    } catch (e) {
                      setError(e instanceof Error ? e.message : String(e));
                    }
                  }}
                  className="obyg-btn p-2 rounded-lg border cursor-pointer disabled:opacity-40 shrink-0"
                  style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
                  title={t("setup.agyRefreshModels")}
                  aria-label={t("setup.agyRefreshModels")}
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingAgyModels ? "animate-spin" : ""}`} />
                </button>
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-2">
              <div className="min-w-0">
                <label className="block font-medium mb-1">{t("translateModal.model")}</label>
                <select
                  value={model}
                  onChange={(e) => {
                    const nextModel = e.target.value;
                    setModel(nextModel);
                    const nextActive = models.find((m) => m.name === nextModel);
                    const nextLevels = nextActive?.thinking_levels?.length ? nextActive.thinking_levels : THINKING_FALLBACK;
                    if (!nextLevels.includes(thinking)) {
                      setThinking(nextLevels[0] ?? "");
                    }
                  }}
                  className="w-full px-2.5 py-2 rounded-lg border outline-none"
                  style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
                >
                  {model && !models.some((m) => m.name === model) && (
                    <option value={model}>{model}</option>
                  )}
                  {models.map((m) => (
                    <option key={m.name} value={m.name}>
                      {m.display_name || m.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="min-w-0">
                <label className="block font-medium mb-1">{t("translateModal.thinking")}</label>
                <select
                  value={thinking}
                  disabled={activeModel ? !activeModel.supports_thinking : false}
                  onChange={(e) => setThinking(e.target.value)}
                  className="w-full px-2.5 py-2 rounded-lg border outline-none disabled:opacity-50"
                  style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
                >
                  {thinkingLevels.map((lvl) => (
                    <option key={lvl} value={lvl}>
                      {lvl}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          )}

          {showHonorifics && (
            <div>
              <label className="block font-medium mb-1">{t("translateModal.honorifics")}</label>
              <select
                value={honorifics}
                onChange={(e) => setHonorifics(e.target.value)}
                className="w-full px-2.5 py-2 rounded-lg border outline-none"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
              >
                {honorificOptions.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="font-medium">{t("translateModal.context")}</label>
              <div className="flex items-center gap-2">
                {contextText.trim().length > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      setContextText("");
                      setContextName("");
                    }}
                    className="flex items-center gap-0.5 text-[11px] cursor-pointer"
                    style={{ color: "var(--danger)" }}
                  >
                    <X className="w-3 h-3" /> {t("translateModal.clearContext")}
                  </button>
                )}
                <button
                  type="button"
                  onClick={handlePickContext}
                  className="flex items-center gap-1 text-[11px] cursor-pointer"
                  style={{ color: "var(--accent)" }}
                >
                  <FileText className="w-3 h-3" /> {contextName || t("translateModal.loadTxt")}
                </button>
              </div>
            </div>
            <textarea
              rows={3}
              value={contextText}
              onChange={(e) => setContextText(e.target.value)}
              placeholder={t("setup.contextPlaceholder")}
              className="w-full p-2 rounded-lg border outline-none selectable resize-none"
              style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
            />
          </div>
          {error && (
            <div role="alert" className="text-xs px-2.5 py-1.5 rounded-lg border" style={{ borderColor: "var(--danger)", color: "var(--danger)" }}>
              {error}
            </div>
          )}
        </div>

        <div className="px-4 py-3 border-t flex justify-end gap-2" style={{ borderColor: "var(--border)" }}>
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
            disabled={sameLanguage || starting}
            onClick={async () => {
              setStarting(true);
              setError("");
              try {
                await onStart({
                  scope,
                  page_index: scope === "page" ? currentPageIndex : undefined,
                  target_language: targetLanguage,
                  context_text: contextText,
                  honorifics_mode: honorifics,
                  model: isAgy ? agyModel : model,
                  thinking: isAgy ? "" : thinking,
                  translation_provider: provider,
                });
                onClose();
              } catch (e) {
                setError(e instanceof Error ? e.message : String(e));
              } finally {
                setStarting(false);
              }
            }}
            className="px-4 py-1.5 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-50"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            {t("translateModal.start")}
          </button>
        </div>
      </div>
    </div>
  );
}
