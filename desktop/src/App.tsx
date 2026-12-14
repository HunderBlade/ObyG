import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api/api";
import type {
  AppConfig,
  BilingualLineItem,
  EditPagePayload,
  EditSyncStatus,
  UpdateState,
} from "./api/types";
import { EditPanel } from "./features/editor/EditPanel";
import { ImageViewer } from "./features/editor/ImageViewer";
import { HeaderBar } from "./features/layout/HeaderBar";
import { useConfirm } from "./features/layout/ConfirmDialog";
import { SplitPane } from "./features/layout/SplitPane";
import { ApiKeysModal } from "./features/modals/ApiKeysModal";
import { ExportSettingsModal } from "./features/modals/ExportSettingsModal";
import { HelpModal } from "./features/modals/HelpModal";
import { PagePickerModal } from "./features/modals/PagePickerModal";
import { SavedChaptersModal } from "./features/modals/SavedChaptersModal";
import { TranslateModal } from "./features/modals/TranslateModal";
import { UpdateModal } from "./features/modals/UpdateModal";
import { SetupPanel } from "./features/setup/SetupPanel";
import { useGlobalShortcuts } from "./hooks/useGlobalShortcuts";
import { useWorkspaceStream } from "./hooks/useWorkspaceStream";
import {
  deleteRow,
  selectRowRange,
  selectSingleRow,
  toggleRowSelection,
} from "./lib/rowOps";
import {
  getSoundEnabled,
  playNotificationSound,
  setSoundEnabled as persistSoundEnabled,
} from "./lib/sound";
import { DROP_CONFIRM_EVENT, hasDraggedFiles, setLeftDropActive } from "./lib/dropzone";

const DEFAULT_UPDATE_STATE: UpdateState = {
  status: "idle",
  local_build: { version: "0.5.3", build_sha: "dev", built_at: "local" },
  remote_manifest: null,
  error: "",
  downloaded_bytes: 0,
  total_bytes: 0,
  progress_ratio: 0,
};

type ActiveModal =
  | { kind: "none" }
  | { kind: "page_picker" }
  | { kind: "saved_chapters" }
  | { kind: "api_keys" }
  | { kind: "translate" }
  | { kind: "export_settings" }
  | { kind: "help" }
  | { kind: "update" };

