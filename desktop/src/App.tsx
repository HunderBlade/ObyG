import { useCallback, useEffect, useState } from "react";
import { api, eventsUrl } from "./api";
import { ApiKeysModal } from "./components/ApiKeysModal";
import { EditPanel } from "./components/EditPanel";
import { HeaderBar } from "./components/HeaderBar";
import { ImageViewer } from "./components/ImageViewer";
import { PagePickerModal } from "./components/PagePickerModal";
import { SavedChaptersModal } from "./components/SavedChaptersModal";
import { SetupPanel } from "./components/SetupPanel";
import { SplitPane } from "./components/SplitPane";
import { TranslateModal } from "./components/TranslateModal";
import type {
  AppConfig,
  BilingualLineItem,
  EditPagePayload,
  WorkspaceSnapshot,
} from "./types";

export default function App() {
  const [snapshot, setSnapshot] = useState<WorkspaceSnapshot | null>(null);
  const [connected, setConnected] = useState(false);

  const [editPage, setEditPage] = useState<EditPagePayload | null>(null);
  const [selectedRowIndex, setSelectedRowIndex] = useState(0);
  const [showBoxOverlay, setShowBoxOverlay] = useState(true);
  const [rubyVisible, setRubyVisible] = useState(false);
  const [showViInToggle, setShowViInToggle] = useState(false);

  const [pagePickerOpen, setPagePickerOpen] = useState(false);
  const [savedChaptersOpen, setSavedChaptersOpen] = useState(false);
  const [apiKeysOpen, setApiKeysOpen] = useState(false);
  const [translateOpen, setTranslateOpen] = useState(false);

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
    api
      .getState()
      .then((snap) => {
        setSnapshot(snap);
        setConnected(true);
        if (snap.is_edit_mode) {
          loadEditPage(snap.current_img_index);
        }
      })
      .catch(() => setConnected(false));

    const es = new EventSource(eventsUrl());
    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);

    es.addEventListener("state", (ev) => {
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
      const { snapshot: snap, kind } = JSON.parse((ev as MessageEvent).data);
      setSnapshot(snap);
      if (kind === "ocr" && snap.files.length) {
        api.enterEditMode(0).then((editSnap) => {
          setSnapshot(editSnap);
          loadEditPage(0);
        });
      } else if (snap.is_edit_mode) {
        loadEditPage(snap.current_img_index);
      }
    });

    return () => es.close();
  }, [loadEditPage]);

  useEffect(() => {
    const isDark = snapshot?.config.theme === "dark";
    document.documentElement.classList.toggle("dark", Boolean(isDark));
  }, [snapshot?.config.theme]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "g") {
        if (snapshot?.files.length) {
          e.preventDefault();
          setPagePickerOpen(true);
        }
      } else if (snapshot?.is_edit_mode && (e.ctrlKey || e.metaKey)) {
        const k = e.key.toLowerCase();
        if (k === "s" && !e.shiftKey) {
          e.preventDefault();
          api.saveDraft();
        } else if (k === "s" && e.shiftKey) {
          e.preventDefault();
          window.pywebview?.api?.pick_save_txt().then((dest) => {
            if (dest) api.exportFinal(dest);
          });
        } else if (k === "z" && !e.shiftKey) {
          e.preventDefault();
          api.undoPage(snapshot.current_img_index).then((p) => {
            setEditPage(p);
            if (p.selected_row !== undefined) setSelectedRowIndex(p.selected_row);
          });
        } else if (k === "y" || (k === "z" && e.shiftKey)) {
          e.preventDefault();
          api.redoPage(snapshot.current_img_index).then((p) => {
            setEditPage(p);
            if (p.selected_row !== undefined) setSelectedRowIndex(p.selected_row);
          });
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          if (snapshot.current_img_index > 0) loadEditPage(snapshot.current_img_index - 1);
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          if (snapshot.current_img_index < snapshot.files.length - 1)
            loadEditPage(snapshot.current_img_index + 1);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [snapshot, loadEditPage]);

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

  const handleGoToPage = async (idx: number) => {
    if (snapshot.is_edit_mode) {
      await loadEditPage(idx);
      setSnapshot((prev) => (prev ? { ...prev, current_img_index: idx } : prev));
    } else {
      setSnapshot((prev) => (prev ? { ...prev, current_img_index: idx } : prev));
    }
  };

  const handleItemsChange = async (
    items: BilingualLineItem[],
    recordHistory = true,
    nextSelected = selectedRowIndex
  ) => {
    const idx = snapshot.current_img_index;
    setEditPage((prev) => (prev ? { ...prev, items } : prev));
    setSelectedRowIndex(nextSelected);
    const updated = await api.updateEditPage(idx, items, recordHistory, nextSelected, 0);
    setEditPage(updated);
  };

  const isBusy = snapshot.is_running || snapshot.is_translating || snapshot.is_reocr_running;
  const currentFile = snapshot.files[snapshot.current_img_index];

  return (
    <div className="h-screen flex flex-col overflow-hidden">
      <HeaderBar
        isEditMode={snapshot.is_edit_mode}
        fileCount={snapshot.files.length}
        currentPageName={currentFile?.name}
        theme={snapshot.config.theme}
        connected={connected}
        disabled={isBusy}
        onToggleTheme={() =>
          updateConfig({ theme: snapshot.config.theme === "dark" ? "light" : "dark" })
        }
        onOpenSavedChapters={() => setSavedChaptersOpen(true)}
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
            onGoToPage={handleGoToPage}
            onOpenPagePicker={() => setPagePickerOpen(true)}
            onConfirmCropRegions={async (regions) => {
              const res = await api.reocrPage(snapshot.current_img_index, regions);
              setEditPage((prev) => (prev ? { ...prev, items: res.items } : prev));
            }}
          />
        }
        right={
          snapshot.is_edit_mode ? (
            <EditPanel
              items={editPage?.items || []}
              selectedRowIndex={selectedRowIndex}
              canUndo={Boolean(editPage?.can_undo)}
              canRedo={Boolean(editPage?.can_redo)}
              isBusy={isBusy}
              hasAnyTranslation={snapshot.has_any_translation}
              textSize={snapshot.config.editor_text_size}
              viewMode={snapshot.config.translation_view_mode}
              showViInToggle={showViInToggle}
              rubyVisible={rubyVisible}
              onSelectRow={setSelectedRowIndex}
              onItemsChange={handleItemsChange}
              onUndo={() =>
                api.undoPage(snapshot.current_img_index).then((p) => {
                  setEditPage(p);
                  if (p.selected_row !== undefined) setSelectedRowIndex(p.selected_row);
                })
              }
              onRedo={() =>
                api.redoPage(snapshot.current_img_index).then((p) => {
                  setEditPage(p);
                  if (p.selected_row !== undefined) setSelectedRowIndex(p.selected_row);
                })
              }
              onResetPage={() =>
                api.resetPage(snapshot.current_img_index).then((p) => setEditPage(p))
              }
              onReocrPage={() =>
                api.reocrPage(snapshot.current_img_index).then((res) =>
                  setEditPage((prev) => (prev ? { ...prev, items: res.items } : prev))
                )
              }
              onOpenTranslateModal={() => setTranslateOpen(true)}
              onToggleRuby={() => setRubyVisible((v) => !v)}
              onChangeTextSize={(sz) => updateConfig({ editor_text_size: sz })}
              onChangeViewMode={(mode) => updateConfig({ translation_view_mode: mode })}
              onToggleLanguage={() => setShowViInToggle((v) => !v)}
              onSaveDraft={() => api.saveDraft()}
              onSaveAndClose={async () => {
                const dest = await window.pywebview?.api?.pick_save_txt();
                if (dest) {
                  await api.exportFinal(dest);
                  const snap = await api.exitEditMode();
                  setSnapshot(snap);
                }
              }}
              onCancelEdit={async () => {
                const snap = await api.exitEditMode();
                setSnapshot(snap);
              }}
            />
          ) : (
            <SetupPanel
              snapshot={snapshot}
              onUpdateConfig={updateConfig}
              onOpenApiKeysModal={() => setApiKeysOpen(true)}
              onSnapshotChange={setSnapshot}
            />
          )
        }
      />

      <PagePickerModal
        open={pagePickerOpen}
        files={snapshot.files}
        currentIndex={snapshot.current_img_index}
        isEditMode={snapshot.is_edit_mode}
        showBoxOverlay={showBoxOverlay}
        pagesLineCounts={snapshot.pages_line_counts}
        locked={snapshot.is_running && !snapshot.is_paused}
        onClose={() => setPagePickerOpen(false)}
        onSelectPage={handleGoToPage}
      />

      <SavedChaptersModal
        open={savedChaptersOpen}
        onClose={() => setSavedChaptersOpen(false)}
        onOpenedSnapshot={(snap) => {
          setSnapshot(snap);
          if (snap.is_edit_mode) loadEditPage(snap.current_img_index);
        }}
      />

      <ApiKeysModal
        open={apiKeysOpen}
        keys={snapshot.config.ocr_api_keys}
        onClose={() => setApiKeysOpen(false)}
        onSaveKeys={async (keys) => {
          await updateConfig({ api_key: keys[0] || "", ocr_api_keys: keys });
        }}
      />

      <TranslateModal
        open={translateOpen}
        currentPageIndex={snapshot.current_img_index}
        honorificsMode={snapshot.config.honorifics_mode}
        onClose={() => setTranslateOpen(false)}
        onStart={(params) => api.startTranslation(params)}
      />
    </div>
  );
}
