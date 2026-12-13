import { useEffect, useState } from "react";
import { FileText, FolderClock, Trash2, X } from "lucide-react";
import { api } from "../../api/api";
import { useConfirm } from "../layout/ConfirmDialog";
import type { CheckpointSummary, WorkspaceSnapshot } from "../../api/types";

interface Props {
  open: boolean;
  onClose: () => void;
  onOpenedSnapshot: (snap: WorkspaceSnapshot) => void;
}

export function SavedChaptersModal({ open, onClose, onOpenedSnapshot }: Props) {
  const confirm = useConfirm();
  const [items, setItems] = useState<CheckpointSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    setError("");
    api
      .listCheckpoints()
      .then((res) => setItems(res.items))
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, [open]);

  if (!open) return null;

  const handleOpenCheckpoint = async (cpFile: string) => {
    try {
      const snap = await api.openCheckpoint(cpFile);
      onOpenedSnapshot(snap);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleReopenTxt = async () => {
    const txtPath = await window.pywebview?.api?.pick_open_txt();
    if (!txtPath) return;
    try {
      const snap = await api.reopenExportedTxt(txtPath);
      onOpenedSnapshot(snap);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleDeleteOne = async (cpFile: string) => {
    try {
      const res = await api.deleteCheckpoint(cpFile);
      if (res.deleted) {
        setItems((prev) => prev.filter((it) => it.checkpoint_file !== cpFile));
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleClearAll = async () => {
    if (!items.length) return;
    const ok = await confirm({
      title: "Xóa toàn bộ checkpoint?",
      message: "Bạn có chắc muốn xóa toàn bộ checkpoint local đã lưu?",
      confirmText: "Xóa toàn bộ",
      cancelText: "Hủy",
      variant: "danger",
    });
    if (!ok) return;
    await api.clearAllCheckpoints();
    setItems([]);
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4">
      <div
        className="w-full max-w-2xl rounded-xl border shadow-2xl flex flex-col max-h-[82vh]"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div className="px-4 py-3 border-b flex items-center justify-between" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center gap-2 font-semibold text-sm">
            <FolderClock className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span>Chương đã lưu (Local Checkpoints)</span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleReopenTxt}
              className="flex items-center gap-1 px-2.5 py-1 rounded-lg border text-xs cursor-pointer"
              style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            >
              <FileText className="w-3.5 h-3.5" /> Mở từ file .txt
            </button>
            <button type="button" onClick={onClose} className="p-1 rounded hover:opacity-75 cursor-pointer">
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="p-4 flex-1 overflow-y-auto space-y-2">
          {error && (
            <p className="text-xs mb-2" style={{ color: "var(--danger)" }}>
              {error}
            </p>
          )}
          {loading ? (
            <p className="text-xs text-center py-10" style={{ color: "var(--text-muted)" }}>
              Đang tải danh sách...
            </p>
          ) : items.length === 0 ? (
            <p className="text-xs text-center py-10" style={{ color: "var(--text-muted)" }}>
              Chưa có chương nào được lưu checkpoint local.
            </p>
          ) : (
            items.map((s) => (
              <div
                key={s.checkpoint_file}
                className="p-3 rounded-lg border flex items-center justify-between gap-3"
                style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
              >
                <div className="min-w-0">
                  <div className="font-semibold text-xs truncate">{s.chapter_name}</div>
                  <div className="text-[11px] mt-0.5 flex flex-wrap gap-2" style={{ color: "var(--text-muted)" }}>
                    <span>{s.page_count} trang</span>
                    {s.has_translation && <span>• Đã dịch</span>}
                    {s.exported_paths.length > 0 && <span>• Đã xuất .txt</span>}
                    {s.updated_at && <span>• {s.updated_at.replace("T", " ")}</span>}
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => handleDeleteOne(s.checkpoint_file)}
                    className="p-1.5 rounded-lg border text-xs cursor-pointer"
                    style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                    title="Xóa checkpoint này"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => handleOpenCheckpoint(s.checkpoint_file)}
                    className="px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer"
                    style={{ background: "var(--accent)", color: "var(--on-accent)" }}
                  >
                    Mở
                  </button>
                </div>
              </div>
            ))
          )}
        </div>

        <div className="px-4 py-3 border-t flex items-center justify-between" style={{ borderColor: "var(--border)" }}>
          <button
            type="button"
            onClick={handleClearAll}
            disabled={items.length === 0}
            className="px-3 py-1.5 rounded-lg border text-xs cursor-pointer disabled:opacity-40"
            style={{ borderColor: "var(--border)", color: "var(--danger)" }}
          >
            Xóa tất cả
          </button>
          <button
            type="button"
            onClick={onClose}
            className="px-3.5 py-1.5 rounded-lg border text-xs cursor-pointer"
            style={{ borderColor: "var(--border)" }}
          >
            Đóng
          </button>
        </div>
      </div>
    </div>
  );
}
