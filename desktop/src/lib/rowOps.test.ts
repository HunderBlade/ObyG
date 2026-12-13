import { describe, expect, it } from "vitest";
import {
  canStepMoveRows,
  clampSelection,
  deleteRow,
  deleteRows,
  insertRowAfter,
  mergeWithPrevious,
  moveRow,
  moveRowsToSlot,
  normalizeSelection,
  renumberRows,
  selectRowRange,
  selectSingleRow,
  splitRow,
  stepMoveRows,
  toggleRowSelection,
} from "./rowOps";
import type { BilingualLineItem } from "../api/types";

const rows = (...texts: string[]): BilingualLineItem[] =>
  texts.map((text, i) => ({
    id: i + 1,
    text,
    vi_text: "",
    box_2d: [i * 10, i * 10, i * 10 + 5, i * 10 + 5],
  }));
const texts = (list: BilingualLineItem[]) => list.map((r) => r.text);
const ids = (list: BilingualLineItem[]) => list.map((r) => r.id);

describe("rowOps", () => {
  it("renumbers ids from 1 in order", () => {
    const list = [{ id: 9, text: "a", vi_text: "" }, { id: 3, text: "b", vi_text: "" }];
    expect(ids(renumberRows(list))).toEqual([1, 2]);
  });

  it("clamps selection, 0 for empty list", () => {
    expect(clampSelection(3, 5)).toBe(2);
    expect(clampSelection(3, -1)).toBe(0);
    expect(clampSelection(0, 0)).toBe(0);
  });

  it("deleteRow removes, renumbers and selects the neighbour", () => {
    const edit = deleteRow(rows("a", "b", "c"), 1)!;
    expect(texts(edit.items)).toEqual(["a", "c"]);
    expect(ids(edit.items)).toEqual([1, 2]);
    expect(edit.selected).toBe(1);
  });

  it("deleteRow on the last row selects the new last row", () => {
    const edit = deleteRow(rows("a", "b"), 1)!;
    expect(edit.selected).toBe(0);
  });

  it("deleteRow handles the final remaining row without error", () => {
    const edit = deleteRow(rows("a"), 0)!;
    expect(edit.items).toEqual([]);
    expect(edit.selected).toBe(0);
  });

  it("deleteRow ignores out-of-range indexes", () => {
    expect(deleteRow(rows("a"), -1)).toBeNull();
    expect(deleteRow(rows("a"), 1)).toBeNull();
  });

  it("moveRow reorders and follows the moved row", () => {
    const edit = moveRow(rows("a", "b", "c"), 0, 2)!;
    expect(texts(edit.items)).toEqual(["b", "c", "a"]);
    expect(edit.selected).toBe(2);
    expect(ids(edit.items)).toEqual([1, 2, 3]);
  });

  it("moveRow rejects no-op and invalid moves", () => {
    expect(moveRow(rows("a", "b"), 0, 0)).toBeNull();
    expect(moveRow(rows("a", "b"), 0, 2)).toBeNull();
    expect(moveRow(rows("a", "b"), -1, 1)).toBeNull();
  });

  it("insertRowAfter inserts below selection or at the end", () => {
    const after = insertRowAfter(rows("a", "b"), 0);
    expect(texts(after.items)).toEqual(["a", "", "b"]);
    expect(after.selected).toBe(1);
    const atEnd = insertRowAfter(rows("a", "b"), -1);
    expect(texts(atEnd.items)).toEqual(["a", "b", ""]);
    expect(atEnd.selected).toBe(2);
  });

  it("splitRow splits text at the cursor and trims both sides", () => {
    const edit = splitRow(rows("hello world"), 0, "text", 6)!;
    expect(texts(edit.items)).toEqual(["hello", "world"]);
    expect(edit.selected).toBe(1);
    expect(ids(edit.items)).toEqual([1, 2]);
  });

  it("splitRow on vi_text leaves the new row's JP text empty", () => {
    const list: BilingualLineItem[] = [{ id: 1, text: "jp", vi_text: "xin chao ban" }];
    const edit = splitRow(list, 0, "vi_text", 8)!;
    expect(edit.items[0].vi_text).toBe("xin chao");
    expect(edit.items[1].vi_text).toBe("ban");
    expect(edit.items[1].text).toBe("");
  });

  it("mergeWithPrevious joins JP and VI text and removes the row", () => {
    const list: BilingualLineItem[] = [
      { id: 1, text: "a", vi_text: "x" },
      { id: 2, text: "b", vi_text: "y" },
    ];
    const edit = mergeWithPrevious(list, 1)!;
    expect(edit.items).toHaveLength(1);
    expect(edit.items[0].text).toBe("a b");
    expect(edit.items[0].vi_text).toBe("x y");
    expect(edit.selected).toBe(0);
  });

  it("mergeWithPrevious ignores the first row", () => {
    expect(mergeWithPrevious(rows("a", "b"), 0)).toBeNull();
  });

  it("normalizeSelection deduplicates, filters out-of-range, and sorts ascending", () => {
    expect(normalizeSelection(5, [3, -1, 1, 3, 99, 0])).toEqual([0, 1, 3]);
    expect(normalizeSelection(0, [0])).toEqual([]);
  });

  it("toggleRowSelection adds, removes, reassigns primary, and keeps sole row selected", () => {
    const s1 = selectSingleRow(5, 1);
    expect(s1).toEqual({ selectedIndices: [1], primaryIndex: 1, anchorIndex: 1 });

    const s2 = toggleRowSelection(5, s1.selectedIndices, s1.primaryIndex, 4);
    expect(s2).toEqual({ selectedIndices: [1, 4], primaryIndex: 4, anchorIndex: 4 });

    const s3 = toggleRowSelection(5, s2.selectedIndices, s2.primaryIndex, 4);
    expect(s3).toEqual({ selectedIndices: [1], primaryIndex: 1, anchorIndex: 1 });

    const keepOne = toggleRowSelection(5, [1], 1, 1);
    expect(keepOne).toEqual({ selectedIndices: [1], primaryIndex: 1, anchorIndex: 1 });
  });

  it("selectRowRange handles forward, backward, and additive Ctrl+Shift ranges", () => {
    expect(selectRowRange(6, 1, 4)).toEqual({
      selectedIndices: [1, 2, 3, 4],
      primaryIndex: 4,
      anchorIndex: 1,
    });
    expect(selectRowRange(6, 4, 1)).toEqual({
      selectedIndices: [1, 2, 3, 4],
      primaryIndex: 1,
      anchorIndex: 4,
    });
    expect(selectRowRange(6, 3, 5, true, [0])).toEqual({
      selectedIndices: [0, 3, 4, 5],
      primaryIndex: 5,
      anchorIndex: 3,
    });
  });

  it("moveRowsToSlot gathers non-contiguous rows in page order and preserves box_2d coupling", () => {
    // Select #2 (idx 1) and #5 (idx 4), drop between #3 (idx 2) and #4 (idx 3) => slot 3
    const base = rows("1", "2", "3", "4", "5", "6");
    const edit = moveRowsToSlot(base, [4, 1], 3)!;
    expect(texts(edit.items)).toEqual(["1", "3", "2", "5", "4", "6"]);
    expect(ids(edit.items)).toEqual([1, 2, 3, 4, 5, 6]);
    expect(edit.selectedIndices).toEqual([2, 3]);
    expect(edit.primaryIndex).toBe(2);
    expect(edit.items[2].box_2d).toEqual(base[1].box_2d);
    expect(edit.items[3].box_2d).toEqual(base[4].box_2d);
  });

  it("moveRowsToSlot handles top/bottom drops and returns null on no-op slots", () => {
    const base = rows("1", "2", "3", "4");
    const top = moveRowsToSlot(base, [1, 3], 0)!;
    expect(texts(top.items)).toEqual(["2", "4", "1", "3"]);
    expect(top.selectedIndices).toEqual([0, 1]);

    const bottom = moveRowsToSlot(base, [0, 2], 4)!;
    expect(texts(bottom.items)).toEqual(["2", "4", "1", "3"]);
    expect(bottom.selectedIndices).toEqual([2, 3]);

    // Contiguous selection [1, 2] dropped at slot 1, 2, or 3 is a no-op
    expect(moveRowsToSlot(base, [1, 2], 1)).toBeNull();
    expect(moveRowsToSlot(base, [1, 2], 2)).toBeNull();
    expect(moveRowsToSlot(base, [1, 2], 3)).toBeNull();
  });

  it("stepMoveRows shifts non-contiguous rows together preserving spacing until boundary", () => {
    const base = rows("1", "2", "3", "4", "5", "6");
    // [1, 4] -> step up -> [0, 3]
    const up1 = stepMoveRows(base, [1, 4], -1, 4)!;
    expect(texts(up1.items)).toEqual(["2", "1", "3", "5", "4", "6"]);
    expect(up1.selectedIndices).toEqual([0, 3]);
    expect(up1.primaryIndex).toBe(3);

    // [0, 3] -> step up -> [0, 2]
    const up2 = stepMoveRows(up1.items, up1.selectedIndices, -1, up1.primaryIndex)!;
    expect(texts(up2.items)).toEqual(["2", "1", "5", "3", "4", "6"]);
    expect(up2.selectedIndices).toEqual([0, 2]);
    expect(up2.primaryIndex).toBe(2);

    // [0, 2] -> step up -> [0, 1]
    const up3 = stepMoveRows(up2.items, up2.selectedIndices, -1, up2.primaryIndex)!;
    expect(up3.selectedIndices).toEqual([0, 1]);
    expect(canStepMoveRows(up3.items.length, up3.selectedIndices, -1)).toBe(false);
    expect(stepMoveRows(up3.items, up3.selectedIndices, -1)).toBeNull();

    // Step down back from [0, 2]
    const down1 = stepMoveRows(up2.items, up2.selectedIndices, 1, up2.primaryIndex)!;
    expect(down1.selectedIndices).toEqual([1, 3]);
  });

  it("deleteRows deletes multi-selected rows in one pass and handles emptying", () => {
    const base = rows("a", "b", "c", "d", "e");
    const edit = deleteRows(base, [3, 1])!;
    expect(texts(edit.items)).toEqual(["a", "c", "e"]);
    expect(ids(edit.items)).toEqual([1, 2, 3]);
    expect(edit.selectedIndices).toEqual([1]);
    expect(edit.primaryIndex).toBe(1);
    expect(edit.items[1].box_2d).toEqual(base[2].box_2d);

    const empty = deleteRows(base, [0, 1, 2, 3, 4])!;
    expect(empty.items).toEqual([]);
    expect(empty.selectedIndices).toEqual([]);
    expect(empty.primaryIndex).toBe(-1);
  });
});
