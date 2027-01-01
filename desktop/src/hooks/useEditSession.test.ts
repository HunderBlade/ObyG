import { describe, expect, it, vi } from "vitest";
import { resolveAutoFocusTarget, shouldIgnoreWindowRowShortcut } from "../features/editor/EditPanel";
import { shouldConfirmOnEnter } from "../features/layout/ConfirmDialog";
import { deriveOptimisticTranslationPolicy } from "../lib/translationPolicy";
import {
  EditSessionController,
  executeGuardedSave,
  executePageLoad,
  isStaleEditAction,
} from "./useEditSession";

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
        return true;
      },
    );

    const ok = await ctrl.flushTyping(0, async (entry) => {
      committed.push(`flush:${entry.items[0].text}`);
      return true;
    });

    // Timer must be cancelled so advancing timers does not double-commit
    await vi.advanceTimersByTimeAsync(1000);
    expect(ok).toBe(true);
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
      async () => true,
    );

    const ok = await ctrl.flushTyping(1, async (entry) => {
      committed.push(entry.pageIndex);
      return true;
    });

    expect(ok).toBe(true);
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
        return true;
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
        return true;
      },
    );

    await vi.advanceTimersByTimeAsync(450);
    expect(events).toEqual(["start"]);

    let flushResolved = false;
    const flushPromise = ctrl
      .flushTyping(0, async () => {
        events.push("unexpected-double-commit");
        return true;
      })
      .then((ok) => {
        flushResolved = true;
        events.push(`flushed:${ok}`);
      });

    await Promise.resolve();
    expect(flushResolved).toBe(false);

    resolveInflight();
    await flushPromise;
    expect(flushResolved).toBe(true);
    expect(events).toEqual(["start", "done", "flushed:true"]);
    vi.useRealTimers();
  });

  it("reports false from flushTyping when debounced save fails or throws", async () => {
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
    await expect(ctrl.flushTyping(0, async () => true)).resolves.toBe(false);
    vi.useRealTimers();
  });

  it("reports false from flushTyping when onCommit returns false", async () => {
    const ctrl = new EditSessionController(450);
    ctrl.scheduleTyping(
      {
        pageIndex: 0,
        items: [{ id: 1, text: "pending-fail" }],
        selectedRow: 0,
        selectedIndices: [0],
      },
      async () => true,
    );

    await expect(ctrl.flushTyping(0, async () => false)).resolves.toBe(false);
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

  it("handles executePageLoad success, error/retry, and stale response sequencing", async () => {
    let latestSeq = 1;
    const payload = {
      index: 0,
      items: [{ id: 1, text: "hello", vi_text: "xin chao" }],
      can_undo: false,
      can_redo: false,
    };

    const okOutcome = await executePageLoad(0, 1, () => latestSeq, async () => payload);
    expect(okOutcome).toEqual({
      stale: false,
      editPage: payload,
      pageLoadError: null,
      incrementToken: true,
    });

    latestSeq = 2;
    const errOutcome = await executePageLoad(
      0,
      2,
      () => latestSeq,
      async () => {
        throw new Error("boom");
      },
    );
    expect(errOutcome).toEqual({
      stale: false,
      editPage: null,
      pageLoadError: "boom",
      incrementToken: false,
    });

    // Retry recovers cleanly
    latestSeq = 3;
    const retryOutcome = await executePageLoad(0, 3, () => latestSeq, async () => payload);
    expect(retryOutcome.pageLoadError).toBeNull();
    expect(retryOutcome.editPage).toEqual(payload);
    expect(retryOutcome.incrementToken).toBe(true);

    // Stale out-of-order response is ignored
    latestSeq = 5;
    const staleOutcome = await executePageLoad(0, 4, () => latestSeq, async () => payload);
    expect(staleOutcome.stale).toBe(true);
    expect(staleOutcome.incrementToken).toBe(false);
  });

  it("guards saveDraft with flushTyping and surfaces persistence errors", async () => {
    const persist = vi.fn(async () => ({ ok: true }));

    const aborted = await executeGuardedSave(async () => false, persist);
    expect(aborted).toEqual({ ok: false, error: null, abortedOnFlush: true });
    expect(persist).not.toHaveBeenCalled();

    const succeeded = await executeGuardedSave(async () => true, persist);
    expect(succeeded).toEqual({ ok: true, error: null });
    expect(persist).toHaveBeenCalledTimes(1);

    const failed = await executeGuardedSave(async () => true, async () => {
      throw new Error("disk full");
    });
    expect(failed).toEqual({ ok: false, error: "disk full" });
  });

  it("resolves auto-focus target for row #0 across view modes and furigana", () => {
    expect(
      resolveAutoFocusTarget({
        hasAnyTranslation: true,
        viewMode: "interleaved",
        showViInToggle: false,
        sourceLanguage: "jp",
        rubyVisible: true,
      }),
    ).toEqual({ field: "vi_text", target: "textarea" });

    expect(
      resolveAutoFocusTarget({
        hasAnyTranslation: true,
        viewMode: "split3",
        showViInToggle: false,
        sourceLanguage: "jp",
        rubyVisible: false,
      }),
    ).toEqual({ field: "vi_text", target: "textarea" });

    expect(
      resolveAutoFocusTarget({
        hasAnyTranslation: false,
        viewMode: "interleaved",
        showViInToggle: false,
        sourceLanguage: "jp",
        rubyVisible: false,
      }),
    ).toEqual({ field: "text", target: "textarea" });

    expect(
      resolveAutoFocusTarget({
        hasAnyTranslation: false,
        viewMode: "interleaved",
        showViInToggle: false,
        sourceLanguage: "jp",
        rubyVisible: true,
      }),
    ).toEqual({ field: "text", target: "ruby" });

    expect(
      resolveAutoFocusTarget({
        hasAnyTranslation: true,
        viewMode: "toggle",
        showViInToggle: false,
        sourceLanguage: "jp",
        rubyVisible: false,
      }),
    ).toEqual({ field: "text", target: "textarea" });

    expect(
      resolveAutoFocusTarget({
        hasAnyTranslation: true,
        viewMode: "toggle",
        showViInToggle: true,
        sourceLanguage: "jp",
        rubyVisible: false,
      }),
    ).toEqual({ field: "vi_text", target: "textarea" });
  });
});

