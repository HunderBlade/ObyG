import type {
  AgyModelsStatus,
  AppConfig,
  BilingualLineItem,
  CheckpointSummary,
  EditPagePayload,
  KeyHealthItem,
  ModelOption,
  TargetLanguage,
  TranslationProvider,
  UpdateState,
  WorkspaceSnapshot,
} from "./types";

declare global {
  interface Window {
    __OBYG_BOOTSTRAP__?: {
      apiBase: string;
      token: string;
    };
    pywebview?: {
      api?: {
        pick_folder: () => Promise<string[]>;
        pick_images: () => Promise<string[]>;
        pick_open_txt: () => Promise<string>;
        pick_save_txt: (defaultName?: string) => Promise<string>;
        pick_context_file: () => Promise<{ name: string; content: string; error?: string }>;
        confirm_close?: () => Promise<void>;
      };
    };
  }
}

function getBootstrap() {
  return window.__OBYG_BOOTSTRAP__ ?? { apiBase: "", token: "" };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const { apiBase, token } = getBootstrap();
  const headers = new Headers(init?.headers || {});
  if (token) {
    headers.set("X-ObyG-Token", token);
  }
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(`${apiBase}${path}`, { ...init, headers });
  const text = await resp.text();
  let data: Record<string, unknown> = {};
  if (text) {
    try {
      data = JSON.parse(text) as Record<string, unknown>;
    } catch {
      data = { error: text };
    }
  }
  if (!resp.ok) {
    throw new Error(typeof data.error === "string" ? data.error : `HTTP ${resp.status}`);
  }
  return data as T;
}

export function imageUrl(index: number, cacheKey?: string | number): string {
  const { apiBase, token } = getBootstrap();
  const v = cacheKey !== undefined && cacheKey !== "" ? `&v=${encodeURIComponent(String(cacheKey))}` : "";
  return `${apiBase}/api/image/${index}?token=${encodeURIComponent(token)}${v}`;
}

export function thumbnailUrl(index: number, overlay: boolean, cacheKey?: string | number): string {
  const { apiBase, token } = getBootstrap();
  const v = cacheKey !== undefined && cacheKey !== "" ? `&v=${encodeURIComponent(String(cacheKey))}` : "";
  return `${apiBase}/api/thumbnail/${index}?overlay=${overlay ? "1" : "0"}&token=${encodeURIComponent(token)}${v}`;
}

export function eventsUrl(): string {
  const { apiBase, token } = getBootstrap();
  return `${apiBase}/api/events?token=${encodeURIComponent(token)}`;
}

