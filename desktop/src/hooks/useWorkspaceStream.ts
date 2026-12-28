import { useEffect, useRef, useState } from "react";
import { api, eventsUrl } from "../api/api";
import type {
  ConnectionState,
  EditSyncStatus,
  UpdateState,
  WorkspaceSnapshot,
} from "../api/types";
import { playNotificationSound } from "../lib/sound";

function safeParseJson<T>(raw: string): T | null {
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

function sameChapterFiles(prev: WorkspaceSnapshot | null, next: WorkspaceSnapshot): boolean {
  if (!prev || prev.files.length !== next.files.length) return false;
  return prev.files.every((f, i) => f.path === next.files[i]?.path);
}

interface UseWorkspaceStreamOptions {
  loadEditPage: (idx: number) => Promise<void>;
  onEditSyncChange: (status: EditSyncStatus) => void;
  onJobError?: (message: string) => void;
  shouldPreserveEditPage?: () => boolean;
}

export function useWorkspaceStream({
  loadEditPage,
  onEditSyncChange,
  onJobError,
  shouldPreserveEditPage,
}: UseWorkspaceStreamOptions) {
  const [snapshot, setSnapshot] = useState<WorkspaceSnapshot | null>(null);
  const snapshotRef = useRef<WorkspaceSnapshot | null>(null);
  snapshotRef.current = snapshot;
  const [connState, setConnState] = useState<ConnectionState>("bootstrapping");
  const [updateState, setUpdateState] = useState<UpdateState | null>(null);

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
              if (snap.is_edit_mode && !shouldPreserveEditPage?.()) {
                void loadEditPage(snap.current_img_index);
              }
            }
          })
          .catch(() => setConnState("offline"));
      }
    }, 800);

    es.addEventListener("state", (ev) => {
      const snap = safeParseJson<WorkspaceSnapshot>((ev as MessageEvent).data);
      if (!snap) return;
      receivedSseState = true;
      setConnState("connected");
      const prevSnap = snapshotRef.current;
      const shouldPreserveIndex =
        Boolean(prevSnap?.is_edit_mode && snap.is_edit_mode && sameChapterFiles(prevSnap, snap));
      const preservedIndex = shouldPreserveIndex && prevSnap
        ? prevSnap.current_img_index
        : snap.current_img_index;
      const nextSnap = shouldPreserveIndex
        ? { ...snap, current_img_index: preservedIndex }
        : snap;
      snapshotRef.current = nextSnap;
      setSnapshot(nextSnap);
      const sameEditPage = Boolean(
        prevSnap?.is_edit_mode &&
          snap.is_edit_mode &&
          sameChapterFiles(prevSnap, snap) &&
          prevSnap.media_revision === snap.media_revision &&
          prevSnap.job?.kind === snap.job?.kind,
      );
      if (snap.is_edit_mode && !shouldPreserveEditPage?.() && !sameEditPage) {
        void loadEditPage(preservedIndex);
      }
    });

    es.addEventListener("progress", (ev) => {
      const p = safeParseJson<Record<string, unknown>>((ev as MessageEvent).data);
      if (!p) return;
      setSnapshot((prev) =>
        prev
          ? {
              ...prev,
              progress_ratio: (p.ratio as number | undefined) ?? prev.progress_ratio,
              status_text: (p.status_text as string | undefined) ?? prev.status_text,
              job: (p.job as WorkspaceSnapshot["job"] | undefined) ?? prev.job,
              key_pool: (p.key_pool as WorkspaceSnapshot["key_pool"] | undefined) ?? prev.key_pool,
            }
          : prev
      );
    });

    es.addEventListener("page_started", (ev) => {
      const data = safeParseJson<{ index: number }>((ev as MessageEvent).data);
      if (!data) return;
      setSnapshot((prev) =>
        prev && prev.is_running && !prev.is_paused ? { ...prev, current_img_index: data.index } : prev
      );
    });

    es.addEventListener("log", (ev) => {
      const data = safeParseJson<{ message: string; clear?: boolean }>((ev as MessageEvent).data);
      if (!data) return;
      setSnapshot((prev) => {
        if (!prev) return prev;
        const nextLogs = data.clear ? (data.message ? [data.message] : []) : [...prev.logs, data.message];
        return { ...prev, logs: nextLogs.slice(-500) };
      });
    });

    es.addEventListener("job_done", (ev) => {
      const data = safeParseJson<{ kind: string; snapshot: WorkspaceSnapshot }>((ev as MessageEvent).data);
      if (!data) return;
      const { kind, snapshot: snap } = data;
      const prevSnap = snapshotRef.current;
      const sameChapter = Boolean(prevSnap && sameChapterFiles(prevSnap, snap));
      snapshotRef.current = snap;
      setSnapshot(snap);
      if (snap.is_edit_mode && !(sameChapter && shouldPreserveEditPage?.())) {
        onEditSyncChange("clean");
        void loadEditPage(snap.current_img_index);
      }
      if (kind === "ocr" || kind === "translate") {
        playNotificationSound("success");
      } else if (kind === "ocr_error" || kind === "translate_error") {
        playNotificationSound("error");
        if (snap.status_text) {
          onJobError?.(snap.status_text);
        }
      }
    });

    es.addEventListener("update_state", (ev) => {
      const next = safeParseJson<UpdateState>((ev as MessageEvent).data);
      if (!next) return;
      setUpdateState(next);
    });

    return () => {
      window.clearTimeout(fallbackTimer);
      es.close();
    };
  }, [loadEditPage, onEditSyncChange, onJobError, shouldPreserveEditPage]);

  return {
    snapshot,
    setSnapshot,
    connState,
    updateState,
    setUpdateState,
  };
}
