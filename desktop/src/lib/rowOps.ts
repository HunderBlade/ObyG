import type { BilingualLineItem } from "../api/types";

/** Result of a row operation: the renumbered list plus the row that should be selected. */
export interface RowEdit {
  items: BilingualLineItem[];
  selected: number;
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
