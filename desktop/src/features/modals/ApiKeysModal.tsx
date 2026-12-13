import { useState } from "react";
import { Activity, CheckCircle2, KeyRound, Plus, Trash2, X, XCircle } from "lucide-react";
import { api } from "../../api/api";
import type { KeyHealthItem } from "../../api/types";

interface Props {
  open: boolean;
  keys: string[];
  apiMode: string;
  onClose: () => void;
  onSaveKeys: (keys: string[], apiMode: string) => Promise<void>;
}

const API_MODE_OPTIONS = [
  { value: "Google AI Studio", label: "Google AI Studio (mặc định)" },
  { value: "Vertex AI Express", label: "Vertex AI Express" },
];

export function ApiKeysModal({ open, keys, apiMode, onClose, onSaveKeys }: Props) {
  const [list, setList] = useState<string[]>(keys.length ? keys : [""]);
  const [selectedApiMode, setSelectedApiMode] = useState<string>(apiMode || "Google AI Studio");
  const [health, setHealth] = useState<KeyHealthItem[]>([]);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");

  if (!open) return null;

  const cleanedKeys = () => list.map((k) => k.trim()).filter(Boolean);

  const handleCheck = async () => {
    setChecking(true);
    setError("");
    try {
      const res = await api.checkKeysHealth(cleanedKeys(), selectedApiMode);
      setHealth(res.results);
      if (res.reordered_keys.length) {
        setList(res.reordered_keys);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setChecking(false);
    }
  };

  const handleSave = async () => {
    await onSaveKeys(cleanedKeys(), selectedApiMode);
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4">
      <div
        className="w-full max-w-lg rounded-xl border shadow-2xl flex flex-col max-h-[85vh]"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div className="px-4 py-3 border-b flex items-center justify-between" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center gap-2 font-semibold text-sm">
            <KeyRound className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span>Quản lý API Keys ({cleanedKeys().length})</span>
          </div>
          <button type="button" onClick={onClose} className="p-1 rounded hover:opacity-75 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-2.5 overflow-y-auto flex-1">
          <div className="space-y-1 pb-2 border-b" style={{ borderColor: "var(--border)" }}>
            <div className="flex items-center justify-between gap-2">
              <label className="text-xs font-medium whitespace-nowrap">Nhà cung cấp API</label>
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
                {API_MODE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
            <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Google AI Studio dùng key miễn phí/trả phí thông thường; Vertex AI Express ưu tiên RPM cao và không trễ giữa các request.
            </p>
          </div>
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>
            Key đầu tiên là key chính; các key bên dưới dùng dự phòng tự động khi hết quota hoặc lỗi 429.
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
                  <span title={h.detail || (h.ok ? "Hợp lệ" : "Lỗi")}>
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
            <Plus className="w-3.5 h-3.5" /> Thêm API Key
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
            <span>{checking ? "Đang kiểm tra..." : "Kiểm tra Key"}</span>
          </button>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3 py-1.5 rounded-lg border text-xs cursor-pointer"
              style={{ borderColor: "var(--border)" }}
            >
              Hủy
            </button>
            <button
              type="button"
              onClick={handleSave}
              className="px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer"
              style={{ background: "var(--accent)", color: "var(--on-accent)" }}
            >
              Lưu Keys
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
