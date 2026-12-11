export type ThemeMode = "light" | "dark";
export type EditorTextSize = "small" | "medium" | "large";
export type TranslationViewMode = "toggle" | "split3" | "interleaved";

export interface AppConfig {
  api_key: string;
  ocr_api_keys: string[];
  api_mode: string;
  model: string;
  thinking_level: string;
  num_threads: number;
  prompt_mode: string;
  translation_mode: string;
  honorifics_mode: string;
  translation_view_mode: TranslationViewMode;
  editor_text_size: EditorTextSize;
  theme: ThemeMode;
  edit_split_ratio: number;
}

export interface ModelOption {
  name: string;
  display_name: string;
  supports_thinking: boolean;
  thinking_levels: string[];
  is_preview: boolean;
}

export interface ImageFileEntry {
  index: number;
  name: string;
  path: string;
}

export interface BilingualLineItem {
  id: number;
  text: string;
  vi_text?: string;
  box_2d?: [number, number, number, number] | null;
}

export interface WorkspaceSnapshot {
  config: AppConfig;
  models: ModelOption[];
  files: ImageFileEntry[];
  current_img_index: number;
  is_running: boolean;
  is_paused: boolean;
  is_translating: boolean;
  is_reocr_running: boolean;
  is_edit_mode: boolean;
  progress_ratio: number;
  status_text: string;
  can_reopen_checkpoint: boolean;
  has_any_translation: boolean;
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
  page_count: number;
  updated_at: string;
  has_translation: boolean;
  exported_paths: string[];
}

export interface KeyHealthItem {
  index: number;
  label: string;
  ok: boolean;
  kind: string | null;
  detail: string;
}
