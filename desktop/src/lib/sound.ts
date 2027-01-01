const SOUND_STORAGE_KEY = "obyg_sound_enabled";

let sharedAudioCtx: AudioContext | null = null;

export function getSoundEnabled(): boolean {
  try {
    const raw = window.localStorage.getItem(SOUND_STORAGE_KEY);
    if (raw === null) return true;
    return raw !== "false";
  } catch {
    return true;
  }
}

export function setSoundEnabled(enabled: boolean): void {
  try {
    window.localStorage.setItem(SOUND_STORAGE_KEY, enabled ? "true" : "false");
  } catch {
    return;
  }
}

export function _resetAudioContextForTests(): void {
  sharedAudioCtx = null;
}

function getOrCreateAudioContext(): AudioContext | null {
  try {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return null;
    if (!sharedAudioCtx) {
      sharedAudioCtx = new AudioCtx();
    }
    return sharedAudioCtx;
  } catch {
    return null;
  }
}

export function unlockNotificationAudio(): void {
  try {
    const ctx = getOrCreateAudioContext();
    if (!ctx) return;
    if (ctx.state === "suspended") {
      void ctx.resume().catch(() => {});
    }
  } catch {
    return;
  }
}

export function installAudioUnlockListeners(): () => void {
  if (typeof window === "undefined") {
    return () => {};
  }
  const cleanup = () => {
    window.removeEventListener("pointerdown", handleGesture, true);
    window.removeEventListener("keydown", handleGesture, true);
  };
  const handleGesture = () => {
    unlockNotificationAudio();
    if (sharedAudioCtx?.state === "running") {
      cleanup();
    }
  };
  window.addEventListener("pointerdown", handleGesture, { capture: true, passive: true });
  window.addEventListener("keydown", handleGesture, { capture: true, passive: true });
  return cleanup;
}

function scheduleTone(
  ctx: AudioContext,
  freq: number,
  startOffsetSec: number,
  durationSec: number,
  type: OscillatorType,
  peakGain: number,
): void {
  const now = ctx.currentTime + startOffsetSec;
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = type;
  osc.frequency.setValueAtTime(freq, now);

  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.exponentialRampToValueAtTime(peakGain, now + 0.015);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + durationSec);

  osc.connect(gain);
  gain.connect(ctx.destination);
  osc.start(now);
  osc.stop(now + durationSec + 0.02);
}

function emitChime(ctx: AudioContext, kind: "success" | "error"): void {
  if (kind === "success") {
    scheduleTone(ctx, 1046.5, 0, 0.18, "sine", 0.12);
    scheduleTone(ctx, 1318.5, 0.11, 0.22, "sine", 0.12);
  } else {
    scheduleTone(ctx, 440, 0, 0.18, "triangle", 0.12);
    scheduleTone(ctx, 330, 0.14, 0.22, "triangle", 0.12);
  }
}

export function playNotificationSound(kind: "success" | "error"): void {
  if (!getSoundEnabled()) return;
  try {
    const ctx = getOrCreateAudioContext();
    if (!ctx) return;
    if (ctx.state === "running") {
      emitChime(ctx, kind);
      return;
    }
    void ctx
      .resume()
      .then(() => {
        if (ctx.state === "running") {
          emitChime(ctx, kind);
        }
      })
      .catch(() => {});
  } catch {
    return;
  }
}
