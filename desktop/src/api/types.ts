export type ThemeMode = "light" | "dark";
export type UiLanguage = "vi" | "en";
export type TargetLanguage = "vi" | "en";
export type TranslationViewMode = "toggle" | "split3" | "interleaved";
export type BilingualExportMode = "separate" | "interleaved" | "all";
export type SourceLanguage = "jp" | "en" | "zh" | "ko" | "vi" | "auto";
export type ReadingDirection = "rtl" | "ltr";
export type CheckpointStorageMode = "app" | "ocr_folder";
export type TranslationProvider = "default" | "agy_cli";

export type WorkspacePhase = "empty" | "ready" | "editing";
export type JobKind =
  | "idle"
  | "ocr_preflight"
  | "ocr_running"
  | "ocr_paused"
  | "ocr_stopping"
  | "reocr_page"
  | "translating"
  | "translate_cancelling";

export type ConnectionState = "bootstrapping" | "connected" | "reconnecting" | "offline";
export type EditSyncStatus = "clean" | "typing" | "saving" | "dirty" | "error";

export interface JobSnapshot {
  kind: JobKind;
  progress_ratio: number;
  completed: number;
  total: number;
  active_threads: number;
  eta_sec: number | null;
  target_page: number | null;
  error_code: string | null;
  error_message: string | null;
}

export interface AllowedActions {
  load_files: boolean;
  start_ocr: boolean;
  pause_ocr: boolean;
  resume_ocr: boolean;
  cancel_ocr: boolean;
  enter_edit: boolean;
  exit_edit: boolean;
  reocr_page: boolean;
  translate: boolean;
  cancel_translation: boolean;
  export: boolean;
  open_checkpoint: boolean;
  check_update: boolean;
}

export interface KeyPoolSlotStatus {
  index: number;
  label: string;
  state: "healthy" | "rpm_throttled" | "cooldown" | "disabled";
  cooldown_remaining_sec: number;
  reason: string;
}

export interface AppConfig {
  api_key: string;
  ocr_api_keys: string[];
  api_mode: string;
  model: string;
  thinking_level: string;
  translation_provider?: TranslationProvider;
  translation_model?: string;
  agy_translation_model?: string;
  translation_thinking_level?: string;
  num_threads: number;
  prompt_mode: string;
  source_language?: SourceLanguage;
  reading_direction?: ReadingDirection;
  include_sfx?: boolean;
  translation_mode: string;
  honorifics_mode: string;
  translation_context_enabled: boolean;
  translation_context_text: string;
  translation_view_mode: TranslationViewMode;
  editor_font_px: number;
  export_furigana?: boolean;
  bilingual_export_mode?: BilingualExportMode;
  export_include_source?: boolean;
  export_include_vi?: boolean;
  export_include_bilingual?: boolean;
  export_jp_prefix?: string;
  export_vi_prefix?: string;
  export_pair_separator?: string;
  export_include_line_numbers?: boolean;
  open_folder_on_close?: boolean;
  check_update?: boolean;
  checkpoint_storage_mode?: CheckpointStorageMode;
  theme: ThemeMode;
  ui_language?: UiLanguage;
  target_language?: TargetLanguage;
  edit_split_ratio: number;
}

export interface ModelOption {
  name: string;
  display_name: string;
  supports_thinking: boolean;
  thinking_levels: string[];
  is_preview: boolean;
}

export interface AgyModelsStatus {
  available: boolean;
  executable: string;
  models: ModelOption[];
  error: string;
}

export interface ImageFileEntry {
  index: number;
  name: string;
  path: string;
  has_image?: boolean;
}

export interface BilingualLineItem {
  id: number;
  text: string;
  ruby_text?: string;
  vi_text?: string;
  box_2d?: [number, number, number, number] | null;
}

export interface WorkspaceSnapshot {
  config: AppConfig;
  models: ModelOption[];
  files: ImageFileEntry[];
  is_text_only?: boolean;
  current_img_index: number;
  media_revision?: number;
  phase?: WorkspacePhase;
  job?: JobSnapshot;
  allowed_actions?: AllowedActions;
  key_pool?: KeyPoolSlotStatus[];
  is_running: boolean;
  is_paused: boolean;
  is_translating: boolean;
  is_reocr_running: boolean;
  is_edit_mode: boolean;
  progress_ratio: number;
  status_text: string;
  can_reopen_checkpoint: boolean;
  has_any_translation: boolean;
  translation_policy: { enabled: boolean; auto_after_ocr: boolean };
  output_file: string;
  saved_output_path: string;
  pages_line_counts: Record<string, number>;
  logs: string[];
}

export interface EditPagePayload {
  index: number;
  items: BilingualLineItem[];
  selected_row?: number;
  cursor_pos?: number;
  can_undo: boolean;
  can_redo: boolean;
}

export interface CheckpointSummary {
  checkpoint_file: string;
  chapter_name: string;
  source_dir: string;
  source_exists?: boolean;
  page_count: number;
  updated_at: string;
  has_translation: boolean;
  exported_paths: string[];
  storage_kind?: "app" | "ocr_folder" | "ocr_folder_with_backup";
  backup_file?: string | null;
  folder?: string;
}

export interface KeyHealthItem {
  index: number;
  label: string;
  ok: boolean;
  kind: string | null;
  detail: string;
}

export interface BuildIdentity {
  version: string;
  build_sha: string;
  built_at: string;
}

export interface UpdateManifest {
  version: string;
  build_sha: string;
  built_at: string;
  sha256: string;
  asset_name: string;
  download_url: string;
  release_notes: string;
}

export type UpdateStatusKind =
  | "idle"
  | "checking"
  | "update_available"
  | "up_to_date"
  | "unsupported_in_dev"
  | "downloading"
  | "installing"
  | "error";

export interface UpdateState {
  status: UpdateStatusKind;
  local_build: BuildIdentity;
  remote_manifest: UpdateManifest | null;
  error: string;
  downloaded_bytes: number;
  total_bytes: number;
  progress_ratio: number;
}
