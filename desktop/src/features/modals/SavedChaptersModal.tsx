import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Check,
  FileText,
  Folder,
  FolderClock,
  Pencil,
  Search,
  Trash2,
  X,
} from "lucide-react";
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
  const [query, setQuery] = useState("");
  const [editingFile, setEditingFile] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [renaming, setRenaming] = useState(false);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    setError("");
    setQuery("");
    setEditingFile(null);
    setDraftName("");
    setRenaming(false);
    api
      .listCheckpoints()
      .then((res) => setItems(res.items))
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, [open]);

  // Intercept Escape in capture phase while renaming so global Escape doesn't close the modal
  useEffect(() => {
    if (!open || !editingFile) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        if (!renaming) {
          setEditingFile(null);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [open, editingFile, renaming]);

  if (!open) return null;

  const startRename = (item: CheckpointSummary) => {
    if (renaming) return;
    setError("");
    setEditingFile(item.checkpoint_file);
    setDraftName(item.chapter_name);
  };

  const commitRename = async (cpFile: string) => {
    if (renaming) return;
    setRenaming(true);
    setError("");
    try {
      const res = await api.renameCheckpoint(cpFile, draftName);
      setItems((prev) =>
        prev.map((it) => (it.checkpoint_file === cpFile ? res.item : it))
      );
      setEditingFile(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRenaming(false);
    }
  };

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
        if (editingFile === cpFile) {
          setEditingFile(null);
        }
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
    setEditingFile(null);
  };

  const normalizedQuery = query.trim().toLowerCase();
  const filteredItems = normalizedQuery
    ? items.filter(
        (s) =>
          s.chapter_name.toLowerCase().includes(normalizedQuery) ||
          s.source_dir.toLowerCase().includes(normalizedQuery)
      )
    : items;

  return (
    <div className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4">
      <div
        className="w-full max-w-2xl rounded-xl border shadow-2xl flex flex-col max-h-[82vh]"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div
          className="px-4 py-3 border-b flex items-center justify-between"
          style={{ borderColor: "var(--border)" }}
        >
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
            <button
              type="button"
              onClick={onClose}
              className="p-1 rounded hover:opacity-75 cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {items.length > 0 && (
          <div className="px-4 pt-3">
            <div
              className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg border text-xs"
              style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
            >
              <Search className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--text-muted)" }} />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Tìm theo tên chương hoặc đường dẫn thư mục..."
                className="flex-1 min-w-0 bg-transparent outline-none"
                style={{ color: "var(--text-main)" }}
              />
              {query && (
                <button
                  type="button"
                  onClick={() => setQuery("")}
                  className="p-0.5 rounded hover:opacity-75 cursor-pointer"
                  style={{ color: "var(--text-muted)" }}
                  title="Xóa bộ lọc"
                >
                  <X className="w-3 h-3" />
                </button>
              )}
            </div>
          </div>
        )}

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
          ) : filteredItems.length === 0 ? (
            <p className="text-xs text-center py-10" style={{ color: "var(--text-muted)" }}>
              Không tìm thấy chương đã lưu nào khớp với bộ lọc.
            </p>
          ) : (
            filteredItems.map((s) => {
              const isEditing = editingFile === s.checkpoint_file;
              const missingSource = s.source_exists === false;

              return (
                <div
                  key={s.checkpoint_file}
                  className="p-3 rounded-lg border flex items-center justify-between gap-3"
                  style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
                >
                  <div className="min-w-0 flex-1">
                    {isEditing ? (
                      <div className="flex items-center gap-1.5">
                        <input
                          type="text"
                          autoFocus
                          maxLength={120}
                          disabled={renaming}
                          value={draftName}
                          onChange={(e) => setDraftName(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              void commitRename(s.checkpoint_file);
                            }
                          }}
                          placeholder="Để trống để dùng tên thư mục gốc"
                          className="flex-1 min-w-0 px-2 py-1 rounded border text-xs font-semibold outline-none"
                          style={{
                            borderColor: "var(--accent)",
                            background: "var(--bg-panel)",
                            color: "var(--text-main)",
                          }}
                        />
                        <button
                          type="button"
                          disabled={renaming}
                          onClick={() => void commitRename(s.checkpoint_file)}
                          className="p-1.5 rounded border cursor-pointer disabled:opacity-40"
                          style={{
                            borderColor: "var(--accent)",
                            background: "var(--accent)",
                            color: "var(--on-accent)",
                          }}
                          title="Lưu tên chương (Enter)"
                        >
                          <Check className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={renaming}
                          onClick={() => setEditingFile(null)}
                          className="p-1.5 rounded border cursor-pointer disabled:opacity-40"
                          style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                          title="Hủy đổi tên (Esc)"
                        >
                          <X className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    ) : (
                      <div className="flex items-center gap-2 min-w-0">
                        <div
                          onDoubleClick={() => startRename(s)}
                          className="font-semibold text-xs truncate cursor-text"
                          title={`${s.chapter_name} (Nhấp đúp để đổi tên)`}
                        >
                          {s.chapter_name}
                        </div>
                        {missingSource && (
                          <span
                            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium shrink-0"
                            style={{
                              color: "var(--danger)",
                              background: "rgba(239,68,68,0.12)",
                            }}
                            title="Thư mục ảnh gốc không còn tồn tại trên đĩa"
                          >
                            <AlertTriangle className="w-3 h-3" />
                            Thiếu thư mục
                          </span>
                        )}
                      </div>
                    )}

                    {s.source_dir && (
                      <div
                        className="mt-1 flex items-center gap-1 min-w-0 text-[11px]"
                        style={{ color: missingSource ? "var(--danger)" : "var(--text-muted)" }}
                      >
                        <Folder className="w-3 h-3 shrink-0 opacity-80" />
                        <span className="font-mono truncate" title={s.source_dir}>
                          {s.source_dir}
                        </span>
                      </div>
                    )}

                    <div
                      className="text-[11px] mt-0.5 flex flex-wrap gap-2"
                      style={{ color: "var(--text-muted)" }}
                    >
                      <span>{s.page_count} trang</span>
                      {s.has_translation && <span>• Đã dịch</span>}
                      {s.exported_paths.length > 0 && <span>• Đã xuất .txt</span>}
                      {s.updated_at && <span>• {s.updated_at.replace("T", " ")}</span>}
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
                    {!isEditing && (
                      <button
                        type="button"
                        disabled={renaming}
                        onClick={() => startRename(s)}
                        className="p-1.5 rounded-lg border text-xs cursor-pointer disabled:opacity-40"
                        style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                        title="Đổi tên chương"
                      >
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={renaming}
                      onClick={() => handleDeleteOne(s.checkpoint_file)}
                      className="p-1.5 rounded-lg border text-xs cursor-pointer disabled:opacity-40"
                      style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                      title="Xóa checkpoint này"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      disabled={missingSource || renaming}
                      onClick={() => handleOpenCheckpoint(s.checkpoint_file)}
                      className="px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                      style={{ background: "var(--accent)", color: "var(--on-accent)" }}
                      title={
                        missingSource
                          ? "Thư mục ảnh gốc không còn tồn tại trên đĩa"
                          : "Mở chương đã lưu"
                      }
                    >
                      Mở
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>

        <div
          className="px-4 py-3 border-t flex items-center justify-between"
          style={{ borderColor: "var(--border)" }}
        >
          <button
            type="button"
            onClick={handleClearAll}
            disabled={items.length === 0 || renaming}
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