export default function App() {
  const confirm = useConfirm();
  const [editPage, setEditPage] = useState<EditPagePayload | null>(null);
  const [selectedRowIndex, setSelectedRowIndex] = useState(0);
  const [selectedRowIndices, setSelectedRowIndices] = useState<number[]>([0]);
  const [selectionAnchorIndex, setSelectionAnchorIndex] = useState(0);
  const [showBoxOverlay, setShowBoxOverlay] = useState(true);
  const [rubyVisible, setRubyVisible] = useState(false);
  const [showViInToggle, setShowViInToggle] = useState(false);
  const [editSync, setEditSync] = useState<EditSyncStatus>("clean");
  const flushEditRef = useRef<(() => Promise<void>) | null>(null);

  const [activeModal, setActiveModal] = useState<ActiveModal>({ kind: "none" });
  const [soundEnabled, setSoundEnabled] = useState<boolean>(() => getSoundEnabled());
  const autoCheckedRef = useRef(false);

  const applySingleSelection = useCallback((length: number, index: number) => {
    const next = selectSingleRow(length, index);
    setSelectedRowIndex(next.primaryIndex);
    setSelectedRowIndices(next.selectedIndices);
    setSelectionAnchorIndex(next.anchorIndex);
  }, []);

  const syncSingleSelection = useCallback((index: number) => {
    setSelectedRowIndex(index);
    setSelectedRowIndices(index >= 0 ? [index] : []);
    setSelectionAnchorIndex(index);
  }, []);

  const loadEditPage = useCallback(
    async (idx: number) => {
      try {
        const data = await api.getEditPage(idx);
        setEditPage(data);
        applySingleSelection(data.items.length, 0);
      } catch {
        setEditPage(null);
      }
    },
    [applySingleSelection]
  );

  const { snapshot, setSnapshot, connState, updateState, setUpdateState } =
    useWorkspaceStream({
      loadEditPage,
      onEditSyncChange: setEditSync,
    });

  useEffect(() => {
    const isInLeftDropzone = (target: EventTarget | null) =>
      target instanceof Element && Boolean(target.closest('[data-obyg-dropzone="left"]'));

    const onWindowDragOver = (e: DragEvent) => {
      if (!hasDraggedFiles(e.dataTransfer)) return;
      if (!isInLeftDropzone(e.target)) {
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "none";
        setLeftDropActive(false);
      }
    };

    const onWindowDrop = (e: DragEvent) => {
      if (!hasDraggedFiles(e.dataTransfer)) return;
      if (!isInLeftDropzone(e.target)) {
        e.preventDefault();
        setLeftDropActive(false);
      }
    };

    const onDropConfirm = (e: Event) => {
      const detail = (e as CustomEvent<{ paths?: string[] }>).detail;
      const paths = detail?.paths;
      if (!paths?.length) return;
      void confirm({
        title: "Thay thế chương đang chỉnh sửa?",
        message: "Bạn đang ở Edit Mode. Mở tệp hoặc thư mục vừa thả sẽ thay thế chương hiện tại.",
        confirmText: "Mở và thay thế",
        cancelText: "Hủy",
        variant: "danger",
      }).then(async (ok) => {
        if (!ok) return;
        const snap = await api.loadFiles(paths);
        setSnapshot(snap);
        setEditSync("clean");
        if (snap.is_edit_mode) void loadEditPage(snap.current_img_index);
      });
    };

    window.addEventListener("dragover", onWindowDragOver);
    window.addEventListener("drop", onWindowDrop);
    window.addEventListener(DROP_CONFIRM_EVENT, onDropConfirm);
    return () => {
      window.removeEventListener("dragover", onWindowDragOver);
      window.removeEventListener("drop", onWindowDrop);
      window.removeEventListener(DROP_CONFIRM_EVENT, onDropConfirm);
    };
  }, [confirm, loadEditPage, setSnapshot]);

  const handleSelectRow = useCallback(
    (index: number, modifiers?: { ctrlKey?: boolean; shiftKey?: boolean }) => {
      const len = editPage?.items.length ?? 0;
      const next = modifiers?.shiftKey
        ? selectRowRange(
            len,
            selectionAnchorIndex,
            index,
            Boolean(modifiers.ctrlKey),
            selectedRowIndices
          )
        : modifiers?.ctrlKey
          ? toggleRowSelection(len, selectedRowIndices, selectedRowIndex, index)
          : selectSingleRow(len, index);
      setSelectedRowIndex(next.primaryIndex);
      setSelectedRowIndices(next.selectedIndices);
      setSelectionAnchorIndex(next.anchorIndex);
    },
    [editPage?.items.length, selectionAnchorIndex, selectedRowIndices, selectedRowIndex]
  );

  const handleClearMultiSelect = useCallback(() => {
    const len = editPage?.items.length ?? 0;
    applySingleSelection(len, selectedRowIndex >= 0 ? selectedRowIndex : 0);
  }, [editPage?.items.length, selectedRowIndex, applySingleSelection]);

  const handleSplitRatioCommit = useCallback(
    (r: number) => {
      setSnapshot((prev) =>
        prev ? { ...prev, config: { ...prev.config, edit_split_ratio: r } } : prev
      );
      void api
        .updateConfig({ edit_split_ratio: r })
        .then((cfg) => {
          if (Math.abs(cfg.edit_split_ratio - r) > 1e-4) {
            setSnapshot((prev) => (prev ? { ...prev, config: cfg } : prev));
          }
        })
        .catch(() => {
          // Ignore transient split ratio persistence failure while preserving local layout
        });
    },
    [setSnapshot]
  );

  useEffect(() => {
    const isDark = snapshot?.config.theme === "dark";
    document.documentElement.classList.toggle("dark", Boolean(isDark));
  }, [snapshot?.config.theme]);

  useEffect(() => {
    if (connState !== "connected" || !snapshot || autoCheckedRef.current) return;
    autoCheckedRef.current = true;
    if (snapshot.config.check_update === false) {
      api.getUpdateStatus().then(setUpdateState).catch(() => {});
      return;
    }
    api
      .checkUpdate(false)
      .then((checked) => {
        setUpdateState(checked);
        if (checked.status === "update_available") {
          setActiveModal((prev) => (prev.kind === "none" ? { kind: "update" } : prev));
        }
      })
      .catch(() => {
        // Ignore background update check errors on startup
      });
  }, [connState, snapshot, setUpdateState]);

  const handleGoToPage = useCallback(
    async (idx: number) => {
      if (!snapshot) return;
      if (snapshot.is_edit_mode) {
        await flushEditRef.current?.();
        await loadEditPage(idx);
        setSnapshot((prev) => (prev ? { ...prev, current_img_index: idx } : prev));
      } else {
        setSnapshot((prev) => (prev ? { ...prev, current_img_index: idx } : prev));
      }
    },
    [snapshot, loadEditPage, setSnapshot]
  );

  const handleCloseModal = useCallback(() => setActiveModal({ kind: "none" }), []);
  const handleOpenPagePicker = useCallback(() => setActiveModal({ kind: "page_picker" }), []);
  const handleOpenHelp = useCallback(() => setActiveModal({ kind: "help" }), []);

  useGlobalShortcuts({
    snapshot,
    modalOpen: activeModal.kind !== "none",
    hasMultiSelection: selectedRowIndices.length > 1,
    flushEditRef,
    onCloseModal: handleCloseModal,
    onClearMultiSelect: handleClearMultiSelect,
    onOpenPagePicker: handleOpenPagePicker,
    onOpenHelp: handleOpenHelp,
    onGoToPage: handleGoToPage,
    onSetEditPage: setEditPage,
    onSetSelectedRowIndex: syncSingleSelection,
    onSetEditSync: setEditSync,
  });

  if (!snapshot) {
    return (
      <div className="h-screen flex items-center justify-center text-sm" style={{ color: "var(--text-muted)" }}>
        Đang kết nối tới ObyG Local Engine...
      </div>
    );
  }

  const updateConfig = async (patch: Partial<AppConfig>) => {
    const cfg = await api.updateConfig(patch);
    setSnapshot((prev) => {
      if (!prev) return prev;
      const effectiveLang = cfg.source_language ?? (cfg.prompt_mode === "manga_vi" ? "vi" : "jp");
      const enabled = effectiveLang !== "vi";
      const auto_after_ocr = enabled && cfg.translation_mode === "before";
      return {
        ...prev,
        config: cfg,
        translation_policy: { enabled, auto_after_ocr },
      };
    });
  };

  const handleItemsChange = async (
    items: BilingualLineItem[],
    recordHistory = true,
    nextSelected = selectedRowIndex,
    nextSelectedIndices?: number[]
  ) => {
    const idx = snapshot.current_img_index;
    const resolvedIndices =
      nextSelectedIndices ??
      (items.length === 0 ? [] : nextSelected >= 0 ? [nextSelected] : [0]);
    setEditPage((prev) => (prev ? { ...prev, items } : prev));
    setSelectedRowIndex(nextSelected);
    setSelectedRowIndices(resolvedIndices);
    if (resolvedIndices.length <= 1) {
      setSelectionAnchorIndex(nextSelected);
    }
    if (!recordHistory) return;
    const updated = await api.updateEditPage(idx, items, true, nextSelected, 0);
    setEditPage(updated);
    setEditSync("dirty");
  };

  const runUpdateAction = (promise: Promise<UpdateState>) => {
    promise.then(setUpdateState).catch((err) => {
      setUpdateState((prev) => ({
        ...(prev ?? DEFAULT_UPDATE_STATE),
        status: "error",
        error: err instanceof Error ? err.message : String(err),
      }));
    });
  };

  const isBusy = snapshot.is_running || snapshot.is_translating || snapshot.is_reocr_running;

  const handleDeleteRowAt = async (index: number) => {
    if (isBusy) return;
    const edit = deleteRow(editPage?.items ?? [], index);
    if (!edit) return;
    await flushEditRef.current?.();
    const nextPrimary = edit.items.length > 0 ? edit.selected : -1;
    const nextIndices = edit.items.length > 0 ? [edit.selected] : [];
    await handleItemsChange(edit.items, true, nextPrimary, nextIndices);
  };

  const currentFile = snapshot.files[snapshot.current_img_index];

  return (
    <div className="h-screen flex flex-col overflow-hidden">
      <HeaderBar
        isEditMode={snapshot.is_edit_mode}
        fileCount={snapshot.files.length}
        currentPageName={currentFile?.name}
        theme={snapshot.config.theme}
        soundEnabled={soundEnabled}
        connState={connState}
        disabled={isBusy}
        hasUpdateAvailable={updateState?.status === "update_available"}
        isCheckingUpdate={
          updateState?.status === "checking" || updateState?.status === "downloading"
        }
        appVersion={updateState?.local_build.version ?? DEFAULT_UPDATE_STATE.local_build.version}
        buildSha={updateState?.local_build.build_sha ?? DEFAULT_UPDATE_STATE.local_build.build_sha}
        onToggleTheme={() =>
          updateConfig({ theme: snapshot.config.theme === "dark" ? "light" : "dark" })
        }
        onToggleSound={() => {
          const next = !soundEnabled;
          setSoundEnabled(next);
          persistSoundEnabled(next);
          if (next) {
            playNotificationSound("success");
          }
        }}
        onOpenSavedChapters={() => setActiveModal({ kind: "saved_chapters" })}
        onOpenHelp={handleOpenHelp}
        onOpenUpdate={() => {
          setActiveModal({ kind: "update" });
          if (
            !updateState ||
            updateState.status === "idle" ||
            updateState.status === "up_to_date" ||
            updateState.status === "error" ||
            updateState.status === "unsupported_in_dev"
          ) {
            runUpdateAction(api.checkUpdate(true));
          }
        }}
      />

      <SplitPane
        ratio={snapshot.config.edit_split_ratio}
        resizable={snapshot.is_edit_mode}
        onRatioCommit={handleSplitRatioCommit}
        left={
          <ImageViewer
            files={snapshot.files}
            currentIndex={snapshot.current_img_index}
            mediaRevision={snapshot.media_revision ?? 0}
            isEditMode={snapshot.is_edit_mode}
            isBusy={isBusy}
            items={editPage?.items || []}
            selectedRowIndex={selectedRowIndex}
            selectedRowIndices={selectedRowIndices}
            showBoxOverlay={showBoxOverlay}
            onToggleBoxOverlay={() => setShowBoxOverlay((v) => !v)}
            onSelectRow={handleSelectRow}
            onDeleteRow={handleDeleteRowAt}
            onGoToPage={handleGoToPage}
            onOpenPagePicker={() => setActiveModal({ kind: "page_picker" })}
            onConfirmCropRegions={async (regions) => {
              await flushEditRef.current?.();
              try {
                const res = await api.reocrPage(snapshot.current_img_index, regions);
                setEditPage((prev) => (prev ? { ...prev, items: res.items } : prev));
                setEditSync("dirty");
                playNotificationSound("success");
              } catch (err) {
                playNotificationSound("error");
                throw err;
              }
            }}
            onAttachImageFolder={async () => {
              const folders = await window.pywebview?.api?.pick_folder();
              if (!folders?.length) return;
              const snap = await api.attachImageFolder(folders[0]);
              setSnapshot(snap);
              if (snap.is_edit_mode) {
                void loadEditPage(snap.current_img_index);
              }
            }}
          />
        }
        right={
          snapshot.is_edit_mode ? (
            <EditPanel
              pageIndex={snapshot.current_img_index}
              items={editPage?.items || []}
              selectedRowIndex={selectedRowIndex}
              selectedRowIndices={selectedRowIndices}
              shortcutsDisabled={activeModal.kind !== "none"}
              canUndo={Boolean(editPage?.can_undo)}
              canRedo={Boolean(editPage?.can_redo)}
              isBusy={isBusy}
              canReocr={snapshot.files[snapshot.current_img_index]?.has_image !== false}
              hasAnyTranslation={snapshot.has_any_translation}
              translationEnabled={snapshot.translation_policy?.enabled ?? true}
              sourceLanguage={snapshot.config.source_language ?? "jp"}
              fontPx={snapshot.config.editor_font_px ?? 14}
              viewMode={snapshot.config.translation_view_mode}
              showViInToggle={showViInToggle}
              rubyVisible={rubyVisible}
              editSync={editSync}
              onEditSyncChange={setEditSync}
              flushRef={flushEditRef}
              onSelectRow={handleSelectRow}
              onClearMultiSelect={handleClearMultiSelect}
              onItemsChange={handleItemsChange}
              onUndo={() =>
                api.undoPage(snapshot.current_img_index).then((p) => {
                  setEditPage(p);
                  applySingleSelection(p.items.length, p.selected_row ?? 0);
                  setEditSync("dirty");
                })
              }
              onRedo={() =>
                api.redoPage(snapshot.current_img_index).then((p) => {
                  setEditPage(p);
                  applySingleSelection(p.items.length, p.selected_row ?? 0);
                  setEditSync("dirty");
                })
              }
              onResetPage={() =>
                api.resetPage(snapshot.current_img_index).then((p) => {
                  setEditPage(p);
                  applySingleSelection(p.items.length, 0);
                  setEditSync("dirty");
                })
              }
              onReocrPage={() =>
                api
                  .reocrPage(snapshot.current_img_index)
                  .then((res) => {
                    setEditPage((prev) => (prev ? { ...prev, items: res.items } : prev));
                    applySingleSelection(res.items.length, 0);
                    setEditSync("dirty");
                    playNotificationSound("success");
                  })
                  .catch((err) => {
                    playNotificationSound("error");
                    throw err;
                  })
              }
              onOpenTranslateModal={() => setActiveModal({ kind: "translate" })}
              isTranslating={snapshot.is_translating}
              onCancelTranslate={() => void api.cancelTranslation()}
              onToggleRuby={() => setRubyVisible((v) => !v)}
              onChangeFontPx={(px) => updateConfig({ editor_font_px: px })}
              onChangeViewMode={(mode) => updateConfig({ translation_view_mode: mode })}
              onToggleLanguage={() => setShowViInToggle((v) => !v)}
              onSaveDraft={async () => {
                await api.saveDraft();
                setEditSync("clean");
              }}
              onSaveAndClose={async () => {
                const dest = await window.pywebview?.api?.pick_save_txt();
                if (dest) {
                  await api.exportFinal(dest);
                  setEditSync("clean");
                  const snap = await api.exitEditMode();
                  setSnapshot(snap);
                }
              }}
              onCancelEdit={async () => {
                setEditSync("clean");
                const snap = await api.exitEditMode();
                setSnapshot(snap);
              }}
              onOpenExportSettings={() => setActiveModal({ kind: "export_settings" })}
            />
          ) : (
            <SetupPanel
              snapshot={snapshot}
              onUpdateConfig={updateConfig}
              onOpenApiKeysModal={() => setActiveModal({ kind: "api_keys" })}
              onSnapshotChange={setSnapshot}
            />
          )
        }
      />

      {activeModal.kind === "page_picker" && (
        <PagePickerModal
          open
          files={snapshot.files}
          currentIndex={snapshot.current_img_index}
          mediaRevision={snapshot.media_revision ?? 0}
          isEditMode={snapshot.is_edit_mode}
          showBoxOverlay={showBoxOverlay}
          pagesLineCounts={snapshot.pages_line_counts}
          locked={snapshot.is_running && !snapshot.is_paused}
          onClose={() => setActiveModal({ kind: "none" })}
          onSelectPage={handleGoToPage}
        />
      )}

      {activeModal.kind === "saved_chapters" && (
        <SavedChaptersModal
          open
          storageMode={snapshot.config.checkpoint_storage_mode ?? "app"}
          onChangeStorageMode={(mode) => {
            void updateConfig({ checkpoint_storage_mode: mode });
          }}
          onClose={() => setActiveModal({ kind: "none" })}
          onOpenedSnapshot={(snap) => {
            setSnapshot(snap);
            setEditSync("clean");
            if (snap.is_edit_mode) void loadEditPage(snap.current_img_index);
          }}
        />
      )}

      {activeModal.kind === "api_keys" && (
        <ApiKeysModal
          open
          keys={Array.from(
            new Set(
              [snapshot.config.api_key, ...(snapshot.config.ocr_api_keys || [])]
                .map((k) => k.trim())
                .filter(Boolean)
            )
          )}
          apiMode={snapshot.config.api_mode || "Google AI Studio"}
          onClose={() => setActiveModal({ kind: "none" })}
          onSaveKeys={async (keys, apiMode) => {
            await updateConfig({
              api_key: keys[0] || "",
              ocr_api_keys: keys.slice(1),
              api_mode: apiMode,
            });
          }}
        />
      )}

      {activeModal.kind === "translate" && (
        <TranslateModal
          open
          currentPageIndex={snapshot.current_img_index}
          sourceLanguage={snapshot.config.source_language ?? "jp"}
          honorificsMode={snapshot.config.honorifics_mode}
          models={snapshot.models}
          defaultModel={snapshot.config.translation_model || snapshot.config.model}
          defaultThinking={snapshot.config.translation_thinking_level || snapshot.config.thinking_level}
          defaultContext={
            snapshot.config.translation_context_enabled ? snapshot.config.translation_context_text : ""
          }
          onClose={() => setActiveModal({ kind: "none" })}
          onStart={(params) => api.startTranslation(params)}
        />
      )}

      {activeModal.kind === "export_settings" && (
        <ExportSettingsModal
          config={snapshot.config}
          sampleItems={editPage?.items || []}
          currentPageName={currentFile?.name}
          onClose={() => setActiveModal({ kind: "none" })}
          onSave={updateConfig}
        />
      )}

      {activeModal.kind === "help" && (
        <HelpModal open onClose={() => setActiveModal({ kind: "none" })} />
      )}

      {activeModal.kind === "update" && (
        <UpdateModal
          updateState={updateState ?? DEFAULT_UPDATE_STATE}
          isBusy={isBusy}
          checkUpdateEnabled={snapshot.config.check_update !== false}
          onClose={() => setActiveModal({ kind: "none" })}
          onCheckNow={() => runUpdateAction(api.checkUpdate(true))}
          onStartInstall={() => runUpdateAction(api.startUpdateInstall())}
          onCancelInstall={() => {
            api.cancelUpdateInstall().then(setUpdateState).catch(() => {});
          }}
          onToggleAutoCheck={(enabled) => {
            void updateConfig({ check_update: enabled });
          }}
        />
      )}
    </div>
  );
}
