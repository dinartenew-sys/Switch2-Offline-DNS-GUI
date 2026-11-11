"""Session log files with size limits, best-effort redaction, and saving text."""

import re
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

MAX_LOG_SESSIONS = 20
# One session file is split into numbered parts past this size, and the whole log
# folder is kept under MAX_LOG_FOLDER_BYTES by deleting the oldest files first.
MAX_SEGMENT_BYTES = 2 * 1024 * 1024
MAX_LOG_FOLDER_BYTES = 20 * 1024 * 1024
# Exports keep the newest lines up to this count, and say how many were left out.
MAX_EXPORT_LINES = 5000

_REDACTIONS = (
    # Windows profile paths name the account: C:\Users\<name>\...
    (re.compile(r"(?i)\b([a-z]:\\users\\)[^\\/\r\n\"'<>|:*?]+"), r"\1<user>"),
    (re.compile(r"(?i)\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b"), "<email>"),
    # Before the key=value rule, so "Authorization: Bearer <token>" loses the token itself.
    (re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]+"), "Bearer <redacted>"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|auth(?:orization)?)\b(\s*[:=]\s*)"
                r"(?!Bearer <redacted>)\S+"), r"\1\2<redacted>"),
    # Long opaque strings that look like keys. SHA-256 digests (64 hex) are kept: they
    # identify payload bytes and are what a reviewer needs.
    (re.compile(r"\b(?![0-9a-f]{64}\b)(?=[A-Za-z0-9+/_-]*[0-9])(?=[A-Za-z0-9+/_-]*[A-Za-z])"
                r"[A-Za-z0-9+/_-]{40,}={0,2}"), "<redacted>"),
)
LOADER_REPLY = re.compile(r"^(\S*\s*)(  Loader: ).*$")


def redact(text, *, loader_replies=True):
    """Best-effort removal of personal paths, e-mail addresses and credential-like text.

    It cannot promise that nothing personal remains, so callers show the result for
    review before it is shared.
    """
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    if loader_replies:
        text = "\n".join(LOADER_REPLY.sub(r"\1\2<loader reply hidden>", line) for line in text.split("\n"))
    return text


def bounded_lines(lines, limit=MAX_EXPORT_LINES):
    """The newest `limit` lines and how many older ones were left out."""
    lines = list(lines)
    omitted = max(0, len(lines) - limit)
    return lines[omitted:], omitted


class SessionLog:
    """A session's log file, split into parts at MAX_SEGMENT_BYTES.

    Failures are swallowed: the Activity log panel is always the primary record.
    """

    def __init__(self, folder: Path, prefix="session"):
        self.folder = folder
        self.stem = f"{prefix}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        self.part = 1
        self.file = None
        self.path = None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self._open()
            prune_logs(folder, keep=self.path)
        except OSError:
            self.close()

    def _open(self):
        name = f"{self.stem}.log" if self.part == 1 else f"{self.stem}-part{self.part}.log"
        self.path = self.folder / name
        self.file = open(self.path, "a", encoding="utf-8")

    def write(self, text):
        if self.file is None:
            return
        try:
            if self.file.tell() + len(text.encode("utf-8")) > MAX_SEGMENT_BYTES:
                previous = self.path.name
                self.file.close()
                self.part += 1
                self._open()
                self.file.write(f"[Continued from {previous}; that part reached its size limit.]\n")
                prune_logs(self.folder, keep=self.path)
            self.file.write(text)
            self.file.flush()
        except OSError:
            pass

    def close(self):
        if self.file is not None:
            try:
                self.file.close()
            except OSError:
                pass
        self.file = None


def prune_logs(folder: Path, keep=None):
    """Keep at most MAX_LOG_SESSIONS sessions and MAX_LOG_FOLDER_BYTES, oldest removed first."""
    files = sorted(folder.glob("*session-*.log"), key=lambda path: path.name)
    sessions = sorted({path.name.split("-part")[0].removesuffix(".log") for path in files})
    old_sessions = set(sessions[:-MAX_LOG_SESSIONS]) if len(sessions) > MAX_LOG_SESSIONS else set()
    remaining = []
    for path in files:
        if path.name.split("-part")[0].removesuffix(".log") in old_sessions and path != keep:
            _unlink(path)
        else:
            remaining.append(path)
    total = sum(_size(path) for path in remaining)
    for path in remaining:
        if total <= MAX_LOG_FOLDER_BYTES:
            break
        if path != keep:
            total -= _size(path)
            _unlink(path)


def _size(path):
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _unlink(path):
    try:
        path.unlink()
    except OSError:
        pass


def save_text(text, parent, *, title="Save", initial_name=None, extension=".txt"):
    """Ask where to save `text` and report the result. Returns True when written."""
    kinds = [("JSON files", "*.json")] if extension == ".json" else [("Text files", "*.txt")]
    filename = filedialog.asksaveasfilename(
        parent=parent, title=title, defaultextension=extension,
        filetypes=kinds + [("All files", "*.*")],
        initialfile=initial_name or f"switch2_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}{extension}",
    )
    if not filename:
        return False
    try:
        with open(filename, "w", encoding="utf-8") as file:
            file.write(text)
    except OSError:
        messagebox.showerror("Export failed", f"Could not write to:\n{filename}", parent=parent)
        return False
    messagebox.showinfo("Export Successful", f"Saved to:\n{filename}", parent=parent)
    return True


def save_log_text(lines, parent):
    """Ask where to save, write the log as plain text, and report the result."""
    return save_text("\n".join(lines), parent)
