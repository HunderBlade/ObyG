import type { AppConfig, WorkspaceSnapshot } from "../api/types";

export function deriveOptimisticTranslationPolicy(
  cfg: Pick<AppConfig, "source_language" | "target_language" | "prompt_mode" | "translation_mode">,
): WorkspaceSnapshot["translation_policy"] {
  const effectiveSource = cfg.source_language ?? (cfg.prompt_mode === "manga_vi" ? "vi" : "jp");
  const effectiveTarget = cfg.target_language ?? "vi";
  const enabled = effectiveSource !== effectiveTarget;
  const auto_after_ocr = enabled && cfg.translation_mode === "before";
  return { enabled, auto_after_ocr };
}