describe("shouldIgnoreWindowRowShortcut", () => {
  it("ignores events originating from an unmounted textarea even after focus falls back to body", () => {
    const event = {
      defaultPrevented: false,
      target: { tagName: "TEXTAREA" } as unknown as EventTarget,
    };
    const body = { tagName: "BODY" } as unknown as Element;
    expect(shouldIgnoreWindowRowShortcut(event, body)).toBe(true);
  });

  it("ignores already-prevented events even on non-editable targets", () => {
    const event = {
      defaultPrevented: true,
      target: { tagName: "DIV" } as unknown as EventTarget,
    };
    const body = { tagName: "BODY" } as unknown as Element;
    expect(shouldIgnoreWindowRowShortcut(event, body)).toBe(true);
  });

  it("ignores events when activeElement is an editable control", () => {
    const event = {
      defaultPrevented: false,
      target: { tagName: "DIV" } as unknown as EventTarget,
    };
    for (const tag of ["TEXTAREA", "INPUT", "SELECT"]) {
      const active = { tagName: tag } as unknown as Element;
      expect(shouldIgnoreWindowRowShortcut(event, active)).toBe(true);
    }
  });

  it("allows unhandled shortcuts when neither target nor activeElement is editable", () => {
    const event = {
      defaultPrevented: false,
      target: { tagName: "DIV" } as unknown as EventTarget,
    };
    const body = { tagName: "BODY" } as unknown as Element;
    expect(shouldIgnoreWindowRowShortcut(event, body)).toBe(false);
  });
});
