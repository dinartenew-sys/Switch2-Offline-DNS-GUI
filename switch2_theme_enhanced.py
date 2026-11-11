"""Enhanced theme system with dark/light mode and improved color palette."""

from pathlib import Path
import json

# Enhanced color palette - modern, accessible
COLORS_DARK = {
    "bg": "#101722",
    "panel": "#192432",
    "log_bg": "#0D1520",
    "text": "#F0F4F8",
    "text_secondary": "#B0BED0",
    "border": "#33465A",
    "success": "#4ADE80",
    "warning": "#F8D08C",
    "error": "#FFABAB",
    "info": "#60A5FA",
    "accent": "#66E0CA",
    "accent_hover": "#8FEBDA",
    "accent_text": "#0D1520",
    "button": "#26364A",
    "button_hover": "#33485F",
    "button_active": "#3A5068",
    "button_disabled": "#1A2533",
    "button_border": "#34485E",
    "text_disabled": "#5E6E80",
    "entry_disabled": "#141D29",
    "notice_bg": "#30291F",
    "selection": "#36546E",
    "timestamp": "#8296AB",
    "chip_bg": "#1E2B3A",
    "pass_bg": "#163A36",
    "warn_bg": "#3A3122",
    "fail_bg": "#40252A",
    "unknown_bg": "#243243",
}

COLORS_LIGHT = {
    "bg": "#F8FAFC",
    "panel": "#FFFFFF",
    "log_bg": "#F1F5F9",
    "text": "#0F1419",
    "text_secondary": "#64748B",
    "border": "#E2E8F0",
    "success": "#22C55E",
    "warning": "#B45309",
    "error": "#EF4444",
    "info": "#3B82F6",
    "accent": "#14B8A6",
    "accent_hover": "#0D9488",
    "accent_text": "#FFFFFF",
    "button": "#E2E8F0",
    "button_hover": "#CBD5E1",
    "button_active": "#B6C2D2",
    "button_disabled": "#EEF2F6",
    "button_border": "#CBD5E1",
    "text_disabled": "#94A3B8",
    "entry_disabled": "#F1F5F9",
    "notice_bg": "#FEF3C7",
    "selection": "#BFDBFE",
    "timestamp": "#64748B",
    "chip_bg": "#EEF2F6",
    "pass_bg": "#CCFBF1",
    "warn_bg": "#FEF3C7",
    "fail_bg": "#FEE2E2",
    "unknown_bg": "#E2E8F0",
}

class Theme:
    def __init__(self):
        self.mode = "dark"
        self.load_preference()

    def load_preference(self):
        """Load user theme preference from file."""
        try:
            prefs_file = Path.home() / ".switch2_prefs.json"
            if prefs_file.exists():
                prefs = json.loads(prefs_file.read_text())
                self.mode = prefs.get("theme_mode", "dark")
        except Exception:
            pass

    def save_preference(self):
        """Save user theme preference."""
        try:
            prefs_file = Path.home() / ".switch2_prefs.json"
            prefs = {}
            if prefs_file.exists():
                prefs = json.loads(prefs_file.read_text())
            prefs["theme_mode"] = self.mode
            prefs_file.write_text(json.dumps(prefs))
        except Exception:
            pass

    def toggle(self):
        """Toggle between dark and light mode."""
        self.mode = "light" if self.mode == "dark" else "dark"
        self.save_preference()

    def get(self, key, default="#000000"):
        """Get color for current theme."""
        colors = COLORS_DARK if self.mode == "dark" else COLORS_LIGHT
        return colors.get(key, default)


# Global theme instance
_theme = Theme()

def get_theme() -> Theme:
    """Get the global theme instance."""
    return _theme

def get_color(key: str, default: str = "#000000") -> str:
    """Get color from current theme."""
    return _theme.get(key, default)

# Backward compatibility - map old names to new theme
BG = get_color("bg")
PANEL = get_color("panel")
LOG_BG = get_color("log_bg")
TEXT = get_color("text")
MUTED = get_color("text_secondary")
ACCENT = get_color("accent")
BORDER = get_color("border")
AMBER = get_color("warning")
RED = get_color("error")
ACCENT_HOVER = get_color("accent_hover")
ACCENT_TEXT = get_color("accent_text")
BUTTON = get_color("button")
BUTTON_HOVER = get_color("button_hover")
BUTTON_ACTIVE = get_color("button_active")
BUTTON_DISABLED = get_color("button_disabled")
BUTTON_BORDER = get_color("button_border")
TEXT_DISABLED = get_color("text_disabled")
ENTRY_DISABLED = get_color("entry_disabled")
NOTICE_BG = get_color("notice_bg")
SELECTION = get_color("selection")
TIMESTAMP = get_color("timestamp")
CHIP_BG = get_color("chip_bg")
# Status pills: (text colour, background) per setup state.
PILL = {
    "pass": (ACCENT, get_color("pass_bg")),
    "warn": (AMBER, get_color("warn_bg")),
    "fail": (RED, get_color("fail_bg")),
    "unknown": (MUTED, get_color("unknown_bg")),
}
