import { useEffect, useState } from "react";
import { api, eventsUrl } from "../api/api";
import type {
  ConnectionState,
  EditSyncStatus,
  UpdateState,
  WorkspaceSnapshot,
} from "../api/types";
import { playNotificationSound } from "../lib/sound";

interface UseWorkspaceStreamOptions {
  loadEditPage: (idx: number) => Promise<void>;
  onEditSyncChange: (status: EditSyncStatus) => void;
}

export function useWorkspaceStream({
  loadEditPage,
  onEditSyncChange,
}: UseWorkspaceStreamOptions) {
  const [snapshot, setSnapshot] = useState<WorkspaceSnapshot | null>(null);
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
              if (snap.is_edit_mode) {
                void loadEditPage(snap.current_img_index);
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
        void loadEditPage(snap.current_img_index);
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
        onEditSyncChange("clean");
        void loadEditPage(snap.current_img_index);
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
  }, [loadEditPage, onEditSyncChange]);

  return {
    snapshot,
    setSnapshot,
    connState,
    updateState,
    setUpdateState,
  };
}
