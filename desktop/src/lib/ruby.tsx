import type { ReactNode } from "react";

const RUBY_RE =
  /[｜|]\s*([^《》｜|]+)《([^《》]+)》|([\u3400-\u4dbf\u4e00-\u9fff々〆ヵヶ]+)《([^《》]+)》/g;

export function renderRubySegments(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  const re = new RegExp(RUBY_RE.source, "g");
  let key = 0;
  while ((match = re.exec(text)) !== null) {
    if (match.index > last) {
      nodes.push(<span key={key++}>{text.slice(last, match.index)}</span>);
    }
    const base = match[1] || match[3];
    const reading = match[2] || match[4];
    nodes.push(
      <ruby key={key++}>
        {base}
        <rt>{reading}</rt>
      </ruby>
    );
    last = re.lastIndex;
  }
  if (last < text.length) {
    nodes.push(<span key={key++}>{text.slice(last)}</span>);
  }
  return nodes;
}
