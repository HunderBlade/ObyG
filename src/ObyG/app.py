import os
import re
import json
import time
import io
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
from PIL import Image, ImageTk, ImageOps
from tkinterdnd2 import TkinterDnD, DND_FILES

from google import genai
from google.genai import types

from ObyG.engine import (
    API_MODE_OPTIONS,
    API_PROVIDER_AI_STUDIO,
    API_PROVIDER_VERTEX_EXPRESS,
    AppConfig,
    CHECKPOINT_FILENAME,
    DEFAULT_API_MODE,
    DEFAULT_FALLBACK_MODELS,
    DEFAULT_MAX_RETRY_DELAY_SEC,
    DEFAULT_MODEL,
    DEFAULT_PROMPT_MODE,
    DEFAULT_REQUEST_DELAY_SEC,
    DEFAULT_THINKING,
    DEFAULT_THREADS,
    DRAG_THRESHOLD_PX,
    EDIT_TYPING_DEBOUNCE_MS,
    EditPageHistory,
    EditSnapshot,
    FatalOcrError,
    MAX_LOG_LINES,
    MAX_RECOMMENDED_BATCH_SIZE,
    MOVE_DOWN_ICON,
    MOVE_UP_ICON,
    ModelOption,
    OcrBatchRunner,
    PROMPT_MODE_LABELS,
    PROMPT_MODE_MANGA_VI,
    PageResult,
    ProgressSnapshot,
    REDO_ICON,
    RuntimeBatchConfig,
    THINKING_OPTIONS,
    THINKING_UNSUPPORTED_LABEL,
    THREAD_OPTIONS,
    UNDO_ICON,
    _sanitize_error_message,
    append_edit_items,
    build_checkpoint_path,
    build_default_export_path,
    build_thinking_config_kwargs,
    clear_checkpoint,
    compute_drop_slot_from_y,
    compute_next_selected_row,
    create_genai_client,
    fetch_available_models,
    format_chapter_export_text,
    format_duration,
    format_page_export_lines,
    format_progress_status,
    get_default_selected_row,
    is_fatal_api_error,
    load_checkpoint,
    load_config,
    map_canvas_rect_to_image_box,
    map_drop_slot_to_target_index,
    merge_edit_items,
    move_edit_item,
    next_edit_item_id,
    normalize_api_mode,
    normalize_num_threads,
    normalize_pasted_single_line,
    normalize_prompt_mode,
    prepare_cropped_image_bytes,
    renumber_edit_items,
    reorder_edit_item,
    save_config,
    split_edit_item_at_cursor,
)

# ================================
# CẤU HÌNH & PROMPT
# ================================
REQUEST_DELAY = DEFAULT_REQUEST_DELAY_SEC
MAX_RETRY_DELAY = DEFAULT_MAX_RETRY_DELAY_SEC
BASE_DIR = Path(os.getcwd()) / "ObyG_Data"
CONFIG_FILE = BASE_DIR / "config.json"
CHECKPOINTS_DIR = BASE_DIR / "checkpoints"
EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".heic"}
OCR_TARGET_SIZE = 900

PROMPT = r"""
Task: Extract 100% of readable story text from this manga page in strict Japanese manga reading order.

READING ORDER:
1. Identify panels first: read panels Right-to-Left, Top-to-Bottom. Finish all text inside a panel before moving to the next.
2. Within each panel, follow visual reading flow: Right-to-Left columns/streams, Top-to-Bottom within each stream. Do not sort naively by Y-coordinate alone.

TEXT BLOCKS & SPLITTING:
1. Output 1 independent text block = 1 array item. Remove all internal line breaks within the same block (join wrapped lines into one line).
2. Joined/connected bubbles: if two bubbles touch, share a border, or form a peanut/compound shape with two distinct text clusters, split them into TWO separate items in reading order.
3. Never merge separate blocks; never split a single continuous bubble into multiple items.

WHAT TO EXTRACT:
- Dialogue, thoughts, narration boxes, captions, small handwritten/margin story notes, and readable in-world signs.
- Preserve exact characters (Hiragana, Katakana, Kanji, Latin, digits, punctuation like ..., ?, !, dashes, quotes, symbols). Do not fix typos, translate, or add extra spaces.
- For ALL CAPS English text only: convert to natural sentence case (capitalize sentence starts, "I", proper nouns, and acronyms).

WHAT TO EXCLUDE:
- Furigana (small phonetic ruby text beside Kanji) — extract only the main text.
- SFX / onomatopoeia sound effects drawn as artwork.
- Page numbers, watermarks, scanlation credits, and magazine margin headers/footers.

OUTPUT FORMAT:
Return ONLY a JSON array of strings in reading order (e.g. ["line 1", "line 2"]). If the page has no readable story text, return []. No explanations, labels, or numbering.
"""

REGION_OCR_PROMPT = r"""
Task: This image is a user-cropped region from a manga page. Extract 100% of readable text visible inside this crop, including small, handwritten, or stylized text.

RULES:
1. 1 independent text block = 1 array item; remove internal line breaks within the same block. Follow Japanese manga reading order (Right-to-Left, Top-to-Bottom) if multiple blocks appear.
2. Preserve exact characters and punctuation; do not translate, explain, or correct spelling.
3. Ignore furigana (small phonetic ruby text beside Kanji) — keep only the main text.
4. For ALL CAPS English text only: convert to natural sentence case (keep "I", proper nouns, and acronyms).

OUTPUT FORMAT:
Return ONLY a JSON array of strings (e.g. ["text"]). Return [] if no readable text exists.
"""

PROMPT_VI = r"""
Task: Extract 100% of readable Vietnamese story text from this manga page in strict Japanese manga reading order.

READING ORDER:
1. Identify panels first: read panels Right-to-Left, Top-to-Bottom. Finish all text inside a panel before moving to the next.
2. Within each panel, follow visual reading flow: Right-to-Left columns/streams, Top-to-Bottom within each stream. Do not sort naively by Y-coordinate alone.

TEXT BLOCKS & SPLITTING:
1. Output 1 independent text block = 1 array item. Remove all internal line breaks within the same block (join wrapped lines into one line).
2. Joined/connected bubbles: if two bubbles touch, share a border, or form a peanut/compound shape with two distinct text clusters, split them into TWO separate items in reading order.
3. Never merge separate blocks; never split a single continuous bubble into multiple items.

VIETNAMESE TEXT & FORMATTING RULES:
- Preserve exact Vietnamese diacritics and tone marks (ă, â, đ, ê, ô, ơ, ư and sắc/huyền/hỏi/ngã/nặng), digits, and punctuation (..., ?, !, dashes, quotes, symbols). Do not fix typos, rephrase, or add extra spaces.
- For ALL CAPS Vietnamese text: convert to natural Vietnamese sentence case (capitalize the first letter of each sentence, proper names/places, and acronyms; e.g. "KHÔNG THỂ NÀO!" -> "Không thể nào!").
- Extract dialogue, thoughts, narration boxes, captions, handwritten notes, and readable in-world signs.

WHAT TO EXCLUDE:
- Vietnamese SFX / sound effects drawn as artwork (e.g. "BÙM", "XOẸT", "RẦM", "CẠCH").
- Page numbers, watermarks, scanlation group credits/recruitment notices, and margin headers/footers.

OUTPUT FORMAT:
Return ONLY a JSON array of strings in reading order (e.g. ["xin chào", "tạm biệt"]). If the page has no readable story text, return []. No explanations, labels, or numbering.
"""

REGION_OCR_PROMPT_VI = r"""
Task: This image is a user-cropped region from a Vietnamese manga page. Extract 100% of readable Vietnamese text visible inside this crop, including small, handwritten, or stylized text.

RULES:
1. 1 independent text block = 1 array item; remove internal line breaks within the same block. Follow Japanese manga reading order (Right-to-Left, Top-to-Bottom) if multiple blocks appear.
2. Preserve exact Vietnamese diacritics, tone marks, and punctuation; do not rephrase or correct spelling.
3. For ALL CAPS Vietnamese text: convert to natural Vietnamese sentence case (capitalize sentence starts, proper nouns, and acronyms).

OUTPUT FORMAT:
Return ONLY a JSON array of strings (e.g. ["văn bản"]). Return [] if no readable text exists.
"""


def get_ocr_prompt(prompt_mode: str, is_region: bool = False) -> str:
    mode = normalize_prompt_mode(prompt_mode)
    if mode == PROMPT_MODE_MANGA_VI:
        return REGION_OCR_PROMPT_VI if is_region else PROMPT_VI
    return REGION_OCR_PROMPT if is_region else PROMPT

SAFETY_SETTINGS = [
    types.SafetySetting(category="HARM_CATEGORY_HATE_SPEECH", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_HARASSMENT", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_SEXUALLY_EXPLICIT", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_DANGEROUS_CONTENT", threshold="BLOCK_NONE"),
]

def natural_sort_key(path):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", path.name)]

def get_mime_type(path):
    ext = path.suffix.lower()
    mimes = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".bmp": "image/bmp", ".tiff": "image/tiff",
        ".tif": "image/tiff", ".heic": "image/heic", ".heif": "image/heic"
    }
    return mimes.get(ext, "application/octet-stream")

def prepare_image_bytes(image_path, target_size=OCR_TARGET_SIZE):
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

