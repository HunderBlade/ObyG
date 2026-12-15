import { AlertTriangle, CheckCircle2, Download, RefreshCw, X, XCircle } from "lucide-react";
import type { UpdateState } from "../../api/types";
import { useI18n } from "../../lib/i18n";

interface Props {
  updateState: UpdateState;
  isBusy: boolean;
  checkUpdateEnabled: boolean;
  onClose: () => void;
  onCheckNow: () => void;
  onStartInstall: () => void;
  onCancelInstall: () => void;
  onToggleAutoCheck: (enabled: boolean) => void;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

function shortSha(sha?: string): string {
  const clean = (sha || "").trim();
  if (!clean) return "dev";
  return clean.length > 7 ? clean.slice(0, 7) : clean;
}

export function UpdateModal({
  updateState,
  isBusy,
  checkUpdateEnabled,
  onClose,
  onCheckNow,
  onStartInstall,
  onCancelInstall,
  onToggleAutoCheck,
}: Props) {
  const { t } = useI18n();
  const { status, local_build, remote_manifest, error, downloaded_bytes, total_bytes, progress_ratio } =
    updateState;

  const isDownloading = status === "downloading";
  const isInstalling = status === "installing";
  const isChecking = status === "checking";
  const canInstall = status === "update_available" && !isBusy;
  const pct = Math.round((progress_ratio || 0) * 100);

  return (
    <div className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4">
      <div
        className="w-full max-w-lg rounded-xl border shadow-2xl flex flex-col max-h-[88vh]"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div
          className="px-4 py-3 border-b flex items-center justify-between"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="flex items-center gap-2 font-semibold text-sm">
            <Download className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span>{t("updateModal.title")}</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={isInstalling}
            className="p-1 rounded hover:opacity-75 cursor-pointer disabled:opacity-40"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3.5 overflow-y-auto text-xs">
          <div
            className="p-3 rounded-lg border flex items-center justify-between gap-3"
            style={{ background: "var(--bg-input)", borderColor: "var(--border)" }}
          >
            <div>
              <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                {t("updateModal.currentLabel")}
              </div>
              <div className="font-semibold mt-0.5">
                v{local_build.version} ({shortSha(local_build.build_sha)})
              </div>
              {local_build.built_at && (
                <div className="text-[11px] mt-0.5" style={{ color: "var(--text-muted)" }}>
                  Build: {local_build.built_at}
                </div>
              )}
            </div>

            {remote_manifest && (
              <div className="text-right">
                <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                  {t("updateModal.remoteLabel")}
                </div>
                <div className="font-semibold mt-0.5" style={{ color: "var(--accent)" }}>
                  v{remote_manifest.version} ({shortSha(remote_manifest.build_sha)})
                </div>
                {remote_manifest.built_at && (
                  <div className="text-[11px] mt-0.5" style={{ color: "var(--text-muted)" }}>
                    Build: {remote_manifest.built_at}
                  </div>
                )}
              </div>
            )}
          </div>

          {isBusy && (
            <div
              className="p-2.5 rounded-lg border flex items-start gap-2"
              style={{
                borderColor: "var(--warning)",
                background: "var(--bg-input)",
                color: "var(--warning)",
              }}
            >
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>
                {t("updateModal.busyWarning")}
              </span>
            </div>
          )}

          {isChecking && (
            <div className="flex items-center gap-2 py-2" style={{ color: "var(--text-muted)" }}>
              <RefreshCw className="w-4 h-4 animate-spin" />
              <span>{t("updateModal.checking")}</span>
            </div>
          )}

          {status === "up_to_date" && (
            <div className="flex items-center justify-between gap-2 py-2">
              <div className="flex items-center gap-2" style={{ color: "var(--success)" }}>
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                <span>{t("updateModal.upToDate")}</span>
              </div>
              <button
                type="button"
                onClick={onCheckNow}
                className="underline cursor-pointer"
                style={{ color: "var(--text-muted)" }}
              >
                {t("updateModal.recheck")}
              </button>
            </div>
          )}

          {status === "unsupported_in_dev" && (
            <div
              className="p-2.5 rounded-lg border"
              style={{ background: "var(--bg-input)", borderColor: "var(--border)", color: "var(--text-muted)" }}
            >
              {t("updateModal.dev")}
            </div>
          )}

          {status === "error" && (
            <div
              className="p-2.5 rounded-lg border flex items-start justify-between gap-2"
              style={{ borderColor: "var(--danger)", background: "var(--bg-input)", color: "var(--danger)" }}
            >
              <div className="flex items-start gap-2">
                <XCircle className="w-4 h-4 shrink-0 mt-0.5" />
                <span>{error || t("updateModal.errorFallback")}</span>
              </div>
              <button
                type="button"
                onClick={onCheckNow}
                className="underline shrink-0 cursor-pointer"
              >
                {t("updateModal.retry")}
              </button>
            </div>
          )}

          {remote_manifest && (status === "update_available" || isDownloading || isInstalling) && (
            <div>
              <div className="font-medium mb-1">{t("updateModal.releaseNotes")}</div>
              <div
                className="p-2.5 rounded-lg border whitespace-pre-wrap max-h-40 overflow-y-auto"
                style={{
                  background: "var(--bg-input)",
                  borderColor: "var(--border)",
                  color: "var(--text-main)",
                }}
              >
                {remote_manifest.release_notes || t("updateModal.releaseNotesFallback")}
              </div>
            </div>
          )}

          {isDownloading && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between text-[11px]">
                <span>{t("updateModal.downloadingAsset", { name: remote_manifest?.asset_name || "ObyG-Setup.exe" })}</span>
                <span style={{ color: "var(--text-muted)" }}>
                  {formatBytes(downloaded_bytes)}
                  {total_bytes > 0 ? ` / ${formatBytes(total_bytes)} (${pct}%)` : ""}
                </span>
              </div>
              <div
                className="w-full h-2 rounded-full overflow-hidden"
                style={{ background: "var(--bg-input)" }}
              >
                <div
                  className="h-full transition-all duration-150"
                  style={{ width: `${total_bytes > 0 ? pct : 35}%`, background: "var(--accent)" }}
                />
              </div>
            </div>
          )}

          {isInstalling && (
            <div className="flex items-center gap-2 py-2" style={{ color: "var(--accent)" }}>
              <RefreshCw className="w-4 h-4 animate-spin" />
              <span>{t("updateModal.installingSha")}</span>
            </div>
          )}
        </div>

        <div
          className="px-4 py-3 border-t flex items-center justify-between gap-3 text-xs"
          style={{ borderColor: "var(--border)" }}
        >
          <label className="flex items-center gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={!checkUpdateEnabled}
              onChange={(e) => onToggleAutoCheck(!e.target.checked)}
              className="rounded cursor-pointer"
            />
            <span style={{ color: "var(--text-muted)" }}>{t("updateModal.neverShowAgain")}</span>
          </label>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={isInstalling}
              className="px-3 py-1.5 rounded-lg border font-medium cursor-pointer disabled:opacity-50"
              style={{
                background: "var(--bg-input)",
                borderColor: "var(--border)",
                color: "var(--text-main)",
              }}
            >
              {t("common.close")}
            </button>

            {isDownloading ? (
              <button
                type="button"
                onClick={onCancelInstall}
                className="px-3 py-1.5 rounded-lg font-medium cursor-pointer"
                style={{ background: "var(--danger)", color: "#fff" }}
              >
                {t("common.cancel")}
              </button>
            ) : (
              <button
                type="button"
                onClick={onStartInstall}
                disabled={!canInstall || isInstalling || isChecking}
                className="px-3 py-1.5 rounded-lg font-medium cursor-pointer disabled:opacity-45"
                style={{ background: "var(--accent)", color: "var(--on-accent)" }}
              >
                {t("updateModal.installBtn")}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
