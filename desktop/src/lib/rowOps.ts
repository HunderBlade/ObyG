import type { BilingualLineItem } from "../api/types";

/** Result of a row operation: the renumbered list plus the row that should be selected. */
export interface RowEdit {
  items: BilingualLineItem[];
  selected: number;
}

/** Multi-row selection state with a primary focused row and a Shift-range anchor. */
export interface SelectionState {
  selectedIndices: number[];
  primaryIndex: number;
  anchorIndex: number;
}

/** Result of a multi-row operation preserving renumbered items and updated selection. */
export interface MultiRowEdit {
  items: BilingualLineItem[];
  selectedIndices: number[];
  primaryIndex: number;
}

export type RowField = "text" | "vi_text";

/** Assign ids 1..n in list order. */
export function renumberRows(list: BilingualLineItem[]): BilingualLineItem[] {
  return list.map((it, i) => ({ ...it, id: i + 1 }));
}

/** Keep a selection inside [0, length - 1] (0 for an empty list). */
export function clampSelection(length: number, index: number): number {
  return Math.max(0, Math.min(length - 1, index));
}

/** Filter valid indices in [0, length - 1], deduplicate, and sort ascending. */
export function normalizeSelection(length: number, indices: number[]): number[] {
  if (length <= 0) return [];
  const unique = new Set<number>();
  for (const idx of indices) {
    if (Number.isInteger(idx) && idx >= 0 && idx < length) {
      unique.add(idx);
    }
  }
  return Array.from(unique).sort((a, b) => a - b);
}

/** Collapse selection to a single row (or empty when list is empty). */
export function selectSingleRow(length: number, index: number): SelectionState {
  if (length <= 0) {
    return { selectedIndices: [], primaryIndex: -1, anchorIndex: -1 };
  }
  const clamped = clampSelection(length, index);
  return { selectedIndices: [clamped], primaryIndex: clamped, anchorIndex: clamped };
}

/** Toggle a row via Ctrl+Click while keeping at least one row selected when non-empty. */
export function toggleRowSelection(
  length: number,
  current: number[],
  primaryIndex: number,
  targetIndex: number
): SelectionState {
  if (length <= 0) {
    return { selectedIndices: [], primaryIndex: -1, anchorIndex: -1 };
  }
  const target = clampSelection(length, targetIndex);
  const norm = normalizeSelection(length, current);

  if (norm.includes(target)) {
    if (norm.length === 1) {
      return { selectedIndices: [target], primaryIndex: target, anchorIndex: target };
    }
    const next = norm.filter((i) => i !== target);
    const nextPrimary =
      primaryIndex === target
        ? next.reduce((best, idx) =>
            Math.abs(idx - target) < Math.abs(best - target) ? idx : best
          )
        : next.includes(primaryIndex)
          ? primaryIndex
          : next[0];
    return { selectedIndices: next, primaryIndex: nextPrimary, anchorIndex: nextPrimary };
  }

  const next = normalizeSelection(length, [...norm, target]);
  return { selectedIndices: next, primaryIndex: target, anchorIndex: target };
}

/** Select an inclusive contiguous range from anchorIndex to targetIndex (Shift+Click). */
export function selectRowRange(
  length: number,
  anchorIndex: number,
  targetIndex: number,
  additive = false,
  current: number[] = []
): SelectionState {
  if (length <= 0) {
    return { selectedIndices: [], primaryIndex: -1, anchorIndex: -1 };
  }
  const target = clampSelection(length, targetIndex);
  const anchor = anchorIndex >= 0 && anchorIndex < length ? anchorIndex : target;
  const lo = Math.min(anchor, target);
  const hi = Math.max(anchor, target);
  const range: number[] = [];
  for (let i = lo; i <= hi; i += 1) {
    range.push(i);
  }
  const next = additive ? normalizeSelection(length, [...current, ...range]) : range;
  return { selectedIndices: next, primaryIndex: target, anchorIndex: anchor };
}

function finish(list: BilingualLineItem[], selected: number): RowEdit {
  return { items: renumberRows(list), selected: clampSelection(list.length, selected) };
}

export function deleteRow(items: BilingualLineItem[], index: number): RowEdit | null {
  if (index < 0 || index >= items.length) return null;
  const next = items.filter((_, i) => i !== index);
  return finish(next, Math.min(index, next.length - 1));
}

export function moveRow(items: BilingualLineItem[], from: number, to: number): RowEdit | null {
  if (from === to || from < 0 || to < 0 || from >= items.length || to >= items.length) return null;
  const next = [...items];
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved);
  return finish(next, to);
}

/**
 * Gather all selected rows in ascending page order and insert them as a contiguous block
 * at `insertSlot` (0..items.length, meaning before original row `insertSlot`).
 */
