import { describe, expect, it } from "vitest";
import {
  buildImageCacheKey,
  computeFitZoom,
  EMPTY_IMAGE_SIZE,
  EMPTY_LOADED_IMAGE,
  recordLoadedImageSize,
  resolveActiveNaturalSize,
} from "./imageViewerState";

describe("imageViewerState", () => {
  it("buildImageCacheKey varies with mediaRevision, currentIndex, and filePath", () => {
    const k0 = buildImageCacheKey(0, 0, "");
    const k1 = buildImageCacheKey(0, 1, "");
    const k2 = buildImageCacheKey(1, 0, "");
    const k3 = buildImageCacheKey(0, 0, "a.png");
    const k4 = buildImageCacheKey(0, 0, "b.png");

    expect(new Set([k0, k1, k2, k3, k4]).size).toBe(5);
  });

  it("resolveActiveNaturalSize resets synchronously when activeKey changes", () => {
    const keyA = buildImageCacheKey(0, 0, "page_1.png");
    const keyB = buildImageCacheKey(0, 1, "page_2.png");
    const loadedA = recordLoadedImageSize(EMPTY_LOADED_IMAGE, keyA, 1200, 1800);

    expect(resolveActiveNaturalSize(loadedA, keyA)).toEqual({ w: 1200, h: 1800 });
    expect(resolveActiveNaturalSize(loadedA, keyB)).toEqual(EMPTY_IMAGE_SIZE);
    expect(resolveActiveNaturalSize({ key: keyA, w: 0, h: 1800 }, keyA)).toEqual(
      EMPTY_IMAGE_SIZE
    );
    expect(resolveActiveNaturalSize({ key: keyA, w: 1200, h: -1 }, keyA)).toEqual(
      EMPTY_IMAGE_SIZE
    );
  });

  it("recordLoadedImageSize preserves reference equality and recovers across A -> B -> A", () => {
    const keyA = buildImageCacheKey(0, 0, "page_1.png");
    const keyB = buildImageCacheKey(0, 1, "page_2.png");

    const s1 = recordLoadedImageSize(EMPTY_LOADED_IMAGE, keyA, 1200, 1800);
    expect(s1).toEqual({ key: keyA, w: 1200, h: 1800 });

    // Duplicate measurement preserves object reference
    expect(recordLoadedImageSize(s1, keyA, 1200, 1800)).toBe(s1);

    // Invalid inputs do not overwrite valid state
    expect(recordLoadedImageSize(s1, "", 1200, 1800)).toBe(s1);
    expect(recordLoadedImageSize(s1, keyB, 0, 1800)).toBe(s1);
    expect(recordLoadedImageSize(s1, keyB, 1400, 0)).toBe(s1);

    // Switch A -> B -> A
    const s2 = recordLoadedImageSize(s1, keyB, 1400, 2000);
    expect(resolveActiveNaturalSize(s2, keyB)).toEqual({ w: 1400, h: 2000 });
    expect(resolveActiveNaturalSize(s2, keyA)).toEqual(EMPTY_IMAGE_SIZE);

    const s3 = recordLoadedImageSize(s2, keyA, 1200, 1800);
    expect(resolveActiveNaturalSize(s3, keyA)).toEqual({ w: 1200, h: 1800 });
  });

  it("computeFitZoom handles invalid sizes, padding, and clamps between 0.1 and 2.0", () => {
    expect(computeFitZoom({ w: 0, h: 1000 }, { w: 700, h: 654 })).toBeNull();
    expect(computeFitZoom({ w: 1000, h: 0 }, { w: 700, h: 654 })).toBeNull();
    expect(computeFitZoom({ w: 1000, h: 1000 }, { w: 0, h: 654 })).toBeNull();
    expect(computeFitZoom({ w: 1000, h: 1000 }, { w: 700, h: 0 })).toBeNull();

    // Portrait: vw=676, vh=630 -> 630/1800 = 0.35
    expect(computeFitZoom({ w: 1200, h: 1800 }, { w: 700, h: 654 })).toBeCloseTo(
      0.35,
      6
    );
    // Landscape: vw=676, vh=630 -> 676/2000 = 0.338
    expect(computeFitZoom({ w: 2000, h: 1000 }, { w: 700, h: 654 })).toBeCloseTo(
      0.338,
      6
    );
    // Tiny image clamped to max 2.0
    expect(computeFitZoom({ w: 100, h: 100 }, { w: 700, h: 654 })).toBe(2.0);
    // Huge image clamped to min 0.1
    expect(computeFitZoom({ w: 20000, h: 20000 }, { w: 700, h: 654 })).toBe(0.1);
  });
});
