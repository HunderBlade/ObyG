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
import type {
  CheckpointStorageMode,
  CheckpointSummary,
  WorkspaceSnapshot,
} from "../../api/types";

const CLEAR_ALL_CONFIRM_KEY = "__ALL__";
const DELETE_CONFIRM_TIMEOUT_MS = 3000;

interface Props {
  open: boolean;
  storageMode: CheckpointStorageMode;
  onChangeStorageMode: (mode: CheckpointStorageMode) => void;
  onClose: () => void;
  onOpenedSnapshot: (snap: WorkspaceSnapshot) => void;
}

export function SavedChaptersModal({
  open,
  storageMode,
  onChangeStorageMode,
  onClose,
  onOpenedSnapshot,
}: Props) {
  const confirm = useConfirm();
  const [items, setItems] = useState<CheckpointSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [editingFile, setEditingFile] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [pendingDeleteKey, setPendingDeleteKey] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    if (!open) {
      setPendingDeleteKey(null);
      return;
    }
    setLoading(true);
    setError("");
    setQuery("");
    setEditingFile(null);
    setDraftName("");
    setRenaming(false);
    setPendingDeleteKey(null);
    setDeleting(false);
    api
      .listCheckpoints()
      .then((res) => setItems(res.items))
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, [open]);

  useEffect(() => {
    if (!open || !pendingDeleteKey) return;
    const timer = window.setTimeout(() => setPendingDeleteKey(null), DELETE_CONFIRM_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [open, pendingDeleteKey]);

  // Intercept Escape in capture phase while confirming delete or renaming so global Escape doesn't close the modal
  useEffect(() => {
    if (!open || (!editingFile && !pendingDeleteKey)) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        if (pendingDeleteKey !== null) {
          setPendingDeleteKey(null);
        } else if (!renaming) {
          setEditingFile(null);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [open, editingFile, renaming, pendingDeleteKey]);

  if (!open) return null;

  const startRename = (item: CheckpointSummary) => {
    if (renaming || deleting) return;
    setError("");
    setPendingDeleteKey(null);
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
    if (deleting) return;
    setPendingDeleteKey(null);
    try {
      const snap = await api.openCheckpoint(cpFile);
      onOpenedSnapshot(snap);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleReopenTxt = async () => {
    setPendingDeleteKey(null);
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

  const handleDeleteOne = async (item: CheckpointSummary) => {
    if (deleting) return;
    if (pendingDeleteKey !== item.checkpoint_file) {
      setPendingDeleteKey(item.checkpoint_file);
      return;
    }
    setPendingDeleteKey(null);
    setDeleting(true);
    try {
      const res = await api.deleteCheckpoint(item.checkpoint_file);
      if (res.deleted) {
        setItems((prev) => prev.filter((it) => it.checkpoint_file !== item.checkpoint_file));
        if (editingFile === item.checkpoint_file) {
          setEditingFile(null);
        }
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeleting(false);
    }
  };

  const handleClearAll = async () => {
    if (!items.length || deleting) return;
    if (pendingDeleteKey !== CLEAR_ALL_CONFIRM_KEY) {
      setPendingDeleteKey(CLEAR_ALL_CONFIRM_KEY);
      return;
    }
    setPendingDeleteKey(null);
    const ok = await confirm({
      title: `Xóa toàn bộ ${items.length} chương đã lưu?`,
      message: `Bạn có chắc muốn xóa toàn bộ ${items.length} chương đã lưu? (Không xóa ảnh gốc hoặc file .txt)`,
      confirmText: "Xóa toàn bộ",
      cancelText: "Hủy",
      variant: "danger",
    });
    if (!ok) return;
    setDeleting(true);
    try {
      await api.clearAllCheckpoints();
      setItems([]);
      setEditingFile(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeleting(false);
    }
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
              <FileText className="w-3.5 h-3.5" /> Mở .txt / checkpoint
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

        <div
          className="px-4 py-2.5 border-b flex items-center justify-between gap-2 text-xs"
          style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
        >
          <span className="font-medium" style={{ color: "var(--text-muted)" }}>
            Nơi lưu checkpoint mặc định:
          </span>
          <div
            className="inline-flex rounded-lg border p-0.5"
            style={{ borderColor: "var(--border)", background: "var(--bg-panel)" }}
          >
            <button
              type="button"
              onClick={() => onChangeStorageMode("app")}
              className="px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer"
              style={
                storageMode === "app"
                  ? { background: "var(--accent)", color: "var(--on-accent)" }
                  : { color: "var(--text-muted)" }
              }
            >
              Trong ứng dụng
            </button>
            <button
              type="button"
              onClick={() => onChangeStorageMode("ocr_folder")}
              className="px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer"
              style={
                storageMode === "ocr_folder"
                  ? { background: "var(--accent)", color: "var(--on-accent)" }
                  : { color: "var(--text-muted)" }
              }
              title="Lưu obyg_checkpoint.json tại thư mục OCR và tự động lưu thêm bản sao dự phòng trong ứng dụng"
            >
              Thư mục OCR (+ Dự phòng)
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
                              color: "#F59E0B",
                              background: "rgba(245,158,11,0.14)",
                            }}
                            title="Thư mục ảnh gốc không còn tồn tại; có thể mở ở chế độ chỉ văn bản hoặc gắn lại thư mục ảnh"
                          >
                            <AlertTriangle className="w-3 h-3" />
                            Chỉ văn bản
                          </span>
                        )}
                        <span
                          className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium shrink-0 border"
                          style={{
                            borderColor: "var(--border)",
                            color: "var(--text-muted)",
                            background: "var(--bg-panel)",
                          }}
                        >
                          {s.storage_kind === "ocr_folder_with_backup"
                            ? "Thư mục OCR + Dự phòng"
                            : s.storage_kind === "ocr_folder"
                            ? "Thư mục OCR"
                            : "Trong ứng dụng"}
                        </span>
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
                        disabled={renaming || deleting}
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
                      disabled={renaming || deleting}
                      onClick={() => handleDeleteOne(s)}
                      className={
                        pendingDeleteKey === s.checkpoint_file
                          ? "px-2 py-1.5 rounded-lg border text-xs font-medium cursor-pointer disabled:opacity-40 flex items-center gap-1"
                          : "p-1.5 rounded-lg border text-xs cursor-pointer disabled:opacity-40"
                      }
                      style={
                        pendingDeleteKey === s.checkpoint_file
                          ? {
                              background: "var(--danger)",
                              borderColor: "var(--danger)",
                              color: "#fff",
                            }
                          : { borderColor: "var(--border)", color: "var(--text-muted)" }
                      }
                      title={
                        pendingDeleteKey === s.checkpoint_file
                          ? s.storage_kind && s.storage_kind !== "app"
                            ? "Bấm lần nữa để xóa obyg_checkpoint.json ở thư mục OCR và bản sao dự phòng (không xóa ảnh gốc hoặc file .txt)"
                            : "Bấm lần nữa để xóa chương đã lưu này"
                          : "Xóa chương đã lưu này"
                      }
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                      {pendingDeleteKey === s.checkpoint_file && <span>Xác nhận?</span>}
                    </button>
                    <button
                      type="button"
                      disabled={renaming || deleting}
                      onClick={() => handleOpenCheckpoint(s.checkpoint_file)}
                      className="px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                      style={{ background: "var(--accent)", color: "var(--on-accent)" }}
                      title={
                        missingSource
                          ? "Mở ở chế độ chỉ văn bản (có thể gắn lại thư mục ảnh sau)"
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
            disabled={items.length === 0 || renaming || deleting}
            className={
              pendingDeleteKey === CLEAR_ALL_CONFIRM_KEY
                ? "px-3 py-1.5 rounded-lg border text-xs font-medium cursor-pointer disabled:opacity-40"
                : "px-3 py-1.5 rounded-lg border text-xs cursor-pointer disabled:opacity-40"
            }
            style={
              pendingDeleteKey === CLEAR_ALL_CONFIRM_KEY
                ? {
                    background: "var(--danger)",
                    borderColor: "var(--danger)",
                    color: "#fff",
                  }
                : { borderColor: "var(--border)", color: "var(--danger)" }
            }
          >
            {pendingDeleteKey === CLEAR_ALL_CONFIRM_KEY ? "Xác nhận xóa tất cả?" : "Xóa tất cả"}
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
