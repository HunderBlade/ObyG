"""Image sorting, encoding, downscaling, and region crop coordinate mapping helpers."""

from __future__ import annotations

import io
import os
from pathlib import Path
import re
import threading
from typing import Any, Iterable, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ObyG.workspace.config import normalize_box_2d

EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif"}
OCR_TARGET_SIZE = 900


def build_image_filedialog_pattern() -> str:
    """Return semicolon-separated glob pattern derived directly from EXTENSIONS."""
    return ";".join(f"*{ext}" for ext in sorted(EXTENSIONS))


def _natural_tokens(text: str) -> list[int | str]:
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", text)]


def common_image_root(image_files: Sequence[Path]) -> Path:
    """Return the deepest shared directory across image_files, falling back to first parent."""
    if not image_files:
        return Path(".")
    parents = [Path(p).parent for p in image_files]
    if len(parents) == 1:
        return parents[0]
    try:
        return Path(os.path.commonpath([str(p) for p in parents]))
    except ValueError:
        return parents[0]


def natural_path_sort_key(path: Path, root: Path | None = None) -> list[list[int | str]]:
    """Return a per-segment natural-sort key relative to root for nested folder ordering."""
    p = Path(path)
    if root is not None:
        try:
            parts = p.relative_to(root).parts
            if parts:
                return [_natural_tokens(part) for part in parts]
        except ValueError:
            pass
    return [_natural_tokens(p.name)]


def build_page_checkpoint_keys(image_files: Sequence[Path]) -> list[str]:
    """Use basename for flat single-folder chapters and POSIX relative paths for nested folders."""
    if not image_files:
        return []
    paths = [Path(p) for p in image_files]
    if len({p.parent for p in paths}) <= 1:
        return [p.name for p in paths]
    root = common_image_root(paths)
    keys: list[str] = []
    for p in paths:
        try:
            keys.append(p.relative_to(root).as_posix())
        except ValueError:
            keys.append(p.name)
    return keys


def collect_image_files(paths: Iterable[str | Path]) -> list[Path]:
    """Collect supported images from files/folders in a single case-insensitive pass, naturally sorted."""
    path_list = list(paths)
    collected: list[Path] = []
    seen: set[Path] = set()
    dir_roots: list[Path] = []
    for raw_path in path_list:
        path = Path(raw_path)
        if path.is_dir():
            dir_roots.append(path)
            for candidate in path.rglob("*"):
                if candidate.is_file() and candidate.suffix.lower() in EXTENSIONS and candidate not in seen:
                    seen.add(candidate)
                    collected.append(candidate)
        elif path.is_file() and path.suffix.lower() in EXTENSIONS and path not in seen:
            seen.add(path)
            collected.append(path)
    if not collected:
        return []
    if len(dir_roots) == 1 and len(path_list) == 1:
        sort_root = dir_roots[0]
    else:
        sort_root = common_image_root(collected)
    return sorted(collected, key=lambda p: natural_path_sort_key(p, sort_root))


def get_mime_type(path):
    """Return MIME type string for a supported image file path."""
    ext = Path(path).suffix.lower()
    mimes = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
    }
    return mimes.get(ext, "application/octet-stream")


def _open_rgb_with_orientation(image_path: Path | str) -> tuple[Image.Image, int]:
    """Open an image, apply EXIF rotation, composite transparency onto white, and return (RGB Image, orientation)."""
    with Image.open(image_path) as raw:
        try:
            orientation = int(raw.getexif().get(274, 1) or 1)
        except Exception:
            orientation = 1
        img = ImageOps.exif_transpose(raw)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            img = Image.alpha_composite(bg, rgba)
        return img.convert("RGB"), orientation


def load_rgb_image(image_path: Path | str) -> Image.Image:
    """Open an image, apply EXIF orientation, and composite any transparency onto a white RGB background."""
    rgb_img, _ = _open_rgb_with_orientation(image_path)
    return rgb_img


def _encode_clean_image_bytes(
    rgb_img: Image.Image,
    image_path: Path | str,
    orientation: int,
    target_size: int = OCR_TARGET_SIZE,
) -> tuple[bytes, str]:
    """Return raw disk bytes only for unrotated small images; otherwise downscale and JPEG-encode."""
    w, h = rgb_img.size
    if min(w, h) <= target_size and orientation == 1:
        with open(image_path, "rb") as f:
            return f.read(), get_mime_type(image_path)

    img = rgb_img
    if min(w, h) > target_size:
        scale = target_size / float(min(w, h))
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        img = rgb_img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92, subsampling=0, optimize=True)
    return buf.getvalue(), "image/jpeg"


def prepare_image_bytes(image_path, target_size=OCR_TARGET_SIZE):
    """Load an image, resize shortest side to target_size if larger, and return (bytes, mime)."""
    rgb_img, orientation = _open_rgb_with_orientation(image_path)
    return _encode_clean_image_bytes(rgb_img, image_path, orientation, target_size=target_size)


