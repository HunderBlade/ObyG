"""Pure UI theme color, font, and layout constants for ObyG."""

BG_MAIN = ("#F9F7F7", "#0B132B")
BG_PANEL = ("#DBE2EF", "#1C2541")
BG_INPUT = ("#F9F7F7", "#070D1F")
BORDER = ("#B8C7DF", "#3A506B")
TEXT_MAIN = ("#112D4E", "#EDF2F7")
TEXT_MUTED = ("#3E5472", "#9DB2CE")
TEXT_ON_ACCENT = ("#F9F7F7", "#0B132B")
BTN_IDLE = ("#C9D6EA", "#263554")
BTN_HOVER = ("#B4C6E0", "#3A506B")
ROW_SELECTED = ("#C5D7EE", "#3A506B")
BTN_PRIMARY = ("#3F72AF", "#5BC0BE")
BTN_PR_HOVER = ("#112D4E", "#73D0CE")
STATUS_WARN = ("#B45309", "#FACC15")

LOG_COLOR_SUCCESS = ("#15803D", "#4ade80")
LOG_COLOR_WARN = ("#B45309", "#facc15")
LOG_COLOR_ERROR = ("#B91C1C", "#f87171")
LOG_COLOR_MUTED = ("#3E5472", "#94a3b8")
RUBY_SELECTION_FILL = ("#9BC0E6", "#2B6A7A")

CORNER_PANEL = 10
CORNER = 6
CORNER_SM = 4

FONT_FAMILY_UI = "Segoe UI"
FONT_TITLE = (FONT_FAMILY_UI, 13, "bold")
FONT_SECTION = (FONT_FAMILY_UI, 12, "bold")
FONT_BODY = (FONT_FAMILY_UI, 12)
FONT_CAPTION = (FONT_FAMILY_UI, 11)
FONT_BUTTON = (FONT_FAMILY_UI, 12)
FONT_BUTTON_BOLD = (FONT_FAMILY_UI, 12, "bold")
FONT_MONO = ("Consolas", 12)
FONT_VI = (FONT_FAMILY_UI, 14)
FONT_EDITOR = (FONT_FAMILY_UI, 17)   # same size as the lines in the furigana view
FONT_JP = FONT_EDITOR
EXPORT_CHOICES = ("Xuất chữ thuần", "Xuất kèm furigana")   # what the saved .txt holds; chosen beside the save buttons
RUBY_STRIP = 11   # room every edit row keeps above its text, so showing furigana moves nothing
# tk.Menu is not scaled by CustomTkinter, so popup menus get an explicit font scaled like the rest of the UI.
FONT_MENU_SIZE = 13


def current_theme_mode() -> str:
    """Return the active CustomTkinter appearance mode ('light' or 'dark')."""
    try:
        import customtkinter as ctk

        if str(ctk.get_appearance_mode()).strip().lower() == "light":
            return "light"
    except Exception:
        pass
    return "dark"


def resolve_color(color: str | tuple[str, str], mode: str | None = None) -> str:
    """Resolve a (light, dark) color tuple or hex string to a single Tk hex color."""
    if isinstance(color, (tuple, list)) and len(color) == 2:
        active = (mode or current_theme_mode()).strip().lower()
        return str(color[0] if active == "light" else color[1])
    return str(color)


def menu_style(widget=None) -> dict:
    """tk.Menu options: app colors and a readable font scaled by CustomTkinter's DPI/window scaling."""
    scaling = 1.0
    if widget is not None:
        try:
            import customtkinter as ctk

            scaling = float(ctk.ScalingTracker.get_widget_scaling(widget))
        except Exception:
            scaling = 1.0
    bg = resolve_color(BG_INPUT)
    fg = resolve_color(TEXT_MAIN)
    hover = resolve_color(BTN_HOVER)
    return {
        "tearoff": 0,
        # negative size = pixels, the same unit CustomTkinter uses for its scaled fonts
        "font": (FONT_FAMILY_UI, -max(FONT_MENU_SIZE, int(round(FONT_MENU_SIZE * scaling)))),
        "bg": bg,
        "fg": fg,
        "activebackground": hover,
        "activeforeground": fg,
        "borderwidth": 1,
    }