def format_duration(seconds):
    mins = int(seconds // 60)
    secs = int(seconds % 60)
    return f"{mins:02d}m{secs:02d}s"

def extract_all_texts(data):
    results = []
    if isinstance(data, str):
        text = data.replace("\r", "").replace("\n", "").strip()
        if text and re.sub(r"(NUL|\s)+", "", text, flags=re.I) != "":
            results.append(text)
    elif isinstance(data, list):
        for item in data:
            results.extend(extract_all_texts(item))
    elif isinstance(data, dict):
        for k, v in data.items():
            if str(k).lower() not in ["panel", "panel_number", "id", "index"]:
                results.extend(extract_all_texts(v))
    return results


def parse_ocr_response_texts(raw_text: str) -> list[str]:
    """Parse Gemini OCR JSON response (with fenced-JSON fallback) into clean text lines."""
    cleaned = (raw_text or "").strip().replace("\x00", "")
    if not cleaned:
        return []
    try:
        data = json.loads(cleaned)
    except Exception:
        clean_json = re.sub(r"^```json\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
        data = json.loads(clean_json)
    return [line.strip() for line in extract_all_texts(data) if line.strip()]

# ================================
# BẢNG MÀU & STYLE
# ================================
BG_MAIN = "#120e15"        
BG_PANEL = "#1b151f"       
BG_INPUT = "#0c090e"       
BORDER = "#35263b"         
TEXT_MAIN = "#e0d1df"      
TEXT_MUTED = "#8f7d8f"     
BTN_IDLE = "#2f1d33"       
BTN_HOVER = "#4c2b52"      
BTN_PRIMARY = "#821b44"    
BTN_PR_HOVER = "#a62357"   
CORNER = 2                 

FONT_JP = ("Yu Gothic UI", 14)

ctk.set_appearance_mode("Dark")

# ================================
# LỚP GIAO DIỆN CHÍNH
# ================================
class DnDCTk(ctk.CTk, TkinterDnD.DnDWrapper):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.TkdndVersion = TkinterDnD._require(self)
        self.configure(fg_color=BG_MAIN)

class ObyGApp(DnDCTk):
    def __init__(self):
        super().__init__()
        self.title("ObyG")
        self.geometry("1250x800")
        
        self.image_files = []
        self.output_file = None
        self.current_img_index = 0
        self.is_running = False
        self.batch_start_time = 0
        
        # Biến quản lý Tạm dừng/Tiếp tục & đa luồng
        self.batch_runner: OcrBatchRunner | None = None
        self.is_paused = False
        
        self.is_edit_mode = False 
        self.ocr_results = {} 
        self.original_ocr_results = {} 
        
        self.zoom_percent = 50
        self.manual_zoom = False 
        self.current_tk_img = None 
        
        self.edit_rows = []
        self.selected_row_index = -1
        self.edit_histories: dict[int, EditPageHistory] = {}
        self._typing_debounce_id: str | None = None
        self._restoring_snapshot: bool = False
        self._drag_state: dict | None = None
        self._drag_indicator = None
        self.reocr_model_override: str | None = None
        self.reocr_thinking_override: str | None = None
        self.is_reocr_running: bool = False
        self.is_crop_mode: bool = False
        self.crop_rect_id: int | None = None
        self.crop_start_xy: tuple[float, float] | None = None
        self.pending_crop_canvas_rect: tuple[float, float, float, float] | None = None
        self.preview_meta: dict = {}
        self.saved_output_path: Path | None = None
        self.active_checkpoint_file: Path | None = None
        self.model_options: dict[str, ModelOption] = {m.name: m for m in DEFAULT_FALLBACK_MODELS}
        self.is_loading_models = False

        self.grid_columnconfigure(0, weight=45, minsize=500) 
        self.grid_columnconfigure(1, weight=55, minsize=550) 
        self.grid_rowconfigure(0, weight=1)

        self.drop_target_register(DND_FILES)
        self.dnd_bind('<<Drop>>', self.handle_drop)

        self.setup_left_panel()
        self.setup_right_panel()
        self._setup_edit_shortcuts()
        self.load_settings()

    def get_elapsed_time(self):
        if self.batch_start_time > 0:
            return format_duration(time.time() - self.batch_start_time)
        return "00m00s"

    # ---------------------------------------------------------
    # PANEL BÊN TRÁI: DỮ LIỆU & XEM TRƯỚC ẢNH
    # ---------------------------------------------------------
    def setup_left_panel(self):
        self.panel_left = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=CORNER, border_width=1, border_color=BORDER)
        self.panel_left.grid(row=0, column=0, padx=(15, 10), pady=15, sticky="nsew")

        self.frame_top_loader = ctk.CTkFrame(self.panel_left, fg_color="transparent")
        self.frame_top_loader.pack(fill="x", padx=15, pady=(12, 0))

        self.frame_file_btns = ctk.CTkFrame(self.frame_top_loader, fg_color="transparent")
        self.frame_file_btns.pack(fill="x", pady=(0, 5))

        self.btn_select_folder = ctk.CTkButton(self.frame_file_btns, text="Chọn Thư Mục", height=32, corner_radius=CORNER,
                                               fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER, text_color=TEXT_MAIN, font=("Segoe UI", 12), command=self.select_folder)
        self.btn_select_folder.pack(side="left", expand=True, fill="x", padx=(0, 5))

        self.btn_select_images = ctk.CTkButton(self.frame_file_btns, text="Chọn File Ảnh", height=32, corner_radius=CORNER,
                                               fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER, text_color=TEXT_MAIN, font=("Segoe UI", 12), command=self.select_images)
        self.btn_select_images.pack(side="right", expand=True, fill="x", padx=(5, 0))

        self.lbl_drag_drop = ctk.CTkLabel(self.frame_top_loader, text="Hoặc kéo thả trực tiếp vào giao diện", text_color=TEXT_MUTED, font=("Segoe UI", 11, "italic"))
        self.lbl_drag_drop.pack(pady=(0, 5))

        self.frame_controls = ctk.CTkFrame(self.panel_left, fg_color="transparent")
        self.frame_controls.pack(pady=(6, 6))

        self.btn_zoom_out = ctk.CTkButton(self.frame_controls, text="−", width=28, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 12), command=self.zoom_out)
        self.btn_zoom_out.pack(side="left", padx=(0, 4))
        
        self.lbl_zoom = ctk.CTkLabel(self.frame_controls, text=f"{self.zoom_percent}%", font=("Segoe UI", 11, "bold"), text_color=TEXT_MAIN, width=40)
        self.lbl_zoom.pack(side="left")
        
        self.btn_zoom_in = ctk.CTkButton(self.frame_controls, text="+", width=28, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 12), command=self.zoom_in)
        self.btn_zoom_in.pack(side="left", padx=(4, 15))

        self.btn_prev = ctk.CTkButton(self.frame_controls, text="<", width=28, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 12), command=self.prev_image, state="disabled")
        self.btn_prev.pack(side="left", padx=(0, 4))

        self.lbl_page = ctk.CTkLabel(self.frame_controls, text="0 / 0", font=("Segoe UI", 11, "bold"), text_color=TEXT_MAIN, width=50)
        self.lbl_page.pack(side="left")

        self.btn_next = ctk.CTkButton(self.frame_controls, text=">", width=28, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 12), command=self.next_image, state="disabled")
        self.btn_next.pack(side="left", padx=(4, 10))

        self.btn_crop_ocr = ctk.CTkButton(self.frame_controls, text="✂", width=30, height=24, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 12), command=self.toggle_crop_mode, state="disabled")
        self.btn_crop_ocr.pack(side="left", padx=(0, 0))

        self.canvas_frame = ctk.CTkFrame(self.panel_left, fg_color=BG_INPUT, corner_radius=CORNER, border_width=1, border_color=BORDER)
        self.canvas_frame.pack(expand=True, fill="both", padx=15, pady=(0, 15))
        self.canvas_frame.grid_rowconfigure(0, weight=1)
        self.canvas_frame.grid_columnconfigure(0, weight=1)
        
        self.img_canvas = tk.Canvas(self.canvas_frame, bg=BG_INPUT, highlightthickness=0)
        self.img_canvas.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)
        
        self.vbar = ctk.CTkScrollbar(self.canvas_frame, orientation="vertical", command=self.img_canvas.yview, fg_color="transparent", button_color=BORDER, button_hover_color=BTN_HOVER)
        self.vbar.grid(row=0, column=1, sticky="ns", padx=(0,2), pady=2)
        self.hbar = ctk.CTkScrollbar(self.canvas_frame, orientation="horizontal", command=self.img_canvas.xview, fg_color="transparent", button_color=BORDER, button_hover_color=BTN_HOVER)
        self.hbar.grid(row=1, column=0, sticky="ew", padx=2, pady=(0,2))
        
        self.img_canvas.configure(yscrollcommand=self.vbar.set, xscrollcommand=self.hbar.set)
        self.img_canvas.create_text(250, 300, text="Drop Images Here", fill=TEXT_MUTED, font=("Segoe UI", 13))
        self.img_canvas.bind("<ButtonPress-1>", self._on_canvas_crop_press)
        self.img_canvas.bind("<Shift-ButtonPress-1>", self._on_canvas_shift_press)
        self.img_canvas.bind("<B1-Motion>", self._on_canvas_crop_motion)
        self.img_canvas.bind("<ButtonRelease-1>", self._on_canvas_crop_release)

        self.frame_crop_confirm = ctk.CTkFrame(self.panel_left, fg_color=BG_INPUT, corner_radius=CORNER, border_width=1, border_color=BTN_PRIMARY)
        self.lbl_crop_confirm = ctk.CTkLabel(self.frame_crop_confirm, text="Vùng đã chọn", font=("Segoe UI", 11, "bold"), text_color=TEXT_MAIN)
        self.lbl_crop_confirm.pack(side="left", padx=(10, 8), pady=6)
        self.btn_confirm_crop = ctk.CTkButton(self.frame_crop_confirm, text="OCR vùng này", width=105, height=26, corner_radius=CORNER, fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 11, "bold"), command=self.confirm_crop_ocr)
        self.btn_confirm_crop.pack(side="left", padx=(0, 6), pady=6)
        self.btn_cancel_crop = ctk.CTkButton(self.frame_crop_confirm, text="Hủy", width=60, height=26, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 11), command=self.cancel_crop_selection)
        self.btn_cancel_crop.pack(side="left", padx=(0, 10), pady=6)

    # ---------------------------------------------------------
    # PANEL BÊN PHẢI: CẤU HÌNH, LOG & CHỈNH SỬA
    # ---------------------------------------------------------
    def setup_right_panel(self):
        self.panel_right = ctk.CTkFrame(self, fg_color="transparent")
        self.panel_right.grid(row=0, column=1, padx=(5, 15), pady=15, sticky="nsew")

        self.frame_setup = ctk.CTkFrame(self.panel_right, fg_color="transparent")
        self.frame_setup.pack(expand=True, fill="both")

        self.lbl_title_right = ctk.CTkLabel(self.frame_setup, text="CÀI ĐẶT & XỬ LÝ", font=("Segoe UI", 13, "bold"), text_color=TEXT_MAIN)
        self.lbl_title_right.pack(anchor="w", pady=(0, 10))

        self.frame_api = ctk.CTkFrame(self.frame_setup, fg_color=BG_PANEL, corner_radius=CORNER, border_width=1, border_color=BORDER)
        self.frame_api.pack(fill="x", pady=(0, 15))
        self.frame_api_header = ctk.CTkFrame(self.frame_api, fg_color="transparent")
        self.frame_api_header.pack(fill="x", padx=15, pady=(10, 4))
        self.lbl_api = ctk.CTkLabel(self.frame_api_header, text="Google Gemini API Key:", font=("Segoe UI", 11), text_color=TEXT_MUTED)
        self.lbl_api.pack(side="left")
        self.combo_api_mode = ctk.CTkOptionMenu(
            self.frame_api_header,
            values=list(API_MODE_OPTIONS),
            width=155,
            height=24,
            fg_color=BG_INPUT,
            button_color=BTN_IDLE,
            button_hover_color=BTN_HOVER,
            corner_radius=CORNER,
            font=("Segoe UI", 11),
        )
        self.combo_api_mode.pack(side="right")
        self.combo_api_mode.set(DEFAULT_API_MODE)
        self.frame_api_row = ctk.CTkFrame(self.frame_api, fg_color="transparent")
        self.frame_api_row.pack(fill="x", padx=15, pady=(0, 15))
        self.entry_api = ctk.CTkEntry(self.frame_api_row, height=32, corner_radius=CORNER, placeholder_text="Nhập API Key (AIza... hoặc AQ....)...", show="•", border_width=1, border_color=BORDER, fg_color=BG_INPUT, text_color=TEXT_MAIN)
        self.entry_api.pack(side="left", expand=True, fill="x", padx=(0, 8))
        self.btn_refresh_models = ctk.CTkButton(
            self.frame_api_row,
            text="↻ Tải Model",
            width=105,
            height=32,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_MAIN,
            font=("Segoe UI", 12),
            command=lambda: self.refresh_models_async(manual=True),
        )
        self.btn_refresh_models.pack(side="right")

        self.frame_options = ctk.CTkFrame(self.frame_setup, fg_color=BG_PANEL, corner_radius=CORNER, border_width=1, border_color=BORDER)
        self.frame_options.pack(fill="x", pady=(0, 15))
        self.frame_options.grid_columnconfigure(0, weight=2)
        self.frame_options.grid_columnconfigure(1, weight=2)
        self.frame_options.grid_columnconfigure(2, weight=1)
        
        self.lbl_model = ctk.CTkLabel(self.frame_options, text="Model:", font=("Segoe UI", 11), text_color=TEXT_MUTED)
        self.lbl_model.grid(row=0, column=0, padx=(15, 5), pady=(10, 2), sticky="w")
        self.combo_model = ctk.CTkOptionMenu(
            self.frame_options,
            values=[m.name for m in DEFAULT_FALLBACK_MODELS],
            fg_color=BG_INPUT,
            button_color=BTN_IDLE,
            button_hover_color=BTN_HOVER,
            corner_radius=CORNER,
            command=self.on_model_selected,
        )
        self.combo_model.grid(row=1, column=0, padx=(15, 5), pady=(0, 8), sticky="ew")
        self.combo_model.set(DEFAULT_MODEL)
        
        self.lbl_thinking = ctk.CTkLabel(self.frame_options, text="Thinking Level:", font=("Segoe UI", 11), text_color=TEXT_MUTED)
        self.lbl_thinking.grid(row=0, column=1, padx=5, pady=(10, 2), sticky="w")
        self.combo_thinking = ctk.CTkOptionMenu(self.frame_options, values=list(THINKING_OPTIONS), 
                                                fg_color=BG_INPUT, button_color=BTN_IDLE, button_hover_color=BTN_HOVER, corner_radius=CORNER)
        self.combo_thinking.grid(row=1, column=1, padx=5, pady=(0, 8), sticky="ew")
        self.combo_thinking.set(DEFAULT_THINKING)

        self.lbl_threads = ctk.CTkLabel(self.frame_options, text="Threads:", font=("Segoe UI", 11), text_color=TEXT_MUTED)
        self.lbl_threads.grid(row=0, column=2, padx=(5, 15), pady=(10, 2), sticky="w")
        self.combo_threads = ctk.CTkOptionMenu(self.frame_options, values=list(THREAD_OPTIONS),
                                               fg_color=BG_INPUT, button_color=BTN_IDLE, button_hover_color=BTN_HOVER, corner_radius=CORNER)
        self.combo_threads.grid(row=1, column=2, padx=(5, 15), pady=(0, 8), sticky="ew")
        self.combo_threads.set(str(DEFAULT_THREADS))

        self.lbl_prompt_mode = ctk.CTkLabel(self.frame_options, text="Prompt Mode:", font=("Segoe UI", 11), text_color=TEXT_MUTED)
        self.lbl_prompt_mode.grid(row=2, column=0, columnspan=3, padx=15, pady=(2, 2), sticky="w")
        self.combo_prompt_mode = ctk.CTkOptionMenu(
            self.frame_options,
            values=list(PROMPT_MODE_LABELS.values()),
            fg_color=BG_INPUT,
            button_color=BTN_IDLE,
            button_hover_color=BTN_HOVER,
            corner_radius=CORNER,
        )
        self.combo_prompt_mode.grid(row=3, column=0, columnspan=3, padx=15, pady=(0, 15), sticky="ew")
        self.combo_prompt_mode.set(PROMPT_MODE_LABELS[DEFAULT_PROMPT_MODE])

        self.frame_control = ctk.CTkFrame(self.frame_setup, fg_color=BG_PANEL, corner_radius=CORNER, border_width=1, border_color=BORDER)
        self.frame_control.pack(fill="x", pady=(0, 15))
        
        self.frame_action = ctk.CTkFrame(self.frame_control, fg_color="transparent")
        self.frame_action.pack(fill="x", padx=15, pady=(15, 10))
        
        self.btn_start = ctk.CTkButton(self.frame_action, text="Start OCR", height=38, width=120, corner_radius=CORNER,
                                       fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, font=("Segoe UI", 13, "bold"), command=self.start_ocr_thread)
        self.btn_start.pack(side="left")

        # NÚT TẠM DỪNG / TIẾP TỤC
        self.btn_pause = ctk.CTkButton(self.frame_action, text="Pause", height=38, width=100, corner_radius=CORNER,
                                       fg_color=BTN_IDLE, hover_color=BTN_HOVER, border_width=1, border_color=BORDER,
                                       font=("Segoe UI", 12), command=self.toggle_pause, state="disabled")
        self.btn_pause.pack(side="left", padx=(10, 0))
        
        self.lbl_file_count = ctk.CTkLabel(self.frame_action, text="Files: 0", text_color=TEXT_MUTED, font=("Segoe UI", 12))
        self.lbl_file_count.pack(side="right")
        
        self.frame_progress = ctk.CTkFrame(self.frame_control, fg_color="transparent")
        self.frame_progress.pack(fill="x", padx=15, pady=(0, 15))
        
        self.lbl_status_main = ctk.CTkLabel(self.frame_progress, text="Ready", text_color=TEXT_MUTED, font=("Segoe UI", 11))
        self.lbl_status_main.pack(anchor="w", pady=(0, 2))
        
        self.progress_bar = ctk.CTkProgressBar(self.frame_progress, height=4, corner_radius=0, progress_color=BTN_PRIMARY, fg_color=BG_INPUT)
        self.progress_bar.pack(fill="x")
        self.progress_bar.set(0)

        self.textbox = ctk.CTkTextbox(self.frame_setup, font=("Consolas", 12), fg_color=BG_INPUT, corner_radius=CORNER, border_width=1, border_color=BORDER, text_color=TEXT_MAIN, state="disabled")
        self.textbox.pack(expand=True, fill="both")

        # === KHUNG 2: CHỈNH SỬA DẠNG DANH SÁCH ===
        self.frame_edit = ctk.CTkFrame(self.panel_right, fg_color=BG_PANEL, corner_radius=CORNER, border_width=1, border_color=BORDER)
        
        self.frame_toolbar = ctk.CTkFrame(self.frame_edit, fg_color="transparent", height=45)
        self.frame_toolbar.pack(fill="x", padx=10, pady=(10, 5))
        
        self.btn_move_up = ctk.CTkButton(self.frame_toolbar, text=MOVE_UP_ICON, width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14, "bold"), command=self.move_box_up)
        self.btn_move_up.pack(side="left", padx=(0, 5))
        
        self.btn_move_down = ctk.CTkButton(self.frame_toolbar, text=MOVE_DOWN_ICON, width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14, "bold"), command=self.move_box_down)
        self.btn_move_down.pack(side="left", padx=(0, 15))

        self.btn_undo = ctk.CTkButton(self.frame_toolbar, text=UNDO_ICON, width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14, "bold"), command=self.undo_edit, state="disabled")
        self.btn_undo.pack(side="left", padx=(0, 5))

        self.btn_redo = ctk.CTkButton(self.frame_toolbar, text=REDO_ICON, width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14, "bold"), command=self.redo_edit, state="disabled")
        self.btn_redo.pack(side="left", padx=(0, 15))

        self.btn_add_box = ctk.CTkButton(self.frame_toolbar, text="+", width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14), command=self.add_box)
        self.btn_add_box.pack(side="left", padx=(0, 15))

        self.btn_del_box = ctk.CTkButton(self.frame_toolbar, text="🗑", width=35, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, font=("Segoe UI", 14), command=self.delete_box)
        self.btn_del_box.pack(side="left", padx=(0, 15))

        self.btn_reset = ctk.CTkButton(self.frame_toolbar, text="↺ Reset All", width=80, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, command=self.reset_page_text)
        self.btn_reset.pack(side="left", padx=(0, 10))

        self.btn_reocr = ctk.CTkButton(self.frame_toolbar, text="Re-OCR", width=70, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 12), command=self.trigger_reocr_current_page)
        self.btn_reocr.pack(side="left", padx=(0, 2))
        self.btn_reocr.bind("<Button-3>", self.show_reocr_options_menu)

        self.btn_reocr_menu = ctk.CTkButton(self.frame_toolbar, text="▾", width=24, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 11), command=self.show_reocr_options_menu)
        self.btn_reocr_menu.pack(side="left", padx=(0, 8))

        self.lbl_reocr_status = ctk.CTkLabel(self.frame_toolbar, text="", font=("Segoe UI", 11, "italic"), text_color=TEXT_MUTED)
        self.lbl_reocr_status.pack(side="left", padx=(0, 6))

        self.btn_done = ctk.CTkButton(self.frame_toolbar, text="Done", width=70, height=30, corner_radius=CORNER, fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 12, "bold"), command=self.finish_editing)
        self.btn_done.pack(side="right")

        self.btn_save_draft = ctk.CTkButton(self.frame_toolbar, text="Save", width=65, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 12), command=self.save_draft_export)
        self.btn_save_draft.pack(side="right", padx=(0, 6))

        self.btn_cancel_edit = ctk.CTkButton(self.frame_toolbar, text="Hủy", width=55, height=30, corner_radius=CORNER, fg_color=BTN_IDLE, hover_color=BTN_HOVER, text_color=TEXT_MAIN, font=("Segoe UI", 12), command=self.cancel_editing)
        self.btn_cancel_edit.pack(side="right", padx=(0, 6))

        self.frame_header = ctk.CTkFrame(self.frame_edit, fg_color=BTN_IDLE, corner_radius=0, height=30)
        self.frame_header.pack(fill="x")
        self.frame_header.grid_columnconfigure(1, weight=1)
        
        self.lbl_col_box = ctk.CTkLabel(self.frame_header, text="No.", font=("Segoe UI", 12, "bold"), text_color=TEXT_MAIN, width=50)
        self.lbl_col_box.grid(row=0, column=0, padx=5, pady=3, sticky="w")
        
        self.lbl_col_text = ctk.CTkLabel(self.frame_header, text="Text", font=("Segoe UI", 12, "bold"), text_color=TEXT_MAIN)
        self.lbl_col_text.grid(row=0, column=1, padx=5, pady=3, sticky="w")

        self.scroll_list = ctk.CTkScrollableFrame(self.frame_edit, fg_color=BG_INPUT, corner_radius=0, scrollbar_button_color=BORDER, scrollbar_button_hover_color=BTN_HOVER)
        self.scroll_list.pack(expand=True, fill="both", pady=(0, 0))

    # ================================
    # XỬ LÝ TẠM DỪNG / TIẾP TỤC
    # ================================
    def set_config_controls_state(self, state):
        self.entry_api.configure(state=state)
        self.combo_api_mode.configure(state=state)
        self.btn_refresh_models.configure(state="disabled" if (state == "disabled" or self.is_loading_models) else "normal")
        self.combo_model.configure(state=state)
        if state == "disabled" or not self._current_model_supports_thinking():
            self.combo_thinking.configure(state="disabled")
        else:
            self.combo_thinking.configure(state="normal")
        self.combo_threads.configure(state=state)
        self.combo_prompt_mode.configure(state=state)

    def _validate_api_key(self, api_key: str, action_label: str) -> bool:
        if not api_key:
            messagebox.showerror("Error", f"Please enter API Key before {action_label}.")
            return False
        return True

    def _build_runtime_config(self):
        return RuntimeBatchConfig(
            api_key=self.entry_api.get().strip(),
            model=self.combo_model.get().strip() or DEFAULT_MODEL,
            thinking_level=self.combo_thinking.get(),
            num_threads=normalize_num_threads(self.combo_threads.get()),
            supports_thinking=self._current_model_supports_thinking(),
            api_mode=normalize_api_mode(self.combo_api_mode.get()),
            prompt_mode=normalize_prompt_mode(self.combo_prompt_mode.get()),
        )

    def toggle_pause(self):
        if not self.is_running or self.batch_runner is None:
            return
        
        if not self.is_paused:
            self.batch_runner.pause()
            self.is_paused = True
            self.set_config_controls_state("normal")
            self.btn_pause.configure(text="Resume", fg_color=BTN_PRIMARY, hover_color=BTN_PR_HOVER)
            self.lbl_status_main.configure(text="Paused (có thể chỉnh cấu hình)", text_color="#ffcc00")
            self.log("⏸️ Tiến trình đã tạm dừng. Có thể chỉnh API Key, API Mode, Model, Thinking Level, Threads hoặc Prompt Mode trước khi Resume.")
        else:
            api_key = self.entry_api.get().strip()
            if not self._validate_api_key(api_key, "resuming"):
                return
            self.save_settings()
            new_cfg = self._build_runtime_config()
            self.set_config_controls_state("disabled")
            self.is_paused = False
            self.btn_pause.configure(text="Pause", fg_color=BTN_IDLE, hover_color=BTN_HOVER)
            self.lbl_status_main.configure(text=f"Running ({new_cfg.num_threads} luồng)...", text_color=TEXT_MAIN)
            self.log(f"▶️ Tiến trình tiếp tục ({new_cfg.num_threads} luồng | {new_cfg.api_mode} | prompt={new_cfg.prompt_mode} | model={new_cfg.model} | thinking={new_cfg.thinking_level}).")
            self.batch_runner.resume(new_cfg)

    def show_context_menu(self, event, entry):
        menu = tk.Menu(self, tearoff=0, bg=BG_INPUT, fg=TEXT_MAIN, borderwidth=1, activebackground=BTN_HOVER, activeforeground=TEXT_MAIN)
        menu.add_command(label="Copy", command=lambda: entry._entry.event_generate("<<Copy>>"))
        menu.add_command(label="Cut", command=lambda: entry._entry.event_generate("<<Cut>>"))
        menu.tk_popup(event.x_root, event.y_root)

    # ================================
    # QUẢN LÝ CẤU HÌNH & LOG
    # ================================
    def _apply_loaded_models(self, models: list[ModelOption], manual: bool, provider: str = API_PROVIDER_AI_STUDIO):
        self.is_loading_models = False
        btn_state = "disabled" if (self.is_running and not self.is_paused) else "normal"
        self.btn_refresh_models.configure(state=btn_state, text="↻ Tải Model")

        effective_models = list(models) if models else list(DEFAULT_FALLBACK_MODELS)
        current_model = self.combo_model.get().strip() or DEFAULT_MODEL
        self.model_options = {m.name: m for m in effective_models}
        values = [m.name for m in effective_models]
        if current_model and current_model not in self.model_options:
            values.append(current_model)
            self.model_options[current_model] = ModelOption(current_model, True)

        self.combo_model.configure(values=values)
        selected = current_model if current_model in self.model_options else values[0]
        self.combo_model.set(selected)
        self.sync_thinking_menu_for_model(selected)
        if manual and models:
            self.log(f"✓ Đã tải {len(models)} model từ {provider}.")

    def _current_model_supports_thinking(self) -> bool:
        opt = self.model_options.get(self.combo_model.get().strip())
        return opt.supports_thinking if opt is not None else True

    def sync_thinking_menu_for_model(self, model_name: str):
        opt = self.model_options.get(model_name.strip())
        supports = opt.supports_thinking if opt is not None else True
        if supports:
            self.combo_thinking.configure(values=list(THINKING_OPTIONS))
            current = self.combo_thinking.get().strip().lower()
            if current not in THINKING_OPTIONS:
                self.combo_thinking.set(DEFAULT_THINKING)
            target_state = "disabled" if (self.is_running and not self.is_paused) else "normal"
            self.combo_thinking.configure(state=target_state)
        else:
            self.combo_thinking.configure(values=[THINKING_UNSUPPORTED_LABEL], state="disabled")
            self.combo_thinking.set(THINKING_UNSUPPORTED_LABEL)

    def on_model_selected(self, selected_model: str):
        self.sync_thinking_menu_for_model(selected_model)

    def refresh_models_async(self, manual: bool = False):
        if self.is_loading_models:
            return
        api_key = self.entry_api.get().strip()
        if manual:
            if not self._validate_api_key(api_key, "tải danh sách model"):
                return
        elif not api_key:
            return

        api_mode = normalize_api_mode(self.combo_api_mode.get())
        self.is_loading_models = True
        self.btn_refresh_models.configure(state="disabled", text="Đang tải...")

        def _worker():
            try:
                loaded = fetch_available_models(api_key, api_mode=api_mode)
                if not loaded:
                    self.log(f"⚠️ Không tìm thấy model phù hợp từ {api_mode}, dùng danh sách mặc định.")
                    self.after(0, lambda: self._apply_loaded_models(list(DEFAULT_FALLBACK_MODELS), manual=False, provider=api_mode))
                    return
                self.after(0, lambda m=loaded: self._apply_loaded_models(m, manual=manual, provider=api_mode))
            except Exception as exc:
                msg = _sanitize_error_message(exc, api_key)
                self.log(f"⚠️ Không thể tải danh sách model từ {api_mode} ({msg}). Dùng danh sách mặc định.")
                self.after(0, lambda: self._apply_loaded_models(list(DEFAULT_FALLBACK_MODELS), manual=False, provider=api_mode))

        threading.Thread(target=_worker, daemon=True).start()

    def load_settings(self):
        cfg = load_config(CONFIG_FILE, on_error=self.log)
        self.entry_api.delete(0, tk.END)
        if cfg.api_key:
            self.entry_api.insert(0, cfg.api_key)
        self.combo_api_mode.set(cfg.api_mode)
        saved_model = cfg.model or DEFAULT_MODEL
        values = list(self.model_options.keys())
        if saved_model not in self.model_options:
            values.append(saved_model)
            self.model_options[saved_model] = ModelOption(saved_model, True)
            self.combo_model.configure(values=values)
        self.combo_model.set(saved_model)
        self.combo_thinking.set(cfg.thinking_level)
        self.sync_thinking_menu_for_model(saved_model)
        self.combo_threads.set(str(cfg.num_threads))
        self.combo_prompt_mode.set(PROMPT_MODE_LABELS[normalize_prompt_mode(cfg.prompt_mode)])
        if cfg.api_key:
            self.after(150, lambda: self.refresh_models_async(manual=False))

    def save_settings(self):
        cfg = AppConfig(
            api_key=self.entry_api.get().strip(),
            thinking_level=self.combo_thinking.get(),
            num_threads=normalize_num_threads(self.combo_threads.get()),
            model=self.combo_model.get().strip() or DEFAULT_MODEL,
            api_mode=normalize_api_mode(self.combo_api_mode.get()),
            prompt_mode=normalize_prompt_mode(self.combo_prompt_mode.get()),
        )
        save_config(CONFIG_FILE, cfg, on_error=self.log)

    def _append_log(self, message, clear=False):
        self.textbox.configure(state="normal")
        if clear:
            self.textbox.delete("1.0", tk.END)
        self.textbox.insert(tk.END, message + "\n")
        total_lines = int(self.textbox.index("end-1c").split(".")[0])
        if total_lines > MAX_LOG_LINES:
            excess = total_lines - MAX_LOG_LINES
            self.textbox.delete("1.0", f"{excess + 1}.0")
        self.textbox.see(tk.END)
        self.textbox.configure(state="disabled")

    def log(self, message, clear=False):
        if threading.current_thread() is threading.main_thread():
            self._append_log(message, clear=clear)
        else:
            self.after(0, lambda m=message, c=clear: self._append_log(m, clear=c))

    # ================================
    # XỬ LÝ ẢNH & ZOOM TỰ ĐỘNG KHỚP
    # ================================
    def zoom_in(self):
        self.manual_zoom = True
        if self.zoom_percent < 200:
            self.zoom_percent += 10
            self.update_zoom_buttons()
            self.load_preview_image(self.current_img_index)

    def zoom_out(self):
        self.manual_zoom = True
        if self.zoom_percent > 10:
            self.zoom_percent -= 10
            self.update_zoom_buttons()
            self.load_preview_image(self.current_img_index)
            
    def update_zoom_buttons(self):
        self.lbl_zoom.configure(text=f"{self.zoom_percent}%")
        self.btn_zoom_in.configure(state="normal" if self.zoom_percent < 200 else "disabled")
        self.btn_zoom_out.configure(state="normal" if self.zoom_percent > 10 else "disabled")

    def load_preview_image(self, index):
        if not self.image_files: return
        img_path = self.image_files[index]
        self.lbl_page.configure(text=f"{index + 1} / {len(self.image_files)}")
        
        try:
            with Image.open(img_path) as img:
                orig_w, orig_h = img.size
                
                self.img_canvas.update_idletasks()
                canvas_h = self.img_canvas.winfo_height()
                
                if not self.manual_zoom and canvas_h > 10 and orig_h > 0:
                    self.zoom_percent = max(10, int((canvas_h - 20) / orig_h * 100))
                    self.update_zoom_buttons()

                new_w = max(10, int(orig_w * (self.zoom_percent / 100.0)))
                new_h = max(10, int(orig_h * (self.zoom_percent / 100.0)))
                
                img_resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
            
            self.current_tk_img = ImageTk.PhotoImage(img_resized)
            self.img_canvas.delete("all")
            canvas_w = self.img_canvas.winfo_width()
            
            x_offset = (canvas_w - new_w) // 2 if canvas_w > new_w else 0
            y_offset = (canvas_h - new_h) // 2 if canvas_h > new_h else 0
                
            self.img_canvas.create_image(x_offset, y_offset, anchor="nw", image=self.current_tk_img)
            self.img_canvas.configure(scrollregion=self.img_canvas.bbox("all"))
            self.preview_meta = {
                "orig_size": (orig_w, orig_h),
                "displayed_size": (new_w, new_h),
                "offset": (x_offset, y_offset),
            }

        except Exception:
            self.img_canvas.delete("all")
            self.img_canvas.create_text(220, 250, text="Error loading image", fill=TEXT_MUTED, font=("Segoe UI", 12))
            self.preview_meta = {}

        self._clear_pending_crop_ui()

        self.btn_prev.configure(state="normal" if index > 0 else "disabled", fg_color=BTN_IDLE if index > 0 else BG_PANEL)
        self.btn_next.configure(state="normal" if index < len(self.image_files) - 1 else "disabled", fg_color=BTN_IDLE if index < len(self.image_files) - 1 else BG_PANEL)

        if self.is_edit_mode and not self.edit_rows:
            self.populate_edit_table(index)

    def prev_image(self):
        if getattr(self, "is_reocr_running", False):
            return
        if self.current_img_index > 0:
            if self.is_edit_mode:
                self._flush_typing_snapshot()
                self.save_current_edit_text()
            self.current_img_index -= 1
            self.manual_zoom = False 
            self.load_preview_image(self.current_img_index)
            if self.is_edit_mode: self.populate_edit_table(self.current_img_index)

    def next_image(self):
        if getattr(self, "is_reocr_running", False):
            return
        if self.current_img_index < len(self.image_files) - 1:
            if self.is_edit_mode:
                self._flush_typing_snapshot()
                self.save_current_edit_text()
            self.current_img_index += 1
            self.manual_zoom = False 
            self.load_preview_image(self.current_img_index)
            if self.is_edit_mode: self.populate_edit_table(self.current_img_index)

    # ================================
    # LOGIC LỊCH SỬ UNDO / REDO & PHÍM TẮT EDIT MODE
    # ================================
    def _setup_edit_shortcuts(self) -> None:
        self._bind_edit_shortcuts_to_widget(self)

    def _bind_edit_shortcuts_to_widget(self, widget) -> None:
        widget.bind("<Control-z>", lambda e: self._on_shortcut_undo())
        widget.bind("<Control-Z>", lambda e: self._on_shortcut_undo())
        widget.bind("<Control-y>", lambda e: self._on_shortcut_redo())
        widget.bind("<Control-Y>", lambda e: self._on_shortcut_redo())
        widget.bind("<Control-Shift-Z>", lambda e: self._on_shortcut_redo())
        widget.bind("<Control-Shift-z>", lambda e: self._on_shortcut_redo())
        widget.bind("<Alt-Up>", lambda e: self._on_shortcut_move_up())
        widget.bind("<Alt-Down>", lambda e: self._on_shortcut_move_down())
        widget.bind("<Control-Left>", lambda e: self._on_shortcut_prev_page())
        widget.bind("<Control-Right>", lambda e: self._on_shortcut_next_page())
        widget.bind("<Control-s>", lambda e: self._on_shortcut_save_draft())
        widget.bind("<Control-S>", lambda e: self._on_shortcut_save_draft())
        widget.bind("<Control-Shift-S>", lambda e: self._on_shortcut_save_as())
        widget.bind("<Control-Shift-s>", lambda e: self._on_shortcut_save_as())

    def _on_shortcut_undo(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.undo_edit()
        return "break"

    def _on_shortcut_redo(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.redo_edit()
        return "break"

    def _on_shortcut_move_up(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.move_box_up()
        return "break"

    def _on_shortcut_move_down(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.move_box_down()
        return "break"

    def _on_shortcut_prev_page(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.prev_image()
        return "break"

    def _on_shortcut_next_page(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.next_image()
        return "break"

    def _on_shortcut_save_draft(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.save_draft_export(force_save_as=False)
        return "break"

    def _on_shortcut_save_as(self):
        if not getattr(self, "is_edit_mode", False):
            return None
        self.save_draft_export(force_save_as=True)
        return "break"

    def _get_live_edit_items(self) -> list[dict]:
        stored_items = getattr(self, "ocr_results", {}).get(getattr(self, "current_img_index", 0), [])
        live_items: list[dict] = []
        for i, row in enumerate(self.edit_rows):
            raw_id = row.get("id")
            if raw_id is None and i < len(stored_items):
                raw_id = stored_items[i].get("id")
            try:
                item_id = int(raw_id) if raw_id is not None else i + 1
                if item_id <= 0:
                    item_id = i + 1
            except (TypeError, ValueError):
                item_id = i + 1
            live_items.append({"id": item_id, "text": row["entry"].get()})
        return live_items

    def _get_current_cursor_pos(self) -> int:
        idx = getattr(self, "selected_row_index", -1)
        if not (0 <= idx < len(self.edit_rows)):
            return 0
        entry = self.edit_rows[idx]["entry"]
        inner = getattr(entry, "_entry", entry)
        try:
            return int(inner.index(tk.INSERT))
        except (tk.TclError, AttributeError, ValueError, TypeError):
            return 0

    def _capture_current_snapshot(self) -> EditSnapshot:
        return EditSnapshot.from_items(
            self._get_live_edit_items(),
            selected_row=getattr(self, "selected_row_index", -1),
            cursor_pos=self._get_current_cursor_pos(),
        )

    def _get_page_history(self, page_index: int) -> EditPageHistory:
        histories = getattr(self, "edit_histories", None)
        if histories is None:
            histories = {}
            self.edit_histories = histories
        history = histories.get(page_index)
        if history is None:
            history = EditPageHistory()
            items = self.ocr_results.get(page_index, [])
            default_row = get_default_selected_row(len(items))
            history.reset(EditSnapshot.from_items(items, selected_row=default_row, cursor_pos=0))
            histories[page_index] = history
        return history

    def _update_undo_redo_buttons(self) -> None:
        histories = getattr(self, "edit_histories", {})
        history = histories.get(getattr(self, "current_img_index", 0))
        can_undo = bool(history and history.can_undo)
        can_redo = bool(history and history.can_redo)
        if hasattr(self, "btn_undo") and self.btn_undo is not None:
            self.btn_undo.configure(state="normal" if can_undo else "disabled")
        if hasattr(self, "btn_redo") and self.btn_redo is not None:
            self.btn_redo.configure(state="normal" if can_redo else "disabled")

    def _cancel_typing_debounce(self) -> None:
        timer_id = getattr(self, "_typing_debounce_id", None)
        if timer_id is not None and hasattr(self, "after_cancel"):
            try:
                self.after_cancel(timer_id)
            except (tk.TclError, AttributeError):
                pass
        self._typing_debounce_id = None

    def _schedule_typing_snapshot(self, event=None) -> None:
        if getattr(self, "_restoring_snapshot", False) or not getattr(self, "is_edit_mode", False):
            return
        keysym = getattr(event, "keysym", "") if event is not None else ""
        if keysym in {
            "Up", "Down", "Left", "Right", "Home", "End", "Prior", "Next",
            "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
            "Return", "KP_Enter", "Escape", "Tab",
        }:
            return
        self._cancel_typing_debounce()
        if hasattr(self, "after"):
            self._typing_debounce_id = self.after(EDIT_TYPING_DEBOUNCE_MS, self._flush_typing_snapshot)

    def _flush_typing_snapshot(self) -> None:
        self._cancel_typing_debounce()
        if getattr(self, "_restoring_snapshot", False) or not getattr(self, "is_edit_mode", False):
            return
        snapshot = self._capture_current_snapshot()
        self.ocr_results[self.current_img_index] = snapshot.to_items()
        history = self._get_page_history(self.current_img_index)
        history.push(snapshot)
        self._update_undo_redo_buttons()

    def _record_structural_snapshot(self) -> None:
        self._cancel_typing_debounce()
        if getattr(self, "_restoring_snapshot", False) or not getattr(self, "is_edit_mode", False):
            return
        snapshot = self._capture_current_snapshot()
        self.ocr_results[self.current_img_index] = snapshot.to_items()
        history = self._get_page_history(self.current_img_index)
        history.push(snapshot)
        self._update_undo_redo_buttons()

    def _apply_snapshot(self, snapshot: EditSnapshot) -> None:
        self._cancel_typing_debounce()
        self._restoring_snapshot = True
        try:
            self.ocr_results[self.current_img_index] = snapshot.to_items()
            self.populate_edit_table(self.current_img_index, select_default=False)
            if 0 <= snapshot.selected_row < len(self.edit_rows):
                self.select_row(snapshot.selected_row, cursor_pos=snapshot.cursor_pos)
            else:
                default_idx = get_default_selected_row(len(self.edit_rows))
                if default_idx >= 0:
                    self.select_row(default_idx, cursor_to_start=True)
        finally:
            self._restoring_snapshot = False
        self._update_undo_redo_buttons()

    def undo_edit(self) -> None:
        if not getattr(self, "is_edit_mode", False):
            return
        self._flush_typing_snapshot()
        history = self._get_page_history(self.current_img_index)
        snapshot = history.undo()
        if snapshot is not None:
            self._apply_snapshot(snapshot)
        else:
            self._update_undo_redo_buttons()

    def redo_edit(self) -> None:
        if not getattr(self, "is_edit_mode", False):
            return
        self._cancel_typing_debounce()
        history = self._get_page_history(self.current_img_index)
        snapshot = history.redo()
        if snapshot is not None:
            self._apply_snapshot(snapshot)
        else:
            self._update_undo_redo_buttons()

    def _clear_edit_histories(self) -> None:
        self._cancel_typing_debounce()
        if hasattr(self, "edit_histories"):
            self.edit_histories.clear()
        else:
            self.edit_histories = {}
        self._drag_state = None
        self._update_undo_redo_buttons()

    # ================================
    # LOGIC BẢNG CHỈNH SỬA TEXT
    # ================================
    def populate_edit_table(self, index, select_default: bool = True):
        self._drag_indicator = None
        for widget in self.scroll_list.winfo_children():
            widget.destroy()
        
        self.edit_rows = []
        self.selected_row_index = -1
        self._drag_state = None
        
        data_list = self.ocr_results.get(index, [])
        for i, item in enumerate(data_list):
            self.add_row_ui(i, item)

        self._get_page_history(index)
        if select_default:
            default_idx = get_default_selected_row(len(self.edit_rows))
            if default_idx >= 0:
                self.select_row(default_idx, cursor_to_start=True)
        self._update_undo_redo_buttons()

    def add_row_ui(self, index, item):
        row_frame = ctk.CTkFrame(self.scroll_list, fg_color="transparent", corner_radius=0)
        row_frame.pack(fill="x", pady=1)
        row_frame.grid_columnconfigure(1, weight=1)

        lbl_num = ctk.CTkLabel(row_frame, text=str(item["id"]), font=("Segoe UI", 12, "bold"), text_color=TEXT_MAIN, width=40, anchor="center")
        lbl_num.grid(row=0, column=0, padx=(5, 5), pady=2, sticky="ns")

        entry = ctk.CTkEntry(row_frame, font=FONT_JP, fg_color="transparent", border_width=0, text_color=TEXT_MAIN, height=30)
        entry.grid(row=0, column=1, padx=5, pady=2, sticky="ew")
        entry.insert(0, item["text"])

        row_data = {"id": int(item["id"]), "frame": row_frame, "lbl": lbl_num, "entry": entry}
        self.edit_rows.append(row_data)

        def on_focus(e, r=row_data):
            try:
                idx = self.edit_rows.index(r)
                if self.selected_row_index != idx:
                    self.select_row(idx, cursor_to_start=False)
                if r["entry"].get() == "Text mới...":
                    r["entry"].delete(0, tk.END)
            except ValueError:
                pass

        def on_lbl_enter(e, lbl=lbl_num):
            if getattr(self, "_drag_state", None) and self._drag_state.get("active"):
                return
            try:
                lbl.configure(cursor="hand2", fg_color=BTN_HOVER)
            except (tk.TclError, AttributeError):
                pass

        def on_lbl_leave(e, lbl=lbl_num):
            if getattr(self, "_drag_state", None) and self._drag_state.get("active"):
                return
            try:
                lbl.configure(cursor="", fg_color="transparent")
            except (tk.TclError, AttributeError):
                pass

        lbl_num.bind("<Enter>", on_lbl_enter)
        lbl_num.bind("<Leave>", on_lbl_leave)
        lbl_num.bind("<ButtonPress-1>", lambda e, r=row_data: self._on_drag_start(e, r))
        lbl_num.bind("<B1-Motion>", lambda e, r=row_data: self._on_drag_motion(e, r))
        lbl_num.bind("<ButtonRelease-1>", lambda e, r=row_data: self._on_drag_release(e, r))

        entry.bind("<FocusIn>", on_focus)
        entry.bind("<FocusOut>", lambda e: self._flush_typing_snapshot())
        entry.bind("<KeyRelease>", self._schedule_typing_snapshot)
        entry.bind("<Button-3>", lambda e, ent=entry: self.show_context_menu(e, ent))
        entry.bind("<Up>", lambda e: self.navigate_edit_row(-1))
        entry.bind("<Down>", lambda e: self.navigate_edit_row(1))
        entry.bind("<Return>", lambda e, r=row_data: self.split_box_at_cursor(r))
        entry.bind("<KP_Enter>", lambda e, r=row_data: self.split_box_at_cursor(r))
        entry.bind("<<Paste>>", lambda e, r=row_data: self.handle_paste_single_line(r))
        entry.bind("<BackSpace>", lambda e, r=row_data: self.handle_smart_merge_backspace(r))
        entry.bind("<Delete>", lambda e, r=row_data: self.handle_smart_merge_delete(r))
        self._bind_edit_shortcuts_to_widget(entry)

    def _ensure_drag_indicator(self):
        indicator = getattr(self, "_drag_indicator", None)
        if indicator is not None:
            try:
                if not hasattr(indicator, "winfo_exists") or indicator.winfo_exists():
                    return indicator
            except (tk.TclError, AttributeError):
                pass
        scroll_list = getattr(self, "scroll_list", None)
        if scroll_list is None:
            return None
        try:
            indicator = tk.Frame(scroll_list, bg=BTN_PRIMARY, height=3, bd=0, highlightthickness=0)
            self._drag_indicator = indicator
            return indicator
        except (tk.TclError, AttributeError):
            return None

    def _compute_indicator_y(self, slot_index: int, local_bounds: list[tuple[int, int]]) -> int:
        if not local_bounds:
            return 0
        if slot_index <= 0:
            return max(0, local_bounds[0][0] - 1)
        if slot_index >= len(local_bounds):
            last_y, last_h = local_bounds[-1]
            return max(0, last_y + last_h - 1)
        prev_y, prev_h = local_bounds[slot_index - 1]
        next_y, _ = local_bounds[slot_index]
        return max(0, ((prev_y + prev_h) + next_y) // 2 - 1)

    def _show_drag_indicator(self, slot_index: int, local_bounds: list[tuple[int, int]]) -> None:
        indicator = self._ensure_drag_indicator()
        if indicator is None:
            return
        y_pos = self._compute_indicator_y(slot_index, local_bounds)
        try:
            indicator.place(x=0, y=y_pos, relwidth=1.0, height=3)
            indicator.lift()
        except (tk.TclError, AttributeError):
            pass

    def _hide_drag_indicator(self) -> None:
        indicator = getattr(self, "_drag_indicator", None)
        if indicator is None:
            return
        try:
            indicator.place_forget()
        except (tk.TclError, AttributeError):
            pass

    def _collect_drag_bounds(self) -> tuple[list[tuple[float, float]], list[tuple[int, int]]]:
        root_bounds: list[tuple[float, float]] = []
        local_bounds: list[tuple[int, int]] = []
        for row in self.edit_rows:
            frame = row["frame"]
            try:
                root_bounds.append((float(frame.winfo_rooty()), float(max(1, frame.winfo_height()))))
                local_bounds.append((int(frame.winfo_y()), int(max(1, frame.winfo_height()))))
            except (tk.TclError, AttributeError):
                pass
        return root_bounds, local_bounds

    def _on_drag_start(self, event, row_data) -> None:
        try:
            idx = self.edit_rows.index(row_data)
        except ValueError:
            self._drag_state = None
            return
        root_bounds, local_bounds = self._collect_drag_bounds()
        self._drag_state = {
            "source_idx": idx,
            "start_y": int(getattr(event, "y_root", 0)),
            "active": False,
            "target_slot": -1,
            "root_bounds": root_bounds,
            "local_bounds": local_bounds,
        }

    def _on_drag_motion(self, event, row_data) -> None:
        state = getattr(self, "_drag_state", None)
        if not state or len(self.edit_rows) < 2:
            return
        cur_y = int(getattr(event, "y_root", state["start_y"]))
        if not state["active"]:
            if abs(cur_y - int(state["start_y"])) < DRAG_THRESHOLD_PX:
                return
            state["active"] = True
        root_bounds = state.get("root_bounds") or []
        local_bounds = state.get("local_bounds") or []
        slot = compute_drop_slot_from_y(cur_y, root_bounds)
        if slot == state["target_slot"]:
            return
        state["target_slot"] = slot
        source_idx = int(state["source_idx"])
        if slot < 0 or slot == source_idx or slot == source_idx + 1:
            self._hide_drag_indicator()
        else:
            self._show_drag_indicator(slot, local_bounds)

    def _on_drag_release(self, event, row_data) -> None:
        state = getattr(self, "_drag_state", None)
        self._drag_state = None
        self._hide_drag_indicator()
        if not state:
            return
        source_idx = int(state["source_idx"])
        if not state["active"]:
            self.select_row(source_idx, cursor_to_start=True)
            return
        target_slot = int(state.get("target_slot", -1))
        to_index = map_drop_slot_to_target_index(source_idx, target_slot, len(self.edit_rows))
        if 0 <= source_idx < len(self.edit_rows) and to_index != source_idx:
            self.reorder_row_to(source_idx, to_index)
        else:
            self.select_row(source_idx, cursor_to_start=True)

    def reorder_row_to(self, from_index: int, to_index: int) -> None:
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        data_list = self.ocr_results.get(self.current_img_index, [])
        updated, new_idx = reorder_edit_item(data_list, from_index, to_index)
        if new_idx == from_index:
            return
        self.ocr_results[self.current_img_index] = updated
        if len(self.edit_rows) == len(updated):
            for i, row in enumerate(self.edit_rows):
                row["id"] = int(updated[i]["id"])
                row["lbl"].configure(text=str(updated[i]["id"]))
                entry = row["entry"]
                new_text = updated[i]["text"]
                if entry.get() != new_text:
                    entry.delete(0, tk.END)
                    entry.insert(0, new_text)
        else:
            self.populate_edit_table(self.current_img_index, select_default=False)
        self.select_row(new_idx, cursor_to_start=True)
        self._record_structural_snapshot()

    def _perform_smart_merge(self, target_index: int) -> None:
        self._flush_typing_snapshot()
        live_items = self._get_live_edit_items()
        if target_index < 0 or target_index + 1 >= len(live_items):
            return
        updated, merged_idx, cursor_pos = merge_edit_items(live_items, target_index)
        self.ocr_results[self.current_img_index] = updated
        self.populate_edit_table(self.current_img_index, select_default=False)
        self.select_row(merged_idx, cursor_pos=cursor_pos)
        self._record_structural_snapshot()

    def handle_smart_merge_backspace(self, row_data):
        try:
            idx = self.edit_rows.index(row_data)
        except ValueError:
            return None
        if idx <= 0:
            return None
        entry = row_data["entry"]
        inner = getattr(entry, "_entry", entry)
        try:
            if inner.selection_present():
                return None
            cursor_pos = int(inner.index(tk.INSERT))
        except (tk.TclError, AttributeError, ValueError, TypeError):
            return None
        if cursor_pos != 0:
            return None
        self._perform_smart_merge(idx - 1)
        return "break"

    def handle_smart_merge_delete(self, row_data):
        try:
            idx = self.edit_rows.index(row_data)
        except ValueError:
            return None
        if idx >= len(self.edit_rows) - 1:
            return None
        entry = row_data["entry"]
        inner = getattr(entry, "_entry", entry)
        try:
            if inner.selection_present():
                return None
            cursor_pos = int(inner.index(tk.INSERT))
            text_len = len(entry.get())
        except (tk.TclError, AttributeError, ValueError, TypeError):
            return None
        if cursor_pos != text_len:
            return None
        self._perform_smart_merge(idx)
        return "break"

    def split_box_at_cursor(self, row_data):
        try:
            idx = self.edit_rows.index(row_data)
        except ValueError:
            return "break"

        self._flush_typing_snapshot()
        entry = row_data["entry"]
        raw_text = entry.get()
        cursor_pos = entry.index(tk.INSERT)
        self.save_current_edit_text()
        data_list = self.ocr_results.get(self.current_img_index, [])
        if idx >= len(data_list):
            return "break"

        data_list[idx]["text"] = raw_text
        updated, new_idx = split_edit_item_at_cursor(data_list, idx, cursor_pos)
        self.ocr_results[self.current_img_index] = updated
        self.populate_edit_table(self.current_img_index, select_default=False)
        if 0 <= new_idx < len(self.edit_rows):
            self.select_row(new_idx, cursor_to_start=True)
        self._record_structural_snapshot()
        return "break"

    def handle_paste_single_line(self, row_data):
        try:
            pasted = self.clipboard_get()
        except tk.TclError:
            return "break"

        self._flush_typing_snapshot()
        cleaned = normalize_pasted_single_line(pasted)
        entry = row_data["entry"]
        inner = getattr(entry, "_entry", entry)
        if inner.selection_present():
            inner.delete(tk.SEL_FIRST, tk.SEL_LAST)
        inner.insert(tk.INSERT, cleaned)
        self._record_structural_snapshot()
        return "break"

    def _focus_row_entry(self, entry, index: int, cursor_to_start: bool, cursor_pos: int | None = None) -> None:
        entry.focus_set()
        if cursor_pos is None and not cursor_to_start:
            return

        def _resolve_target_pos() -> int:
            if cursor_pos is None:
                return 0
            try:
                text_len = len(entry.get()) if hasattr(entry, "get") else cursor_pos
            except (tk.TclError, AttributeError):
                text_len = cursor_pos
            return max(0, min(int(cursor_pos), max(0, text_len)))

        def _apply_cursor_pos() -> None:
            inner = getattr(entry, "_entry", entry)
            target_pos = _resolve_target_pos()
            try:
                inner.selection_clear()
                inner.icursor(target_pos)
                if target_pos == 0:
                    inner.xview_moveto(0.0)
            except (tk.TclError, AttributeError):
                pass

        _apply_cursor_pos()

        def _deferred_apply() -> None:
            if getattr(self, "selected_row_index", -1) != index:
                return
            try:
                if hasattr(entry, "winfo_exists") and not entry.winfo_exists():
                    return
            except (tk.TclError, AttributeError):
                return
            _apply_cursor_pos()

        if hasattr(self, "after_idle"):
            self.after_idle(_deferred_apply)

    def _scroll_row_into_view(self, index: int) -> None:
        if not (0 <= index < len(self.edit_rows)):
            return
        try:
            canvas = getattr(self.scroll_list, "_parent_canvas", None)
            if canvas is None:
                return
            self.scroll_list.update_idletasks()
            bbox = canvas.bbox("all")
            if not bbox:
                return
            total_height = bbox[3] - bbox[1]
            viewport_height = canvas.winfo_height()
            if total_height <= 0 or viewport_height <= 0 or total_height <= viewport_height:
                return

            row_frame = self.edit_rows[index]["frame"]
            row_top = row_frame.winfo_y()
            row_bottom = row_top + row_frame.winfo_height()
            top_frac, bottom_frac = canvas.yview()
            visible_top = top_frac * total_height
            visible_bottom = bottom_frac * total_height

            if row_top < visible_top:
                canvas.yview_moveto(max(0.0, row_top / total_height))
            elif row_bottom > visible_bottom:
                canvas.yview_moveto(min(1.0, max(0.0, (row_bottom - viewport_height) / total_height)))
        except (tk.TclError, AttributeError):
            pass

    def select_row(self, index: int, cursor_to_start: bool = False, cursor_pos: int | None = None):
        if not (0 <= index < len(self.edit_rows)):
            self.selected_row_index = -1
            return

        self.selected_row_index = index
        target_entry = None
        for i, row in enumerate(self.edit_rows):
            if i == index:
                row["frame"].configure(fg_color=BTN_PRIMARY)
                target_entry = row["entry"]
            else:
                row["frame"].configure(fg_color="transparent")

        if target_entry is not None:
            self._focus_row_entry(target_entry, index, cursor_to_start=cursor_to_start, cursor_pos=cursor_pos)
        if cursor_to_start or cursor_pos is not None:
            self._scroll_row_into_view(index)

    def navigate_edit_row(self, delta: int) -> str:
        next_idx = compute_next_selected_row(self.selected_row_index, len(self.edit_rows), delta)
        if next_idx >= 0 and next_idx != self.selected_row_index:
            self.select_row(next_idx, cursor_to_start=True)
        return "break"

    def save_current_edit_text(self):
        if not self.is_edit_mode: return
        data_list = self.ocr_results.get(self.current_img_index, [])
        for i, row in enumerate(self.edit_rows):
            if i < len(data_list):
                data_list[i]["text"] = row["entry"].get().strip()

    def _move_selected_box(self, direction: int):
        idx = self.selected_row_index
        if idx < 0:
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        data_list = self.ocr_results.get(self.current_img_index, [])
        updated, new_idx = move_edit_item(data_list, idx, direction)
        self.ocr_results[self.current_img_index] = updated
        if new_idx == idx:
            return

        for pos in (idx, new_idx):
            self.edit_rows[pos]["id"] = int(updated[pos]["id"])
            self.edit_rows[pos]["lbl"].configure(text=str(updated[pos]["id"]))
            entry = self.edit_rows[pos]["entry"]
            entry.delete(0, tk.END)
            entry.insert(0, updated[pos]["text"])

        self.select_row(new_idx, cursor_to_start=True)
        self._record_structural_snapshot()

    def move_box_up(self):
        self._move_selected_box(-1)

    def move_box_down(self):
        self._move_selected_box(1)

    def add_box(self):
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        data_list = self.ocr_results.get(self.current_img_index, [])
        new_item = {"id": next_edit_item_id(data_list), "text": "Text mới..."}
        
        insert_idx = len(data_list)
        if self.selected_row_index >= 0:
            insert_idx = self.selected_row_index + 1
            
        data_list.insert(insert_idx, new_item)
        self.ocr_results[self.current_img_index] = data_list
        self.populate_edit_table(self.current_img_index, select_default=False)
        self.select_row(insert_idx, cursor_to_start=True)
        self._record_structural_snapshot()

    def delete_box(self):
        idx = self.selected_row_index
        if 0 <= idx < len(self.edit_rows):
            self._flush_typing_snapshot()
            self.edit_rows[idx]["frame"].destroy()
            self.edit_rows.pop(idx)
            
            data_list = self.ocr_results[self.current_img_index]
            data_list.pop(idx)
            self.save_current_edit_text()
            self.ocr_results[self.current_img_index] = data_list
            
            if self.edit_rows:
                new_idx = min(idx, len(self.edit_rows) - 1)
                self.select_row(new_idx, cursor_to_start=True)
            else:
                self.selected_row_index = -1
            self._record_structural_snapshot()

    def reset_page_text(self):
        import copy
        self._flush_typing_snapshot()
        restored = copy.deepcopy(self.original_ocr_results.get(self.current_img_index, []))
        self.ocr_results[self.current_img_index] = renumber_edit_items(restored)
        self.populate_edit_table(self.current_img_index)
        self._record_structural_snapshot()

    # ================================
    # XỬ LÝ DỮ LIỆU ĐẦU VÀO
    # ================================
    def handle_drop(self, event):
        if self.is_running or self.is_edit_mode: return
        paths = self.tk.splitlist(event.data)
        self.process_input_paths(paths)

    def select_folder(self):
        if self.is_running or self.is_edit_mode: return
        folder_path = filedialog.askdirectory(title="Chọn thư mục")
        if folder_path: self.process_input_paths([folder_path])

    def select_images(self):
        if self.is_running or self.is_edit_mode: return
        file_paths = filedialog.askopenfilenames(title="Chọn ảnh", filetypes=[("Images", "*.png;*.jpg;*.jpeg;*.webp")])
        if file_paths: self.process_input_paths(file_paths)

    def process_input_paths(self, paths):
        extracted_files = []
        for p in paths:
            path = Path(p)
            if path.is_dir():
                for ext in EXTENSIONS:
                    extracted_files.extend(path.rglob(f"*{ext}"))
                    extracted_files.extend(path.rglob(f"*{ext.upper()}"))
            elif path.is_file() and path.suffix.lower() in EXTENSIONS:
                extracted_files.append(path)

        extracted_files = sorted(list(set(extracted_files)), key=natural_sort_key)
        if not extracted_files: return

        self.image_files = extracted_files
        self.current_img_index = 0
        self.ocr_results.clear()
        self.original_ocr_results.clear()
        self.output_file = build_default_export_path(self.image_files)
        self.saved_output_path = None
        self.active_checkpoint_file = None
        self.manual_zoom = False 

        self.lbl_file_count.configure(text=f"Files: {len(self.image_files)}", text_color=TEXT_MAIN)
        self.progress_bar.set(0)
        self.lbl_status_main.configure(text="Ready to Process", text_color=TEXT_MUTED)

        self.log(f"📁 Loaded {len(self.image_files)} files.", clear=True)
        self.load_preview_image(0)

    # ================================
    # LUỒNG XỬ LÝ OCR
    # ================================
    def start_ocr_thread(self):
        api_key = self.entry_api.get().strip()
        if not self._validate_api_key(api_key, "starting OCR"):
            return
        if not self.image_files: return messagebox.showerror("Error", "Please load images first.")

        total_images = len(self.image_files)
        if total_images > MAX_RECOMMENDED_BATCH_SIZE:
            proceed = messagebox.askyesno(
                "Cảnh báo lô lớn",
                f"Bạn đang chọn {total_images} ảnh (khuyến nghị tối đa {MAX_RECOMMENDED_BATCH_SIZE} ảnh/lô). "
                "Bạn có muốn tiếp tục chạy không?",
            )
            if not proceed:
                return

        self._clear_edit_histories()
        checkpoint_file = build_checkpoint_path(CHECKPOINTS_DIR, self.image_files[0].parent)
        self.active_checkpoint_file = checkpoint_file
        initial_completed_pages = None
        if checkpoint_file.exists():
            cp = load_checkpoint(checkpoint_file, on_error=self.log)
            matched_count = sum(1 for p in self.image_files if p.name in cp.pages)
            if matched_count > 0:
                choice = messagebox.askyesnocancel(
                    "Phát hiện tiến trình cũ",
                    f"Đã hoàn tất {matched_count}/{total_images} ảnh trước đó.\n\n"
                    "- Yes: Tiếp tục từ chỗ dừng\n"
                    "- No: Chạy lại từ đầu\n"
                    "- Cancel: Hủy",
                )
                if choice is None:
                    return
                if choice is True:
                    initial_completed_pages = {p.name: cp.pages[p.name] for p in self.image_files if p.name in cp.pages}
                else:
                    clear_checkpoint(checkpoint_file, on_error=self.log)

        self.save_settings()
        self.is_running = True
        self.is_paused = False
        self.batch_start_time = time.time()
        self.ocr_results.clear()
        self.original_ocr_results.clear()
        
        self.set_config_controls_state("disabled")
        self.btn_start.configure(state="disabled", text="Processing...", fg_color=BTN_IDLE, text_color=TEXT_MUTED)
        self.btn_pause.configure(state="normal", text="Pause", fg_color=BTN_IDLE, hover_color=BTN_HOVER)
        
        runtime_cfg = self._build_runtime_config()
        effective_threads = min(runtime_cfg.num_threads, total_images)
        self.canvas_frame.configure(border_color=BTN_PRIMARY)
        self.progress_bar.set(0)
        self.lbl_status_main.configure(
            text=format_progress_status(0, total_images, effective_threads, None),
            text_color=TEXT_MAIN,
        )

        try:
            self.batch_runner = OcrBatchRunner(
                image_files=self.image_files,
                output_file=self.output_file,
                initial_config=runtime_cfg,
                ocr_page_fn=self._ocr_single_page,
                on_log=self.log,
                on_progress_snapshot=self._on_runner_progress_snapshot,
                on_page_completed=self._on_runner_page_completed,
                on_complete=self._on_runner_complete,
                on_fatal_error=self._on_runner_fatal_error,
                checkpoint_file=checkpoint_file,
                initial_completed_pages=initial_completed_pages,
                request_delay=REQUEST_DELAY,
                max_retry_delay=MAX_RETRY_DELAY,
                clear_on_complete=False,
            )
            self.batch_runner.start()
        except Exception as e:
            self.log(f"FATAL ERROR: {e}")
            self.reset_ui_after_ocr_fail()
            messagebox.showerror("Error", str(e))

    def _ocr_single_page(self, image_path: Path, cfg: RuntimeBatchConfig):
        img_bytes, mime_type = prepare_image_bytes(image_path, OCR_TARGET_SIZE)
        image_part = types.Part.from_bytes(data=img_bytes, mime_type=mime_type)
        client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)

        config_kwargs = {
            "temperature": 0.0,
            "response_mime_type": "application/json",
            "response_schema": list[str],
            "safety_settings": SAFETY_SETTINGS,
        }
        thinking_kwargs = build_thinking_config_kwargs(cfg.thinking_level, cfg.supports_thinking)
        if thinking_kwargs:
            config_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)

        prompt_text = get_ocr_prompt(cfg.prompt_mode, is_region=False)
        try:
            response = client.models.generate_content(
                model=cfg.model,
                contents=[image_part, prompt_text],
                config=types.GenerateContentConfig(**config_kwargs),
            )
        except Exception as exc:
            if is_fatal_api_error(exc):
                raise FatalOcrError(_sanitize_error_message(exc, cfg.api_key)) from exc
            raise

        cleaned_lines = parse_ocr_response_texts(response.text)
        return [{"id": i + 1, "text": line} for i, line in enumerate(cleaned_lines)]

    def _on_runner_page_completed(self, result: PageResult):
        import copy
        def _store():
            self.ocr_results[result.page_index] = result.items
            self.original_ocr_results[result.page_index] = copy.deepcopy(result.items)
        self.after(0, _store)

    def _on_runner_progress_snapshot(self, snap: ProgressSnapshot):
        def _update():
            if snap.total > 0:
                self.progress_bar.set(snap.completed_total / snap.total)
            if not self.is_paused and self.is_running:
                self.lbl_status_main.configure(
                    text=format_progress_status(
                        snap.completed_total,
                        snap.total,
                        snap.active_threads,
                        snap.eta_sec,
                    ),
                    text_color=TEXT_MAIN,
                )
        self.after(0, _update)

    def _on_runner_complete(self, results: dict[int, PageResult]):
        import copy
        def _finish():
            for idx, res in results.items():
                self.ocr_results[idx] = res.items
                self.original_ocr_results[idx] = copy.deepcopy(res.items)
            self.enter_edit_mode()
        self.after(0, _finish)

    def _on_runner_fatal_error(self, _exc: Exception):
        self.after(0, self.reset_ui_after_ocr_fail)

    def reset_ui_after_ocr_fail(self):
        self.is_running = False
        self.is_paused = False
        self.batch_runner = None
        self.set_config_controls_state("normal")
        self.canvas_frame.configure(border_color=BORDER)
        self.btn_start.configure(state="normal", text="Start OCR", fg_color=BTN_PRIMARY, text_color=TEXT_MAIN)
        self.btn_pause.configure(state="disabled", text="Pause", fg_color=BTN_IDLE)

    # ================================
    # CHUYỂN ĐỔI GIAO DIỆN EDIT
    # ================================
    def enter_edit_mode(self):
        self.is_running = False
        self.is_paused = False
        self.batch_runner = None
        self.set_config_controls_state("normal")
        self.is_edit_mode = True
        self.canvas_frame.configure(border_color=BORDER)
        
        self.frame_top_loader.pack_forget()
        self.frame_setup.pack_forget()
        self.frame_edit.pack(expand=True, fill="both")
        
        self.current_img_index = 0
        self.manual_zoom = False
        self.saved_output_path = None
        if hasattr(self, "btn_crop_ocr"):
            self.btn_crop_ocr.configure(state="normal" if self.image_files else "disabled")
        self.load_preview_image(0)
        self.populate_edit_table(0)

    # ================================
    # RE-OCR & KHOANH VÙNG OCR
    # ================================
    def _clear_pending_crop_ui(self) -> None:
        if getattr(self, "crop_rect_id", None) is not None and hasattr(self, "img_canvas"):
            try:
                self.img_canvas.delete(self.crop_rect_id)
            except (tk.TclError, AttributeError):
                pass
        self.crop_rect_id = None
        self.crop_start_xy = None
        self.pending_crop_canvas_rect = None
        if hasattr(self, "frame_crop_confirm"):
            try:
                self.frame_crop_confirm.pack_forget()
            except (tk.TclError, AttributeError):
                pass
        self._unbind_crop_confirm_keys()

    def _bind_crop_confirm_keys(self) -> None:
        try:
            self.bind("<Return>", self._on_crop_confirm_return)
            self.bind("<Escape>", self._on_crop_cancel_escape)
        except (tk.TclError, AttributeError):
            pass

    def _unbind_crop_confirm_keys(self) -> None:
        try:
            self.unbind("<Return>")
            self.unbind("<Escape>")
        except (tk.TclError, AttributeError):
            pass

    def _on_crop_confirm_return(self, event=None):
        if getattr(self, "pending_crop_canvas_rect", None) is not None and self.is_edit_mode:
            self.confirm_crop_ocr()
            return "break"
        return None

    def _on_crop_cancel_escape(self, event=None):
        if getattr(self, "pending_crop_canvas_rect", None) is not None or getattr(self, "is_crop_mode", False):
            self.cancel_crop_selection()
            return "break"
        return None

    def toggle_crop_mode(self) -> None:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return
        if self.is_crop_mode:
            self._exit_crop_mode()
        else:
            self.is_crop_mode = True
            self._clear_pending_crop_ui()
            self.img_canvas.configure(cursor="crosshair")
            self.btn_crop_ocr.configure(fg_color=BTN_PRIMARY)

    def _exit_crop_mode(self) -> None:
        self.is_crop_mode = False
        self._clear_pending_crop_ui()
        if hasattr(self, "img_canvas"):
            try:
                self.img_canvas.configure(cursor="")
            except (tk.TclError, AttributeError):
                pass
        if hasattr(self, "btn_crop_ocr"):
            try:
                self.btn_crop_ocr.configure(fg_color=BTN_IDLE)
            except (tk.TclError, AttributeError):
                pass

    def _on_canvas_shift_press(self, event) -> None:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return
        if not self.is_crop_mode:
            self.is_crop_mode = True
            self.img_canvas.configure(cursor="crosshair")
            self.btn_crop_ocr.configure(fg_color=BTN_PRIMARY)
        self._on_canvas_crop_press(event)

    def _on_canvas_crop_press(self, event) -> None:
        if not self.is_edit_mode or not self.is_crop_mode or self.is_reocr_running or not self.image_files:
            return
        self._clear_pending_crop_ui()
        cx = self.img_canvas.canvasx(event.x)
        cy = self.img_canvas.canvasy(event.y)
        self.crop_start_xy = (cx, cy)
        self.crop_rect_id = self.img_canvas.create_rectangle(
            cx, cy, cx, cy, outline=BTN_PRIMARY, width=2, dash=(4, 2)
        )

    def _on_canvas_crop_motion(self, event) -> None:
        if not self.is_crop_mode or self.crop_start_xy is None or self.crop_rect_id is None:
            return
        x0, y0 = self.crop_start_xy
        cx = self.img_canvas.canvasx(event.x)
        cy = self.img_canvas.canvasy(event.y)
        self.img_canvas.coords(self.crop_rect_id, x0, y0, cx, cy)

    def _on_canvas_crop_release(self, event) -> None:
        if not self.is_crop_mode or self.crop_start_xy is None or self.crop_rect_id is None:
            return
        x0, y0 = self.crop_start_xy
        cx = self.img_canvas.canvasx(event.x)
        cy = self.img_canvas.canvasy(event.y)
        self.crop_start_xy = None
        rect = (x0, y0, cx, cy)
        meta = getattr(self, "preview_meta", {}) or {}
        crop_box = map_canvas_rect_to_image_box(
            rect,
            meta.get("offset", (0, 0)),
            meta.get("displayed_size", (0, 0)),
            meta.get("orig_size", (0, 0)),
        )
        if crop_box is None:
            self._clear_pending_crop_ui()
            return
        self.pending_crop_canvas_rect = rect
        self.frame_crop_confirm.pack(fill="x", padx=15, pady=(0, 12), after=self.canvas_frame)
        self._bind_crop_confirm_keys()

    def cancel_crop_selection(self) -> None:
        self._exit_crop_mode()

    def confirm_crop_ocr(self) -> None:
        if not self.is_edit_mode or self.is_reocr_running or self.pending_crop_canvas_rect is None:
            return
        meta = getattr(self, "preview_meta", {}) or {}
        crop_box = map_canvas_rect_to_image_box(
            self.pending_crop_canvas_rect,
            meta.get("offset", (0, 0)),
            meta.get("displayed_size", (0, 0)),
            meta.get("orig_size", (0, 0)),
        )
        if crop_box is None:
            self._exit_crop_mode()
            return
        self._run_single_page_ocr_worker(self.current_img_index, crop_box=crop_box)

    def show_reocr_options_menu(self, event=None) -> None:
        if not self.is_edit_mode or self.is_reocr_running:
            return
        menu = tk.Menu(self, tearoff=0)
        main_model = self.combo_model.get()
        menu.add_command(
            label=f"Mặc định (theo cấu hình chính: {main_model})",
            command=lambda: self._set_reocr_overrides(None, None),
        )
        menu.add_separator()
        model_menu = tk.Menu(menu, tearoff=0)
        for m_name in self.model_options:
            prefix = "✓ " if self.reocr_model_override == m_name else "   "
            model_menu.add_command(
                label=f"{prefix}{m_name}",
                command=lambda n=m_name: self._set_reocr_overrides(n, self.reocr_thinking_override),
            )
        menu.add_cascade(label="Chọn Model tạm thời", menu=model_menu)

        active_model = self.reocr_model_override or main_model
        opt = self.model_options.get(active_model)
        if opt is None or opt.supports_thinking:
            think_menu = tk.Menu(menu, tearoff=0)
            for lvl in THINKING_OPTIONS:
                prefix = "✓ " if self.reocr_thinking_override == lvl else "   "
                think_menu.add_command(
                    label=f"{prefix}{lvl}",
                    command=lambda lv=lvl: self._set_reocr_overrides(self.reocr_model_override, lv),
                )
            menu.add_cascade(label="Chọn Thinking Level", menu=think_menu)

        try:
            if event is not None:
                menu.tk_popup(event.x_root, event.y_root)
            else:
                bx = self.btn_reocr_menu.winfo_rootx()
                by = self.btn_reocr_menu.winfo_rooty() + self.btn_reocr_menu.winfo_height()
                menu.tk_popup(bx, by)
        finally:
            menu.grab_release()

    def _set_reocr_overrides(self, model_name: str | None, thinking_level: str | None) -> None:
        self.reocr_model_override = model_name
        self.reocr_thinking_override = thinking_level

    def _set_reocr_busy(self, busy: bool) -> None:
        self.is_reocr_running = busy
        state = "disabled" if busy else "normal"
        if hasattr(self, "lbl_reocr_status"):
            self.lbl_reocr_status.configure(text="Đang OCR..." if busy else "")
        for attr in (
            "btn_move_up", "btn_move_down", "btn_add_box", "btn_del_box", "btn_reset",
            "btn_reocr", "btn_reocr_menu", "btn_save_draft", "btn_cancel_edit", "btn_done",
            "btn_crop_ocr", "btn_prev", "btn_next",
        ):
            widget = getattr(self, attr, None)
            if widget is not None:
                try:
                    widget.configure(state=state)
                except (tk.TclError, AttributeError):
                    pass
        if busy:
            for attr in ("btn_undo", "btn_redo"):
                widget = getattr(self, attr, None)
                if widget is not None:
                    widget.configure(state="disabled")
        else:
            self._update_undo_redo_buttons()
            idx = self.current_img_index
            if hasattr(self, "btn_prev"):
                self.btn_prev.configure(state="normal" if idx > 0 else "disabled")
            if hasattr(self, "btn_next"):
                self.btn_next.configure(state="normal" if idx < len(self.image_files) - 1 else "disabled")
        for row in self.edit_rows:
            try:
                row["entry"].configure(state=state)
            except (tk.TclError, AttributeError):
                pass

    def trigger_reocr_current_page(self) -> None:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return
        self._run_single_page_ocr_worker(self.current_img_index, crop_box=None)

    def _run_single_page_ocr_worker(self, page_idx: int, crop_box: tuple[int, int, int, int] | None = None) -> None:
        api_key = self.entry_api.get().strip()
        if not self._validate_api_key(api_key, "Re-OCR"):
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        base_cfg = self._build_runtime_config()
        model_name = self.reocr_model_override or base_cfg.model
        opt = self.model_options.get(model_name)
        supports_thinking = opt.supports_thinking if opt is not None else True
        thinking = (
            THINKING_UNSUPPORTED_LABEL
            if not supports_thinking
            else (self.reocr_thinking_override or base_cfg.thinking_level)
        )
        cfg = RuntimeBatchConfig(
            api_key=base_cfg.api_key,
            model=model_name,
            thinking_level=thinking,
            num_threads=1,
            supports_thinking=supports_thinking,
            api_mode=base_cfg.api_mode,
            prompt_mode=base_cfg.prompt_mode,
        )
        img_path = self.image_files[page_idx]
        self._set_reocr_busy(True)

        def _worker() -> None:
            last_exc: Exception | None = None
            result_items: list[dict] | None = None
            try:
                if crop_box is not None:
                    img_bytes, mime_type = prepare_cropped_image_bytes(img_path, crop_box)
                else:
                    img_bytes, mime_type = prepare_image_bytes(img_path, OCR_TARGET_SIZE)
                image_part = types.Part.from_bytes(data=img_bytes, mime_type=mime_type)
                client = create_genai_client(cfg.api_key, api_mode=cfg.api_mode, genai_module=genai)
                config_kwargs = {
                    "temperature": 0.0,
                    "response_mime_type": "application/json",
                    "response_schema": list[str],
                    "safety_settings": SAFETY_SETTINGS,
                }
                thinking_kwargs = build_thinking_config_kwargs(cfg.thinking_level, cfg.supports_thinking)
                if thinking_kwargs:
                    config_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)

                prompt_text = get_ocr_prompt(cfg.prompt_mode, is_region=crop_box is not None)
                for attempt in range(3):
                    try:
                        response = client.models.generate_content(
                            model=cfg.model,
                            contents=[image_part, prompt_text],
                            config=types.GenerateContentConfig(**config_kwargs),
                        )
                        raw_texts = parse_ocr_response_texts(response.text)
                        result_items = [{"id": i + 1, "text": t} for i, t in enumerate(raw_texts)]
                        last_exc = None
                        break
                    except Exception as exc:
                        last_exc = exc
                        if is_fatal_api_error(exc) or attempt >= 2:
                            break
                        time.sleep(float(attempt + 1))
            except Exception as exc:
                last_exc = exc

            def _finish_on_ui() -> None:
                try:
                    if last_exc is not None or result_items is None:
                        safe_msg = _sanitize_error_message(str(last_exc or "Unknown error"), cfg.api_key)
                        messagebox.showerror("Lỗi OCR", f"Không thể OCR lại: {safe_msg}")
                        return
                    if not self.is_edit_mode or self.current_img_index != page_idx:
                        return
                    if crop_box is not None:
                        texts = [it["text"] for it in result_items if str(it.get("text", "")).strip()]
                        if not texts:
                            messagebox.showinfo("Khoanh vùng OCR", "Không phát hiện chữ trong vùng đã chọn.")
                            return
                        updated, first_new = append_edit_items(self._get_live_edit_items(), texts)
                        self.ocr_results[page_idx] = updated
                        self.populate_edit_table(page_idx, select_default=False)
                        if first_new >= 0:
                            self.select_row(first_new, cursor_to_start=True)
                        self._record_structural_snapshot()
                    else:
                        self.ocr_results[page_idx] = renumber_edit_items(result_items)
                        self.populate_edit_table(page_idx)
                        self._record_structural_snapshot()
                finally:
                    if crop_box is not None:
                        self._exit_crop_mode()
                    self._set_reocr_busy(False)

            self.after(0, _finish_on_ui)

        threading.Thread(target=_worker, daemon=True).start()

    # ================================
    # LƯU NHÁP, XUẤT FILE & HỦY
    # ================================
    def save_draft_export(self, force_save_as: bool = False) -> bool:
        if not self.is_edit_mode or self.is_reocr_running or not self.image_files:
            return False
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        if force_save_as or self.saved_output_path is None:
            default_path = self.output_file or build_default_export_path(self.image_files)
            selected = filedialog.asksaveasfilename(
                title="Lưu kết quả OCR",
                initialdir=str(default_path.parent),
                initialfile=default_path.name,
                defaultextension=".txt",
                filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
            )
            if not selected:
                return False
            chosen = Path(selected)
        else:
            chosen = self.saved_output_path

        try:
            content = format_chapter_export_text(self.image_files, self.ocr_results)
            chosen.write_text(content, encoding="utf-8")
            self.saved_output_path = chosen
            self.output_file = chosen
            if hasattr(self, "btn_save_draft"):
                self.btn_save_draft.configure(text="Saved ✓")
                self.after(1500, lambda: self.btn_save_draft.configure(text="Save") if hasattr(self, "btn_save_draft") else None)
            return True
        except Exception as exc:
            messagebox.showerror("Save Error", str(exc))
            return False

    def finish_editing(self):
        if self.is_reocr_running:
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        if self.saved_output_path is None:
            if not self.save_draft_export(force_save_as=True):
                return
        else:
            try:
                content = format_chapter_export_text(self.image_files, self.ocr_results)
                self.saved_output_path.write_text(content, encoding="utf-8")
                self.output_file = self.saved_output_path
            except Exception as e:
                messagebox.showerror("Save Error", str(e))
                return

        if getattr(self, "active_checkpoint_file", None) is not None:
            clear_checkpoint(self.active_checkpoint_file, on_error=self.log)
            self.active_checkpoint_file = None

        messagebox.showinfo("Thành công", f"File saved: {self.output_file}")
        if self.output_file.parent.exists():
            os.startfile(self.output_file.parent)
        self.exit_edit_mode(cancelled=False)

    def cancel_editing(self) -> None:
        if self.is_reocr_running:
            return
        self._flush_typing_snapshot()
        self.save_current_edit_text()
        choice = messagebox.askyesnocancel(
            "Hủy xuất file",
            "Bạn muốn xử lý kết quả chỉnh sửa như thế nào?\n\n"
            "• Yes: Lưu & Thoát\n"
            "• No: Thoát không xuất\n"
            "• Cancel: Quay lại",
        )
        if choice is True:
            self.finish_editing()
        elif choice is False:
            self.exit_edit_mode(cancelled=True)

    def exit_edit_mode(self, cancelled: bool = False):
        self.is_edit_mode = False
        self._exit_crop_mode()
        self._clear_edit_histories()
        self.saved_output_path = None
        if hasattr(self, "btn_crop_ocr"):
            self.btn_crop_ocr.configure(state="disabled")
            
        self.frame_top_loader.pack(fill="x", padx=15, pady=(12, 0), before=self.frame_controls)
        self.frame_edit.pack_forget()
        self.frame_setup.pack(expand=True, fill="both")
        
        self.lbl_status_main.configure(text="Ready" if cancelled else "Complete", text_color=TEXT_MAIN)
        self.progress_bar.set(0.0 if cancelled else 1.0)
        self.btn_start.configure(state="normal", text="Start OCR", fg_color=BTN_PRIMARY, text_color=TEXT_MAIN)
        self.btn_pause.configure(state="disabled", text="Pause", fg_color=BTN_IDLE)
        self.load_preview_image(self.current_img_index)

def main():
    app = ObyGApp()
    app.mainloop()


if __name__ == "__main__":
    main()