def map_canvas_rect_to_image_box(
    canvas_rect: tuple[float, float, float, float],
    img_offset: tuple[float, float],
    displayed_size: tuple[int, int],
    orig_size: tuple[int, int],
) -> tuple[int, int, int, int] | None:
    """Map canvas rectangle to clamped full-resolution pixel box (or None if < 4px)."""
    disp_w, disp_h = displayed_size
    orig_w, orig_h = orig_size
    if disp_w <= 0 or disp_h <= 0 or orig_w <= 0 or orig_h <= 0:
        return None

    x1, y1, x2, y2 = canvas_rect
    left = min(float(x1), float(x2)) - float(img_offset[0])
    right = max(float(x1), float(x2)) - float(img_offset[0])
    top = min(float(y1), float(y2)) - float(img_offset[1])
    bottom = max(float(y1), float(y2)) - float(img_offset[1])

    left = max(0.0, min(left, float(disp_w)))
    right = max(0.0, min(right, float(disp_w)))
    top = max(0.0, min(top, float(disp_h)))
    bottom = max(0.0, min(bottom, float(disp_h)))

    scale_x = float(orig_w) / float(disp_w)
    scale_y = float(orig_h) / float(disp_h)
    img_left = max(0, min(orig_w, int(round(left * scale_x))))
    img_right = max(0, min(orig_w, int(round(right * scale_x))))
    img_top = max(0, min(orig_h, int(round(top * scale_y))))
    img_bottom = max(0, min(orig_h, int(round(bottom * scale_y))))

    if (img_right - img_left) < 4 or (img_bottom - img_top) < 4:
        return None
    return (img_left, img_top, img_right, img_bottom)


def prepare_cropped_image_bytes(
    image_path: Path,
    crop_box: tuple[int, int, int, int],
) -> tuple[bytes, str]:
    """Crop image at full original resolution without downscaling and encode as PNG bytes."""
    with Image.open(image_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img)
        orig_w, orig_h = img.size
        left = max(0, min(int(crop_box[0]), orig_w))
        top = max(0, min(int(crop_box[1]), orig_h))
        right = max(0, min(int(crop_box[2]), orig_w))
        bottom = max(0, min(int(crop_box[3]), orig_h))
        if right <= left or bottom <= top:
            raise ValueError(f"Invalid crop box {crop_box} for image size {(orig_w, orig_h)}")
        cropped = img.crop((left, top, right, bottom))
        if cropped.mode not in ("RGB", "RGBA", "L"):
            cropped = cropped.convert("RGB")
        buf = io.BytesIO()
        cropped.save(buf, format="PNG")
        return buf.getvalue(), "image/png"


