export interface ImageSize {
  w: number;
  h: number;
}

export interface LoadedImageSize extends ImageSize {
  key: string;
}

export const EMPTY_IMAGE_SIZE: ImageSize = { w: 0, h: 0 };
export const EMPTY_LOADED_IMAGE: LoadedImageSize = { key: "", w: 0, h: 0 };

export function buildImageCacheKey(
  mediaRevision: number,
  currentIndex: number,
  filePath: string
): string {
  return `${mediaRevision}:${currentIndex}:${filePath}`;
}

export function resolveActiveNaturalSize(
  loaded: LoadedImageSize,
  activeKey: string
): ImageSize {
  return loaded.key === activeKey && loaded.w > 0 && loaded.h > 0
    ? { w: loaded.w, h: loaded.h }
    : EMPTY_IMAGE_SIZE;
}

export function recordLoadedImageSize(
  prev: LoadedImageSize,
  key: string,
  w: number,
  h: number
): LoadedImageSize {
  if (!key || w <= 0 || h <= 0) {
    return prev;
  }
  if (prev.key === key && prev.w === w && prev.h === h) {
    return prev;
  }
  return { key, w, h };
}

export function computeFitZoom(
  natural: ImageSize,
  viewport: ImageSize
): number | null {
  if (natural.w <= 0 || natural.h <= 0 || viewport.w <= 0 || viewport.h <= 0) {
    return null;
  }
  const vw = Math.max(100, viewport.w - 24);
  const vh = Math.max(100, viewport.h - 24);
  return Math.max(0.1, Math.min(vw / natural.w, vh / natural.h, 2.0));
}
