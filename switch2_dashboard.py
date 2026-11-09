"""Dashboard widgets for real-time status display."""

import tkinter as tk
from switch2_theme_enhanced import get_color, color_success, color_warning, color_error

class StatusIndicator(tk.Frame):
    """Colored status indicator with label and value."""

    def __init__(self, parent, label_text, initial_status="unknown", **kwargs):
        super().__init__(parent, bg=get_color("log_bg"), relief="flat", bd=1,
                        highlightthickness=1, highlightbackground=get_color("border"),
                        padx=10, pady=8, **kwargs)
        self.label_text = label_text
        self.status = initial_status

        # Label
        self.label = tk.Label(
            self, text=label_text, font=("Segoe UI", 9, "bold"),
            bg=get_color("log_bg"), fg=get_color("text_secondary")
        )
        self.label.pack(anchor="w", pady=(0, 4))

        # Status row
        status_frame = tk.Frame(self, bg=get_color("log_bg"))
        status_frame.pack(anchor="w", fill="x")

        # Indicator dot (larger, more visible)
        self.indicator = tk.Canvas(
            status_frame, width=16, height=16, bg=get_color("log_bg"),
            highlightthickness=0, relief="flat", bd=0
        )
        self.indicator.pack(side="left", padx=(0, 8))

        # Status text (larger)
        self.status_label = tk.Label(
            status_frame, text="Checking…", font=("Segoe UI", 10, "bold"),
            bg=get_color("log_bg"), fg=get_color("text")
        )
        self.status_label.pack(side="left", fill="x", expand=True)

        self.update_status(initial_status)

    def update_status(self, status, text=None):
        """Update indicator status (success, warning, error, unknown)."""
        self.status = status

        # Color map
        colors = {
            "success": (color_success(), "✓"),
            "warning": (color_warning(), "⚠"),
            "error": (color_error(), "✗"),
            "unknown": (get_color("text_secondary"), "◯"),
        }

        color, symbol = colors.get(status, (get_color("text_secondary"), "?"))

        # Draw indicator
        self.indicator.delete("all")
        self.indicator.create_oval(1, 1, 11, 11, fill=color, outline=color)

        # Update text
        status_names = {
            "success": "OK",
            "warning": "CHECK",
            "error": "FIX",
            "unknown": "CHECKING",
        }

        if text is None:
            text = status_names.get(status, status)

        self.status_label.configure(text=text, fg=color)


class Dashboard(tk.Frame):
    """Status dashboard showing setup checks and network stats."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, bg=get_color("panel"), relief="flat", bd=0,
                        padx=0, pady=0, **kwargs)

        # Header with gradient effect (dark accent bar)
        header = tk.Frame(self, bg=get_color("log_bg"), height=50)
        header.pack(fill="x", padx=0, pady=0)
        header.pack_propagate(False)

        title = tk.Label(
            header, text="📊 Status Dashboard",
            font=("Segoe UI", 13, "bold"),
            bg=get_color("log_bg"), fg=get_color("accent")
        )
        title.pack(anchor="w", padx=12, pady=10)

        # Content container
        content = tk.Frame(self, bg=get_color("panel"), padx=12, pady=10)
        content.pack(fill="both", expand=True)

        # Setup checks section
        setup_frame = tk.LabelFrame(
            content, text="🔧 Setup Status", font=("Segoe UI", 11, "bold"),
            bg=get_color("panel"), fg=get_color("text"),
            bd=0, relief="flat", highlightthickness=1, highlightbackground=get_color("border"),
            padx=10, pady=10
        )
        setup_frame.pack(fill="x", pady=(0, 12))

        self.indicators = {}
        for check_name in ["Ethernet", "Default Routes", "Firewall"]:
            indicator = StatusIndicator(setup_frame, check_name)
            indicator.pack(fill="x", pady=(0, 8))
            self.indicators[check_name] = indicator


    def update_indicator(self, name, status, text=None):
        """Update a status indicator."""
        if name in self.indicators:
            self.indicators[name].update_status(status, text)


    def update_all_indicators(self, results):
        """Update all indicators from setup_results dict."""
        for name, (status, detail) in results.items():
            if name in self.indicators:
                self.update_indicator(name, status, detail)
