import { useEffect, useState } from "react";
import {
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
  AppConfig,
  ModelOption,
  ReadingDirection,
  SourceLanguage,
  WorkspaceSnapshot,
} from "../../api/types";

interface Props {
  snapshot: WorkspaceSnapshot;
  onUpdateConfig: (patch: Partial<AppConfig>) => Promise<void>;
  onOpenApiKeysModal: () => void;
  onSnapshotChange: (snap: WorkspaceSnapshot) => void;
}

export function SetupPanel({
  snapshot,
  onUpdateConfig,
  onOpenApiKeysModal,
  onSnapshotChange,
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
  const [refreshingModels, setRefreshingModels] = useState(false);
  const [error, setError] = useState("");
  const [contextDraft, setContextDraft] = useState(config.translation_context_text ?? "");

  const handlePickContextFile = async () => {
    const res = await window.pywebview?.api?.pick_context_file();
    if (res && res.content) {
      setContextDraft(res.content);
      await onUpdateConfig({ translation_context_text: res.content, translation_context_enabled: true });
    }
  };
  const activeModel = models.find((m) => m.name === config.model);
  const thinkingLevels = activeModel?.thinking_levels?.length
    ? activeModel.thinking_levels
    : ["minimal", "low", "medium", "high", "xhigh"];
  const sourceLanguage: SourceLanguage =
    config.source_language ?? (config.prompt_mode === "manga_vi" ? "vi" : "jp");
  const readingDirection: ReadingDirection =
    config.reading_direction ?? (sourceLanguage === "jp" || sourceLanguage === "vi" ? "rtl" : "ltr");
  const includeSfx =
    config.include_sfx ?? config.prompt_mode === "manga_jp_sfx";
  const isViSource = sourceLanguage === "vi";
  const showHonorifics = sourceLanguage === "jp" || sourceLanguage === "ko";
  const translationModel = config.translation_model ?? "";
  const translationThinking = config.translation_thinking_level ?? "";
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
    const paths = await window.pywebview?.api?.pick_folder();
    if (!paths?.length) return;
    try {
      setError("");
      const snap = await api.loadFiles(paths);
      onSnapshotChange(snap);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handlePickImages = async () => {
    const paths = await window.pywebview?.api?.pick_images();
    if (!paths?.length) return;
    try {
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
      if (apiKeyDraft !== config.api_key) {
        await onUpdateConfig({ api_key: apiKeyDraft });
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
      onSnapshotChange(snap);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const [apiKeyDraft, setApiKeyDraft] = useState(config.api_key);
  useEffect(() => {
    setApiKeyDraft(config.api_key);
  }, [config.api_key]);

  const commitApiKey = () => {
    if (apiKeyDraft !== config.api_key) {
      void onUpdateConfig({ api_key: apiKeyDraft });
    }
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col p-3.5 gap-3 overflow-y-auto">
      {/* Input Picker Row */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={is_running}
            onClick={handlePickFolder}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-50"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            <FolderOpen className="w-3.5 h-3.5" /> Chọn thư mục
          </button>
          <button
            type="button"
            disabled={is_running}
            onClick={handlePickImages}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-medium cursor-pointer disabled:opacity-50"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <ImagePlus className="w-3.5 h-3.5" /> Chọn ảnh
          </button>
        </div>
        <span className="text-xs font-medium" style={{ color: "var(--text-muted)" }}>
          Số ảnh: {files.length}
        </span>
      </div>

      {/* Config Card */}
      <div
        className="p-3 rounded-xl border space-y-2.5 text-xs"
        style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
      >
        <div className="flex items-center gap-2 min-w-0">
          <label className="w-24 shrink-0 font-medium whitespace-nowrap">API Key</label>
          <input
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
            className="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg border outline-none selectable"
            style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
          />
          <button
            type="button"
            disabled={is_running}
            onClick={onOpenApiKeysModal}
            className="shrink-0 whitespace-nowrap flex items-center gap-1 px-2.5 py-1.5 rounded-lg border font-medium cursor-pointer disabled:opacity-50"
            style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
            title="Quản lý API Keys & Nhà cung cấp API"
          >
            <KeyRound className="w-3.5 h-3.5" />
            <span>
              {totalKeyCount} Keys · {isVertexProvider ? "Vertex" : "AI Studio"}
            </span>
          </button>
        </div>

        <div className="flex items-center gap-2 min-w-0">
          <label className="w-24 shrink-0 font-medium whitespace-nowrap">Model OCR</label>
          <select
            disabled={is_running}
            value={config.model}
            onChange={(e) => onUpdateConfig({ model: e.target.value })}
            className="flex-1 min-w-0 w-full px-2.5 py-1.5 rounded-lg border outline-none"
            style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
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
            className="shrink-0 p-1.5 rounded-lg border cursor-pointer disabled:opacity-50"
            style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
            title="Cập nhật danh sách Model"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshingModels ? "animate-spin" : ""}`} />
          </button>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <label className="w-24 shrink-0 font-medium whitespace-nowrap">Thinking</label>
            <select
              disabled={is_running || (activeModel && !activeModel.supports_thinking)}
              value={config.thinking_level}
              onChange={(e) => onUpdateConfig({ thinking_level: e.target.value })}
              className="flex-1 min-w-0 w-full px-2 py-1.5 rounded-lg border outline-none"
              style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
            >
              {thinkingLevels.map((lvl) => (
                <option key={lvl} value={lvl}>
                  {lvl}
                </option>
              ))}
            </select>
          </div>
          <div className="flex items-center gap-2 min-w-0">
            <label className="w-20 shrink-0 font-medium whitespace-nowrap">Luồng</label>
            <select
              disabled={is_running}
              value={config.num_threads}
              onChange={(e) => onUpdateConfig({ num_threads: Number(e.target.value) })}
              className="flex-1 min-w-0 w-full px-2 py-1.5 rounded-lg border outline-none"
              style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
            >
              {[1, 2, 3, 4, 5, 6, 8, 10, 12, 16].map((n) => (
                <option key={n} value={n}>
                  {n} luồng
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <label className="w-24 shrink-0 font-medium whitespace-nowrap">Model dịch</label>
            <select
              disabled={is_running || isViSource}
              value={translationModel}
              onChange={(e) => onUpdateConfig({ translation_model: e.target.value })}
              className="flex-1 min-w-0 w-full px-2 py-1.5 rounded-lg border outline-none disabled:opacity-50"
              style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
              title={
                isViSource
                  ? "Ngôn ngữ nguồn là Tiếng Việt nên tắt dịch"
                  : "Chọn model riêng để dịch (để trống = dùng chung Model OCR)"
              }
            >
              <option value="">Dùng chung Model OCR</option>
              {translationModel && !models.some((m) => m.name === translationModel) && (
                <option value={translationModel}>{translationModel}</option>
              )}
              {models.map((m: ModelOption) => (
                <option key={m.name} value={m.name}>
                  {m.display_name || m.name}
                </option>
              ))}
            </select>
          </div>
          <div className="flex items-center gap-2 min-w-0">
            <label className="w-20 shrink-0 font-medium whitespace-nowrap">Thinking</label>
            <select
              disabled={
                is_running ||
                isViSource ||
                (activeTranslationModel && !activeTranslationModel.supports_thinking)
              }
              value={translationThinking}
              onChange={(e) => onUpdateConfig({ translation_thinking_level: e.target.value })}
              className="flex-1 min-w-0 w-full px-2 py-1.5 rounded-lg border outline-none disabled:opacity-50"
              style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
              title="Mức Thinking riêng cho Model dịch (để trống = theo Thinking OCR)"
            >
              <option value="">Theo OCR</option>
              {translationThinkingLevels.map((lvl) => (
                <option key={lvl} value={lvl}>
                  {lvl}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <label className="w-24 shrink-0 font-medium whitespace-nowrap">Ngôn ngữ</label>
            <select
              disabled={is_running}
              value={sourceLanguage}
              onChange={(e) =>
                onUpdateConfig({ source_language: e.target.value as SourceLanguage })
              }
              title="Chọn ngôn ngữ gốc trên ảnh (chọn Khác để tự nhận diện ES, FR, RU, Thái...)"
              className="flex-1 min-w-0 w-full px-2 py-1.5 rounded-lg border outline-none"
              style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
            >
              <option value="jp">Nhật (Manga)</option>
              <option value="en">Anh (Comic / EN)</option>
              <option value="zh">Trung (Manhua)</option>
              <option value="ko">Hàn (Manhwa)</option>
              <option value="vi">Việt (Chỉ OCR)</option>
              <option value="auto">Khác (Tự nhận diện)</option>
            </select>
          </div>
          <div className="flex items-center gap-2 min-w-0">
            <label className="w-20 shrink-0 font-medium whitespace-nowrap">Chiều đọc</label>
            <select
              disabled={is_running}
              value={readingDirection}
              onChange={(e) =>
                onUpdateConfig({ reading_direction: e.target.value as ReadingDirection })
              }
              className="flex-1 min-w-0 w-full px-2 py-1.5 rounded-lg border outline-none"
              style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
            >
              <option value="rtl">Phải → Trái (RTL)</option>
              <option value="ltr">Trái → Phải (LTR)</option>
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <label className="w-24 shrink-0 font-medium whitespace-nowrap">Chế độ dịch</label>
            <select
              disabled={is_running || isViSource}
              value={config.translation_mode}
              onChange={(e) => onUpdateConfig({ translation_mode: e.target.value })}
              className="flex-1 min-w-0 w-full px-2 py-1.5 rounded-lg border outline-none disabled:opacity-50"
              style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
              title={isViSource ? "Ngôn ngữ nguồn là Tiếng Việt nên tắt dịch" : "Chọn thời điểm dịch"}
            >
              <option value="after">Dịch sau</option>
              <option value="before">Dịch trước</option>
            </select>
          </div>
          <label className="flex items-center gap-2 font-medium cursor-pointer pl-1 min-w-0">
            <input
              type="checkbox"
              disabled={is_running}
              checked={includeSfx}
              onChange={(e) => onUpdateConfig({ include_sfx: e.target.checked })}
            />
            <span className="truncate">Giữ SFX (từ tượng thanh)</span>
          </label>
        </div>

        {showHonorifics && (
          <div className="flex items-center gap-2 min-w-0">
            <label className="w-24 shrink-0 font-medium whitespace-nowrap">Kính ngữ</label>
            <select
              disabled={is_running}
              value={config.honorifics_mode}
              onChange={(e) => onUpdateConfig({ honorifics_mode: e.target.value })}
              className="flex-1 min-w-0 w-full px-2.5 py-1.5 rounded-lg border outline-none"
              style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
            >
              <option value="drop">Bỏ hậu tố (Việt hóa)</option>
              <option value="keep">
                {sourceLanguage === "ko"
                  ? "Giữ kính ngữ (-nim, oppa, hyung...)"
                  : "Giữ hậu tố (-san, -kun...)"}
              </option>
            </select>
          </div>
        )}

        <div className="space-y-1.5">
          <div className="flex items-center gap-2">
            <label className="flex items-center gap-2 font-medium cursor-pointer">
              <input
                type="checkbox"
                disabled={is_running}
                checked={Boolean(config.translation_context_enabled)}
                onChange={(e) => onUpdateConfig({ translation_context_enabled: e.target.checked })}
              />
              Context dịch (gửi kèm khi dịch)
            </label>
            <button
              type="button"
              disabled={is_running}
              onClick={handlePickContextFile}
              className="ml-auto flex items-center gap-1 text-[11px] cursor-pointer disabled:opacity-50"
              style={{ color: "var(--accent)" }}
            >
              <FileText className="w-3 h-3" /> Nạp file .txt
            </button>
          </div>
          {config.translation_context_enabled && (
            <textarea
              rows={3}
              disabled={is_running}
              value={contextDraft}
              onChange={(e) => setContextDraft(e.target.value)}
              onBlur={() => {
                if (contextDraft !== config.translation_context_text) {
                  void onUpdateConfig({ translation_context_text: contextDraft });
                }
              }}
              placeholder="Ví dụ: A gọi B là tiền bối, giọng hài hước..."
              className="w-full p-2 rounded-lg border outline-none selectable resize-none"
              style={{ background: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-main)" }}
            />
          )}
        </div>
      </div>

      {/* Action Buttons */}
      <div className="flex items-center gap-2 flex-wrap">
        {!is_running ? (
          <button
            type="button"
            disabled={allowed_actions ? !allowed_actions.start_ocr : files.length === 0}
            onClick={handleStart}
            className="flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-semibold disabled:opacity-40 cursor-pointer"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            <Play className="w-3.5 h-3.5" /> Bắt đầu OCR
          </button>
        ) : (
          <>
            <button
              type="button"
              onClick={() => (is_paused ? api.resumeOcr() : api.pauseOcr())}
              className="flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold cursor-pointer"
              style={{ background: "var(--accent)", color: "var(--on-accent)" }}
            >
              {is_paused ? <Play className="w-3.5 h-3.5" /> : <Pause className="w-3.5 h-3.5" />}
              {is_paused ? "Tiếp tục" : "Tạm dừng"}
            </button>
            <button
              type="button"
              onClick={() => api.cancelOcr()}
              className="flex items-center gap-1.5 px-3.5 py-2 rounded-lg border text-xs font-semibold cursor-pointer"
              style={{ borderColor: "var(--danger)", color: "var(--danger)" }}
            >
              <Square className="w-3.5 h-3.5" /> Hủy
            </button>
          </>
        )}

        {is_translating && (
          <button
            type="button"
            onClick={() => api.cancelTranslation()}
            className="flex items-center gap-1.5 px-3.5 py-2 rounded-lg border text-xs font-semibold cursor-pointer"
            style={{ borderColor: "var(--danger)", color: "var(--danger)" }}
          >
            <Square className="w-3.5 h-3.5" /> Hủy dịch
          </button>
        )}

        <button
          type="button"
          disabled={!can_reopen_checkpoint || is_running}
          onClick={handleReopenEdit}
          className="flex items-center gap-1.5 px-3.5 py-2 rounded-lg border text-xs font-medium disabled:opacity-40 cursor-pointer"
          style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
        >
          <Edit3 className="w-3.5 h-3.5" /> Mở lại Edit Mode
        </button>

        {is_running && key_pool && key_pool.length > 0 && (() => {
          const healthyCount = key_pool.filter((k) => k.state === "healthy").length;
          const cooling = key_pool.find((k) => k.state === "cooldown");
          const summary = cooling
            ? `${healthyCount}/${key_pool.length} keys • #${cooling.index} nghỉ ${Math.ceil(cooling.cooldown_remaining_sec)}s`
            : `${healthyCount}/${key_pool.length} keys sẵn sàng`;
          return (
            <span
              className="text-[11px] px-2 py-1 rounded-md border"
              style={{ borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-muted)" }}
            >
              {summary}
            </span>
          );
        })()}
      </div>

      {error && (
        <div className="text-xs px-2.5 py-1.5 rounded-lg border" style={{ borderColor: "var(--danger)", color: "var(--danger)" }}>
          {error}
        </div>
      )}

      {/* Progress */}
      <div className="space-y-1">
        <div className="flex items-center justify-between text-xs">
          <span style={{ color: "var(--text-muted)" }}>{status_text}</span>
          <span className="font-semibold">{Math.round(progress_ratio * 100)}%</span>
        </div>
        <div className="h-2 rounded-full overflow-hidden" style={{ background: "var(--bg-input)" }}>
          <div
            className="h-full transition-all duration-200"
            style={{ width: `${Math.round(progress_ratio * 100)}%`, background: "var(--accent)" }}
          />
        </div>
      </div>

      {/* Log Console */}
      <div
        className="flex-1 min-h-[120px] flex flex-col rounded-xl border overflow-hidden"
        style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
      >
        <div className="px-3 py-1.5 border-b flex items-center justify-between text-[11px]" style={{ borderColor: "var(--border)" }}>
          <span className="font-semibold" style={{ color: "var(--text-muted)" }}>
            Nhật ký xử lý
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => navigator.clipboard.writeText(logs.join("\n"))}
              className="flex items-center gap-1 cursor-pointer hover:opacity-80"
              style={{ color: "var(--text-muted)" }}
            >
              <Copy className="w-3 h-3" /> Copy
            </button>
            <button
              type="button"
              onClick={() => api.clearLogs()}
              className="flex items-center gap-1 cursor-pointer hover:opacity-80"
              style={{ color: "var(--text-muted)" }}
            >
              <Trash2 className="w-3 h-3" /> Xóa
            </button>
          </div>
        </div>
        <div className="flex-1 overflow-y-auto p-2.5 font-mono text-[11px] space-y-0.5 selectable">
          {logs.map((line, i) => {
            const color = line.includes("❌") || line.includes("Lỗi")
              ? "var(--danger)"
              : line.includes("⚠️")
              ? "var(--warning)"
              : line.includes("✅") || line.includes("Hoàn tất")
              ? "var(--success)"
              : "var(--text-main)";
            return (
              <div key={i} style={{ color }} className="whitespace-pre-wrap break-words">
                {line}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
