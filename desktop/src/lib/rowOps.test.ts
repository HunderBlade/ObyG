import { describe, expect, it } from "vitest";
import {
  clampSelection,
  deleteRow,
  insertRowAfter,
  mergeWithPrevious,
  moveRow,
  renumberRows,
  splitRow,
} from "./rowOps";
import type { BilingualLineItem } from "../api/types";

const rows = (...texts: string[]): BilingualLineItem[] =>
  texts.map((text, i) => ({ id: i + 1, text, vi_text: "" }));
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
});
