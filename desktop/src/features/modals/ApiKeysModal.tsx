import { useState } from "react";
import { Activity, CheckCircle2, KeyRound, Plus, Trash2, X, XCircle } from "lucide-react";
import { api } from "../../api/api";
import type { KeyHealthItem } from "../../api/types";
import { useI18n } from "../../lib/i18n";

interface Props {
  open: boolean;
  keys: string[];
  apiMode: string;
  onClose: () => void;
  onSaveKeys: (keys: string[], apiMode: string) => Promise<void>;
}

export function ApiKeysModal({ open, keys, apiMode, onClose, onSaveKeys }: Props) {
  const { t } = useI18n();
  const [list, setList] = useState<string[]>(keys.length ? keys : [""]);
  const [selectedApiMode, setSelectedApiMode] = useState<string>(apiMode || "Google AI Studio");
  const [health, setHealth] = useState<KeyHealthItem[]>([]);
  const [checking, setChecking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  if (!open) return null;

  const apiModeOptions = [
    { value: "Google AI Studio", label: t("keysModal.studioDefault") },
    { value: "Vertex AI Express", label: "Vertex AI Express" },
  ];

  const cleanedKeys = () => list.map((k) => k.trim()).filter(Boolean);

  const handleCheck = async () => {
    const cleaned = cleanedKeys();
    setChecking(true);
    setError("");
    try {
      const res = await api.checkKeysHealth(cleaned, selectedApiMode);
      setHealth(res.results);
      if (res.reordered_keys.length) {
        setList(res.reordered_keys);
      } else {
        setList(cleaned.length ? cleaned : [""]);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setChecking(false);
    }
  };

  const handleSave = async () => {
    if (saving) return;
    setSaving(true);
    setError("");
    try {
      await onSaveKeys(cleanedKeys(), selectedApiMode);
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
        aria-labelledby="api-keys-modal-title"
        className="w-full max-w-lg rounded-xl border shadow-2xl flex flex-col max-h-[85vh]"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div className="px-4 py-3 border-b flex items-center justify-between" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center gap-2 font-semibold text-sm">
            <KeyRound className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span id="api-keys-modal-title">{t("keysModal.title")} ({cleanedKeys().length})</span>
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

        <div className="p-4 space-y-2.5 overflow-y-auto flex-1">
          <div className="space-y-1 pb-2 border-b" style={{ borderColor: "var(--border)" }}>
            <div className="flex items-center justify-between gap-2">
              <label className="text-xs font-medium whitespace-nowrap">{t("keysModal.provider")}</label>
              <select
                value={selectedApiMode}
                onChange={(e) => {
                  setSelectedApiMode(e.target.value);
                  setHealth([]);
                }}
                className="px-2.5 py-1.5 rounded-lg border text-xs outline-none"
                style={{
                  background: "var(--bg-input)",
                  borderColor: "var(--border)",
                  color: "var(--text-main)",
                }}
              >
                {apiModeOptions.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
            <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              {selectedApiMode === "Vertex AI Express"
                ? t("keysModal.providerVertexDesc")
                : t("keysModal.providerStudioDesc")}
            </p>
          </div>
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>
            {t("keysModal.keyPoolHint")}
          </p>
          {list.map((val, idx) => {
            const h = health[idx];
            return (
              <div key={idx} className="flex items-center gap-2">
                <span className="text-xs w-6 text-right shrink-0" style={{ color: "var(--text-muted)" }}>
                  #{idx + 1}
                </span>
                <input
                  type="password"
                  value={val}
                  onChange={(e) => {
                    setList((prev) => prev.map((x, i) => (i === idx ? e.target.value : x)));
                    setHealth([]);
                  }}
                  placeholder="AIza..."
                  className="flex-1 px-2.5 py-1.5 rounded-lg border text-xs outline-none selectable"
                  style={{
                    background: "var(--bg-input)",
                    borderColor: "var(--border)",
                    color: "var(--text-main)",
                  }}
                />
                {h && (
                  <span title={h.detail || (h.ok ? t("keysModal.valid") : t("keysModal.error"))}>
                    {h.ok ? (
                      <CheckCircle2 className="w-4 h-4" style={{ color: "var(--success)" }} />
                    ) : (
                      <XCircle className="w-4 h-4" style={{ color: "var(--danger)" }} />
                    )}
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => {
                    setList((prev) => (prev.length > 1 ? prev.filter((_, i) => i !== idx) : [""]));
                    setHealth([]);
                  }}
                  aria-label={t("common.delete")}
                  title={t("common.delete")}
                  className="p-1.5 rounded-lg border cursor-pointer"
                  style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            );
          })}

          <button
            type="button"
            onClick={() => {
              setList((prev) => [...prev, ""]);
              setHealth([]);
            }}
            className="flex items-center gap-1.5 text-xs font-medium px-2.5 py-1.5 rounded-lg border cursor-pointer"
            style={{ borderColor: "var(--border)", color: "var(--accent)" }}
          >
            <Plus className="w-3.5 h-3.5" /> {t("keysModal.add")}
          </button>

          {error && (
            <p className="text-xs" style={{ color: "var(--danger)" }}>
              {error}
            </p>
          )}
        </div>

        <div className="px-4 py-3 border-t flex items-center justify-between" style={{ borderColor: "var(--border)" }}>
          <button
            type="button"
            onClick={handleCheck}
            disabled={checking || cleanedKeys().length === 0}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-medium cursor-pointer disabled:opacity-50"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <Activity className="w-3.5 h-3.5" />
            <span>{checking ? t("keysModal.checking") : t("keysModal.checkAll")}</span>
          </button>
          <div className="flex items-center gap-2">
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
              disabled={saving}
              onClick={handleSave}
              className="px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-50"
              style={{ background: "var(--accent)", color: "var(--on-accent)" }}
            >
              {t("keysModal.save", { count: cleanedKeys().length })}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