export function moveRowsToSlot(
  items: BilingualLineItem[],
  selectedIndices: number[],
  insertSlot: number
): MultiRowEdit | null {
  const sel = normalizeSelection(items.length, selectedIndices);
  if (!sel.length) return null;

  const clampedSlot = Math.max(0, Math.min(items.length, insertSlot));
  const selSet = new Set(sel);
  const moved = sel.map((i) => items[i]);
  const remaining = items.filter((_, i) => !selSet.has(i));
  const removedBefore = sel.filter((i) => i < clampedSlot).length;
  const targetIdx = Math.max(0, Math.min(remaining.length, clampedSlot - removedBefore));

  const next = [
    ...remaining.slice(0, targetIdx),
    ...moved,
    ...remaining.slice(targetIdx),
  ];
  if (next.every((it, idx) => it === items[idx])) {
    return null;
  }

  const nextIndices = moved.map((_, offset) => targetIdx + offset);
  return {
    items: renumberRows(next),
    selectedIndices: nextIndices,
    primaryIndex: targetIdx,
  };
}

/** Return true if at least one selected row can step in `delta` (-1 up, +1 down). */
export function canStepMoveRows(
  length: number,
  selectedIndices: number[],
  delta: -1 | 1
): boolean {
  const sel = normalizeSelection(length, selectedIndices);
  if (!sel.length) return false;
  if (delta === -1) {
    return sel.some((idx, k) => idx > k);
  }
  return sel.some((idx, k) => idx < length - sel.length + k);
}

/**
 * Step every movable selected row by 1 position in `delta` while preserving spacing
 * until leading rows hit the boundary.
 */
export function stepMoveRows(
  items: BilingualLineItem[],
  selectedIndices: number[],
  delta: -1 | 1,
  primaryIndex?: number
): MultiRowEdit | null {
  const sel = normalizeSelection(items.length, selectedIndices);
  if (!canStepMoveRows(items.length, sel, delta)) return null;

  const next = [...items];
  const primaryItem =
    primaryIndex !== undefined && sel.includes(primaryIndex)
      ? items[primaryIndex]
      : items[sel[0]];
  const selectedSet = new Set(sel);

  if (delta === -1) {
    for (const pos of sel) {
      if (pos > 0 && !selectedSet.has(pos - 1)) {
        [next[pos - 1], next[pos]] = [next[pos], next[pos - 1]];
        selectedSet.delete(pos);
        selectedSet.add(pos - 1);
      }
    }
  } else {
    for (let k = sel.length - 1; k >= 0; k -= 1) {
      const pos = sel[k];
      if (pos < next.length - 1 && !selectedSet.has(pos + 1)) {
        [next[pos], next[pos + 1]] = [next[pos + 1], next[pos]];
        selectedSet.delete(pos);
        selectedSet.add(pos + 1);
      }
    }
  }

  const newIndices = Array.from(selectedSet).sort((a, b) => a - b);
  const resolvedPrimary = next.indexOf(primaryItem);
  return {
    items: renumberRows(next),
    selectedIndices: newIndices,
    primaryIndex: resolvedPrimary >= 0 ? resolvedPrimary : newIndices[0],
  };
}

/** Delete all selected rows in a single renumbered edit. */
export function deleteRows(
  items: BilingualLineItem[],
  selectedIndices: number[]
): MultiRowEdit | null {
  const sel = normalizeSelection(items.length, selectedIndices);
  if (!sel.length) return null;

  const selSet = new Set(sel);
  const remaining = items.filter((_, i) => !selSet.has(i));
  if (remaining.length === 0) {
    return { items: [], selectedIndices: [], primaryIndex: -1 };
  }
  const nextPrimary = Math.min(sel[0], remaining.length - 1);
  return {
    items: renumberRows(remaining),
    selectedIndices: [nextPrimary],
    primaryIndex: nextPrimary,
  };
}

/** Insert an empty row after `selected` (or at the end when nothing is selected). */
export function insertRowAfter(items: BilingualLineItem[], selected: number): RowEdit {
  const at = selected >= 0 ? selected + 1 : items.length;
  const next = [...items];
  next.splice(at, 0, { id: at + 1, text: "", vi_text: "" });
  return finish(next, at);
}

/** Split row `index` at cursor `pos` inside `field`; the right part becomes a new row below. */
export function splitRow(
  items: BilingualLineItem[],
  index: number,
  field: RowField,
  pos: number
): RowEdit | null {
  const cur = items[index];
  if (!cur) return null;
  const val = (field === "vi_text" ? cur.vi_text : cur.text) || "";
  const left = val.slice(0, pos).trimEnd();
  const right = val.slice(pos).trimStart();
  const next = [...items];
  next[index] = { ...cur, [field]: left };
  next.splice(index + 1, 0, {
    id: index + 2,
    text: field === "text" ? right : "",
    vi_text: field === "vi_text" ? right : "",
  });
  return finish(next, index + 1);
}

/** Merge row `index` into the previous row (Backspace at the start of a row). */
export function mergeWithPrevious(items: BilingualLineItem[], index: number): RowEdit | null {
  if (index <= 0 || index >= items.length) return null;
  const prev = items[index - 1];
  const cur = items[index];
  const next = [...items];
  next[index - 1] = {
    ...prev,
    text: [prev.text, cur.text].filter(Boolean).join(" "),
    vi_text: [prev.vi_text, cur.vi_text].filter(Boolean).join(" "),
  };
  next.splice(index, 1);
  return finish(next, index - 1);
}
