"""Advanced log utilities: filtering, export, and colorization."""

import tkinter as tk
from tkinter import filedialog, messagebox
from datetime import datetime
from pathlib import Path


class LogColorizer:
    """Applies colors to log messages based on type."""

    TAG_COLORS = {
        "DNS": "#66E0CA",      # Teal
        "HTTP": "#A5B4FC",     # Indigo
        "ERROR": "#F87171",    # Red
        "WARN": "#FBBF24",     # Amber
        "INFO": "#60A5FA",     # Blue
        "DIAG": "#C084FC",     # Purple
    }

    @staticmethod
    def colorize_line(line):
        """Detect message type from line and return tag."""
        upper = line.upper()
        for key in LogColorizer.TAG_COLORS:
            if key in upper:
                return key
        return None

    @staticmethod
    def setup_tags(text_widget):
        """Configure color tags on a Text widget."""
        for tag, color in LogColorizer.TAG_COLORS.items():
            text_widget.tag_configure(tag, foreground=color)
        text_widget.tag_configure("time", foreground="#9AAEC3")
        text_widget.tag_configure("console", foreground="#66E0CA")


class LogFilter:
    """Filters log lines based on criteria."""

    def __init__(self):
        self.search_text = ""
        self.msg_types = {"DNS", "HTTP", "ERROR", "WARN", "INFO", "DIAG"}
        self.show_timestamps = True

    def set_search(self, text):
        """Set search filter text."""
        self.search_text = text.lower()

    def set_message_types(self, types):
        """Set which message types to show."""
        self.msg_types = types

    def matches(self, line):
        """Check if line matches current filter criteria."""
        # Search text filter
        if self.search_text and self.search_text not in line.lower():
            return False

        # Message type filter
        line_upper = line.upper()
        if not any(mtype in line_upper for mtype in self.msg_types):
            return False

        return True

    def filter_lines(self, lines):
        """Filter list of log lines."""
        return [line for line in lines if self.matches(line)]


class LogExporter:
    """Export logs in various formats."""

    @staticmethod
    def to_csv(lines, filepath):
        """Export logs as CSV."""
        try:
            import csv
            with open(filepath, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(["Timestamp", "Type", "Message"])

                for line in lines:
                    # Simple parsing: extract type and message
                    parts = line.split("  ", 1)
                    timestamp = parts[0] if len(parts) > 1 else ""
                    message = parts[1] if len(parts) > 1 else line

                    # Detect type
                    msg_type = "OTHER"
                    for type_name in ["DNS", "HTTP", "ERROR", "WARN", "INFO", "DIAG"]:
                        if type_name in message.upper():
                            msg_type = type_name
                            break

                    writer.writerow([timestamp, msg_type, message])
            return True
        except Exception as e:
            return False

    @staticmethod
    def to_txt(lines, filepath):
        """Export logs as plain text."""
        try:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write('\n'.join(lines))
            return True
        except Exception as e:
            return False

    @staticmethod
    def export(lines, format_type="txt"):
        """Show file dialog and export logs."""
        root = tk.Tk()
        root.withdraw()

        if format_type == "csv":
            filename = filedialog.asksaveasfilename(
                defaultextension=".csv",
                filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
                initialfile=f"switch2_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            )
            if filename:
                success = LogExporter.to_csv(lines, filename)
        else:
            filename = filedialog.asksaveasfilename(
                defaultextension=".txt",
                filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
                initialfile=f"switch2_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            )
            if filename:
                success = LogExporter.to_txt(lines, filename)

        root.destroy()

        if filename and success:
            messagebox.showinfo("Export Successful", f"Log exported to:\n{filename}")
            return True
        return False


class LogBuffer:
    """Manages log buffer with rotation and deduplication."""

    def __init__(self, max_lines=1000):
        self.max_lines = max_lines
        self.lines = []
        self.duplicates = {}  # Track recent duplicates for dedup

    def add(self, line):
        """Add a line to the buffer."""
        # Check for exact duplicate within last 10 lines
        recent = self.lines[-10:] if len(self.lines) >= 10 else self.lines
        if line not in recent:
            self.lines.append(line)

            # Rotate if needed
            if len(self.lines) > self.max_lines:
                self.lines = self.lines[-self.max_lines:]

    def get_all(self):
        """Get all buffered lines."""
        return self.lines.copy()

    def clear(self):
        """Clear the buffer."""
        self.lines = []
        self.duplicates = {}

    def get_stats(self):
        """Get statistics about the buffer."""
        return {
            "total_lines": len(self.lines),
            "dns_count": sum(1 for line in self.lines if "DNS" in line.upper()),
            "http_count": sum(1 for line in self.lines if "HTTP" in line.upper()),
            "error_count": sum(1 for line in self.lines if "ERROR" in line.upper()),
        }


class LogPanel(tk.Frame):
    """Enhanced log panel with filter bar and export."""

    def __init__(self, parent, text_widget, **kwargs):
        super().__init__(parent, **kwargs)
        self.text_widget = text_widget
        self.filter = LogFilter()
        self.buffer = LogBuffer()

        # Filter bar
        filter_bar = tk.Frame(self)
        filter_bar.pack(fill="x", padx=8, pady=(0, 6))

        tk.Label(filter_bar, text="Filter:", font=("Segoe UI", 9)).pack(side="left", padx=(0, 6))

        # Search entry
        self.search_var = tk.StringVar()
        self.search_var.trace("w", self._on_search_change)
        search = tk.Entry(filter_bar, textvariable=self.search_var, width=20, font=("Segoe UI", 9))
        search.pack(side="left", padx=(0, 10))

        # Message type checkboxes
        for msg_type in ["DNS", "HTTP", "ERROR", "WARN"]:
            var = tk.BooleanVar(value=True)
            check = tk.Checkbutton(
                filter_bar, text=msg_type, variable=var,
                command=self._on_type_change, font=("Segoe UI", 9)
            )
            check.pack(side="left", padx=(0, 4))
            if not hasattr(self, 'type_vars'):
                self.type_vars = {}
            self.type_vars[msg_type] = var

        # Export button
        tk.Button(
            filter_bar, text="Export", command=self._export_logs,
            font=("Segoe UI", 9), relief="flat", bd=0, padx=8, pady=2
        ).pack(side="right")

    def _on_search_change(self, *args):
        """Handle search text change."""
        self.filter.set_search(self.search_var.get())
        self._apply_filter()

    def _on_type_change(self):
        """Handle message type checkbox change."""
        types = {mtype for mtype, var in self.type_vars.items() if var.get()}
        self.filter.set_message_types(types)
        self._apply_filter()

    def _apply_filter(self):
        """Apply current filter to log display."""
        # This would be called from main GUI to re-display filtered logs
        pass

    def _export_logs(self):
        """Export current logs."""
        lines = self.buffer.get_all()
        LogExporter.export(lines, "txt")

    def add_log_line(self, line):
        """Add a line to the log buffer."""
        self.buffer.add(line)
