/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";

const SOURCE_FILES = import.meta.glob<string>(
  ["./**/*.{ts,tsx,js,jsx}", "!./**/*.test.{ts,tsx}"],
  { query: "?raw", import: "default", eager: true }
);

const FORBIDDEN_PATTERNS = [
  /\bwindow\.(alert|confirm|prompt)\s*\(/,
  /(?<![.\w])(alert|prompt)\s*\(/,
  /(?<![.\w])confirm\s*\(\s*["'`]/,
];

describe("no native browser dialogs", () => {
  it("forbids window.alert/confirm/prompt in desktop/src", () => {
    const violations: string[] = [];

    for (const [filePath, content] of Object.entries(SOURCE_FILES)) {
      const lines = content.split(/\r?\n/);
      lines.forEach((line, idx) => {
        if (FORBIDDEN_PATTERNS.some((re) => re.test(line))) {
          violations.push(`${filePath}:${idx + 1}: ${line.trim()}`);
        }
      });
    }

    expect(Object.keys(SOURCE_FILES).length).toBeGreaterThan(0);
    expect(violations).toEqual([]);
  });
});
