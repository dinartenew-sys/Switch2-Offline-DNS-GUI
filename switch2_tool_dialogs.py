"""Payload library, attempt history and export-preview dialogs."""

import json
import tkinter as tk
from pathlib import Path
from tkinter import ttk

import switch2_dialogs as ui
from switch2_dialogs import ACCENT, AMBER, BG, BORDER, LOG_BG, MUTED, RED, SELECTION, TEXT
from switch2_history import KINDS, filter_records, load_records, summary
from switch2_injector import OUTCOMES, load_js
from switch2_log_utils import redact, save_text
from switch2_payloads import (
    PayloadEntry, edited, find, load_library, remove, save_library, sha256, upsert,
)

LIBRARY_FIELDS = (
    ("name", "Name"), ("version", "Version"), ("author", "Author"), ("source_url", "Source link"),
    ("description", "Description"), ("requires_loader", "Requires loader (declared)"),
    ("requires_firmware", "Requires firmware (declared)"), ("notes", "Notes"),
    ("expected_sha256", "Trusted SHA-256 (optional)"),
)


def _text_box(parent, *, height, width=72):
    box = tk.Text(
        parent, height=height, width=width, bg=LOG_BG, fg=TEXT, font=("Consolas", 9), wrap="word",
        relief="flat", bd=0, padx=8, pady=6, highlightthickness=1, highlightbackground=BORDER,
        selectbackground=SELECTION, selectforeground=TEXT, state="disabled",
    )
    return box


def _show_text(box, text):
    box.configure(state="normal")
    box.delete("1.0", "end")
    box.insert("1.0", text)
    box.configure(state="disabled")


def _listbox(parent, *, height, width):
    return tk.Listbox(
        parent, height=height, width=width, bg=LOG_BG, fg=TEXT, font=("Segoe UI", 9), relief="flat",
        bd=0, highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
        selectbackground=SELECTION, selectforeground=TEXT, activestyle="none", exportselection=False,
    )