def enlarge_small_crop(data: bytes, target_side: int = 768, max_scale: float = 3.0) -> bytes:
    """Upscale a small user-drawn crop so tiny kana and furigana get more of the model's attention."""
    with Image.open(io.BytesIO(data)) as img:
        short = min(img.size)
        if short >= target_side or short <= 0:
            return data
        scale = min(max_scale, target_side / short)
        resized = img.resize((round(img.width * scale), round(img.height * scale)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        resized.save(buf, format="PNG")
        return buf.getvalue()


def normalize_crop_box_to_box_2d(
    crop_box: tuple[int, int, int, int],
    orig_size: tuple[int, int],
) -> list[int] | None:
    """Convert original-resolution pixel (left, top, right, bottom) to normalized 0..1000 box_2d."""
    orig_w, orig_h = int(orig_size[0]), int(orig_size[1])
    if orig_w <= 0 or orig_h <= 0:
        return None
    left, top, right, bottom = (
        min(int(crop_box[0]), int(crop_box[2])),
        min(int(crop_box[1]), int(crop_box[3])),
        max(int(crop_box[0]), int(crop_box[2])),
        max(int(crop_box[1]), int(crop_box[3])),
    )
    if right <= left or bottom <= top:
        return None

    ymin = max(0, min(1000, int(round(top / float(orig_h) * 1000.0))))
    xmin = max(0, min(1000, int(round(left / float(orig_w) * 1000.0))))
    ymax = max(0, min(1000, int(round(bottom / float(orig_h) * 1000.0))))
    xmax = max(0, min(1000, int(round(right / float(orig_w) * 1000.0))))

    if ymax <= ymin:
        if ymin < 1000:
            ymax = ymin + 1
        else:
            ymin = 999
    if xmax <= xmin:
        if xmin < 1000:
            xmax = xmin + 1
        else:
            xmin = 999
    return [ymin, xmin, ymax, xmax]


def box_2d_to_display_rect(
    box_2d: Any,
    displayed_size: tuple[int, int],
    offset: tuple[float, float] = (0.0, 0.0),
) -> tuple[float, float, float, float] | None:
    """Map normalized 0..1000 box_2d to displayed (x1, y1, x2, y2) coordinates."""
    norm = normalize_box_2d(box_2d)
    disp_w, disp_h = int(displayed_size[0]), int(displayed_size[1])
    if norm is None or disp_w <= 0 or disp_h <= 0:
        return None
    ymin, xmin, ymax, xmax = norm
    ox, oy = float(offset[0]), float(offset[1])
    x1 = ox + (xmin / 1000.0) * disp_w
    y1 = oy + (ymin / 1000.0) * disp_h
    x2 = ox + (xmax / 1000.0) * disp_w
    y2 = oy + (ymax / 1000.0) * disp_h
    return (x1, y1, x2, y2)


def hit_test_box_2d(
    items: list[dict[str, Any]],
    point_xy: tuple[float, float],
    displayed_size: tuple[int, int],
    offset: tuple[float, float] = (0.0, 0.0),
) -> int:
    """Return 0-based index of smallest-area box_2d containing point_xy, or -1."""
    px, py = float(point_xy[0]), float(point_xy[1])
    best_idx = -1
    best_area: float | None = None
    for idx, item in enumerate(items):
        rect = box_2d_to_display_rect(item.get("box_2d"), displayed_size, offset)
        if rect is None:
            continue
        x1, y1, x2, y2 = rect
        if x1 <= px <= x2 and y1 <= py <= y2:
            area = max(0.0, x2 - x1) * max(0.0, y2 - y1)
            if best_area is None or area < best_area:
                best_area = area
                best_idx = idx
    return best_idx


_OVERLAY_FONT_TLS = threading.local()


def _load_overlay_font(size: int = 13) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    cache: dict[int, Any] | None = getattr(_OVERLAY_FONT_TLS, "fonts", None)
    if cache is None:
        cache = {}
        _OVERLAY_FONT_TLS.fonts = cache
    cached = cache.get(size)
    if cached is not None:
        return cached
    font: Any = None
    for font_name in ("segoeuib.ttf", "arialbd.ttf", "segoeui.ttf", "arial.ttf"):
        try:
            font = ImageFont.truetype(font_name, size)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()
    cache[size] = font
    return font


def render_boxes_overlay(
    base_image: Image.Image,
    items: list[dict[str, Any]],
    selected_index: int = -1,
    displayed_size: tuple[int, int] | None = None,
    offset: tuple[float, float] = (0.0, 0.0),
) -> Image.Image:
    """Composite semi-transparent green/blue box_2d overlays with outer white-stroked No. labels.
    When base_image is only a window onto a larger page, give the page's displayed size and the window's
    negated origin as offset."""
    width, height = base_image.size
    if width <= 0 or height <= 0 or not items:
        return base_image.copy() if base_image.mode == "RGB" else base_image.convert("RGB")
    base_rgba = base_image.convert("RGBA")

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    font = _load_overlay_font(13)

    normal_fill = (46, 204, 113, 45)
    normal_outline = (46, 170, 90, 220)
    normal_label_color = (46, 170, 90, 245)
    selected_fill = (33, 150, 243, 68)
    selected_outline = (33, 150, 243, 240)
    selected_label_color = (33, 150, 243, 255)
    stroke_fill = (255, 255, 255, 245)
    stroke_width = 2

    draw_order = [i for i in range(len(items)) if i != selected_index]
    if 0 <= selected_index < len(items):
        draw_order.append(selected_index)

    for idx in draw_order:
        item = items[idx]
        rect = box_2d_to_display_rect(item.get("box_2d"), displayed_size or (width, height), offset)
        if rect is None:
            continue
        x1, y1, x2, y2 = rect
        if x2 <= 0 or y2 <= 0 or x1 >= width or y1 >= height:
            continue  # outside the window
        ix1 = max(0, min(width - 1, int(round(x1))))
        iy1 = max(0, min(height - 1, int(round(y1))))
        ix2 = max(ix1 + 1, min(width - 1, int(round(x2))))
        iy2 = max(iy1 + 1, min(height - 1, int(round(y2))))

        is_selected = idx == selected_index
        fill_color = selected_fill if is_selected else normal_fill
        border_color = selected_outline if is_selected else normal_outline
        draw.rectangle([ix1, iy1, ix2, iy2], fill=fill_color, outline=border_color, width=2)

        label = str(item.get("id", idx + 1))
        text_bbox = draw.textbbox((0, 0), label, font=font, stroke_width=stroke_width)
        tw = max(1, text_bbox[2] - text_bbox[0])
        th = max(1, text_bbox[3] - text_bbox[1])

        tx = max(0, min(ix1, max(0, width - tw)))
        ty = max(0, min(iy1 - th + 1, max(0, height - th)))
        label_color = selected_label_color if is_selected else normal_label_color
        draw.text(
            (tx - text_bbox[0], ty - text_bbox[1]),
            label,
            fill=label_color,
            font=font,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
        )

    return Image.alpha_composite(base_rgba, overlay).convert("RGB")
