import { BookOpen, Download, FolderClock, Languages, Moon, RefreshCw, Sun, Volume2, VolumeX, Wifi, WifiOff } from "lucide-react";
import type { ConnectionState, ThemeMode, UiLanguage } from "../../api/types";
import { useI18n } from "../../lib/i18n";

interface Props {
  isEditMode: boolean;
  fileCount: number;
  currentPageName?: string;
  theme: ThemeMode;
  uiLanguage: UiLanguage;
  soundEnabled: boolean;
  connState: ConnectionState;
  disabled: boolean;
  hasUpdateAvailable: boolean;
  isCheckingUpdate: boolean;
  appVersion: string;
  buildSha?: string;
  onToggleTheme: () => void;
  onToggleUiLanguage: () => void;
  onToggleSound: () => void;
  onOpenSavedChapters: () => void;
  onOpenHelp: () => void;
  onOpenUpdate: () => void;
}

export function HeaderBar({
  isEditMode,
  fileCount,
  currentPageName,
  theme,
  uiLanguage,
  soundEnabled,
  connState,
  disabled,
  hasUpdateAvailable,
  isCheckingUpdate,
  appVersion,
  buildSha,
  onToggleTheme,
  onToggleUiLanguage,
  onToggleSound,
  onOpenSavedChapters,
  onOpenHelp,
  onOpenUpdate,
}: Props) {
  const { t } = useI18n();
  const isConnected = connState === "connected";
  const connLabel =
    connState === "connected"
      ? "Local Engine"
      : connState === "reconnecting"
      ? t("header.conn.reconnecting")
      : connState === "bootstrapping"
      ? t("header.conn.connecting")
      : "Offline";
  const connColor = isConnected
    ? "var(--success)"
    : connState === "reconnecting" || connState === "bootstrapping"
    ? "var(--warning)"
    : "var(--danger)";
  const cleanVersion = (appVersion || "").replace(/^v/i, "").trim() || "0.5.7";
  const shortSha = (buildSha || "").trim().slice(0, 7) || "dev";
  return (
    <header
      className="h-12 shrink-0 px-4 flex items-center justify-between border-b"
      style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
    >
      <div className="flex items-center gap-3 min-w-0">
        <img
          src="/icon.png"
          alt="ObyG"
          className="w-7 h-7 rounded-lg object-cover shrink-0"
        />
        <div className="flex items-center gap-2 min-w-0">
          <span className="font-semibold text-sm tracking-tight">ObyG</span>
          <button
            type="button"
            onClick={onOpenUpdate}
            disabled={!isConnected}
            title={t("header.versionTooltip", { version: cleanVersion, sha: shortSha })}
            className="text-[11px] font-mono font-medium px-1.5 py-0.5 rounded-md border transition-colors cursor-pointer disabled:cursor-default disabled:opacity-75 hover:opacity-90"
            style={{
              background: "var(--bg-input)",
              borderColor: "var(--border)",
              color: "var(--text-muted)",
            }}
          >
            v{cleanVersion}
          </button>
          <span
            className="text-[11px] font-medium px-2 py-0.5 rounded-full"
            style={{
              background: isEditMode ? "var(--row-selected)" : "var(--bg-hover)",
              color: isEditMode ? "var(--accent)" : "var(--text-muted)",
            }}
          >
            {isEditMode ? t("header.mode.edit") : t("header.mode.setup")}
          </span>
          {fileCount > 0 && (
            <span className="text-xs truncate max-w-[260px]" style={{ color: "var(--text-muted)" }}>
              • {t("header.pages", { count: fileCount })} {currentPageName ? `(${currentPageName})` : ""}
            </span>
          )}
        </div>
      </div>

      <div className="flex items-center gap-2">
        <span
          className="flex items-center gap-1 text-[11px] px-2 py-1 rounded-md"
          style={{ color: connColor }}
          title={isConnected ? t("header.conn.connectedTooltip") : connLabel}
        >
          {isConnected ? <Wifi className="w-3.5 h-3.5" /> : <WifiOff className="w-3.5 h-3.5" />}
          <span className="hidden sm:inline">{connLabel}</span>
        </span>

        <button
          type="button"
          onClick={onOpenUpdate}
          disabled={!isConnected}
          title={
            hasUpdateAvailable
              ? t("header.updateTooltipAvailable")
              : t("header.updateTooltipCheck")
          }
          className="relative flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium border transition-colors disabled:opacity-50 cursor-pointer"
          style={{
            background: hasUpdateAvailable ? "var(--row-selected)" : "var(--bg-input)",
            borderColor: hasUpdateAvailable ? "var(--accent)" : "var(--border)",
            color: hasUpdateAvailable ? "var(--accent)" : "var(--text-main)",
          }}
        >
          {isCheckingUpdate ? (
            <RefreshCw className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <Download className="w-3.5 h-3.5" />
          )}
          <span>{t("header.update")}</span>
          {hasUpdateAvailable && (
            <span
              className="w-2 h-2 rounded-full"
              style={{ background: "var(--danger)" }}
              aria-label={t("header.updateAria")}
            />
          )}
        </button>

        <button
          type="button"
          onClick={onOpenSavedChapters}
          disabled={disabled}
          className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium border transition-colors disabled:opacity-50 cursor-pointer"
          style={{
            background: "var(--bg-input)",
            borderColor: "var(--border)",
            color: "var(--text-main)",
          }}
        >
          <FolderClock className="w-3.5 h-3.5" />
          <span>{t("header.savedChapters")}</span>
        </button>

        <button
          type="button"
          onClick={onOpenHelp}
          title={t("header.helpTooltip")}
          className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer"
          style={{
            background: "var(--bg-input)",
            borderColor: "var(--border)",
            color: "var(--text-main)",
          }}
        >
          <BookOpen className="w-3.5 h-3.5" />
          <span>{uiLanguage === "en" ? "Help" : "Hướng dẫn"}</span>
        </button>

        <button
          type="button"
          onClick={onToggleUiLanguage}
          title={t("header.langToggleTooltip")}
          aria-label={t("header.langToggleTooltip")}
          className="flex items-center gap-1 px-2 py-1.5 rounded-lg text-xs font-semibold border transition-colors cursor-pointer"
          style={{
            background: "var(--bg-input)",
            borderColor: "var(--border)",
            color: "var(--text-main)",
          }}
        >
          <Languages className="w-3.5 h-3.5" />
          <span>{uiLanguage.toUpperCase()}</span>
        </button>

        <button
          type="button"
          onClick={onToggleSound}
          title={soundEnabled ? t("header.soundOn") : t("header.soundOff")}
          aria-label={soundEnabled ? t("header.soundOn") : t("header.soundOff")}
          className="p-1.5 rounded-lg border transition-colors cursor-pointer"
          style={{
            background: "var(--bg-input)",
            borderColor: "var(--border)",
            color: soundEnabled ? "var(--text-main)" : "var(--text-muted)",
          }}
        >
          {soundEnabled ? <Volume2 className="w-4 h-4" /> : <VolumeX className="w-4 h-4" />}
        </button>

        <button
          type="button"
          onClick={onToggleTheme}
          title={theme === "dark" ? t("header.themeLight") : t("header.themeDark")}
          className="p-1.5 rounded-lg border transition-colors cursor-pointer"
          style={{
            background: "var(--bg-input)",
            borderColor: "var(--border)",
            color: "var(--text-main)",
          }}
        >
          {theme === "dark" ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
        </button>
      </div>
    </header>
  );
}
