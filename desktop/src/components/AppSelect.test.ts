import { describe, expect, it } from "vitest";
import { computeMenuPosition, findNextEnabledIndex } from "./AppSelect";

describe("computeMenuPosition", () => {
  it("opens below the trigger when enough room exists", () => {
    const pos = computeMenuPosition(
      { left: 100, top: 120, bottom: 152, width: 220 },
      { width: 1280, height: 800 },
      180,
    );
    expect(pos.placement).toBe("bottom");
    expect(pos.top).toBe(158);
    expect(pos.left).toBe(100);
    expect(pos.width).toBe(220);
    expect(pos.maxHeight).toBe(260);
  });

  it("flips above the trigger near the bottom of the viewport", () => {
    const pos = computeMenuPosition(
      { left: 100, top: 700, bottom: 732, width: 220 },
      { width: 1280, height: 800 },
      200,
    );
    expect(pos.placement).toBe("top");
    expect(pos.top).toBe(494);
    expect(pos.maxHeight).toBe(260);
  });

  it("clamps left edge inside the viewport when minWidth exceeds space on the right", () => {
    const pos = computeMenuPosition(
      { left: 1180, top: 100, bottom: 132, width: 90 },
      { width: 1280, height: 800 },
      140,
      180,
    );
    expect(pos.width).toBe(180);
    expect(pos.left).toBe(1092);
  });
});

describe("findNextEnabledIndex", () => {
  it("wraps around and skips disabled options", () => {
    const opts = [
      { disabled: true },
      { disabled: false },
      { disabled: true },
      { disabled: false },
    ];
    expect(findNextEnabledIndex(opts, -1, 1)).toBe(1);
    expect(findNextEnabledIndex(opts, 1, 1)).toBe(3);
    expect(findNextEnabledIndex(opts, 3, 1)).toBe(1);
    expect(findNextEnabledIndex(opts, 1, -1)).toBe(3);
    expect(findNextEnabledIndex(opts, 4, -1)).toBe(3);
  });

  it("returns -1 when empty or all disabled", () => {
    expect(findNextEnabledIndex([], 0, 1)).toBe(-1);
    expect(findNextEnabledIndex([{ disabled: true }, { disabled: true }], 0, 1)).toBe(-1);
  });
});
