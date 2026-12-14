import { describe, expect, it, vi } from "vitest";
import { EditSessionController } from "./useEditSession";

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
});
