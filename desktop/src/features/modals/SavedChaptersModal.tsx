import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowUpDown,
  Check,
  FileText,
  Folder,
  FolderClock,
  FolderPlus,
  Pencil,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../../api/api";
import { useConfirm } from "../layout/ConfirmDialog";
import { useI18n } from "../../lib/i18n";
import type {
  CheckpointStorageMode,
  CheckpointSummary,
  WorkspaceSnapshot,
} from "../../api/types";

const CLEAR_ALL_CONFIRM_KEY = "__ALL__";
const FOLDER_ALL_KEY = "__ALL__";
const FOLDER_UNCAT_KEY = "__UNCAT__";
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
  const { t } = useI18n();
  const confirm = useConfirm();
  const [items, setItems] = useState<CheckpointSummary[]>([]);
  const [folders, setFolders] = useState<string[]>([]);
  const [selectedFolder, setSelectedFolder] = useState<string>(FOLDER_ALL_KEY);
  const [sortBy, setSortBy] = useState<"recent" | "name">("recent");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [editingFile, setEditingFile] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [pendingDeleteKey, setPendingDeleteKey] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  const [creatingFolder, setCreatingFolder] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [renamingFolder, setRenamingFolder] = useState<string | null>(null);
  const [draftFolderName, setDraftFolderName] = useState("");
  const [pendingDeleteFolder, setPendingDeleteFolder] = useState<string | null>(null);
  const [busyFolder, setBusyFolder] = useState(false);

  useEffect(() => {
    if (!open) {
      setPendingDeleteKey(null);
      setPendingDeleteFolder(null);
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
    setCreatingFolder(false);
    setNewFolderName("");
    setRenamingFolder(null);
    setDraftFolderName("");
    setPendingDeleteFolder(null);
    setBusyFolder(false);
    api
      .listCheckpoints()
      .then((res) => {
        setItems(res.items);
        setFolders(res.folders ?? []);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, [open]);

  useEffect(() => {
    if (!open || !pendingDeleteKey) return;
    const timer = window.setTimeout(() => setPendingDeleteKey(null), DELETE_CONFIRM_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [open, pendingDeleteKey]);

  useEffect(() => {
    if (!open || !pendingDeleteFolder) return;
    const timer = window.setTimeout(() => setPendingDeleteFolder(null), DELETE_CONFIRM_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [open, pendingDeleteFolder]);

  useEffect(() => {
    if (
      !open ||
      (!editingFile &&
        !pendingDeleteKey &&
        !creatingFolder &&
        !renamingFolder &&
        !pendingDeleteFolder)
    ) {
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        if (pendingDeleteKey !== null) {
          setPendingDeleteKey(null);
        } else if (pendingDeleteFolder !== null) {
          setPendingDeleteFolder(null);
        } else if (renamingFolder !== null && !busyFolder) {
          setRenamingFolder(null);
        } else if (creatingFolder && !busyFolder) {
          setCreatingFolder(false);
        } else if (!renaming) {
          setEditingFile(null);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [
    open,
    editingFile,
    renaming,
    pendingDeleteKey,
    creatingFolder,
    renamingFolder,
    pendingDeleteFolder,
    busyFolder,
  ]);

  if (!open) return null;

  const isAnyBusy = renaming || deleting || busyFolder;

  const startRename = (item: CheckpointSummary) => {
    if (isAnyBusy) return;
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

  const handleMoveToFolder = async (cpFile: string, folder: string) => {
    if (isAnyBusy) return;
    setBusyFolder(true);
    setError("");
    try {
      const res = await api.setCheckpointFolder(cpFile, folder);
      setItems((prev) =>
        prev.map((it) => (it.checkpoint_file === cpFile ? res.item : it))
      );
      setFolders(res.folders);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyFolder(false);
    }
  };

  const handleCreateFolder = async () => {
    const trimmed = newFolderName.trim();
    if (!trimmed || busyFolder) return;
    setBusyFolder(true);
    setError("");
    try {
      const res = await api.createCheckpointFolder(trimmed);
      setFolders(res.folders);
      setNewFolderName("");
      setCreatingFolder(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyFolder(false);
    }
  };

  const startRenameFolder = (folder: string) => {
    if (isAnyBusy) return;
    setError("");
    setPendingDeleteFolder(null);
    setCreatingFolder(false);
    setRenamingFolder(folder);
    setDraftFolderName(folder);
  };

  const commitRenameFolder = async (oldName: string) => {
    const trimmed = draftFolderName.trim();
    if (!trimmed || busyFolder) return;
    setBusyFolder(true);
    setError("");
    try {
      const res = await api.renameCheckpointFolder(oldName, trimmed);
      setFolders(res.folders);
      setItems(res.items);
      if (selectedFolder === oldName) {
        const nextName = res.folders.find((f) => f.toLowerCase() === trimmed.toLowerCase()) ?? trimmed;
        setSelectedFolder(nextName);
      }
      setRenamingFolder(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyFolder(false);
    }
  };

  const handleDeleteFolder = async (folder: string) => {
    if (isAnyBusy) return;
    if (pendingDeleteFolder !== folder) {
      setPendingDeleteFolder(folder);
      return;
    }
    setPendingDeleteFolder(null);
    setBusyFolder(true);
    setError("");
    try {
      const res = await api.deleteCheckpointFolder(folder);
      setFolders(res.folders);
      setItems(res.items);
      if (selectedFolder === folder) {
        setSelectedFolder(FOLDER_ALL_KEY);
      }
      if (renamingFolder === folder) {
        setRenamingFolder(null);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyFolder(false);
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
      title: t("savedModal.clearAllTitle", { count: items.length }),
      message: t("savedModal.clearAllMessage", { count: items.length }),
      confirmText: t("savedModal.clearAllBtn"),
      cancelText: t("common.cancel"),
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

  const uncatCount = items.filter((s) => !(s.folder || "").trim()).length;
  const folderCounts = new Map<string, number>();
  for (const s of items) {
    const f = (s.folder || "").trim();
    if (f) {
      folderCounts.set(f, (folderCounts.get(f) ?? 0) + 1);
    }
  }

  const scopedItems =
    selectedFolder === FOLDER_ALL_KEY
      ? items
      : selectedFolder === FOLDER_UNCAT_KEY
      ? items.filter((s) => !(s.folder || "").trim())
      : items.filter((s) => (s.folder || "").trim() === selectedFolder);

  const normalizedQuery = query.trim().toLowerCase();
  const filteredItems = normalizedQuery
    ? scopedItems.filter(
        (s) =>
          s.chapter_name.toLowerCase().includes(normalizedQuery) ||
          s.source_dir.toLowerCase().includes(normalizedQuery) ||
          (s.folder || "").toLowerCase().includes(normalizedQuery)
      )
    : scopedItems;

  const displayedItems =
    sortBy === "name"
      ? [...filteredItems].sort((a, b) =>
          a.chapter_name.localeCompare(b.chapter_name, undefined, {
            numeric: true,
            sensitivity: "base",
          })
        )
      : filteredItems;

  return (
    <div className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="saved-chapters-title"
        className="w-full max-w-4xl h-[84vh] rounded-xl border shadow-2xl flex flex-col"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div
          className="px-4 py-3 border-b flex items-center justify-between"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="flex items-center gap-2 font-semibold text-sm">
            <FolderClock className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span id="saved-chapters-title">{t("savedModal.title")}</span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleReopenTxt}
              className="obyg-btn flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs font-medium cursor-pointer transition-colors"
              style={{ borderColor: "var(--border)", background: "var(--bg-input)", color: "var(--text-main)" }}
            >
              <FileText className="w-3.5 h-3.5" /> {t("savedModal.openTxtBtn")}
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label={t("common.close")}
              className="obyg-btn p-1.5 rounded-lg cursor-pointer transition-colors"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div
          className="px-4 py-2.5 border-b flex items-center justify-between gap-2 text-xs"
          style={{ borderColor: "var(--border)", background: "var(--bg-panel)" }}
        >
          <span className="font-medium" style={{ color: "var(--text-muted)" }}>
            {t("savedModal.storageMode")}
          </span>
          <div
            className="inline-flex rounded-lg border p-0.5"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <button
              type="button"
              data-active={storageMode === "app" ? "true" : undefined}
              onClick={() => onChangeStorageMode("app")}
              className="obyg-btn px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer transition-colors"
              style={
                storageMode === "app"
                  ? { background: "var(--accent)", color: "var(--on-accent)" }
                  : { color: "var(--text-muted)" }
              }
            >
              {t("savedModal.storageApp")}
            </button>
            <button
              type="button"
              data-active={storageMode === "ocr_folder" ? "true" : undefined}
              onClick={() => onChangeStorageMode("ocr_folder")}
              className="obyg-btn px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer transition-colors"
              style={
                storageMode === "ocr_folder"
                  ? { background: "var(--accent)", color: "var(--on-accent)" }
                  : { color: "var(--text-muted)" }
              }
              title={t("savedModal.storageFolderTooltip")}
            >
              {t("savedModal.storageFolder")}
            </button>
          </div>
        </div>

        <div className="flex-1 min-h-0 flex">
          {/* Left Folder Sidebar */}
          <aside
            className="w-56 shrink-0 border-r flex flex-col min-h-0"
            style={{ borderColor: "var(--border)", background: "var(--bg-main)" }}
          >
            <div
              className="px-3 py-2 border-b flex items-center justify-between text-xs font-semibold"
              style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
            >
              <span>{t("savedModal.foldersTitle")}</span>
              <button
                type="button"
                disabled={isAnyBusy}
                onClick={() => {
                  setError("");
                  setRenamingFolder(null);
                  setPendingDeleteFolder(null);
                  setNewFolderName("");
                  setCreatingFolder(true);
                }}
                className="obyg-btn inline-flex items-center gap-1 px-2 py-1 rounded-lg border text-[11px] font-medium cursor-pointer disabled:opacity-40 transition-colors"
                style={{
                  borderColor: "var(--border)",
                  background: "var(--bg-panel)",
                  color: "var(--text-main)",
                }}
                title={t("savedModal.folderNewTitle")}
              >
                <FolderPlus className="w-3 h-3" />
                {t("savedModal.folderNewBtn")}
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-2 space-y-1 text-xs">
              {creatingFolder && (
                <div className="flex items-center gap-1 p-1 rounded-lg border" style={{ borderColor: "var(--accent)", background: "var(--bg-panel)" }}>
                  <input
                    type="text"
                    autoFocus
                    maxLength={80}
                    disabled={busyFolder}
                    value={newFolderName}
                    onChange={(e) => setNewFolderName(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        void handleCreateFolder();
                      }
                    }}
                    placeholder={t("savedModal.folderPlaceholder")}
                    className="flex-1 min-w-0 px-1.5 py-0.5 bg-transparent outline-none text-xs"
                    style={{ color: "var(--text-main)" }}
                  />
                  <button
                    type="button"
                    disabled={busyFolder || !newFolderName.trim()}
                    onClick={() => void handleCreateFolder()}
                    className="p-1 rounded cursor-pointer disabled:opacity-40"
                    style={{ background: "var(--accent)", color: "var(--on-accent)" }}
                    aria-label={t("savedModal.folderNewTitle")}
                  >
                    <Check className="w-3 h-3" />
                  </button>
                  <button
                    type="button"
                    disabled={busyFolder}
                    onClick={() => setCreatingFolder(false)}
                    className="p-1 rounded cursor-pointer disabled:opacity-40"
                    style={{ color: "var(--text-muted)" }}
                    aria-label={t("common.cancel")}
                  >
                    <X className="w-3 h-3" />
                  </button>
                </div>
              )}

              <button
                type="button"
                data-selected={selectedFolder === FOLDER_ALL_KEY ? "true" : undefined}
                onClick={() => setSelectedFolder(FOLDER_ALL_KEY)}
                className="obyg-row w-full px-2.5 py-1.5 rounded-lg flex items-center justify-between gap-2 text-left cursor-pointer transition-colors"
                style={
                  selectedFolder === FOLDER_ALL_KEY
                    ? { background: "var(--row-selected)", color: "var(--text-main)", fontWeight: 600 }
                    : { color: "var(--text-main)" }
                }
              >
                <span className="truncate">{t("savedModal.folderAll")}</span>
                <span className="text-[11px] tabular-nums" style={{ color: "var(--text-muted)" }}>
                  {items.length}
                </span>
              </button>

              <button
                type="button"
                data-selected={selectedFolder === FOLDER_UNCAT_KEY ? "true" : undefined}
                onClick={() => setSelectedFolder(FOLDER_UNCAT_KEY)}
                className="obyg-row w-full px-2.5 py-1.5 rounded-lg flex items-center justify-between gap-2 text-left cursor-pointer transition-colors"
                style={
                  selectedFolder === FOLDER_UNCAT_KEY
                    ? { background: "var(--row-selected)", color: "var(--text-main)", fontWeight: 600 }
                    : { color: "var(--text-main)" }
                }
              >
                <span className="truncate">{t("savedModal.folderUncategorized")}</span>
                <span className="text-[11px] tabular-nums" style={{ color: "var(--text-muted)" }}>
                  {uncatCount}
                </span>
              </button>

              {folders.length > 0 && (
                <div className="my-1.5 border-t" style={{ borderColor: "var(--border)" }} />
              )}

              {folders.map((folder) => {
                const isSelected = selectedFolder === folder;
                const isRenamingThis = renamingFolder === folder;
                const isArmedDelete = pendingDeleteFolder === folder;
                const count = folderCounts.get(folder) ?? 0;

                if (isRenamingThis) {
                  return (
                    <div
                      key={folder}
                      className="flex items-center gap-1 p-1 rounded-lg border"
                      style={{ borderColor: "var(--accent)", background: "var(--bg-panel)" }}
                    >
                      <input
                        type="text"
                        autoFocus
                        maxLength={80}
                        disabled={busyFolder}
                        value={draftFolderName}
                        onChange={(e) => setDraftFolderName(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            void commitRenameFolder(folder);
                          }
                        }}
                        className="flex-1 min-w-0 px-1.5 py-0.5 bg-transparent outline-none text-xs"
                        style={{ color: "var(--text-main)" }}
                      />
                      <button
                        type="button"
                        disabled={busyFolder || !draftFolderName.trim()}
                        onClick={() => void commitRenameFolder(folder)}
                        className="p-1 rounded cursor-pointer disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "var(--on-accent)" }}
                        aria-label={t("savedModal.folderRenameTitle")}
                      >
                        <Check className="w-3 h-3" />
                      </button>
                      <button
                        type="button"
                        disabled={busyFolder}
                        onClick={() => setRenamingFolder(null)}
                        className="p-1 rounded cursor-pointer disabled:opacity-40"
                        style={{ color: "var(--text-muted)" }}
                        aria-label={t("common.cancel")}
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </div>
                  );
                }

                return (
                  <div
                    key={folder}
                    data-selected={isSelected ? "true" : undefined}
                    className="obyg-row group rounded-lg px-2 py-1.5 flex items-center gap-1 transition-colors"
                    style={
                      isSelected
                        ? { background: "var(--row-selected)", color: "var(--text-main)" }
                        : { color: "var(--text-main)" }
                    }
                  >
                    <button
                      type="button"
                      onClick={() => setSelectedFolder(folder)}
                      onDoubleClick={() => startRenameFolder(folder)}
                      className="flex-1 min-w-0 flex items-center gap-1.5 text-left cursor-pointer"
                      title={folder}
                    >
                      <Folder
                        className="w-3.5 h-3.5 shrink-0 opacity-80"
                        style={{ color: isSelected ? "var(--accent)" : "var(--text-muted)" }}
                      />
                      <span className={`truncate ${isSelected ? "font-semibold" : ""}`}>{folder}</span>
                    </button>
                    {!isArmedDelete && (
                      <span className="text-[11px] tabular-nums shrink-0" style={{ color: "var(--text-muted)" }}>
                        {count}
                      </span>
                    )}
                    <div
                      className={`flex items-center gap-0.5 shrink-0 transition-opacity ${
                        isArmedDelete
                          ? "opacity-100"
                          : "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100"
                      }`}
                    >
                      {!isArmedDelete && (
                        <button
                          type="button"
                          disabled={isAnyBusy}
                          onClick={() => startRenameFolder(folder)}
                          className="obyg-btn p-1 rounded cursor-pointer disabled:opacity-40 transition-colors"
                          style={{ color: "var(--text-muted)" }}
                          title={t("savedModal.folderRenameTitle")}
                          aria-label={t("savedModal.folderRenameTitle")}
                        >
                          <Pencil className="w-3 h-3" />
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={isAnyBusy}
                        onClick={() => void handleDeleteFolder(folder)}
                        className={
                          isArmedDelete
                            ? "px-1.5 py-0.5 rounded text-[10px] font-medium cursor-pointer disabled:opacity-40 flex items-center gap-0.5"
                            : "obyg-btn p-1 rounded cursor-pointer disabled:opacity-40 transition-colors"
                        }
                        style={
                          isArmedDelete
                            ? { background: "var(--danger)", color: "var(--on-accent)" }
                            : { color: "var(--text-muted)" }
                        }
                        title={
                          isArmedDelete
                            ? t("savedModal.folderDeleteArm")
                            : t("savedModal.folderDeleteTooltip")
                        }
                        aria-label={t("savedModal.folderDeleteTooltip")}
                      >
                        <Trash2 className="w-3 h-3" />
                        {isArmedDelete && <span>{t("common.confirm")}?</span>}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </aside>

          {/* Right Chapter List Pane */}
          <div className="flex-1 min-w-0 flex flex-col min-h-0">
            {items.length > 0 && (
              <div className="px-4 pt-3 flex items-center gap-2">
                <div
                  className="flex-1 min-w-0 flex items-center gap-2 px-2.5 py-1.5 rounded-lg border text-xs"
                  style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
                >
                  <Search className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--text-muted)" }} />
                  <input
                    type="text"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder={t("savedModal.searchPlaceholder")}
                    className="flex-1 min-w-0 bg-transparent outline-none"
                    style={{ color: "var(--text-main)" }}
                  />
                  {query && (
                    <button
                      type="button"
                      onClick={() => setQuery("")}
                      className="obyg-btn p-0.5 rounded cursor-pointer transition-colors"
                      style={{ color: "var(--text-muted)" }}
                      title={t("savedModal.clearFilter")}
                    >
                      <X className="w-3 h-3" />
                    </button>
                  )}
                </div>
                <button
                  type="button"
                  data-active={sortBy === "name" ? "true" : undefined}
                  onClick={() => setSortBy((prev) => (prev === "recent" ? "name" : "recent"))}
                  className="obyg-btn px-2.5 py-1.5 rounded-lg border text-xs font-medium flex items-center gap-1.5 shrink-0 cursor-pointer transition-colors"
                  style={{
                    borderColor: sortBy === "name" ? "var(--accent)" : "var(--border)",
                    background: sortBy === "name" ? "var(--row-selected)" : "var(--bg-input)",
                    color: "var(--text-main)",
                  }}
                >
                  <ArrowUpDown className="w-3.5 h-3.5" />
                  <span>{sortBy === "recent" ? t("savedModal.sortRecent") : t("savedModal.sortName")}</span>
                </button>
              </div>
            )}

            <div
              className="p-4 flex-1 overflow-y-auto space-y-2"
              style={{ scrollbarGutter: "stable" }}
            >
              {error && (
                <div
                  role="alert"
                  className="px-3 py-2 rounded-lg border text-xs flex items-center gap-2 mb-2"
                  style={{
                    borderColor: "var(--danger)",
                    color: "var(--danger)",
                    background: "var(--bg-input)",
                  }}
                >
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                  <span className="break-words">{error}</span>
                </div>
              )}
              {loading ? (
                <p className="text-xs text-center py-10" style={{ color: "var(--text-muted)" }}>
                  {t("savedModal.loading")}
                </p>
              ) : items.length === 0 ? (
                <p className="text-xs text-center py-10" style={{ color: "var(--text-muted)" }}>
                  {t("savedModal.empty")}
                </p>
              ) : displayedItems.length === 0 ? (
                <p className="text-xs text-center py-10" style={{ color: "var(--text-muted)" }}>
                  {normalizedQuery ? t("savedModal.noFilterMatch") : t("savedModal.folderEmpty")}
                </p>
              ) : (
                displayedItems.map((s) => {
                  const isEditing = editingFile === s.checkpoint_file;
                  const missingSource = s.source_exists === false;
                  const itemFolder = (s.folder || "").trim();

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
                              placeholder={t("savedModal.renamePlaceholder")}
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
                              title={t("savedModal.saveRenameTitle")}
                            >
                              <Check className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              disabled={renaming}
                              onClick={() => setEditingFile(null)}
                              className="p-1.5 rounded border cursor-pointer disabled:opacity-40"
                              style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                              title={t("savedModal.cancelRenameTitle")}
                            >
                              <X className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        ) : (
                          <div className="flex items-center gap-2 min-w-0 flex-wrap">
                            <div
                              onDoubleClick={() => startRename(s)}
                              className="font-semibold text-xs truncate cursor-text"
                              title={t("savedModal.doubleClickRename", { name: s.chapter_name })}
                            >
                              {s.chapter_name}
                            </div>
                            {missingSource && (
                              <span
                                className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium shrink-0 border"
                                style={{
                                  borderColor: "var(--warning)",
                                  color: "var(--warning)",
                                  background: "var(--bg-panel)",
                                }}
                                title={t("savedModal.missingSourceTooltip")}
                              >
                                <AlertTriangle className="w-3 h-3" />
                                {t("savedModal.textOnly")}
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
                                ? t("savedModal.badgeFolderBackup")
                                : s.storage_kind === "ocr_folder"
                                ? t("savedModal.badgeFolder")
                                : t("savedModal.badgeApp")}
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
                          <span>{t("savedModal.pages", { count: s.page_count })}</span>
                          {s.has_translation && <span>• {t("savedModal.translated")}</span>}
                          {s.exported_paths.length > 0 && <span>• {t("savedModal.exportedTxt")}</span>}
                          {s.updated_at && <span>• {s.updated_at.replace("T", " ")}</span>}
                        </div>
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        {folders.length > 0 && !isEditing && (
                          <select
                            aria-label={t("savedModal.moveFolderTitle")}
                            title={t("savedModal.moveFolderTitle")}
                            disabled={isAnyBusy}
                            value={itemFolder}
                            onChange={(e) => void handleMoveToFolder(s.checkpoint_file, e.target.value)}
                            className="w-[140px] px-2 py-1.5 rounded-lg border text-xs cursor-pointer disabled:opacity-40 outline-none"
                            style={{
                              borderColor: "var(--border)",
                              background: "var(--bg-panel)",
                              color: "var(--text-main)",
                            }}
                          >
                            <option value="">{t("savedModal.folderUncategorized")}</option>
                            {folders.map((f) => (
                              <option key={f} value={f}>
                                {f}
                              </option>
                            ))}
                          </select>
                        )}
                        {!isEditing && (
                          <button
                            type="button"
                            disabled={isAnyBusy}
                            onClick={() => startRename(s)}
                            className="obyg-btn p-1.5 rounded-lg border text-xs cursor-pointer disabled:opacity-40 transition-colors"
                            style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-muted)" }}
                            title={t("savedModal.renameTitle")}
                          >
                            <Pencil className="w-3.5 h-3.5" />
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={isAnyBusy}
                          onClick={() => handleDeleteOne(s)}
                          className={
                            pendingDeleteKey === s.checkpoint_file
                              ? "px-2 py-1.5 rounded-lg border text-xs font-medium cursor-pointer disabled:opacity-40 flex items-center gap-1"
                              : "obyg-btn p-1.5 rounded-lg border text-xs cursor-pointer disabled:opacity-40 transition-colors"
                          }
                          style={
                            pendingDeleteKey === s.checkpoint_file
                              ? {
                                  background: "var(--danger)",
                                  borderColor: "var(--danger)",
                                  color: "var(--on-accent)",
                                }
                              : { borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-muted)" }
                          }
                          title={
                            pendingDeleteKey === s.checkpoint_file
                              ? s.storage_kind && s.storage_kind !== "app"
                                ? t("savedModal.deleteArmFolder")
                                : t("savedModal.deleteArmApp")
                              : t("savedModal.deleteTooltip")
                          }
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          {pendingDeleteKey === s.checkpoint_file && <span>{t("common.confirm")}?</span>}
                        </button>
                        <button
                          type="button"
                          disabled={isAnyBusy}
                          onClick={() => handleOpenCheckpoint(s.checkpoint_file)}
                          className="px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                          style={{ background: "var(--accent)", color: "var(--on-accent)" }}
                          title={
                            missingSource
                              ? t("savedModal.missingImages")
                              : t("savedModal.open")
                          }
                        >
                          {t("savedModal.open")}
                        </button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </div>

        <div
          className="px-4 py-3 border-t flex items-center justify-between"
          style={{ borderColor: "var(--border)" }}
        >
          <button
            type="button"
            onClick={handleClearAll}
            disabled={items.length === 0 || isAnyBusy}
            className={
              pendingDeleteKey === CLEAR_ALL_CONFIRM_KEY
                ? "px-3 py-1.5 rounded-lg border text-xs font-medium cursor-pointer disabled:opacity-40"
                : "obyg-btn px-3 py-1.5 rounded-lg border text-xs font-medium cursor-pointer disabled:opacity-40 transition-colors"
            }
            style={
              pendingDeleteKey === CLEAR_ALL_CONFIRM_KEY
                ? {
                    background: "var(--danger)",
                    borderColor: "var(--danger)",
                    color: "var(--on-accent)",
                  }
                : { borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--danger)" }
            }
          >
            {pendingDeleteKey === CLEAR_ALL_CONFIRM_KEY ? `${t("common.confirm")}?` : t("savedModal.clearAll")}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="obyg-btn px-3.5 py-1.5 rounded-lg border text-xs font-medium cursor-pointer transition-colors"
            style={{ borderColor: "var(--border)", background: "var(--bg-panel)", color: "var(--text-main)" }}
          >
            {t("common.close")}
          </button>
        </div>
      </div>
    </div>
  );
}
