"""Save the Activity log to a text file."""

from datetime import datetime
from tkinter import filedialog, messagebox


def save_log_text(lines, parent):
    """Ask where to save, write the log as plain text, and report the result.

    The main window is the dialogs' parent, so no second Tk interpreter is created
    just to host them. Returns True when a file was written.
    """
    filename = filedialog.asksaveasfilename(
        parent=parent,
        defaultextension=".txt",
        filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        initialfile=f"switch2_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
    )
    if not filename:
        return False
    try:
        with open(filename, "w", encoding="utf-8") as file:
            file.write("\n".join(lines))
    except OSError:
        messagebox.showerror("Export failed", f"Could not write the log to:\n{filename}", parent=parent)
        return False
    messagebox.showinfo("Export Successful", f"Log exported to:\n{filename}", parent=parent)
    return True
