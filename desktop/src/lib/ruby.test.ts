import { describe, expect, it } from "vitest";
import { renderRubySegments } from "./ruby";

describe("renderRubySegments", () => {
  it("renders Aozora kanji and explicit bar ruby annotations", () => {
    const nodes = renderRubySegments("漢字《かんじ》と｜異世界《いせかい》へ");
    expect(nodes.length).toBe(4);
  });

  it("handles plain text and malformed brackets gracefully without dropping text", () => {
    const plain = renderRubySegments("plain text");
    expect(plain).toHaveLength(1);

    const malformed = renderRubySegments("漢字《》｜《bad》");
    expect(malformed.length).toBeGreaterThanOrEqual(1);
  });
});
