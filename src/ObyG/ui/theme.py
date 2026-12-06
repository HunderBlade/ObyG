"""Pure UI theme color, font, and layout constants for ObyG."""

BG_MAIN = "#0B132B"
BG_PANEL = "#1C2541"
BG_INPUT = "#070D1F"
BORDER = "#3A506B"
TEXT_MAIN = "#EDF2F7"
TEXT_MUTED = "#9DB2CE"
TEXT_ON_ACCENT = "#0B132B"
BTN_IDLE = "#263554"
BTN_HOVER = "#3A506B"
ROW_SELECTED = "#3A506B"
BTN_PRIMARY = "#5BC0BE"
BTN_PR_HOVER = "#73D0CE"
STATUS_WARN = "#FACC15"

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


def menu_style(widget=None) -> dict:
    """tk.Menu options: app colors and a readable font scaled by CustomTkinter's DPI/window scaling."""
    scaling = 1.0
    if widget is not None:
        try:
            import customtkinter as ctk

            scaling = float(ctk.ScalingTracker.get_widget_scaling(widget))
        except Exception:
            scaling = 1.0
    return {
        "tearoff": 0,
        # negative size = pixels, the same unit CustomTkinter uses for its scaled fonts
        "font": (FONT_FAMILY_UI, -max(FONT_MENU_SIZE, int(round(FONT_MENU_SIZE * scaling)))),
        "bg": BG_INPUT,
        "fg": TEXT_MAIN,
        "activebackground": BTN_HOVER,
        "activeforeground": TEXT_MAIN,
        "borderwidth": 1,
    }
