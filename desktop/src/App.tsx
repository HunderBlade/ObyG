import { useCallback, useEffect, useRef, useState } from "react";
import { api, eventsUrl } from "./api";
import { ApiKeysModal } from "./components/ApiKeysModal";
import { useConfirm } from "./components/ConfirmDialog";
import { EditPanel } from "./components/EditPanel";
import { ExportSettingsModal } from "./components/ExportSettingsModal";
import { HeaderBar } from "./components/HeaderBar";
import { ImageViewer } from "./components/ImageViewer";
import { PagePickerModal } from "./components/PagePickerModal";
import { SavedChaptersModal } from "./components/SavedChaptersModal";
import { SetupPanel } from "./components/SetupPanel";
import { SplitPane } from "./components/SplitPane";
import { TranslateModal } from "./components/TranslateModal";
import { UpdateModal } from "./components/UpdateModal";
import { deleteRow } from "./rowOps";
import { getSoundEnabled, playNotificationSound, setSoundEnabled as persistSoundEnabled } from "./sound";
import type {
  AppConfig,
  BilingualLineItem,
  ConnectionState,
  EditPagePayload,
  EditSyncStatus,
  UpdateState,
  WorkspaceSnapshot,
} from "./types";

const DEFAULT_UPDATE_STATE: UpdateState = {
  status: "idle",
  local_build: { version: "0.5.0", build_sha: "dev", built_at: "local" },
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
  | { kind: "update" };

export default function App() {
  const confirm = useConfirm();
  const [snapshot, setSnapshot] = useState<WorkspaceSnapshot | null>(null);
  const [connState, setConnState] = useState<ConnectionState>("bootstrapping");

  const [editPage, setEditPage] = useState<EditPagePayload | null>(null);
  const [selectedRowIndex, setSelectedRowIndex] = useState(0);
  const [showBoxOverlay, setShowBoxOverlay] = useState(true);
  const [rubyVisible, setRubyVisible] = useState(false);
  const [showViInToggle, setShowViInToggle] = useState(false);
  const [editSync, setEditSync] = useState<EditSyncStatus>("clean");
  const flushEditRef = useRef<(() => Promise<void>) | null>(null);

  const [activeModal, setActiveModal] = useState<ActiveModal>({ kind: "none" });
  const [updateState, setUpdateState] = useState<UpdateState | null>(null);
  const [soundEnabled, setSoundEnabled] = useState<boolean>(() => getSoundEnabled());
  const autoCheckedRef = useRef(false);

  useEffect(() => {
    const onRequestClose = async () => {
      const ok = await confirm({
        title: "Xác nhận thoát ObyG",
        message: "Đang có tác vụ OCR hoặc dịch đang chạy. Bạn có chắc muốn hủy và thoát?",
        confirmText: "Hủy tác vụ & Thoát",
        cancelText: "Ở lại",
        variant: "warning",
      });
      if (ok) {
        await window.pywebview?.api?.confirm_close?.();
      }
    };
    window.addEventListener("obyg:request-close", onRequestClose);
    return () => window.removeEventListener("obyg:request-close", onRequestClose);
  }, [confirm]);

  const loadEditPage = useCallback(async (idx: number) => {
    try {
      const data = await api.getEditPage(idx);
      setEditPage(data);
      setSelectedRowIndex(data.items.length ? 0 : -1);
    } catch {
      setEditPage(null);
    }
  }, []);

  useEffect(() => {
    let receivedSseState = false;
    const es = new EventSource(eventsUrl());
    es.onopen = () => setConnState("connected");
    es.onerror = () =>
      setConnState((prev) => (prev === "bootstrapping" ? "offline" : "reconnecting"));

    const fallbackTimer = window.setTimeout(() => {
      if (!receivedSseState) {
        api
          .getState()
          .then((snap) => {
            if (!receivedSseState) {
              setSnapshot(snap);
              setConnState("connected");
              if (snap.is_edit_mode) {
                loadEditPage(snap.current_img_index);
              }
            }
          })
          .catch(() => setConnState("offline"));
      }
    }, 800);

    es.addEventListener("state", (ev) => {
      receivedSseState = true;
      setConnState("connected");
      const snap = JSON.parse((ev as MessageEvent).data) as WorkspaceSnapshot;
      setSnapshot(snap);
      if (snap.is_edit_mode) {
        loadEditPage(snap.current_img_index);
      }
    });

    es.addEventListener("progress", (ev) => {
      const p = JSON.parse((ev as MessageEvent).data);
      setSnapshot((prev) =>
        prev
          ? {
              ...prev,
              progress_ratio: p.ratio ?? prev.progress_ratio,
              status_text: p.status_text ?? prev.status_text,
              job: p.job ?? prev.job,
              key_pool: p.key_pool ?? prev.key_pool,
            }
          : prev
      );
    });

    es.addEventListener("page_started", (ev) => {
      const { index } = JSON.parse((ev as MessageEvent).data);
      setSnapshot((prev) =>
        prev && prev.is_running && !prev.is_paused ? { ...prev, current_img_index: index } : prev
      );
    });

    es.addEventListener("log", (ev) => {
      const { message, clear } = JSON.parse((ev as MessageEvent).data);
      setSnapshot((prev) => {
        if (!prev) return prev;
        const nextLogs = clear ? (message ? [message] : []) : [...prev.logs, message];
        return { ...prev, logs: nextLogs.slice(-500) };
      });
    });

    es.addEventListener("job_done", (ev) => {
      const { kind, snapshot: snap } = JSON.parse((ev as MessageEvent).data);
      setSnapshot(snap);
      if (snap.is_edit_mode) {
        setEditSync("clean");
        loadEditPage(snap.current_img_index);
      }
      if (kind === "ocr" || kind === "translate") {
        playNotificationSound("success");
      } else if (kind === "ocr_error") {
        playNotificationSound("error");
      }
    });

    es.addEventListener("update_state", (ev) => {
      const next = JSON.parse((ev as MessageEvent).data) as UpdateState;
      setUpdateState(next);
    });

    return () => {
      window.clearTimeout(fallbackTimer);
      es.close();
    };
  }, [loadEditPage]);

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
  }, [connState, snapshot]);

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
    [snapshot, loadEditPage]
  );

  useEffect(() => {
    const onKeyDown = async (e: KeyboardEvent) => {
      if (e.key === "Escape" && activeModal.kind !== "none") {
        e.preventDefault();
        setActiveModal({ kind: "none" });
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "g") {
        if (activeModal.kind === "none" && snapshot?.files.length) {
          e.preventDefault();
          setActiveModal({ kind: "page_picker" });
        }
      } else if (snapshot?.is_edit_mode && (e.ctrlKey || e.metaKey)) {
        const k = e.key.toLowerCase();
        if (k === "s" && !e.shiftKey) {
          e.preventDefault();
          await flushEditRef.current?.();
          await api.saveDraft();
          setEditSync("clean");
        } else if (k === "s" && e.shiftKey) {
          e.preventDefault();
          await flushEditRef.current?.();
          const dest = await window.pywebview?.api?.pick_save_txt();
          if (dest) {
            await api.exportFinal(dest);
            setEditSync("clean");
          }
        } else if (k === "z" && !e.shiftKey) {
          e.preventDefault();
          await flushEditRef.current?.();
          const p = await api.undoPage(snapshot.current_img_index);
          setEditPage(p);
          if (p.selected_row !== undefined) setSelectedRowIndex(p.selected_row);
          setEditSync("dirty");
        } else if (k === "y" || (k === "z" && e.shiftKey)) {
          e.preventDefault();
          await flushEditRef.current?.();
          const p = await api.redoPage(snapshot.current_img_index);
          setEditPage(p);
          if (p.selected_row !== undefined) setSelectedRowIndex(p.selected_row);
          setEditSync("dirty");
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          if (snapshot.current_img_index > 0) await handleGoToPage(snapshot.current_img_index - 1);
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          if (snapshot.current_img_index < snapshot.files.length - 1)
            await handleGoToPage(snapshot.current_img_index + 1);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [snapshot, activeModal.kind, handleGoToPage]);

  if (!snapshot) {
    return (
      <div className="h-screen flex items-center justify-center text-sm" style={{ color: "var(--text-muted)" }}>
        Đang kết nối tới ObyG Local Engine...
      </div>
    );
  }

  const updateConfig = async (patch: Partial<AppConfig>) => {
    const cfg = await api.updateConfig(patch);
    setSnapshot((prev) => (prev ? { ...prev, config: cfg } : prev));
  };

  const handleItemsChange = async (
    items: BilingualLineItem[],
    recordHistory = true,
    nextSelected = selectedRowIndex
  ) => {
    const idx = snapshot.current_img_index;
    setEditPage((prev) => (prev ? { ...prev, items } : prev));
    setSelectedRowIndex(nextSelected);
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
    await handleItemsChange(edit.items, true, edit.selected);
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
        onRatioCommit={(r) => updateConfig({ edit_split_ratio: r })}
        left={
          <ImageViewer
            files={snapshot.files}
            currentIndex={snapshot.current_img_index}
            isEditMode={snapshot.is_edit_mode}
            isBusy={isBusy}
            items={editPage?.items || []}
            selectedRowIndex={selectedRowIndex}
            showBoxOverlay={showBoxOverlay}
            onToggleBoxOverlay={() => setShowBoxOverlay((v) => !v)}
            onSelectRow={setSelectedRowIndex}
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
          />
        }
        right={
          snapshot.is_edit_mode ? (
            <EditPanel
              pageIndex={snapshot.current_img_index}
              items={editPage?.items || []}
              selectedRowIndex={selectedRowIndex}
              canUndo={Boolean(editPage?.can_undo)}
              canRedo={Boolean(editPage?.can_redo)}
              isBusy={isBusy}
              hasAnyTranslation={snapshot.has_any_translation}
              translationEnabled={snapshot.translation_policy?.enabled ?? true}
              fontPx={snapshot.config.editor_font_px ?? 14}
              viewMode={snapshot.config.translation_view_mode}
              showViInToggle={showViInToggle}
              rubyVisible={Boolean(snapshot.config.export_furigana ?? rubyVisible)}
              editSync={editSync}
              onEditSyncChange={setEditSync}
              flushRef={flushEditRef}
              onSelectRow={setSelectedRowIndex}
              onItemsChange={handleItemsChange}
              onUndo={() =>
                api.undoPage(snapshot.current_img_index).then((p) => {
                  setEditPage(p);
                  if (p.selected_row !== undefined) setSelectedRowIndex(p.selected_row);
                  setEditSync("dirty");
                })
              }
              onRedo={() =>
                api.redoPage(snapshot.current_img_index).then((p) => {
                  setEditPage(p);
                  if (p.selected_row !== undefined) setSelectedRowIndex(p.selected_row);
                  setEditSync("dirty");
                })
              }
              onResetPage={() =>
                api.resetPage(snapshot.current_img_index).then((p) => {
                  setEditPage(p);
                  setEditSync("dirty");
                })
              }
              onReocrPage={() =>
                api
                  .reocrPage(snapshot.current_img_index)
                  .then((res) => {
                    setEditPage((prev) => (prev ? { ...prev, items: res.items } : prev));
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
              onToggleRuby={() => {
                const next = !Boolean(snapshot.config.export_furigana ?? rubyVisible);
                setRubyVisible(next);
                updateConfig({ export_furigana: next });
              }}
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
          onClose={() => setActiveModal({ kind: "none" })}
          onOpenedSnapshot={(snap) => {
            setSnapshot(snap);
            setEditSync("clean");
            if (snap.is_edit_mode) loadEditPage(snap.current_img_index);
          }}
        />
      )}

      {activeModal.kind === "api_keys" && (
        <ApiKeysModal
          open
          keys={snapshot.config.ocr_api_keys}
          onClose={() => setActiveModal({ kind: "none" })}
          onSaveKeys={async (keys) => {
            await updateConfig({ api_key: keys[0] || "", ocr_api_keys: keys });
          }}
        />
      )}

      {activeModal.kind === "translate" && (
        <TranslateModal
          open
          currentPageIndex={snapshot.current_img_index}
          honorificsMode={snapshot.config.honorifics_mode}
          models={snapshot.models}
          defaultModel={snapshot.config.model}
          defaultThinking={snapshot.config.thinking_level}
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
