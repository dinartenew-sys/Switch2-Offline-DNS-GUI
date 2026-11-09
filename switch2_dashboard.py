"""Dashboard widgets for real-time status display."""

import tkinter as tk
from switch2_theme_enhanced import get_color, color_success, color_warning, color_error

class StatusIndicator(tk.Frame):
    """Colored status indicator with label and value."""

    def __init__(self, parent, label_text, initial_status="unknown", **kwargs):
        super().__init__(parent, bg=get_color("panel"), **kwargs)
        self.label_text = label_text
        self.status = initial_status

        # Label
        self.label = tk.Label(
            self, text=label_text, font=("Segoe UI", 10, "bold"),
            bg=get_color("panel"), fg=get_color("text")
        )
        self.label.pack(anchor="w", pady=(0, 3))

        # Status row
        status_frame = tk.Frame(self, bg=get_color("panel"))
        status_frame.pack(anchor="w", fill="x")

        # Indicator dot
        self.indicator = tk.Canvas(
            status_frame, width=12, height=12, bg=get_color("panel"),
            highlightthickness=0, relief="flat", bd=0
        )
        self.indicator.pack(side="left", padx=(0, 6))

        # Status text
        self.status_label = tk.Label(
            status_frame, text="Checking…", font=("Segoe UI", 9),
            bg=get_color("panel"), fg=get_color("text_secondary")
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


class StatCard(tk.Frame):
    """Card showing a statistic with label and value."""

    def __init__(self, parent, label_text, initial_value="0", **kwargs):
        super().__init__(parent, bg=get_color("log_bg"), relief="flat", bd=1,
                        highlightthickness=1, highlightbackground=get_color("border"),
                        **kwargs)
        self.label_text = label_text
        self.value = initial_value

        # Padding frame
        inner = tk.Frame(self, bg=get_color("log_bg"), padx=8, pady=6)
        inner.pack(fill="both", expand=True)

        # Label
        tk.Label(
            inner, text=label_text, font=("Segoe UI", 8),
            bg=get_color("log_bg"), fg=get_color("text_secondary")
        ).pack(anchor="w")

        # Value
        self.value_label = tk.Label(
            inner, text=initial_value, font=("Segoe UI", 14, "bold"),
            bg=get_color("log_bg"), fg=get_color("accent")
        )
        self.value_label.pack(anchor="w", pady=(2, 0))

    def set_value(self, value):
        """Update the displayed value."""
        self.value = str(value)
        self.value_label.configure(text=self.value)


class Dashboard(tk.Frame):
    """Status dashboard showing setup checks and network stats."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, bg=get_color("panel"), padx=12, pady=10, **kwargs)

        # Title
        title = tk.Label(
            self, text="Status Dashboard",
            font=("Segoe UI", 12, "bold"),
            bg=get_color("panel"), fg=get_color("text")
        )
        title.pack(anchor="w", pady=(0, 8))

        # Setup checks section
        setup_frame = tk.LabelFrame(
            self, text="Setup Status", font=("Segoe UI", 10, "bold"),
            bg=get_color("panel"), fg=get_color("text"),
            bd=1, relief="flat", highlightthickness=0, padx=8, pady=8
        )
        setup_frame.pack(fill="x", pady=(0, 10))

        self.indicators = {}
        for check_name in ["Ethernet", "Default Routes", "Firewall"]:
            indicator = StatusIndicator(setup_frame, check_name)
            indicator.pack(fill="x", pady=(0, 6))
            self.indicators[check_name] = indicator

        # Stats section
        stats_frame = tk.LabelFrame(
            self, text="Session Statistics", font=("Segoe UI", 10, "bold"),
            bg=get_color("panel"), fg=get_color("text"),
            bd=1, relief="flat", highlightthickness=0, padx=8, pady=8
        )
        stats_frame.pack(fill="x")

        # Grid of stat cards
        stats_grid = tk.Frame(stats_frame, bg=get_color("panel"))
        stats_grid.pack(fill="x")
        stats_grid.columnconfigure((0, 1), weight=1, uniform="stat")

        self.stat_cards = {}
        stats = [
            ("DNS Queries", "0"),
            ("HTTP Requests", "0"),
            ("Blocked Domains", "0"),
            ("Uptime", "00:00"),
        ]

        for idx, (label, initial) in enumerate(stats):
            row = idx // 2
            col = idx % 2
            card = StatCard(stats_grid, label, initial)
            card.grid(row=row, column=col, sticky="ew", padx=(0 if col == 0 else 4, 0),
                     pady=(0 if row == 0 else 4, 0))
            self.stat_cards[label] = card

    def update_indicator(self, name, status, text=None):
        """Update a status indicator."""
        if name in self.indicators:
            self.indicators[name].update_status(status, text)

    def update_stat(self, label, value):
        """Update a stat card value."""
        if label in self.stat_cards:
            self.stat_cards[label].set_value(value)

    def update_all_indicators(self, results):
        """Update all indicators from setup_results dict."""
        for name, (status, detail) in results.items():
            if name in self.indicators:
                self.update_indicator(name, status, detail)
