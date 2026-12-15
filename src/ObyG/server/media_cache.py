"""LRU preview and thumbnail byte cache service for ServerAppState."""

from __future__ import annotations

from collections import OrderedDict
import copy
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image, ImageOps

from ObyG.infra.image_utils import render_boxes_overlay

if TYPE_CHECKING:
    from ObyG.server.state import ServerAppState

PREVIEW_CACHE_MAX = 5
THUMB_CACHE_MAX = 250
THUMB_SIZE = (140, 198)


class MediaCacheService:
    """Serves full-size previews and box-annotated thumbnails with bounded LRU caches."""

    def __init__(self, state: ServerAppState) -> None:
        self._state = state
        self.preview_cache: OrderedDict[Path, bytes] = OrderedDict()
        self.thumb_cache: OrderedDict[tuple[Path, int, bool, tuple], bytes] = OrderedDict()

    def clear(self) -> None:
        self.preview_cache.clear()
        self.thumb_cache.clear()

    def get_image_bytes(self, index: int) -> tuple[bytes, str]:
        s = self._state
        with s._lock:
            if not (0 <= index < len(s.image_files)):
                raise IndexError("Page index out of range")
            path = s.image_files[index]
            hit = self.preview_cache.get(path)
            if hit is not None:
                self.preview_cache.move_to_end(path)
                return hit, "image/jpeg"

        with Image.open(path) as raw:
            img = ImageOps.exif_transpose(raw).convert("RGB")
            buf = BytesIO()
            img.save(buf, format="JPEG", quality=92)
            data = buf.getvalue()

        with s._lock:
            self.preview_cache[path] = data
            self.preview_cache.move_to_end(path)
            while len(self.preview_cache) > PREVIEW_CACHE_MAX:
                self.preview_cache.popitem(last=False)
        return data, "image/jpeg"

    def get_thumbnail_bytes(self, index: int, show_overlay: bool = False) -> tuple[bytes, str]:
        s = self._state
        with s._lock:
            if not (0 <= index < len(s.image_files)):
                raise IndexError("Page index out of range")
            path = s.image_files[index]
            raw_items = s.ocr_results.get(index) if show_overlay else None
            try:
                mtime_ns = path.stat().st_mtime_ns
            except OSError:
                mtime_ns = 0
            sig = tuple(
                (it.get("id", i + 1), tuple(it["box_2d"]))
                for i, it in enumerate(raw_items or [])
                if isinstance(it, dict) and it.get("box_2d") is not None
            )
            key = (path, mtime_ns, bool(show_overlay), sig)
            hit = self.thumb_cache.get(key)
            if hit is not None:
                self.thumb_cache.move_to_end(key)
                return hit, "image/jpeg"
            items = copy.deepcopy(raw_items) if raw_items else None

        with Image.open(path) as raw:
            raw.draft("RGB", (THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2))
            thumb = ImageOps.exif_transpose(raw).convert("RGB")
        thumb.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
        if show_overlay and items:
            thumb = render_boxes_overlay(thumb, items)
        buf = BytesIO()
        thumb.save(buf, format="JPEG", quality=85)
        data = buf.getvalue()

        with s._lock:
            self.thumb_cache[key] = data
            self.thumb_cache.move_to_end(key)
            while len(self.thumb_cache) > THUMB_CACHE_MAX:
                self.thumb_cache.popitem(last=False)
        return data, "image/jpeg"