export const api = {
  getState: () => request<WorkspaceSnapshot>("/api/state"),
  updateConfig: (patch: Partial<AppConfig>) =>
    request<AppConfig>("/api/config", { method: "PUT", body: JSON.stringify(patch) }),
  refreshModels: () => request<{ models: ModelOption[] }>("/api/models/refresh", { method: "POST" }),
  getAgyModels: () => request<AgyModelsStatus>("/api/agy/models"),
  refreshAgyModels: () => request<AgyModelsStatus>("/api/agy/models/refresh", { method: "POST" }),
  checkKeysHealth: (keys?: string[], apiMode?: string) =>
    request<{ results: KeyHealthItem[]; reordered_keys: string[] }>("/api/keys/health", {
      method: "POST",
      body: JSON.stringify({
        ...(keys ? { keys } : {}),
        ...(apiMode ? { api_mode: apiMode } : {}),
      }),
    }),
  loadFiles: (paths: string[]) =>
    request<WorkspaceSnapshot>("/api/files/load", { method: "POST", body: JSON.stringify({ paths }) }),
  startOcr: () => request<{ started: boolean }>("/api/ocr/start", { method: "POST" }),
  pauseOcr: () => request<{ paused: boolean }>("/api/ocr/pause", { method: "POST" }),
  resumeOcr: () => request<{ resumed: boolean }>("/api/ocr/resume", { method: "POST" }),
  cancelOcr: () => request<{ cancelled: boolean }>("/api/ocr/cancel", { method: "POST" }),
  enterEditMode: (index?: number) =>
    request<WorkspaceSnapshot>("/api/edit/enter", { method: "POST", body: JSON.stringify({ index }) }),
  exitEditMode: () => request<WorkspaceSnapshot>("/api/edit/exit", { method: "POST" }),
  attachImageFolder: (folderPath: string) =>
    request<WorkspaceSnapshot>("/api/edit/attach-images", {
      method: "POST",
      body: JSON.stringify({ folder_path: folderPath }),
    }),
  getEditPage: (index: number) => request<EditPagePayload>(`/api/edit/page/${index}`),
  updateEditPage: (
    index: number,
    items: BilingualLineItem[],
    recordHistory = true,
    selectedRow = 0,
    cursorPos = 0
  ) =>
    request<EditPagePayload>(`/api/edit/page/${index}`, {
      method: "PUT",
      body: JSON.stringify({ items, record_history: recordHistory, selected_row: selectedRow, cursor_pos: cursorPos }),
    }),
  undoPage: (index: number) => request<EditPagePayload>(`/api/edit/page/${index}/undo`, { method: "POST" }),
  redoPage: (index: number) => request<EditPagePayload>(`/api/edit/page/${index}/redo`, { method: "POST" }),
  resetPage: (index: number) => request<EditPagePayload>(`/api/edit/page/${index}/reset`, { method: "POST" }),
  reocrPage: (
    index: number,
    regions?: number[][],
    model?: string,
    thinking?: string,
    signal?: AbortSignal,
  ) =>
    request<{ index: number; items: BilingualLineItem[]; cancelled?: boolean }>(`/api/edit/page/${index}/reocr`, {
      method: "POST",
      body: JSON.stringify({ regions, model, thinking }),
      signal,
    }),
  cancelReocr: () => request<{ cancelling: boolean }>("/api/edit/reocr/cancel", { method: "POST" }),
  startTranslation: (params: {
    scope: "chapter" | "page";
    page_index?: number;
    context_text?: string;
    honorifics_mode?: string;
    model?: string;
    thinking?: string;
    target_language?: TargetLanguage;
    translation_provider?: TranslationProvider;
  }) => request<{ started: boolean }>("/api/translate/start", { method: "POST", body: JSON.stringify(params) }),
  cancelTranslation: () => request<{ cancelling: boolean }>("/api/translate/cancel", { method: "POST" }),
  saveDraft: () => request<{ paths: string[] }>("/api/export/draft", { method: "POST" }),
  exportFinal: (destPath?: string) =>
    request<{ paths: string[] }>("/api/export/final", {
      method: "POST",
      body: JSON.stringify(destPath ? { dest_path: destPath } : {}),
    }),
  listCheckpoints: () =>
    request<{ items: CheckpointSummary[]; folders?: string[] }>("/api/checkpoints"),
  setCheckpointFolder: (checkpointFile: string, folder: string) =>
    request<{ item: CheckpointSummary; folders: string[] }>("/api/checkpoints/folder", {
      method: "POST",
      body: JSON.stringify({ checkpoint_file: checkpointFile, folder }),
    }),
  createCheckpointFolder: (name: string) =>
    request<{ folders: string[] }>("/api/checkpoints/folders/create", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
  renameCheckpointFolder: (oldName: string, newName: string) =>
    request<{ folders: string[]; items: CheckpointSummary[] }>("/api/checkpoints/folders/rename", {
      method: "POST",
      body: JSON.stringify({ old_name: oldName, new_name: newName }),
    }),
  deleteCheckpointFolder: (name: string) =>
    request<{ folders: string[]; items: CheckpointSummary[] }>("/api/checkpoints/folders/delete", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
  openCheckpoint: (checkpointFile: string) =>
    request<WorkspaceSnapshot>("/api/checkpoints/open", {
      method: "POST",
      body: JSON.stringify({ checkpoint_file: checkpointFile }),
    }),
  reopenExportedTxt: (txtPath: string) =>
    request<WorkspaceSnapshot>("/api/checkpoints/reopen-txt", {
      method: "POST",
      body: JSON.stringify({ txt_path: txtPath }),
    }),
  renameCheckpoint: (checkpointFile: string, chapterName: string) =>
    request<{ item: CheckpointSummary }>("/api/checkpoints/rename", {
      method: "POST",
      body: JSON.stringify({ checkpoint_file: checkpointFile, chapter_name: chapterName }),
    }),
  deleteCheckpoint: (checkpointFile: string) =>
    request<{ deleted: boolean }>("/api/checkpoints", {
      method: "DELETE",
      body: JSON.stringify({ checkpoint_file: checkpointFile }),
    }),
  clearAllCheckpoints: () => request<{ removed: number }>("/api/checkpoints/clear-all", { method: "POST" }),
  clearLogs: () => request<{ cleared: boolean }>("/api/logs/clear", { method: "POST" }),
  getUpdateStatus: () => request<UpdateState>("/api/update/status"),
  checkUpdate: (manual = false) =>
    request<UpdateState>("/api/update/check", {
      method: "POST",
      body: JSON.stringify({ manual }),
    }),
  startUpdateInstall: () => request<UpdateState>("/api/update/install", { method: "POST", body: "{}" }),
  cancelUpdateInstall: () => request<UpdateState>("/api/update/cancel", { method: "POST", body: "{}" }),
};
