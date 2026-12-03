"""Image sorting, encoding, downscaling, and region crop coordinate mapping helpers."""

from __future__ import annotations

import io
from pathlib import Path
import re

from PIL import Image, ImageOps

EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".heic"}
OCR_TARGET_SIZE = 900


def natural_sort_key(path):
    """Return a natural-sort key splitting numeric runs for filename ordering."""
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", path.name)]


def get_mime_type(path):
    """Return MIME type string for a supported image file path."""
    ext = path.suffix.lower()
    mimes = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
        ".heic": "image/heic",
        ".heif": "image/heic",
    }
    return mimes.get(ext, "application/octet-stream")


def prepare_image_bytes(image_path, target_size=OCR_TARGET_SIZE):
    """Load an image, resize shortest side to target_size if larger, and return (bytes, mime)."""
    with Image.open(image_path) as img:
        img = ImageOps.exif_transpose(img)
        w, h = img.size

        if min(w, h) <= target_size:
            with open(image_path, "rb") as f:
                return f.read(), get_mime_type(image_path)

        scale = target_size / float(min(w, h))
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[3])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92, subsampling=0, optimize=True)
        return buf.getvalue(), "image/jpeg"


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