class PayloadLibraryDialog:
    """A local list of trusted payload files with their declared details.

    Using an entry only selects the file; Send JS still shows its confirmation.
    """

    def __init__(self, root, gui):
        self.gui = gui
        self.entries = load_library()
        self.window, panel = ui.open_dialog(root, "Payload library", self.dismiss)
        ui.label(panel, "Files you trust, with what you know about them. Requirements are declarations "
                        "from you or the author; the app cannot check them on the console. Using a payload "
                        "only selects it: Send JS still asks you to confirm.",
                 bg=BG, fg=MUTED, size=9, wraplength=640).pack(anchor="w", pady=(4, 10))
        body = tk.Frame(panel, bg=BG)
        body.pack(fill="both", expand=True)
        self.list = _listbox(body, height=16, width=30)
        self.list.grid(row=0, column=0, sticky="ns", padx=(0, 14))
        self.list.bind("<<ListboxSelect>>", lambda event: self.show_selected())
        form = tk.Frame(body, bg=BG)
        form.grid(row=0, column=1, sticky="nsew")
        self.vars = {}
        for row, (name, title) in enumerate(LIBRARY_FIELDS):
            ui.label(form, title, bg=BG, fg=MUTED, size=9).grid(row=row, column=0, sticky="w", pady=2)
            variable = self.vars[name] = tk.StringVar()
            ui.entry(form, variable, width=40, mono=name == "expected_sha256").grid(
                row=row, column=1, sticky="ew", pady=2, ipady=2, padx=(8, 0))
        self.favourite = tk.BooleanVar()
        ui.checkbox(form, "Favourite (listed first; never sent automatically)", self.favourite,
                    wraplength=380).grid(row=len(LIBRARY_FIELDS), column=1, sticky="w", padx=(8, 0))
        self.path_label = ui.label(form, "", bg=BG, fg=MUTED, size=8, wraplength=380)
        self.path_label.grid(row=len(LIBRARY_FIELDS) + 1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.feedback = ui.label(panel, "", bg=BG, fg=MUTED, size=9, wraplength=640)
        self.feedback.pack(anchor="w", pady=(8, 6))
        ui.divider(panel).pack(fill="x", pady=(0, 10))
        actions = tk.Frame(panel, bg=BG)
        actions.pack(fill="x")
        ui.button(actions, "Add selected payload", self.add_current).pack(side="left", padx=(0, 6))
        ui.button(actions, "Fill digest from file", self.fill_digest).pack(side="left", padx=(0, 6))
        ui.button(actions, "Save", self.save).pack(side="left", padx=(0, 6))
        ui.button(actions, "Remove", self.remove).pack(side="left", padx=(0, 6))
        ui.button(actions, "Close", self.dismiss).pack(side="right")
        ui.button(actions, "Use this payload", self.use, primary=True).pack(side="right", padx=(0, 6))
        self.refresh_list()
        current = find(self.entries, gui.inject_payload_path.get()) if gui.inject_payload_path.get() else None
        if current is not None:
            self.select(current.path)
        ui.show_dialog(self.window, root)

    def refresh_list(self):
        self.list.delete(0, "end")
        for entry in self.entries:
            self.list.insert("end", ("★ " if entry.favourite else "   ") + entry.title)

    def selected(self):
        chosen = self.list.curselection()
        return self.entries[chosen[0]] if chosen else None

    def select(self, path):
        for index, entry in enumerate(self.entries):
            if entry.path == path:
                self.list.selection_clear(0, "end")
                self.list.selection_set(index)
                self.list.see(index)
                break
        self.show_selected()

    def show_selected(self):
        entry = self.selected()
        for name, variable in self.vars.items():
            variable.set(getattr(entry, name) if entry else "")
        self.favourite.set(bool(entry and entry.favourite))
        self.path_label.configure(text=f"File: {entry.path}" if entry else "Choose or add a payload.")

    def say(self, text, color=MUTED):
        self.feedback.configure(text=text, fg=color)

    def persist(self, entries, message):
        if not save_library(entries):
            self.say("Could not save the payload library.", RED)
            return False
        self.entries = load_library()
        self.refresh_list()
        self.say(message, ACCENT)
        return True

    def add_current(self):
        path = self.gui.inject_payload_path.get().strip()
        if not path:
            self.say("Choose a payload with Browse JS first, then add it here.", AMBER)
            return
        if find(self.entries, path) is None:
            entry = PayloadEntry(path=path, name=Path(path).stem)
            if not self.persist(upsert(self.entries, entry), f"Added {entry.name}."):
                return
        self.select(path)

    def fill_digest(self):
        entry = self.selected()
        if entry is None:
            self.say("Choose a payload first.", AMBER)
            return
        try:
            digest = sha256(load_js(entry.path))
        except (OSError, ValueError) as exc:
            self.say(f"Could not read the file: {exc}", RED)
            return
        self.vars["expected_sha256"].set(digest)
        self.say("Digest of the bytes Send JS would send right now. Save to trust exactly these bytes.")

    def save(self):
        entry = self.selected()
        if entry is None:
            self.say("Choose a payload first.", AMBER)
            return
        try:
            changed = edited(entry, favourite=self.favourite.get(),
                             **{name: variable.get().strip() for name, variable in self.vars.items()})
        except ValueError as exc:
            self.say(str(exc), RED)
            return
        if self.persist(upsert(self.entries, changed), f"Saved {changed.title}."):
            self.select(changed.path)

    def remove(self):
        entry = self.selected()
        if entry is not None and self.persist(remove(self.entries, entry.path), f"Removed {entry.title}."):
            self.show_selected()

    def use(self):
        entry = self.selected()
        if entry is None:
            self.say("Choose a payload first.", AMBER)
            return
        if not Path(entry.path).is_file():
            self.say("That file is no longer there. Remove the entry or add the file again.", RED)
            return
        self.gui.inject_payload_path.set(entry.path)
        self.gui.log(f"Injector: selected {entry.title} from the library (not sent).")
        self.dismiss()

    def dismiss(self):
        self.gui.library_dialog = None
        self.window.destroy()
        self.gui.refresh_buttons()


HISTORY_PAGE_SIZE = 100


class HistoryDialog:
    """Past attempts, filtered by date, action and result, a page at a time.

    A record is never re-run.
    """

    def __init__(self, root, gui):
        self.gui = gui
        self.records = load_records(demo=gui.demo)
        self.matching = []
        self.shown = []
        self.page = 0
        self.window, panel = ui.open_dialog(root, "Attempt history" + (" (demo)" if gui.demo else ""),
                                            self.dismiss)
        ui.label(panel, "A record of what each attempt did and the checks it relied on. Nothing here "
                        "resumes an operation or sends a payload again.",
                 bg=BG, fg=MUTED, size=9, wraplength=760).pack(anchor="w", pady=(4, 10))
        filters = tk.Frame(panel, bg=BG)
        filters.pack(fill="x", pady=(0, 8))
        self.date = tk.StringVar()
        ui.label(filters, "Date (YYYY-MM-DD)", bg=BG, fg=MUTED, size=9).pack(side="left")
        ui.entry(filters, self.date, width=12, mono=True).pack(side="left", padx=(6, 14), ipady=3)
        self.kind_names = {"All actions": ""} | {title: kind for kind, title in KINDS.items()}
        self.kind = ttk.Combobox(filters, state="readonly", width=24, values=list(self.kind_names))
        self.kind.set("All actions")
        self.kind.pack(side="left", padx=(0, 10))
        outcomes = sorted({str(record.get("outcome", "")) for record in self.records} - {""})
        self.outcome_names = {"All results": ""} | {name.upper().replace("_", " "): name for name in outcomes}
        self.outcome = ttk.Combobox(filters, state="readonly", width=22, values=list(self.outcome_names))
        self.outcome.set("All results")
        self.outcome.pack(side="left", padx=(0, 10))
        ui.button(filters, "Filter", self.apply_filters, small=True).pack(side="left")
        for widget in (self.kind, self.outcome):
            widget.bind("<<ComboboxSelected>>", lambda event: self.apply_filters())
        self.count = ui.label(panel, "", bg=BG, fg=MUTED, size=9)
        self.count.pack(anchor="w")
        self.list = _listbox(panel, height=10, width=110)
        self.list.pack(fill="x", pady=(4, 8))
        self.list.bind("<<ListboxSelect>>", lambda event: self.show_selected())
        self.details = _text_box(panel, height=14, width=110)
        self.details.pack(fill="both", expand=True)
        actions = tk.Frame(panel, bg=BG)
        actions.pack(fill="x", pady=(10, 0))
        ui.button(actions, "Export selected…", self.export).pack(side="left")
        ui.button(actions, "Close", self.dismiss).pack(side="right")
        self.next_button = ui.button(actions, "Older ›", lambda: self.turn(1), small=True)
        self.next_button.pack(side="right", padx=(0, 12))
        self.page_label = ui.label(actions, "", bg=BG, fg=MUTED, size=9)
        self.page_label.pack(side="right", padx=8)
        self.previous_button = ui.button(actions, "‹ Newer", lambda: self.turn(-1), small=True)
        self.previous_button.pack(side="right")
        self.apply_filters()
        ui.show_dialog(self.window, root)

    def apply_filters(self):
        self.matching = filter_records(self.records, date=self.date.get(),
                                       kind=self.kind_names.get(self.kind.get(), ""),
                                       outcome=self.outcome_names.get(self.outcome.get(), ""))
        self.page = 0
        self.show_page()

    def pages(self):
        return max(1, -(-len(self.matching) // HISTORY_PAGE_SIZE))

    def turn(self, step):
        self.page = min(max(0, self.page + step), self.pages() - 1)
        self.show_page()

    def show_page(self):
        start = self.page * HISTORY_PAGE_SIZE
        self.shown = self.matching[start:start + HISTORY_PAGE_SIZE]
        self.list.delete(0, "end")
        for record in self.shown:
            self.list.insert("end", summary(record))
        self.count.configure(text=f"{len(self.matching)} of {len(self.records)} attempts", fg=MUTED)
        self.page_label.configure(text=f"Page {self.page + 1} of {self.pages()}")
        self.previous_button.configure(state="normal" if self.page > 0 else "disabled")
        self.next_button.configure(state="normal" if self.page < self.pages() - 1 else "disabled")
        _show_text(self.details, "" if self.shown else "No attempts match.")

    def selected(self):
        chosen = self.list.curselection()
        return self.shown[chosen[0]] if chosen else None

    def show_selected(self):
        record = self.selected()
        if record is None:
            return
        lines = [summary(record)]
        if record.get("first_failure"):
            lines.append(f"First failure: {record['first_failure']}")
        for error in record.get("later_errors", ()):
            lines.append(f"Later error:   {error}")
        if record.get("kind") == "payload_send":
            lines.append(OUTCOMES.get(record.get("outcome"), "")
                         + " Console execution is never confirmed by this app.")
        lines += ["", json.dumps(record, indent=2, ensure_ascii=False)]
        _show_text(self.details, "\n".join(line for line in lines if line is not None))

    def export(self):
        record = self.selected()
        if record is None:
            self.count.configure(text="Choose an attempt to export.", fg=AMBER)
            return
        text = json.dumps(record, indent=2, ensure_ascii=False)
        ExportPreviewDialog(self.window, f"Export attempt {record['id']}",
                            lambda redacted: ((redact(text, loader_replies=False) if redacted else text), 0),
                            initial_name=f"switch2_attempt_{record['id']}.json", extension=".json")

    def dismiss(self):
        self.gui.history_dialog = None
        self.window.destroy()


class ExportPreviewDialog:
    """Shows exactly what will be saved or copied, with redaction on by default.

    `render(redacted)` returns (text, omitted_line_count).
    """

    def __init__(self, root, title, render, *, initial_name=None, extension=".txt"):
        self.render = render
        self.initial_name = initial_name
        self.extension = extension
        self.window, panel = ui.open_dialog(root, title, self.dismiss)
        self.redacted = tk.BooleanVar(value=True)
        ui.checkbox(panel, "Redact personal folder names, e-mail addresses, credential-like text and loader "
                           "replies", self.redacted, wraplength=700).pack(anchor="w", pady=(6, 2))
        self.redacted.trace_add("write", lambda *_args: self.refresh())
        ui.label(panel, "Redaction is best effort and cannot promise nothing personal remains. Review the "
                        "text below before sharing it.", bg=BG, fg=AMBER, size=9, wraplength=700).pack(anchor="w")
        self.summary = ui.label(panel, "", bg=BG, fg=MUTED, size=9)
        self.summary.pack(anchor="w", pady=(6, 4))
        self.preview = _text_box(panel, height=22, width=100)
        self.preview.pack(fill="both", expand=True)
        actions = tk.Frame(panel, bg=BG)
        actions.pack(fill="x", pady=(10, 0))
        ui.button(actions, "Save…", self.save, primary=True).pack(side="left", padx=(0, 6))
        ui.button(actions, "Copy", self.copy).pack(side="left")
        ui.button(actions, "Close", self.dismiss).pack(side="right")
        self.refresh()
        ui.show_dialog(self.window, root)

    def refresh(self):
        self.text, omitted = self.render(self.redacted.get())
        lines = self.text.count("\n") + 1 if self.text else 0
        note = f"; {omitted:,} older line(s) left out (export limit)" if omitted else ""
        self.summary.configure(text=f"{lines:,} line(s){note}. "
                                    + ("Redacted." if self.redacted.get() else "Not redacted."))
        _show_text(self.preview, self.text)

    def save(self):
        save_text(self.text, self.window, title="Save export", initial_name=self.initial_name,
                  extension=self.extension)

    def copy(self):
        self.window.clipboard_clear()
        self.window.clipboard_append(self.text)
        self.summary.configure(text="Copied to the clipboard.")

    def dismiss(self):
        self.window.destroy()


CHECK_ICONS = {
    "pass": ("✓", ACCENT),
    "warn": ("⚠", AMBER),
    "fail": ("✗", RED),
    "unknown": ("◯", MUTED),
}
CHECK_BADGES = {"pass": "OK", "warn": "CHECK", "fail": "FIX", "unknown": "UNKNOWN"}
GROUP_TITLES = {"system": "System", "responder": "Responder", "manual": "On the console"}


class DiagnosticsDialog:
    """One checklist of the read-only system checks, the responder self-test and the
    manual console step. Running it changes nothing and never contacts the console.
    """

    def __init__(self, root, gui):
        self.gui = gui
        self.root = root
        self.rows = []
        self.window, panel = ui.open_dialog(root, "Diagnostics", self.dismiss)
        ui.label(panel, "Local checks only. All green here still does not prove the console is "
                        "isolated from the internet — confirm that on the console itself.",
                 bg=BG, fg=MUTED, size=9, wraplength=520).pack(anchor="w", pady=(4, 12))
        self.body = tk.Frame(panel, bg=BG)
        self.body.pack(fill="both", expand=True)
        self._message("Running local checks…")
        actions = tk.Frame(panel, bg=BG)
        actions.pack(fill="x", pady=(14, 0))
        ui.button(actions, "Re-run", self.rerun, small=True).pack(side="left")
        ui.button(actions, "Copy", self.copy, small=True).pack(side="left", padx=(8, 0))
        ui.button(actions, "Close", self.dismiss).pack(side="right")
        ui.show_dialog(self.window, root)

    def _clear(self):
        for child in self.body.winfo_children():
            child.destroy()

    def _message(self, text):
        self._clear()
        ui.label(self.body, text, bg=BG, fg=MUTED, size=10).pack(anchor="w")

    def show_results(self, rows):
        self.rows = rows
        self._clear()
        if not rows:
            ui.label(self.body, "No results.", bg=BG, fg=MUTED, size=10).pack(anchor="w")
            return
        current_group = None
        for group, name, state, detail in rows:
            if group != current_group:
                current_group = group
                ui.label(self.body, GROUP_TITLES.get(group, group), bg=BG, weight="bold",
                         size=10).pack(anchor="w", pady=(10, 2))
            if group == "manual":
                ui.label(self.body, detail, bg=BG, fg=MUTED, size=9,
                         wraplength=500).pack(anchor="w", padx=(4, 0))
                continue
            symbol, colour = CHECK_ICONS.get(state, CHECK_ICONS["unknown"])
            line = tk.Frame(self.body, bg=BG)
            line.pack(fill="x", anchor="w", pady=(3, 0))
            ui.label(line, symbol, bg=BG, fg=colour, size=10, width=2).pack(side="left")
            ui.label(line, name, bg=BG, weight="bold", size=9).pack(side="left")
            ui.label(self.body, detail, bg=BG, fg=MUTED, size=8,
                     wraplength=500).pack(anchor="w", padx=(28, 0))

    def rerun(self):
        self._message("Running local checks…")
        self.gui.run_diagnostics()

    def copy(self):
        lines = []
        current_group = None
        for group, name, state, detail in self.rows:
            if group != current_group:
                current_group = group
                lines.append(GROUP_TITLES.get(group, group))
            if group == "manual":
                lines.append(f"  {detail}")
            else:
                lines.append(f"  [{CHECK_BADGES.get(state, state.upper())}] {name}: {detail}")
        text = "\n".join(lines) if lines else "No results yet."
        self.root.clipboard_clear()
        self.root.clipboard_append(redact(text))

    def dismiss(self):
        self.gui.diagnostics_dialog = None
        self.window.destroy()
