import { describe, expect, it, vi } from "vitest";
import { shouldConfirmOnEnter } from "../features/layout/ConfirmDialog";
import { deriveOptimisticTranslationPolicy } from "../lib/translationPolicy";
import { EditSessionController, isStaleEditAction } from "./useEditSession";

describe("EditSessionController", () => {
  it("flushes pending typing before subsequent edit command on same page", async () => {
    vi.useFakeTimers();
    const ctrl = new EditSessionController(450);
    const committed: string[] = [];

    ctrl.scheduleTyping(
      {
        pageIndex: 0,
        items: [{ id: 1, text: "edited" }],
        selectedRow: 0,
        selectedIndices: [0],
      },
      async (entry) => {
        committed.push(`timer:${entry.items[0].text}`);
      },
    );

    await ctrl.flushTyping(0, async (entry) => {
      committed.push(`flush:${entry.items[0].text}`);
    });

    // Timer must be cancelled so advancing timers does not double-commit
    await vi.advanceTimersByTimeAsync(1000);
    expect(committed).toEqual(["flush:edited"]);
    vi.useRealTimers();
  });

  it("ignores stale pending typing from a different page index on flush", async () => {
    const ctrl = new EditSessionController(450);
    const committed: number[] = [];

    ctrl.scheduleTyping(
      {
        pageIndex: 0,
        items: [{ id: 1, text: "p0" }],
        selectedRow: 0,
        selectedIndices: [0],
      },
      async () => {},
    );

    await ctrl.flushTyping(1, async (entry) => {
      committed.push(entry.pageIndex);
    });

    expect(committed).toEqual([]);
    ctrl.cancelTyping();
  });

  it("cancels pending debounce timer when structural edit cancels typing", async () => {
    vi.useFakeTimers();
    const ctrl = new EditSessionController(450);
    let fired = false;

    ctrl.scheduleTyping(
      {
        pageIndex: 0,
        items: [{ id: 1, text: "before-split" }],
        selectedRow: 0,
        selectedIndices: [0],
      },
      async () => {
        fired = true;
      },
    );

    ctrl.cancelTyping();
    await vi.advanceTimersByTimeAsync(1000);
    expect(fired).toBe(false);
    vi.useRealTimers();
  });

  it("awaits an already in-flight debounced save before flushTyping resolves", async () => {
    vi.useFakeTimers();
    const ctrl = new EditSessionController(450);
    let resolveInflight!: () => void;
    const inflightPromise = new Promise<void>((resolve) => {
      resolveInflight = resolve;
    });
    const events: string[] = [];

    ctrl.scheduleTyping(
      {
        pageIndex: 0,
        items: [{ id: 1, text: "in-flight" }],
        selectedRow: 0,
        selectedIndices: [0],
      },
      async () => {
        events.push("start");
        await inflightPromise;
        events.push("done");
      },
    );

    await vi.advanceTimersByTimeAsync(450);
    expect(events).toEqual(["start"]);

    let flushResolved = false;
    const flushPromise = ctrl
      .flushTyping(0, async () => {
        events.push("unexpected-double-commit");
      })
      .then(() => {
        flushResolved = true;
        events.push("flushed");
      });

    await Promise.resolve();
    expect(flushResolved).toBe(false);

    resolveInflight();
    await flushPromise;
    expect(flushResolved).toBe(true);
    expect(events).toEqual(["start", "done", "flushed"]);
    vi.useRealTimers();
  });

  it("does not wedge inflight or reject flushTyping when a debounced save fails", async () => {
    vi.useFakeTimers();
    const ctrl = new EditSessionController(450);

    ctrl.scheduleTyping(
      {
        pageIndex: 0,
        items: [{ id: 1, text: "will-fail" }],
        selectedRow: 0,
        selectedIndices: [0],
      },
      async () => {
        throw new Error("network error");
      },
    );

    await vi.advanceTimersByTimeAsync(450);
    await expect(ctrl.flushTyping(0, async () => {})).resolves.toBeUndefined();
    vi.useRealTimers();
  });
});

describe("adversarial review guards", () => {
  it("detects stale async edit actions when page or sequence changed", () => {
    expect(isStaleEditAction(0, 0, 3, 3)).toBe(false);
    expect(isStaleEditAction(0, 1, 3, 3)).toBe(true);
    expect(isStaleEditAction(0, 0, 3, 4)).toBe(true);
  });

  it("does not confirm dialog on Enter when focus is inside a button", () => {
    const buttonTarget = { closest: (sel: string) => (sel === "button" ? {} : null) };
    const divTarget = { closest: () => null };
    expect(shouldConfirmOnEnter("Enter", buttonTarget)).toBe(false);
    expect(shouldConfirmOnEnter("Enter", divTarget)).toBe(true);
    expect(shouldConfirmOnEnter("Escape", divTarget)).toBe(false);
  });

  it("derives optimistic translation policy from both source and target languages", () => {
    expect(
      deriveOptimisticTranslationPolicy({
        source_language: "jp",
        target_language: "vi",
        prompt_mode: "manga_jp",
        translation_mode: "before",
      }),
    ).toEqual({ enabled: true, auto_after_ocr: true });

    expect(
      deriveOptimisticTranslationPolicy({
        source_language: "en",
        target_language: "en",
        prompt_mode: "manga_en",
        translation_mode: "before",
      }),
    ).toEqual({ enabled: false, auto_after_ocr: false });

    expect(
      deriveOptimisticTranslationPolicy({
        source_language: "vi",
        target_language: "vi",
        prompt_mode: "manga_vi",
        translation_mode: "after",
      }),
    ).toEqual({ enabled: false, auto_after_ocr: false });

    expect(
      deriveOptimisticTranslationPolicy({
        source_language: "vi",
        target_language: "en",
        prompt_mode: "manga_vi",
        translation_mode: "after",
      }),
    ).toEqual({ enabled: true, auto_after_ocr: false });
  });
});
