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
    "button": "#26364A",
    "button_active": "#3A5068",
}

COLORS_LIGHT = {
    "bg": "#F8FAFC",
    "panel": "#FFFFFF",
    "log_bg": "#F1F5F9",
    "text": "#0F1419",
    "text_secondary": "#64748B",
    "border": "#E2E8F0",
    "success": "#22C55E",
    "warning": "#EAB308",
    "error": "#EF4444",
    "info": "#3B82F6",
    "accent": "#14B8A6",
    "button": "#E2E8F0",
    "button_active": "#CBD5E1",
}

class Theme:
    def __init__(self):
        self.mode = "dark"
        self.load_preference()
        self.listeners = []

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
        self.notify_listeners()

    def add_listener(self, callback):
        """Register callback for theme changes."""
        self.listeners.append(callback)

    def notify_listeners(self):
        """Notify all listeners of theme change."""
        for callback in self.listeners:
            callback()

    def get(self, key, default="#000000"):
        """Get color for current theme."""
        colors = COLORS_DARK if self.mode == "dark" else COLORS_LIGHT
        return colors.get(key, default)

    def get_bg(self):
        return self.get("bg")

    def get_panel(self):
        return self.get("panel")

    def get_text(self):
        return self.get("text")

    def get_accent(self):
        return self.get("accent")


# Global theme instance
_theme = Theme()

def get_theme() -> Theme:
    """Get the global theme instance."""
    return _theme

def get_color(key: str, default: str = "#000000") -> str:
    """Get color from current theme."""
    return _theme.get(key, default)

# Status color shortcuts
def color_success():
    return get_color("success")

def color_warning():
    return get_color("warning")

def color_error():
    return get_color("error")

def color_info():
    return get_color("info")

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
