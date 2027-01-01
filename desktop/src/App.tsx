import { AlertCircle, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api/api";
import type {
  AgyModelsStatus,
  AppConfig,
  ConnectionState,
  EditSyncStatus,
  UpdateState,
  WorkspaceSnapshot,
} from "./api/types";
import { EditPanel } from "./features/editor/EditPanel";
import { ImageViewer } from "./features/editor/ImageViewer";
import { ConfirmProvider } from "./features/layout/ConfirmDialog";
import { HeaderBar } from "./features/layout/HeaderBar";
import { SplitPane } from "./features/layout/SplitPane";
import { ApiKeysModal } from "./features/modals/ApiKeysModal";
import { ExportSettingsModal } from "./features/modals/ExportSettingsModal";
import { HelpModal } from "./features/modals/HelpModal";
import { PagePickerModal } from "./features/modals/PagePickerModal";
import { SavedChaptersModal } from "./features/modals/SavedChaptersModal";
import { TranslateModal } from "./features/modals/TranslateModal";
import { UpdateModal } from "./features/modals/UpdateModal";
import { SetupPanel } from "./features/setup/SetupPanel";
import { useDesktopBridge } from "./hooks/useDesktopBridge";
import { useEditSession, type EditSession } from "./hooks/useEditSession";
import { useGlobalShortcuts } from "./hooks/useGlobalShortcuts";
import { useWorkspaceStream } from "./hooks/useWorkspaceStream";
import { I18nProvider, useI18n } from "./lib/i18n";
import {
  getSoundEnabled,
  installAudioUnlockListeners,
  playNotificationSound,
  setSoundEnabled as persistSoundEnabled,
} from "./lib/sound";
import { deriveOptimisticTranslationPolicy } from "./lib/translationPolicy";

const DEFAULT_UPDATE_STATE: UpdateState = {
  status: "idle",
  local_build: { version: "0.6.0", build_sha: "dev", built_at: "local" },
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
  useEffect(() => installAudioUnlockListeners(), []);

  const editSessionRef = useRef<Pick<EditSession, "loadEditPage" | "setEditSync" | "reportError" | "editSync" | "lastError"> | null>(null);

  const handleStreamLoadEditPage = useCallback(
    async (idx: number): Promise<void> => {
      await editSessionRef.current?.loadEditPage(idx);
    },
    [],
  );
  const handleStreamEditSync = useCallback(
    (status: EditSyncStatus) => editSessionRef.current?.setEditSync(status),
    [],
  );
  const handleStreamJobError = useCallback(
    (message: string) => editSessionRef.current?.reportError(message),
    [],
  );
  const handleShouldPreserveEditPage = useCallback(() => {
    const sync = editSessionRef.current?.editSync;
    return sync === "typing" || sync === "saving" || sync === "error";
  }, []);

  const { snapshot, setSnapshot, connState, updateState, setUpdateState } =
    useWorkspaceStream({
      loadEditPage: handleStreamLoadEditPage,
      onEditSyncChange: handleStreamEditSync,
      onJobError: handleStreamJobError,
      shouldPreserveEditPage: handleShouldPreserveEditPage,
    });

  const uiLang = snapshot?.config.ui_language ?? "vi";

  return (
    <I18nProvider lang={uiLang}>
      <ConfirmProvider>
        {snapshot ? (
          <AppWorkspace
            snapshot={snapshot}
            setSnapshot={setSnapshot}
            connState={connState}
            updateState={updateState}
            setUpdateState={setUpdateState}
            editSessionRef={editSessionRef}
          />
        ) : (
          <div className="h-screen flex items-center justify-center text-sm" style={{ color: "var(--text-muted)" }}>
            Đang kết nối tới ObyG Local Engine...
          </div>
        )}
      </ConfirmProvider>
    </I18nProvider>
  );
}

interface AppWorkspaceProps {
  snapshot: WorkspaceSnapshot;
  setSnapshot: React.Dispatch<React.SetStateAction<WorkspaceSnapshot | null>>;
  connState: ConnectionState;
  updateState: UpdateState | null;
  setUpdateState: React.Dispatch<React.SetStateAction<UpdateState | null>>;
  editSessionRef: React.MutableRefObject<Pick<EditSession, "loadEditPage" | "setEditSync" | "reportError" | "editSync" | "lastError"> | null>;
}

function AppWorkspace({
  snapshot,
  setSnapshot,
  connState,
  updateState,
  setUpdateState,
  editSessionRef,
}: AppWorkspaceProps) {
  const [activeModal, setActiveModal] = useState<ActiveModal>({ kind: "none" });
  const [soundEnabled, setSoundEnabled] = useState<boolean>(() => getSoundEnabled());
  const [bridgeError, setBridgeError] = useState<string | null>(null);
  const [agyStatus, setAgyStatus] = useState<AgyModelsStatus | null>(null);
  const [loadingAgyModels, setLoadingAgyModels] = useState(false);
  const agyFetchInFlightRef = useRef<Promise<AgyModelsStatus> | null>(null);
  const agyStatusRef = useRef<AgyModelsStatus | null>(null);
  agyStatusRef.current = agyStatus;
  const autoCheckedRef = useRef(false);
  const { t } = useI18n();

  const ensureAgyModels = useCallback(async () => {
    const current = agyStatusRef.current;
    if (current?.available || agyFetchInFlightRef.current) {
      return;
    }
    setLoadingAgyModels(true);
    const req = api.getAgyModels();
    agyFetchInFlightRef.current = req;
    try {
      const res = await req;
      agyStatusRef.current = res;
      setAgyStatus(res);
    } catch (e) {
      const fallback: AgyModelsStatus = {
        available: false,
        executable: "",
        models: [],
        error: e instanceof Error ? e.message : String(e),
      };
      agyStatusRef.current = fallback;
      setAgyStatus(fallback);
    } finally {
      if (agyFetchInFlightRef.current === req) {
        agyFetchInFlightRef.current = null;
        setLoadingAgyModels(false);
      }
    }
  }, []);

  const refreshAgyModels = useCallback(async () => {
    setLoadingAgyModels(true);
    const req = api.refreshAgyModels();
    agyFetchInFlightRef.current = req;
    try {
      const res = await req;
      agyStatusRef.current = res;
      setAgyStatus(res);
      return res;
    } finally {
      if (agyFetchInFlightRef.current === req) {
        agyFetchInFlightRef.current = null;
        setLoadingAgyModels(false);
      }
    }
  }, []);

  const isBusy = Boolean(snapshot.is_running || snapshot.is_translating || snapshot.is_reocr_running);

  const edit = useEditSession({
    snapshot,
    setSnapshot,
    isBusy,
  });
  editSessionRef.current = edit;

  const { loadEditPage, setEditSync, editPage, pageLoadError } = edit;
  const didBootstrapEditRef = useRef(false);
  useEffect(() => {
    if (editPage) {
      didBootstrapEditRef.current = true;
      return;
    }
    if (!didBootstrapEditRef.current && snapshot.is_edit_mode && !pageLoadError) {
      didBootstrapEditRef.current = true;
      void loadEditPage(snapshot.current_img_index);
    }
  }, [snapshot.is_edit_mode, snapshot.current_img_index, editPage, pageLoadError, loadEditPage]);

  const handleLoadDroppedPaths = useCallback(
    async (paths: string[]) => {
      setBridgeError(null);
      const snap = await api.loadFiles(paths);
      setSnapshot(snap);
      setEditSync("clean");
      if (snap.is_edit_mode) void loadEditPage(snap.current_img_index);
    },
    [loadEditPage, setEditSync, setSnapshot],
  );

  const { isDragOver, dropzoneProps } = useDesktopBridge({
    isBusy,
    onLoadDroppedPaths: handleLoadDroppedPaths,
    onDropError: setBridgeError,
  });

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
    const isDark = snapshot.config.theme === "dark";
    document.documentElement.classList.toggle("dark", Boolean(isDark));
  }, [snapshot.config.theme]);

  useEffect(() => {
    if (connState !== "connected" || autoCheckedRef.current) return;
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
  }, [connState, snapshot.config.check_update, setUpdateState]);

  const handleCloseModal = useCallback(() => setActiveModal({ kind: "none" }), []);
  const handleOpenPagePicker = useCallback(() => setActiveModal({ kind: "page_picker" }), []);
  const handleOpenHelp = useCallback(() => setActiveModal({ kind: "help" }), []);

  useGlobalShortcuts({
    snapshot,
    modalOpen: activeModal.kind !== "none",
    isBusy,
    edit,
    onCloseModal: handleCloseModal,
    onOpenPagePicker: handleOpenPagePicker,
    onOpenHelp: handleOpenHelp,
  });

  const updateConfig = async (patch: Partial<AppConfig>) => {
    const cfg = await api.updateConfig(patch);
    setSnapshot((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        config: cfg,
        translation_policy: deriveOptimisticTranslationPolicy(cfg),
      };
    });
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

  const currentFile = snapshot.files[snapshot.current_img_index];
  const uiLang = snapshot.config.ui_language ?? "vi";

  return (
    <div className="h-screen flex flex-col overflow-hidden">
      <HeaderBar
        isEditMode={snapshot.is_edit_mode}
        fileCount={snapshot.files.length}
        currentPageName={currentFile?.name}
        theme={snapshot.config.theme}
        uiLanguage={uiLang}
        soundEnabled={soundEnabled}
        connState={connState}
        disabled={isBusy}
        hasUpdateAvailable={updateState?.status === "update_available"}
        isCheckingUpdate={
          updateState?.status === "checking" || updateState?.status === "downloading"
        }
        appVersion={updateState?.local_build.version ?? DEFAULT_UPDATE_STATE.local_build.version}
        buildSha={updateState?.local_build.build_sha ?? DEFAULT_UPDATE_STATE.local_build.build_sha}
        onToggleTheme={() => {
          void updateConfig({ theme: snapshot.config.theme === "dark" ? "light" : "dark" }).catch(() => {});
        }}
        onToggleUiLanguage={() => {
          void updateConfig({ ui_language: uiLang === "vi" ? "en" : "vi" }).catch(() => {});
        }}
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

      {bridgeError && (
        <div
          role="alert"
          aria-live="assertive"
          className="px-4 py-2 border-b flex items-center justify-between gap-2 text-xs shrink-0"
          style={{ borderColor: "var(--danger)", background: "var(--bg-panel)", color: "var(--danger)" }}
        >
          <div className="flex items-start gap-2 min-w-0">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span className="break-words whitespace-pre-wrap">{bridgeError}</span>
          </div>
          <button
            type="button"
            onClick={() => setBridgeError(null)}
            aria-label={t("edit.dismiss")}
            className="obyg-btn p-1 rounded-lg cursor-pointer shrink-0"
            style={{ color: "var(--danger)" }}
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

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
            items={edit.editPage?.items || []}
            selectedRowIndex={edit.selectedRowIndex}
            selectedRowIndices={edit.selectedRowIndices}
            showBoxOverlay={edit.showBoxOverlay}
            onToggleBoxOverlay={edit.toggleBoxOverlay}
            onSelectRow={edit.selectRow}
            onDeleteRow={edit.deleteRowAt}
            onGoToPage={edit.goToPage}
            onOpenPagePicker={() => setActiveModal({ kind: "page_picker" })}
            onConfirmCropRegions={edit.reocrRegions}
            onAttachImageFolder={async () => {
              const folders = await window.pywebview?.api?.pick_folder();
              if (!folders?.length) return;
              const snap = await api.attachImageFolder(folders[0]);
              setSnapshot(snap);
              if (snap.is_edit_mode) {
                void edit.loadEditPage(snap.current_img_index);
              }
            }}
            isDragOver={isDragOver}
            dropzoneProps={dropzoneProps}
          />
        }
        right={
          snapshot.is_edit_mode ? (
            <EditPanel
              pageIndex={snapshot.current_img_index}
              session={edit}
              shortcutsDisabled={activeModal.kind !== "none"}
              isBusy={isBusy}
              isReocring={snapshot.is_reocr_running}
              canReocr={snapshot.files[snapshot.current_img_index]?.has_image !== false}
              hasAnyTranslation={snapshot.has_any_translation}
              translationEnabled={snapshot.translation_policy?.enabled ?? true}
              sourceLanguage={snapshot.config.source_language ?? "jp"}
              targetLanguage={snapshot.config.target_language ?? "vi"}
              fontPx={snapshot.config.editor_font_px ?? 14}
              viewMode={snapshot.config.translation_view_mode}
              onOpenTranslateModal={() => setActiveModal({ kind: "translate" })}
              isTranslating={snapshot.is_translating}
              statusText={snapshot.status_text}
              onCancelTranslate={() => void api.cancelTranslation().catch(() => {})}
              onCancelReocr={edit.cancelReocr}
              onChangeFontPx={(px) => {
                void updateConfig({ editor_font_px: px }).catch(() => {});
              }}
              onChangeViewMode={(mode) => {
                void updateConfig({ translation_view_mode: mode }).catch(() => {});
              }}
              onOpenExportSettings={() => setActiveModal({ kind: "export_settings" })}
            />
          ) : (
            <SetupPanel
              snapshot={snapshot}
              agyStatus={agyStatus}
              loadingAgyModels={loadingAgyModels}
              onEnsureAgyModels={ensureAgyModels}
              onRefreshAgyModels={refreshAgyModels}
              onUpdateConfig={updateConfig}
              onOpenApiKeysModal={() => setActiveModal({ kind: "api_keys" })}
              onSnapshotChange={setSnapshot}
              onEnteredEditMode={(snap) => {
                setSnapshot(snap);
                edit.setEditSync("clean");
                if (snap.is_edit_mode) void edit.loadEditPage(snap.current_img_index);
              }}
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
          showBoxOverlay={edit.showBoxOverlay}
          pagesLineCounts={snapshot.pages_line_counts}
          locked={snapshot.is_running && !snapshot.is_paused}
          onClose={() => setActiveModal({ kind: "none" })}
          onSelectPage={edit.goToPage}
        />
      )}

      {activeModal.kind === "saved_chapters" && (
        <SavedChaptersModal
          open
          storageMode={snapshot.config.checkpoint_storage_mode ?? "app"}
          onChangeStorageMode={(mode) => {
            void updateConfig({ checkpoint_storage_mode: mode }).catch(() => {});
          }}
          onClose={() => setActiveModal({ kind: "none" })}
          onOpenedSnapshot={(snap) => {
            setSnapshot(snap);
            edit.setEditSync("clean");
            if (snap.is_edit_mode) void edit.loadEditPage(snap.current_img_index);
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
          defaultScope={snapshot.has_any_translation ? "page" : "chapter"}
          sourceLanguage={snapshot.config.source_language ?? "jp"}
          defaultTargetLanguage={snapshot.config.target_language ?? "vi"}
          defaultProvider={snapshot.config.translation_provider ?? "default"}
          defaultAgyModel={snapshot.config.agy_translation_model || "gemini-helium-high"}
          agyStatus={agyStatus}
          loadingAgyModels={loadingAgyModels}
          onEnsureAgyModels={ensureAgyModels}
          onRefreshAgyModels={refreshAgyModels}
          honorificsMode={snapshot.config.honorifics_mode}
          models={snapshot.models}
          defaultModel={snapshot.config.translation_model || snapshot.config.model}
          defaultThinking={snapshot.config.translation_thinking_level || snapshot.config.thinking_level}
          defaultContext=""
          onClose={() => setActiveModal({ kind: "none" })}
          onStart={async (params) => {
            const ok = await edit.flushTyping();
            if (!ok) {
              throw new Error(
                editSessionRef.current?.lastError ?? "Failed to save pending edits",
              );
            }
            return api.startTranslation(params);
          }}
        />
      )}

      {activeModal.kind === "export_settings" && (
        <ExportSettingsModal
          config={snapshot.config}
          sampleItems={edit.editPage?.items || []}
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
            void updateConfig({ check_update: enabled }).catch(() => {});
          }}
        />
      )}
    </div>
  );
}
