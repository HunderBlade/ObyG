import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  _resetAudioContextForTests,
  playNotificationSound,
  setSoundEnabled,
} from "./sound";

function createFakeAudioContext(initialState: AudioContextState) {
  let state: AudioContextState = initialState;
  const startedFreqs: number[] = [];
  let resolveResume: (() => void) | null = null;
  const resumePromise = new Promise<void>((resolve) => {
    resolveResume = resolve;
  });

  const ctx = {
    get state() {
      return state;
    },
    currentTime: 0,
    destination: {},
    createOscillator() {
      let freq = 0;
      return {
        type: "sine" as OscillatorType,
        frequency: {
          setValueAtTime(v: number) {
            freq = v;
          },
        },
        connect() {},
        start() {
          startedFreqs.push(freq);
        },
        stop() {},
      };
    },
    createGain() {
      return {
        gain: {
          setValueAtTime() {},
          exponentialRampToValueAtTime() {},
        },
        connect() {},
      };
    },
    resume: vi.fn(() => {
      if (initialState === "running") {
        return Promise.resolve();
      }
      return resumePromise;
    }),
  };

  return {
    ctx,
    startedFreqs,
    finishResume() {
      state = "running";
      resolveResume?.();
    },
  };
}

describe("playNotificationSound", () => {
  const storage = new Map<string, string>();
  let ctorCalls = 0;
  let activeFake: ReturnType<typeof createFakeAudioContext>;

  beforeEach(() => {
    storage.clear();
    ctorCalls = 0;
    _resetAudioContextForTests();
    activeFake = createFakeAudioContext("running");

    const fakeWindow = {
      localStorage: {
        getItem: (k: string) => storage.get(k) ?? null,
        setItem: (k: string, v: string) => {
          storage.set(k, v);
        },
      },
      AudioContext: function FakeAudioContext() {
        ctorCalls += 1;
        return activeFake.ctx;
      },
    };
    vi.stubGlobal("window", fakeWindow);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("schedules 2 tones immediately when AudioContext is running", () => {
    playNotificationSound("success");
    expect(ctorCalls).toBe(1);
    expect(activeFake.startedFreqs).toEqual([1046.5, 1318.5]);
  });

  it("waits for resume() before scheduling tones when AudioContext is suspended", async () => {
    activeFake = createFakeAudioContext("suspended");
    playNotificationSound("success");
    expect(activeFake.ctx.resume).toHaveBeenCalledTimes(1);
    expect(activeFake.startedFreqs).toEqual([]);

    activeFake.finishResume();
    await Promise.resolve();
    await Promise.resolve();
    expect(activeFake.startedFreqs).toEqual([1046.5, 1318.5]);
  });

  it("does not create AudioContext or play tones when sound is disabled", () => {
    setSoundEnabled(false);
    playNotificationSound("success");
    expect(ctorCalls).toBe(0);
    expect(activeFake.startedFreqs).toEqual([]);
  });
});
