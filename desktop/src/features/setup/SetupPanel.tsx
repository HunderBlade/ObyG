import { useEffect, useRef, useState } from "react";
import {
  Check,
  Copy,
  Edit3,
  FileText,
  FolderOpen,
  ImagePlus,
  KeyRound,
  Pause,
  Play,
  RefreshCw,
  Square,
  Trash2,
} from "lucide-react";
import { api } from "../../api/api";
import type {
  AgyModelsStatus,
  AppConfig,
  ModelOption,
  ReadingDirection,
  SourceLanguage,
  TargetLanguage,
  TranslationProvider,
  WorkspaceSnapshot,
} from "../../api/types";
import { useI18n } from "../../lib/i18n";

interface Props {
  snapshot: WorkspaceSnapshot;
  agyStatus: AgyModelsStatus | null;
  loadingAgyModels: boolean;
  onEnsureAgyModels: () => Promise<void>;
  onRefreshAgyModels: () => Promise<AgyModelsStatus>;
  onUpdateConfig: (patch: Partial<AppConfig>) => Promise<void>;
  onOpenApiKeysModal: () => void;
  onSnapshotChange: (snap: WorkspaceSnapshot) => void;
  onEnteredEditMode?: (snap: WorkspaceSnapshot) => void;
}

export function SetupPanel({
  snapshot,
  agyStatus,
  loadingAgyModels,
  onEnsureAgyModels,
  onRefreshAgyModels,
  onUpdateConfig,
  onOpenApiKeysModal,
  onSnapshotChange,
  onEnteredEditMode,
}: Props) {
  const {
    config,
    models,
    files,
    is_running,
    is_paused,
    is_translating,
    progress_ratio,
    status_text,
    can_reopen_checkpoint,
    logs,
    allowed_actions,
    key_pool,
  } = snapshot;
  const { t } = useI18n();
  const [refreshingModels, setRefreshingModels] = useState(false);
  const [error, setError] = useState("");
  const [copiedLogs, setCopiedLogs] = useState(false);
  const copiedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [contextDraft, setContextDraft] = useState(config.translation_context_text ?? "");
  const [apiKeyDraft, setApiKeyDraft] = useState(config.api_key);

  useEffect(() => {
    return () => {
      if (copiedTimerRef.current !== null) {
        clearTimeout(copiedTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    setApiKeyDraft(config.api_key);
  }, [config.api_key]);

  useEffect(() => {
    setContextDraft(config.translation_context_text ?? "");
  }, [config.translation_context_text]);

  const safeUpdateConfig = (patch: Partial<AppConfig>) => {
    void onUpdateConfig(patch).catch((e) => {
      setError(e instanceof Error ? e.message : String(e));
    });
  };

  const handlePickContextFile = async () => {
    try {
      setError("");
      const res = await window.pywebview?.api?.pick_context_file();
      if (res?.error) {
        setError(res.error);
        return;
      }
      if (res && res.content) {
        setContextDraft(res.content);
        await onUpdateConfig({ translation_context_text: res.content, translation_context_enabled: true });
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const activeModel = models.find((m) => m.name === config.model);
  const thinkingLevels = activeModel?.thinking_levels?.length
    ? activeModel.thinking_levels
    : ["minimal", "low", "medium", "high", "xhigh"];
  const sourceLanguage: SourceLanguage =
    config.source_language ?? (config.prompt_mode === "manga_vi" ? "vi" : "jp");
  const targetLanguage: TargetLanguage = config.target_language ?? "vi";
  const readingDirection: ReadingDirection =
    config.reading_direction ?? (sourceLanguage === "jp" || sourceLanguage === "en" || sourceLanguage === "vi" ? "rtl" : "ltr");
  const includeSfx =
    config.include_sfx ?? config.prompt_mode === "manga_jp_sfx";
  const translationDisabled = sourceLanguage === targetLanguage;
  const showHonorifics = sourceLanguage === "jp" || sourceLanguage === "ko";
  const translationProvider: TranslationProvider =
    config.translation_provider === "agy_cli" ? "agy_cli" : "default";
  const isAgyTranslation = translationProvider === "agy_cli";
  const translationModel = config.translation_model ?? "";
  const agyTranslationModel = config.agy_translation_model || "gemini-helium-high";
  const agyModels = agyStatus?.models ?? [];
  const translationThinking = config.translation_thinking_level ?? "";

  useEffect(() => {
    if (!isAgyTranslation) return;
    void onEnsureAgyModels();
  }, [isAgyTranslation, onEnsureAgyModels]);

  const handleRefreshAgyModels = async () => {
    try {
      setError("");
      await onRefreshAgyModels();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  const effectiveTranslationModelName = translationModel || config.model;
  const activeTranslationModel = models.find((m) => m.name === effectiveTranslationModelName);
  const translationThinkingLevels = activeTranslationModel?.thinking_levels?.length
    ? activeTranslationModel.thinking_levels
    : ["minimal", "low", "medium", "high", "xhigh"];
  const totalKeyCount = new Set(
    [config.api_key, ...(config.ocr_api_keys || [])].map((k) => k.trim()).filter(Boolean)
  ).size;
  const isVertexProvider = config.api_mode === "Vertex AI Express";

  const handlePickFolder = async () => {
    try {
      const paths = await window.pywebview?.api?.pick_folder();
      if (!paths?.length) return;
      setError("");
      const snap = await api.loadFiles(paths);
      onSnapshotChange(snap);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handlePickImages = async () => {
    try {
      const paths = await window.pywebview?.api?.pick_images();
      if (!paths?.length) return;
      setError("");
      const snap = await api.loadFiles(paths);
      onSnapshotChange(snap);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleRefreshModels = async () => {
    setRefreshingModels(true);
    setError("");
    try {
      await api.refreshModels();
      const snap = await api.getState();
      onSnapshotChange(snap);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRefreshingModels(false);
    }
  };

  const handleStart = async () => {
    setError("");
    try {
      const patch: Partial<AppConfig> = {};
      if (apiKeyDraft !== config.api_key) {
        patch.api_key = apiKeyDraft;
      }
      if (contextDraft !== (config.translation_context_text ?? "")) {
        patch.translation_context_text = contextDraft;
      }
      if (Object.keys(patch).length > 0) {
        await onUpdateConfig(patch);
      }
      await api.startOcr();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleReopenEdit = async () => {
    setError("");
    try {
      const snap = await api.enterEditMode(0);
      if (onEnteredEditMode) {
        onEnteredEditMode(snap);
      } else {
        onSnapshotChange(snap);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const commitApiKey = () => {
    if (apiKeyDraft !== config.api_key) {
      safeUpdateConfig({ api_key: apiKeyDraft });
    }
  };

  const handleCopyLogs = async () => {
    try {
      await navigator.clipboard.writeText(logs.join("\n"));
      if (copiedTimerRef.current !== null) {
        clearTimeout(copiedTimerRef.current);
      }
      setCopiedLogs(true);
      copiedTimerRef.current = setTimeout(() => {
        copiedTimerRef.current = null;
        setCopiedLogs(false);
      }, 1800);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const fieldClass =
    "w-full min-w-0 px-2.5 py-1.5 rounded-lg border text-xs transition-colors disabled:opacity-50";
  const fieldStyle = {
    background: "var(--bg-panel)",
    borderColor: "var(--border)",
    color: "var(--text-main)",
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col p-4 gap-4 overflow-y-auto" style={{ background: "var(--bg-main)" }}>
      {/* Input Picker Bar */}
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={is_running}
            onClick={handlePickFolder}
            className="flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-50 transition-colors"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            <FolderOpen className="w-4 h-4" /> {t("setup.pickFolder")}
          </button>
          <button
            type="button"
            disabled={is_running}
            onClick={handlePickImages}
            className="obyg-btn flex items-center gap-1.5 px-3.5 py-2 rounded-lg border text-xs font-medium cursor-pointer disabled:opacity-50 transition-colors"
            style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-main)" }}
          >
            <ImagePlus className="w-4 h-4" /> {t("setup.pickImages")}
          </button>
        </div>
        <span
          className="text-xs font-medium px-2.5 py-1 rounded-full border tabular-nums"
          style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-muted)" }}
        >
          {t("setup.imageCount", { count: files.length })}
        </span>
      </div>

      {files.length === 0 && (
        <p className="text-xs -mt-2" style={{ color: "var(--text-muted)" }}>
          {t("setup.emptyFolderHint")}
        </p>
      )}

      {/* Section 1: API & Models */}
      <section
        aria-label={t("setup.sectionApi")}
        className="p-4 rounded-xl border space-y-3 text-xs"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <h2 className="text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
          {t("setup.sectionApi")}
        </h2>

        <div className="flex items-center gap-2 min-w-0">
          <label htmlFor="setup-api-key" className="w-24 shrink-0 font-medium whitespace-nowrap">
            {t("setup.apiKey")}
          </label>
          <input
            id="setup-api-key"
            type="password"
            disabled={is_running}
            value={apiKeyDraft}
            onChange={(e) => setApiKeyDraft(e.target.value)}
            onBlur={commitApiKey}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                commitApiKey();
              }
            }}
            placeholder="AIza..."
            className="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg border selectable text-xs"
            style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
          />
          <button
            type="button"
            disabled={is_running}
            onClick={onOpenApiKeysModal}
            className="obyg-btn shrink-0 whitespace-nowrap flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border font-medium cursor-pointer disabled:opacity-50 transition-colors tabular-nums"
            style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
            title={t("setup.keysManageTooltip")}
          >
            <KeyRound className="w-3.5 h-3.5" />
            <span>
              {totalKeyCount} Keys · {isVertexProvider ? "Vertex" : "AI Studio"}
            </span>
          </button>
        </div>

        <div className="flex items-center gap-2 min-w-0">
          <label htmlFor="setup-ocr-model" className="w-24 shrink-0 font-medium whitespace-nowrap">
            {t("setup.ocrModel")}
          </label>
          <select
            id="setup-ocr-model"
            disabled={is_running}
            value={config.model}
            onChange={(e) => safeUpdateConfig({ model: e.target.value })}
            className="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg border text-xs"
            style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
          >
            {models.map((m: ModelOption) => (
              <option key={m.name} value={m.name}>
                {m.display_name || m.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={is_running || refreshingModels}
            onClick={handleRefreshModels}
            className="obyg-btn shrink-0 p-1.5 rounded-lg border cursor-pointer disabled:opacity-50 transition-colors"
            style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)" }}
            title={t("setup.refreshModelsTooltip")}
            aria-label={t("setup.refreshModelsTooltip")}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshingModels ? "animate-spin" : ""}`} />
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div className="flex items-center gap-2 min-w-0">
            <label htmlFor="setup-thinking" className="w-24 shrink-0 font-medium whitespace-nowrap">
              {t("setup.thinking")}
            </label>
            <select
              id="setup-thinking"
              disabled={is_running || (activeModel && !activeModel.supports_thinking)}
              value={config.thinking_level}
              onChange={(e) => safeUpdateConfig({ thinking_level: e.target.value })}
              className={fieldClass}
              style={{ ...fieldStyle, background: "var(--bg-input)" }}
            >
              {thinkingLevels.map((lvl) => (
                <option key={lvl} value={lvl}>
                  {lvl}
                </option>
              ))}
            </select>
          </div>
          <div className="flex items-center gap-2 min-w-0">
            <label htmlFor="setup-threads" className="w-20 shrink-0 font-medium whitespace-nowrap">
              {t("setup.threads")}
            </label>
            <select
              id="setup-threads"
              disabled={is_running}
              value={config.num_threads}
              onChange={(e) => safeUpdateConfig({ num_threads: Number(e.target.value) })}
              className={fieldClass}
              style={{ ...fieldStyle, background: "var(--bg-input)" }}
            >
              {[1, 2, 3, 4, 5, 6, 8, 10, 12, 16].map((n) => (
                <option key={n} value={n}>
                  {t("setup.threadsUnit", { n })}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="flex items-center gap-2 min-w-0">
          <label className="w-24 shrink-0 font-medium whitespace-nowrap">
            {t("setup.translateProvider")}
          </label>
          <div
            className="inline-flex rounded-lg border p-0.5"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            {(["default", "agy_cli"] as const).map((prov) => (
              <button
                key={prov}
                type="button"
                disabled={is_running || translationDisabled}
                data-active={translationProvider === prov ? "true" : undefined}
                onClick={() => safeUpdateConfig({ translation_provider: prov })}
                className="obyg-btn px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer disabled:opacity-40 transition-colors"
                style={
                  translationProvider === prov
                    ? { background: "var(--accent)", color: "var(--on-accent)" }
                    : { color: "var(--text-muted)" }
                }
              >
                {prov === "agy_cli"
                  ? t("setup.translateProviderAgy")
                  : t("setup.translateProviderDefault")}
              </button>
            ))}
          </div>
          {isAgyTranslation && !translationDisabled && (
            <span
              className="text-[11px] truncate"
              style={{ color: agyStatus && !agyStatus.available ? "var(--warning)" : "var(--text-muted)" }}
              title={
                loadingAgyModels && agyModels.length === 0
                  ? t("setup.agyLoadingModels")
                  : agyStatus && !agyStatus.available
                    ? agyStatus.error
                    : t("setup.agyNoKeyNeeded")
              }
            >
              {loadingAgyModels && agyModels.length === 0
                ? t("setup.agyLoadingModels")
                : agyStatus && !agyStatus.available
                  ? t("setup.agyUnavailable")
                  : t("setup.agyNoKeyNeeded")}
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div className="flex items-center gap-2 min-w-0">
            <label htmlFor="setup-tr-model" className="w-24 shrink-0 font-medium whitespace-nowrap">
              {t("setup.translateModel")}
            </label>
            {isAgyTranslation ? (
              <div className="flex items-center gap-1.5 flex-1 min-w-0">
                <select
                  id="setup-tr-model"
                  disabled={is_running || translationDisabled}
                  value={agyTranslationModel}
                  onChange={(e) => safeUpdateConfig({ agy_translation_model: e.target.value })}
                  className={fieldClass}
                  style={{ ...fieldStyle, background: "var(--bg-input)" }}
                >
                  {loadingAgyModels && agyModels.length === 0 && (
                    <option value="" disabled>
                      {t("setup.agyLoadingModels")}
                    </option>
                  )}
                  {!agyModels.some((m) => m.name === agyTranslationModel) && (
                    <option value={agyTranslationModel}>{agyTranslationModel}</option>
                  )}
                  {agyModels.map((m: ModelOption) => (
                    <option key={m.name} value={m.name}>
                      {m.display_name || m.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={is_running || translationDisabled || loadingAgyModels}
                  onClick={() => void handleRefreshAgyModels()}
                  className="obyg-btn p-1.5 rounded-lg border cursor-pointer disabled:opacity-40 shrink-0"
                  style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
                  title={t("setup.agyRefreshModels")}
                  aria-label={t("setup.agyRefreshModels")}
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingAgyModels ? "animate-spin" : ""}`} />
                </button>
              </div>
            ) : (
              <select
                id="setup-tr-model"
                disabled={is_running || translationDisabled}
                value={translationModel}
                onChange={(e) => safeUpdateConfig({ translation_model: e.target.value })}
                className={fieldClass}
                style={{ ...fieldStyle, background: "var(--bg-input)" }}
                title={
                  translationDisabled
                    ? t("setup.translationDisabledTooltip")
                    : t("setup.translateModelTooltip")
                }
              >
                <option value="">{t("setup.sameAsOcrModel")}</option>
                {translationModel && !models.some((m) => m.name === translationModel) && (
                  <option value={translationModel}>{translationModel}</option>
                )}
                {models.map((m: ModelOption) => (
                  <option key={m.name} value={m.name}>
                    {m.display_name || m.name}
                  </option>
                ))}
              </select>
            )}
          </div>
          {!isAgyTranslation && (
            <div className="flex items-center gap-2 min-w-0">
              <label htmlFor="setup-tr-thinking" className="w-20 shrink-0 font-medium whitespace-nowrap">
                {t("setup.thinking")}
              </label>
              <select
                id="setup-tr-thinking"
                disabled={
                  is_running ||
                  translationDisabled ||
                  (activeTranslationModel && !activeTranslationModel.supports_thinking)
                }
                value={translationThinking}
                onChange={(e) => safeUpdateConfig({ translation_thinking_level: e.target.value })}
                className={fieldClass}
                style={{ ...fieldStyle, background: "var(--bg-input)" }}
                title={t("setup.translateThinkingTooltip")}
              >
                <option value="">{t("setup.sameAsOcrThinking")}</option>
                {translationThinkingLevels.map((lvl) => (
                  <option key={lvl} value={lvl}>
                    {lvl}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
      </section>

      {/* Section 2: Language & Translation Policy */}
      <section
        aria-label={t("setup.sectionLang")}
        className="p-4 rounded-xl border space-y-3 text-xs"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <h2 className="text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
          {t("setup.sectionLang")}
        </h2>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div className="flex items-center gap-2 min-w-0">
            <label htmlFor="setup-src-lang" className="w-24 shrink-0 font-medium whitespace-nowrap">
              {t("setup.sourceLang")}
            </label>
            <select
              id="setup-src-lang"
              disabled={is_running}
              value={sourceLanguage}
              onChange={(e) =>
                safeUpdateConfig({ source_language: e.target.value as SourceLanguage })
              }
              title={t("setup.sourceLangTooltip")}
              className={fieldClass}
              style={{ ...fieldStyle, background: "var(--bg-input)" }}
            >
              <option value="jp">{t("setup.lang.jp")}</option>
              <option value="en">{t("setup.lang.en")}</option>
              <option value="zh">{t("setup.lang.zh")}</option>
              <option value="ko">{t("setup.lang.ko")}</option>
              <option value="vi">{t("setup.lang.vi")}</option>
              <option value="auto">{t("setup.lang.auto")}</option>
            </select>
          </div>
          <div className="flex items-center gap-2 min-w-0">
            <label htmlFor="setup-dir" className="w-20 shrink-0 font-medium whitespace-nowrap">
              {t("setup.readingDir")}
            </label>
            <select
              id="setup-dir"
              disabled={is_running}
              value={readingDirection}
              onChange={(e) =>
                safeUpdateConfig({ reading_direction: e.target.value as ReadingDirection })
              }
              className={fieldClass}
              style={{ ...fieldStyle, background: "var(--bg-input)" }}
            >
              <option value="rtl">{t("setup.rtl")}</option>
              <option value="ltr">{t("setup.ltr")}</option>
            </select>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div className="flex items-center gap-2 min-w-0">
            <label htmlFor="setup-tgt-lang" className="w-24 shrink-0 font-medium whitespace-nowrap">
              {t("setup.targetLang")}
            </label>
            <select
              id="setup-tgt-lang"
              disabled={is_running}
              value={targetLanguage}
              onChange={(e) =>
                safeUpdateConfig({ target_language: e.target.value as TargetLanguage })
              }
              className={fieldClass}
              style={{ ...fieldStyle, background: "var(--bg-input)" }}
            >
              <option value="vi">{t("setup.targetLang.vi")}</option>
              <option value="en">{t("setup.targetLang.en")}</option>
            </select>
          </div>
          <div className="flex items-center gap-2 min-w-0">
            <label htmlFor="setup-tr-mode" className="w-20 shrink-0 font-medium whitespace-nowrap">
              {t("setup.translateMode")}
            </label>
            <select
              id="setup-tr-mode"
              disabled={is_running || translationDisabled}
              value={config.translation_mode}
              onChange={(e) => safeUpdateConfig({ translation_mode: e.target.value })}
              className={fieldClass}
              style={{ ...fieldStyle, background: "var(--bg-input)" }}
              title={translationDisabled ? t("setup.translationDisabledTooltip") : t("setup.translateModeTooltip")}
            >
              <option value="after">{t("setup.translateAfter")}</option>
              <option value="before">{t("setup.translateBefore")}</option>
            </select>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-center">
          <label className="flex items-center gap-2 font-medium cursor-pointer min-w-0 py-1">
            <input
              type="checkbox"
              disabled={is_running}
              checked={includeSfx}
              onChange={(e) => safeUpdateConfig({ include_sfx: e.target.checked })}
            />
            <span className="truncate">{t("setup.keepSfx")}</span>
          </label>
          {showHonorifics ? (
            <div className="flex items-center gap-2 min-w-0">
              <label htmlFor="setup-honorifics" className="w-20 shrink-0 font-medium whitespace-nowrap">
                {t("setup.honorifics")}
              </label>
              <select
                id="setup-honorifics"
                disabled={is_running}
                value={config.honorifics_mode}
                onChange={(e) => safeUpdateConfig({ honorifics_mode: e.target.value })}
                className={fieldClass}
                style={{ ...fieldStyle, background: "var(--bg-input)" }}
              >
                <option value="drop">
                  {targetLanguage === "en" ? t("setup.honorifics.dropEn") : t("setup.honorifics.dropVi")}
                </option>
                <option value="keep">
                  {sourceLanguage === "ko"
                    ? t("setup.honorifics.keepKo")
                    : t("setup.honorifics.keepJp")}
                </option>
              </select>
            </div>
          ) : (
            <div />
          )}
        </div>

        <div className="pt-2 border-t space-y-2" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center gap-2">
            <label className="flex items-center gap-2 font-medium cursor-pointer">
              <input
                type="checkbox"
                disabled={is_running}
                checked={Boolean(config.translation_context_enabled)}
                onChange={(e) => safeUpdateConfig({ translation_context_enabled: e.target.checked })}
              />
              {t("setup.contextLabel")}
            </label>
            <button
              type="button"
              disabled={is_running}
              onClick={handlePickContextFile}
              className="ml-auto flex items-center gap-1 text-xs font-medium cursor-pointer disabled:opacity-50 hover:opacity-80"
              style={{ color: "var(--accent)" }}
            >
              <FileText className="w-3.5 h-3.5" /> {t("setup.loadTxt")}
            </button>
          </div>
          {config.translation_context_enabled && (
            <textarea
              rows={3}
              disabled={is_running}
              value={contextDraft}
              aria-label={t("setup.contextLabel")}
              onChange={(e) => setContextDraft(e.target.value)}
              onBlur={() => {
                if (contextDraft !== config.translation_context_text) {
                  safeUpdateConfig({ translation_context_text: contextDraft });
                }
              }}
              placeholder={t("setup.contextPlaceholder")}
              className="w-full p-2.5 rounded-lg border selectable resize-none text-xs"
              style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-main)", lineHeight: 1.5 }}
            />
          )}
        </div>
      </section>

      {/* Action Buttons */}
      <div className="flex items-center gap-2 flex-wrap">
        {!is_running ? (
          <button
            type="button"
            disabled={allowed_actions ? !allowed_actions.start_ocr : files.length === 0}
            onClick={handleStart}
            className="flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-semibold disabled:opacity-40 cursor-pointer transition-colors"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            <Play className="w-3.5 h-3.5" /> {t("setup.startOcr")}
          </button>
        ) : (
          <>
            <button
              type="button"
              onClick={() => void (is_paused ? api.resumeOcr() : api.pauseOcr()).catch((e) => setError(e instanceof Error ? e.message : String(e)))}
              className="flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold cursor-pointer"
              style={{ background: "var(--accent)", color: "var(--on-accent)" }}
            >
              {is_paused ? <Play className="w-3.5 h-3.5" /> : <Pause className="w-3.5 h-3.5" />}
              {is_paused ? t("setup.resume") : t("setup.pause")}
            </button>
            <button
              type="button"
              onClick={() => void api.cancelOcr().catch((e) => setError(e instanceof Error ? e.message : String(e)))}
              className="obyg-btn flex items-center gap-1.5 px-3.5 py-2 rounded-lg border text-xs font-semibold cursor-pointer"
              style={{ borderColor: "var(--danger)", color: "var(--danger)", background: "var(--bg-panel)" }}
            >
              <Square className="w-3.5 h-3.5" /> {t("common.cancel")}
            </button>
          </>
        )}

        {is_translating && (
          <button
            type="button"
            onClick={() => void api.cancelTranslation().catch((e) => setError(e instanceof Error ? e.message : String(e)))}
            className="obyg-btn flex items-center gap-1.5 px-3.5 py-2 rounded-lg border text-xs font-semibold cursor-pointer"
            style={{ borderColor: "var(--danger)", color: "var(--danger)", background: "var(--bg-panel)" }}
          >
            <Square className="w-3.5 h-3.5" /> {t("edit.cancelTranslate")}
          </button>
        )}

        <button
          type="button"
          disabled={!can_reopen_checkpoint || is_running}
          onClick={handleReopenEdit}
          className="obyg-btn flex items-center gap-1.5 px-3.5 py-2 rounded-lg border text-xs font-medium disabled:opacity-40 cursor-pointer transition-colors"
          style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-main)" }}
        >
          <Edit3 className="w-3.5 h-3.5" /> {t("setup.reopenEdit")}
        </button>

        {is_running && key_pool && key_pool.length > 0 && (() => {
          const healthyCount = key_pool.filter((k) => k.state === "healthy").length;
          const cooling = key_pool.find((k) => k.state === "cooldown");
          const summary = cooling
            ? t("setup.keyPoolCooling", {
                healthy: healthyCount,
                total: key_pool.length,
                idx: cooling.index,
                sec: Math.ceil(cooling.cooldown_remaining_sec),
              })
            : t("setup.keyPoolReady", {
                healthy: healthyCount,
                total: key_pool.length,
              });
          return (
            <span
              className="text-xs px-2.5 py-1 rounded-full border tabular-nums"
              style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-muted)" }}
            >
              {summary}
            </span>
          );
        })()}
      </div>

      {error && (
        <div
          role="alert"
          className="text-xs px-3 py-2 rounded-lg border"
          style={{ borderColor: "var(--danger)", background: "var(--bg-panel)", color: "var(--danger)" }}
        >
          {error}
        </div>
      )}

      {/* Progress */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between text-xs">
          <span style={{ color: "var(--text-muted)" }}>{status_text}</span>
          <span className="font-semibold tabular-nums">{Math.round(progress_ratio * 100)}%</span>
        </div>
        <div className="h-2 rounded-full overflow-hidden" style={{ background: "var(--bg-panel)" }}>
          <div
            className="h-full transition-all duration-200"
            style={{ width: `${Math.round(progress_ratio * 100)}%`, background: "var(--accent)" }}
          />
        </div>
      </div>

      {/* Log Console */}
      <div
        className="flex-1 min-h-[140px] flex flex-col rounded-xl border overflow-hidden"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div
          className="px-3.5 py-2 border-b flex items-center justify-between text-xs"
          style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
        >
          <span className="font-semibold" style={{ color: "var(--text-muted)" }}>
            {t("setup.logs")}
          </span>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => void handleCopyLogs()}
              className="flex items-center gap-1 cursor-pointer hover:opacity-80"
              style={{ color: copiedLogs ? "var(--success)" : "var(--text-muted)" }}
            >
              {copiedLogs ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
              {copiedLogs ? t("setup.copied") : t("setup.copyLogs")}
            </button>
            <button
              type="button"
              onClick={() => void api.clearLogs().catch((e) => setError(e instanceof Error ? e.message : String(e)))}
              className="flex items-center gap-1 cursor-pointer hover:opacity-80"
              style={{ color: "var(--text-muted)" }}
            >
              <Trash2 className="w-3.5 h-3.5" /> {t("setup.clearLogs")}
            </button>
          </div>
        </div>
        <div className="flex-1 overflow-y-auto p-3 font-mono text-xs space-y-0.5 selectable">
          {logs.map((line, i) => {
            const color = line.includes("❌") || line.includes("Lỗi") || line.includes("Error") || line.includes("FATAL")
              ? "var(--danger)"
              : line.includes("⚠️")
              ? "var(--warning)"
              : line.includes("✅") || line.includes("Hoàn tất") || line.includes("Batch complete") || line.includes("[DONE")
              ? "var(--success)"
              : "var(--text-main)";
            return (
              <div key={i} style={{ color }} className="whitespace-pre-wrap break-words leading-relaxed">
                {line}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
