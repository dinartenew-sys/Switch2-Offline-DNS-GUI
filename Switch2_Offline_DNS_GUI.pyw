import os
import queue
import tempfile
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from time import monotonic
from tkinter import ttk

from switch2_adapter import run_adapter_action
from switch2_firewall import run_firewall
from switch2_lan import list_lan_adapters, run_lan
from switch2_offline_dns_http import DIAGNOSTIC_PORTS, Responders
from switch2_preflight import (
    check_ethernet, list_other_adapters_with_default_route, read_lan_ipv4, run_preflight,
)
from switch2_self_test import run_checks


PC_IP = "192.168.77.1"
SWITCH_IP = "192.168.77.2"
DNS_PORT = 53
HTTP_PORT = 80
ROUTER_CHECK_INTERVAL = 4
ROUTER_CHECK_LIMIT = 180
MAX_LOG_SESSIONS = 20
FOOTER_TEXT = "Run the wired connection test on the Switch 2 to confirm its result."
RENEW_TEXT = "Renew Ethernet IPv4"

BG = "#101722"
PANEL = "#192432"
LOG_BG = "#0D1520"
TEXT = "#F0F4F8"
MUTED = "#B0BED0"
ACCENT = "#66E0CA"
BORDER = "#33465A"
AMBER = "#F8D08C"
RED = "#FFABAB"

SETUP_ROWS = ("Ethernet", "Default routes", "Firewall")
SETUP_STATES = {
    "pass": ("OK", ACCENT),
    "warn": ("CHECK", AMBER),
    "fail": ("FIX", RED),
    "unknown": ("UNKNOWN", MUTED),
}

# Only the record types a console connectivity test is ever likely to send;
# anything else just falls back to "type N" rather than growing this table.
DNS_QTYPE_NAMES = {
    1: "A", 2: "NS", 5: "CNAME", 6: "SOA", 12: "PTR", 15: "MX",
    16: "TXT", 28: "AAAA", 33: "SRV", 41: "OPT", 65: "HTTPS",
}


def label(parent, text, *, bg=PANEL, fg=TEXT, size=10, weight="normal", **kwargs):
    return tk.Label(
        parent, text=text, bg=bg, fg=fg, font=("Segoe UI", size, weight),
        anchor="w", justify="left", **kwargs
    )


def button(parent, text, command, *, primary=False):
    return tk.Button(
        parent, text=text, command=command, font=("Segoe UI", 10, "bold"),
        bg=ACCENT if primary else "#26364A", fg=LOG_BG if primary else TEXT,
        activebackground="#A2F4E5" if primary else "#3A5068",
        activeforeground=LOG_BG if primary else TEXT, disabledforeground="#77879A",
        relief="flat", bd=0, highlightthickness=1, highlightbackground=BORDER,
        highlightcolor=ACCENT, padx=13, pady=7, cursor="hand2"
    )


class LanSettingsDialog:
    def __init__(self, root, refresh, change, dismiss, renew):
        self.adapters = ()
        self.busy = False
        self.attempted_change = False
        self.error_text = ""
        self.change = change
        self.window = tk.Toplevel(root)
        self.window.title("CIVSWITCH LAN settings")
        self.window.configure(bg=BG)
        self.window.transient(root)
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", dismiss)
        self.window.bind("<Escape>", lambda event: dismiss())

        panel = tk.Frame(self.window, bg=BG, padx=20, pady=16)
        panel.pack(fill="both", expand=True)
        label(panel, "CIVSWITCH LAN settings", bg=BG, size=19, weight="bold").pack(anchor="w")
        label(
            panel, "Connect the Ethernet adapter directly to the Switch 2 dock first. "
            "Applying the profile can disconnect the selected adapter from its current network.",
            bg=BG, fg=MUTED, wraplength=510
        ).pack(anchor="w", pady=(4, 13))
        label(panel, "PC Ethernet adapter", bg=BG, weight="bold").pack(anchor="w")
        adapter_row = tk.Frame(panel, bg=BG)
        adapter_row.pack(fill="x", pady=(4, 4))
        self.choice = ttk.Combobox(adapter_row, state="disabled", width=48)
        self.choice.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.choice.bind("<<ComboboxSelected>>", lambda event: self.update_controls())
        self.refresh = button(adapter_row, "Refresh", refresh)
        self.refresh.pack(side="right")
        self.adapter_status = label(panel, "Reading Windows adapters…", bg=BG, fg=MUTED, size=9,
                                    wraplength=510)
        self.adapter_status.pack(anchor="w")
        label(panel, "192.168.77.1 / 255.255.255.0    •    No IPv4 gateway or DNS servers",
              bg=BG, fg=ACCENT, size=9).pack(anchor="w", pady=(8, 4))
        feedback_row = tk.Frame(panel, bg=BG)
        feedback_row.pack(fill="x", pady=(0, 8))
        feedback_row.columnconfigure(0, weight=1)
        self.feedback = label(
            feedback_row, "Windows asks for administrator approval when you apply or restore.",
            bg=BG, fg=MUTED, size=9, wraplength=510
        )
        self.feedback.grid(row=0, column=0, sticky="w")
        self.copy_error = button(feedback_row, "Copy error", self.copy_failure)
        self.copy_error.grid(row=0, column=1, sticky="e", padx=(7, 0))
        self.copy_error.grid_remove()
        self.renew_button = button(feedback_row, RENEW_TEXT, renew)
        self.renew_button.grid(row=0, column=1, sticky="e", padx=(7, 0))
        self.renew_button.grid_remove()
        actions = tk.Frame(panel, bg=BG)
        actions.pack(fill="x")
        self.apply = button(
            actions, "Apply CIVSWITCH LAN settings", lambda: self.submit("apply"), primary=True
        )
        self.apply.pack(side="left", padx=(0, 7))
        self.restore = button(actions, "Restore previous settings", lambda: self.submit("restore"))
        self.restore.pack(side="left")
        self.done = button(actions, "Close", dismiss)
        self.done.pack(side="right")
        self.window.update_idletasks()
        x = root.winfo_rootx() + max(0, (root.winfo_width() - self.window.winfo_reqwidth()) // 2)
        y = root.winfo_rooty() + max(0, (root.winfo_height() - self.window.winfo_reqheight()) // 3)
        self.window.geometry(f"+{x}+{y}")
        self.window.grab_set()

    def selected(self):
        index = self.choice.current()
        return self.adapters[index] if 0 <= index < len(self.adapters) else None

    def update_controls(self):
        adapter = self.selected()
        can_apply = not self.busy and adapter is not None and adapter.has_backup is not True
        can_restore = not self.busy and adapter is not None and adapter.has_backup is not False
        self.apply.configure(
            state="normal" if can_apply else "disabled", bg=ACCENT if can_apply else "#26364A"
        )
        self.restore.configure(state="normal" if can_restore else "disabled")
        if adapter is not None:
            message = {
                True: "Saved settings are available. Restore them before applying again.",
                False: "The current IPv4 settings will be saved before applying.",
                None: "Backup status is unavailable. Windows will check before making changes.",
            }[adapter.has_backup]
            self.adapter_status.configure(text=message, fg=MUTED)

    def set_busy(self, busy):
        self.busy = busy
        self.choice.configure(state="readonly" if not busy and self.adapters else "disabled")
        self.refresh.configure(state="disabled" if busy else "normal")
        self.update_controls()

    def show_adapters(self, adapters):
        selected = self.selected()
        self.adapters = adapters or ()
        self.choice.set("")
        self.choice.configure(values=[f"{adapter.name}  ·  {adapter.status}" for adapter in self.adapters])
        if selected is not None:
            for index, adapter in enumerate(self.adapters):
                if selected.id == adapter.id:
                    self.choice.current(index)
                    break
        if self.choice.current() < 0 and len(self.adapters) == 1:
            self.choice.current(0)
        if self.choice.current() < 0:
            if adapters is False:
                message = "Unable to read Ethernet adapters. See the Activity log."
            elif self.adapters:
                message = "Choose the Ethernet adapter connected to the dock."
            else:
                message = "Connect a wired Ethernet adapter and click Refresh."
            self.adapter_status.configure(text=message)
        self.set_busy(False)

    def submit(self, action):
        adapter = self.selected()
        if adapter is not None and not self.busy:
            self.change(action, adapter)

    def show_feedback(self, message, color, details="", copy_label="Copy error"):
        self.error_text = details
        self.feedback.configure(text=message, fg=color, wraplength=400 if details else 510)
        if details:
            self.copy_error.configure(text=copy_label)
            self.copy_error.grid()
        else:
            self.copy_error.grid_remove()

    def show_renew(self, visible, enabled, renewing):
        self.feedback.configure(wraplength=330 if visible else (400 if self.error_text else 510))
        if visible:
            self.renew_button.configure(
                text="Renewing…" if renewing else RENEW_TEXT, state="normal" if enabled else "disabled"
            )
            self.renew_button.grid()
        else:
            self.renew_button.grid_remove()

    def copy_failure(self):
        if self.error_text:
            self.window.clipboard_clear()
            self.window.clipboard_append(self.error_text)
            self.copy_error.configure(text="Copied")


class AdvancedSettingsDialog:
    """Local-only settings: the listener ports and which test hostname(s) and
    diagnostic ports this app's own responder uses. None of this touches
    Windows Firewall or adapter settings - it only changes what the app binds
    to and answers for the next time it starts.
    """

    def __init__(self, root, gui):
        self.gui = gui
        self.window = tk.Toplevel(root)
        self.window.title("Advanced settings")
        self.window.configure(bg=BG)
        self.window.transient(root)
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.dismiss)
        self.window.bind("<Escape>", lambda event: self.dismiss())

        panel = tk.Frame(self.window, bg=BG, padx=20, pady=16)
        panel.pack(fill="both", expand=True)
        label(panel, "Advanced settings", bg=BG, size=19, weight="bold").pack(anchor="w")
        label(
            panel, "These only change this app's own local listeners. The Windows Firewall rules "
            "added by Add firewall rules stay fixed to UDP 53 and TCP 80 - if you change the ports "
            "below without also managing your own firewall rule, the console's requests may be blocked.",
            bg=BG, fg=AMBER, size=9, wraplength=470
        ).pack(anchor="w", pady=(4, 12))

        can_edit = gui.responders is None
        ports_row = tk.Frame(panel, bg=BG)
        ports_row.pack(fill="x", pady=(0, 2))
        label(ports_row, "DNS port (UDP)", bg=BG, weight="bold").grid(row=0, column=0, sticky="w", padx=(0, 10))
        label(ports_row, "HTTP port (TCP)", bg=BG, weight="bold").grid(row=0, column=1, sticky="w")
        self.dns_var = tk.StringVar(value=str(gui.dns_port))
        self.http_var = tk.StringVar(value=str(gui.http_port))
        entry_state = "normal" if can_edit else "disabled"
        tk.Entry(ports_row, textvariable=self.dns_var, width=10, state=entry_state).grid(
            row=1, column=0, sticky="w", padx=(0, 10), pady=(2, 0)
        )
        tk.Entry(ports_row, textvariable=self.http_var, width=10, state=entry_state).grid(
            row=1, column=1, sticky="w", pady=(2, 0)
        )
        if not can_edit:
            label(panel, "Stop the server to change ports.", bg=BG, fg=MUTED, size=9).pack(
                anchor="w", pady=(4, 0)
            )

        self.switch1_var = tk.BooleanVar(value=gui.recognize_switch1)
        tk.Checkbutton(
            panel, text="Also recognize the original Nintendo Switch test hostname (ctest.cdn.nintendo.net)",
            variable=self.switch1_var, bg=BG, fg=TEXT, selectcolor=LOG_BG, activebackground=BG,
            activeforeground=TEXT, anchor="w", wraplength=470, highlightthickness=0,
        ).pack(anchor="w", pady=(12, 2))

        self.diagnostics_var = tk.BooleanVar(value=gui.diagnostic_enabled)
        diag_ports_text = ", ".join(f"{label_text} {port}" for _transport, port, label_text in DIAGNOSTIC_PORTS)
        tk.Checkbutton(
            panel, text=f"Watch extra ports ({diag_ports_text}) that never answer, just to confirm "
                        "nothing besides DNS/HTTP leaves this PC",
            variable=self.diagnostics_var, bg=BG, fg=TEXT, selectcolor=LOG_BG, activebackground=BG,
            activeforeground=TEXT, anchor="w", wraplength=470, highlightthickness=0,
        ).pack(anchor="w", pady=(0, 4))

        self.feedback = label(panel, "", bg=BG, fg=RED, size=9, wraplength=470)
        self.feedback.pack(anchor="w", pady=(6, 8))

        actions = tk.Frame(panel, bg=BG)
        actions.pack(fill="x")
        button(actions, "Apply", self.apply, primary=True).pack(side="left", padx=(0, 7))
        button(actions, "Close", self.dismiss).pack(side="right")

        self.window.update_idletasks()
        x = root.winfo_rootx() + max(0, (root.winfo_width() - self.window.winfo_reqwidth()) // 2)
        y = root.winfo_rooty() + max(0, (root.winfo_height() - self.window.winfo_reqheight()) // 3)
        self.window.geometry(f"+{x}+{y}")
        self.window.grab_set()

    def apply(self):
        if self.gui.responders is None:
            try:
                dns_port = int(self.dns_var.get())
                http_port = int(self.http_var.get())
            except ValueError:
                self.feedback.configure(text="Ports must be whole numbers.")
                return
            if not (1 <= dns_port <= 65535) or not (1 <= http_port <= 65535):
                self.feedback.configure(text="Ports must be between 1 and 65535.")
                return
            if dns_port == http_port:
                self.feedback.configure(text="DNS and HTTP ports must be different.")
                return
            changed_ports = dns_port != self.gui.dns_port or http_port != self.gui.http_port
            self.gui.dns_port = dns_port
            self.gui.http_port = http_port
            if changed_ports:
                self.gui.log(
                    f"Listener ports changed to UDP {dns_port} / TCP {http_port}. "
                    "The GUI firewall rule is still fixed to UDP 53 / TCP 80."
                )
            self.gui.refresh_port_labels()
        self.gui.recognize_switch1 = self.switch1_var.get()
        self.gui.diagnostic_enabled = self.diagnostics_var.get()
        self.gui.log("Advanced settings applied.")
        self.dismiss()

    def dismiss(self):
        self.gui.advanced_dialog = None
        self.window.destroy()


class OtherAdaptersDialog:
    """Lists adapters other than the one connected to the Switch 2 dock that
    currently carry their own default route (typically Wi-Fi or a VPN), with a
    Disable button for each - and a matching Enable button for anything this
    dialog has disabled during the current session, so a mistaken click is
    never a dead end.
    """

    def __init__(self, root, gui):
        self.gui = gui
        self.busy = False
        self.pending_toggle = None
        self.window = tk.Toplevel(root)
        self.window.title("Other network adapters")
        self.window.configure(bg=BG)
        self.window.transient(root)
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.dismiss)
        self.window.bind("<Escape>", lambda event: self.dismiss())

        panel = tk.Frame(self.window, bg=BG, padx=20, pady=16)
        panel.pack(fill="both", expand=True)
        label(panel, "Other network adapters", bg=BG, size=19, weight="bold").pack(anchor="w")
        label(
            panel, "Adapters other than the one connected to the Switch 2 dock that currently have "
            "their own default route - typically Wi-Fi or a VPN. Disabling one here only turns off "
            "that adapter in Windows; it never touches the Switch 2 adapter itself.",
            bg=BG, fg=MUTED, wraplength=470
        ).pack(anchor="w", pady=(4, 10))

        label(panel, "Currently routing", bg=BG, weight="bold", size=10).pack(anchor="w")
        self.candidates_rows = tk.Frame(panel, bg=BG)
        self.candidates_rows.pack(fill="x", pady=(4, 2))
        self.candidates_empty = label(panel, "", bg=BG, fg=MUTED, size=9, wraplength=470)
        self.candidates_empty.pack(anchor="w", pady=(0, 10))

        self.undo_header = label(panel, "Disabled by this tool this session", bg=BG, weight="bold", size=10)
        self.undo_rows = tk.Frame(panel, bg=BG)

        self.feedback = label(panel, "Reading Windows adapters\u2026", bg=BG, fg=MUTED, size=9, wraplength=470)
        self.feedback.pack(anchor="w", pady=(4, 8))

        actions = tk.Frame(panel, bg=BG)
        actions.pack(fill="x")
        self.refresh_button = button(actions, "Refresh", self.refresh)
        self.refresh_button.pack(side="left")
        button(actions, "Close", self.dismiss).pack(side="right")

        self.window.update_idletasks()
        x = root.winfo_rootx() + max(0, (root.winfo_width() - self.window.winfo_reqwidth()) // 2)
        y = root.winfo_rooty() + max(0, (root.winfo_height() - self.window.winfo_reqheight()) // 3)
        self.window.geometry(f"+{x}+{y}")
        self.window.grab_set()
        self.show_undo_section()

    def set_busy(self, busy):
        self.busy = busy
        self.refresh_button.configure(state="disabled" if busy else "normal")

    def refresh(self):
        self.set_busy(True)
        self.feedback.configure(text="Reading Windows adapters\u2026", fg=MUTED)
        self.gui.work(
            "other_adapters", lambda: list_other_adapters_with_default_route(self.gui.host)
        )

    def show_candidates(self, candidates):
        for child in self.candidates_rows.winfo_children():
            child.destroy()
        if candidates is False:
            self.feedback.configure(text="Unable to read Windows adapters. See the Activity log.", fg=RED)
        else:
            self.feedback.configure(text="", fg=MUTED)
        if not candidates:
            self.candidates_empty.configure(
                text="None found - every other adapter is either already disabled or has no default route."
            )
        else:
            self.candidates_empty.configure(text="")
            for adapter_id, name, status in candidates:
                self.add_row(self.candidates_rows, adapter_id, name, status, "disable", "Disable")
        self.show_undo_section()
        self.set_busy(False)

    def show_undo_section(self):
        for child in self.undo_rows.winfo_children():
            child.destroy()
        if self.gui.toggled_adapters:
            self.undo_header.pack(anchor="w")
            self.undo_rows.pack(fill="x", pady=(4, 10))
            for adapter_id, name in self.gui.toggled_adapters.items():
                self.add_row(self.undo_rows, adapter_id, name, "Disabled", "enable", "Enable")
        else:
            self.undo_header.pack_forget()
            self.undo_rows.pack_forget()

    def add_row(self, parent, adapter_id, name, status, action, button_text):
        row = tk.Frame(parent, bg=PANEL, padx=10, pady=6)
        row.pack(fill="x", pady=(0, 4))
        label(row, f"{name}  \u00b7  {status}", bg=PANEL, size=9).pack(side="left")
        button(row, button_text, lambda: self.toggle(adapter_id, name, action)).pack(side="right")

    def toggle(self, adapter_id, name, action):
        self.set_busy(True)
        self.pending_toggle = (action, adapter_id, name)
        self.feedback.configure(
            text=f"Waiting for Windows administrator approval to {action} {name}\u2026", fg=AMBER
        )
        self.gui.work("adapter_toggle", lambda: run_adapter_action(action, adapter_id, self.gui.log))

    def show_toggle_result(self, success):
        action, adapter_id, name = self.pending_toggle
        self.pending_toggle = None
        if success:
            if action == "disable":
                self.gui.toggled_adapters[adapter_id] = name
            else:
                self.gui.toggled_adapters.pop(adapter_id, None)
            self.feedback.configure(
                text=f"{name} {'disabled' if action == 'disable' else 'enabled'}.", fg=ACCENT
            )
        else:
            self.feedback.configure(text=f"Could not {action} {name}. See the Activity log.", fg=RED)
        self.refresh()

    def dismiss(self):
        if self.busy:
            return
        self.gui.adapters_dialog = None
        self.window.destroy()
        self.gui.refresh_setup()


class SwitchGui:
    def __init__(self, root, host=PC_IP, dns_port=DNS_PORT, http_port=HTTP_PORT, switch_ip=SWITCH_IP):
        self.root = root
        self.host = host
        self.switch_ip = switch_ip
        self.dns_port = dns_port
        self.http_port = http_port
        self.events = queue.Queue()
        self.responders = None
        self.pending = set()
        self.session = None
        self.test_cancel = None
        self.firewall_action = None
        self.lan_dialog = None
        self.lan_adapter_id = None
        self.lan_ipv4 = None
        self.ip_generation = object()
        self.ip_read_at = 0
        self.router_watch = None
        self.router_dialog = None
        self.closing = False

        # Local-only responder settings (Advanced settings dialog); changing
        # these never touches Windows Firewall or the Ethernet adapter.
        self.recognize_switch1 = True
        self.diagnostic_enabled = True
        self.advanced_dialog = None

        # Setup-check results as last read, used to gate "Run full sequence"
        # and to tell whether any GUI firewall rule is still present.
        self.setup_results = {}
        self.firewall_rules_active = None

        # "Run full sequence" chains Add firewall rules -> Start server -> Run
        # PC self-test through the normal operations below; it never touches
        # LAN settings, which stay a deliberate, manual, per-adapter choice.
        self.sequence_active = None

        # Other-adapters dialog (disable/enable a non-Switch adapter that is
        # carrying its own default route) and what it has disabled this run,
        # so a mistaken click always has an Enable button to undo it.
        self.adapters_dialog = None
        self.toggled_adapters = {}

        # Last Apply/Restore result, kept after the LAN dialog closes so Copy
        # diagnostics can still report it.
        self.last_lan_result = None

        # Blocked DNS queries seen from the Switch 2 this session, grouped by
        # (hostname, qtype) with a running count and last-seen time, and the
        # DNS/HTTP timestamps of the Switch's own wired test (for the summary
        # line) - both reset at the start of each server run.
        self.blocked_dns = {}
        self.wired_test_times = {}

        self.log_path, self.log_file = self._open_session_log()

        root.title("Switch 2 Offline DNS v4.0")
        root.configure(bg=BG)
        root.geometry("1200x720")
        root.minsize(1040, 680)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.build()
        self.log("Ready. Connect the PC directly to the Switch 2 dock over Ethernet.")
        if self.log_path is not None:
            self.log(f"Session log: {self.log_path}")
        root.after(60, self.process_events)
        self.refresh_setup()

    def _open_session_log(self):
        """Best-effort session log file under the user's local app-data folder.
        Logging failures never affect the app itself - the Activity log panel
        is always the primary record.
        """
        try:
            base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "Switch2OfflineDnsGui" / "logs"
            base.mkdir(parents=True, exist_ok=True)
            path = base / f"session-{datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
            log_file = open(path, "a", encoding="utf-8")
            existing = sorted(base.glob("session-*.log"))
            if len(existing) > MAX_LOG_SESSIONS:
                for old in existing[:-MAX_LOG_SESSIONS]:
                    try:
                        old.unlink()
                    except OSError:
                        pass
            return path, log_file
        except OSError:
            return None, None

    def build(self):
        layout = tk.Frame(self.root, bg=BG, padx=22, pady=18)
        layout.pack(fill="both", expand=True)
        layout.columnconfigure(0, weight=1)
        layout.rowconfigure(3, weight=1)

        header = tk.Frame(layout, bg=BG)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        label(header, "DIRECT ETHERNET  /  WINDOWS", bg=BG, fg=ACCENT, size=9, weight="bold").grid(
            row=0, column=0, sticky="w"
        )
        label(header, "Switch 2 Offline DNS", bg=BG, size=25, weight="bold").grid(
            row=1, column=0, sticky="w"
        )
        label(header, "Local DNS and HTTP responder for the wired connection test.",
              bg=BG, fg=MUTED).grid(row=2, column=0, sticky="w", pady=(1, 0))
        self.status = label(
            header, "SERVER STOPPED", bg=PANEL, fg=MUTED, size=9, weight="bold", padx=13, pady=7
        )
        self.status.grid(row=1, column=1, rowspan=2, sticky="ne")

        controls = tk.Frame(layout, bg=PANEL, padx=14, pady=10)
        controls.grid(row=1, column=0, sticky="ew", pady=(15, 10))
        self.start_button = button(controls, "Start server", self.start, primary=True)
        self.stop_button = button(controls, "Stop server", self.stop)
        self.test_button = button(controls, "Run PC self-test", self.test)
        for control in (self.start_button, self.stop_button, self.test_button):
            control.pack(side="left", padx=(0, 8))

        tk.Frame(controls, bg=BORDER, width=1).pack(side="left", fill="y", padx=(2, 10), pady=2)

        self.lan_button = button(controls, "CIVSWITCH LAN settings…", self.open_lan_settings)
        self.sequence_button = button(controls, "Run full sequence", self.run_sequence)
        self.advanced_button = button(controls, "Advanced settings…", self.open_advanced_settings)
        for control in (self.lan_button, self.sequence_button, self.advanced_button):
            control.pack(side="left", padx=(0, 8))

        self.check_status = label(controls, "PC self-test pending", fg=MUTED, size=9)
        self.check_status.pack(side="right", padx=(6, 2))

        notice = tk.Frame(layout, bg="#30291F", padx=12, pady=8)
        notice.grid(row=2, column=0, sticky="ew", pady=(0, 11))
        label(
            notice, "Use direct Ethernet only. Disconnect Wi-Fi and VPN, and keep bridging and "
            "Internet Connection Sharing off.", bg="#30291F", fg=AMBER, size=9
        ).pack(anchor="w")

        body = tk.Frame(layout, bg=BG)
        body.grid(row=3, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        self.build_console(left)
        self.build_activity(left)
        self.build_setup(body)

        footer = tk.Frame(layout, bg=BG)
        footer.grid(row=4, column=0, sticky="ew", pady=(9, 0))
        footer.columnconfigure(0, weight=1)
        self.cleanup_banner = label(footer, "", bg=BG, fg=ACCENT, size=9, weight="bold", wraplength=800)
        self.cleanup_banner.grid(row=0, column=0, sticky="w")
        self.cleanup_banner.grid_remove()
        router_row = tk.Frame(footer, bg=BG)
        router_row.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        self.router_status = label(router_row, FOOTER_TEXT, bg=BG, fg=MUTED, size=9, wraplength=680)
        self.router_status.pack(side="left")
        self.renew_button = button(router_row, RENEW_TEXT, self.renew_ipv4)

    def build_console(self, left):
        panel = tk.Frame(left, bg=PANEL, padx=13, pady=10)
        panel.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        label(panel, "Console activity", size=13, weight="bold").pack(anchor="w")
        self.console_hint = label(panel, "Start the server to watch for the Switch 2.", fg=MUTED, size=9)
        self.console_hint.pack(anchor="w", pady=(2, 7))
        steps = tk.Frame(panel, bg=PANEL)
        steps.pack(fill="x")
        steps.columnconfigure((0, 1), weight=1, uniform="step")
        self.console_steps = {}
        for column, (protocol, name) in enumerate((("dns", "DNS"), ("http", "HTTP"))):
            step = tk.Frame(steps, bg=LOG_BG, padx=10, pady=6)
            step.grid(row=0, column=column, sticky="ew", padx=(0, 6) if column == 0 else (6, 0))
            label(step, name, bg=LOG_BG, fg=ACCENT, size=9, weight="bold").pack(anchor="w")
            status = label(step, "Waiting", bg=LOG_BG, fg=MUTED, size=9)
            status.pack(anchor="w", pady=(2, 0))
            self.console_steps[protocol] = status

        # Fixed-position summary line with a text/color transition instead of
        # show/hide, so the panel's height never jumps as the wired test
        # progresses from nothing seen -> one half seen -> both confirmed.
        self.wired_summary = label(
            panel, "Waiting for the Switch 2's wired test.", fg=MUTED, size=9
        )
        self.wired_summary.pack(anchor="w", pady=(8, 0))

        blocked_section = tk.Frame(panel, bg=PANEL)
        blocked_section.pack(fill="x", pady=(10, 0))
        label(blocked_section, "Other DNS queries seen", size=9, weight="bold", fg=MUTED).pack(anchor="w")
        self.blocked_rows = tk.Frame(blocked_section, bg=PANEL)
        self.blocked_rows.pack(fill="x", anchor="w", pady=(2, 0))
        self.blocked_empty = label(blocked_section, "None yet.", fg=MUTED, size=9)
        self.blocked_empty.pack(anchor="w")

    def build_activity(self, left):
        activity = tk.Frame(left, bg=PANEL, padx=13, pady=11)
        activity.grid(row=1, column=0, sticky="nsew")
        activity.columnconfigure(0, weight=1)
        activity.rowconfigure(1, weight=1)
        activity_header = tk.Frame(activity, bg=PANEL)
        activity_header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        label(activity_header, "Activity log", size=13, weight="bold").pack(side="left")
        button(activity_header, "Clear", self.clear_log).pack(side="right")
        button(activity_header, "Copy log", self.copy_log).pack(side="right", padx=(0, 6))

        log_panel = tk.Frame(activity, bg=LOG_BG, highlightthickness=1, highlightbackground=BORDER)
        log_panel.grid(row=1, column=0, sticky="nsew")
        self.log_view = tk.Text(
            log_panel, bg=LOG_BG, fg=TEXT, font=("Consolas", 10), wrap="word", width=1, height=1,
            selectbackground="#36546E", selectforeground=TEXT, relief="flat", bd=0,
            padx=10, pady=8, highlightthickness=0, state="disabled"
        )
        scroll = tk.Scrollbar(log_panel, command=self.log_view.yview)
        self.log_view.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_view.pack(side="left", fill="both", expand=True)
        self.log_view.tag_configure("time", foreground="#9AAEC3")
        self.log_view.tag_configure("console", foreground=ACCENT)

    def build_setup(self, body):
        sidebar = tk.Frame(body, bg=PANEL, padx=14, pady=11)
        sidebar.grid(row=0, column=1, sticky="nsew")
        sidebar.configure(width=354)
        sidebar.pack_propagate(False)
        self.build_firewall_controls(sidebar)
        heading = tk.Frame(sidebar, bg=PANEL)
        heading.pack(fill="x", pady=(0, 5))
        label(heading, "Setup check", size=13, weight="bold").pack(side="left")
        self.setup_button = button(heading, "Refresh", self.refresh_setup)
        self.setup_button.pack(side="right")
        self.diagnostics_button = button(heading, "Copy diagnostics", self.copy_diagnostics)
        self.diagnostics_button.configure(font=("Segoe UI", 8, "bold"), padx=8, pady=3)
        self.diagnostics_button.pack(side="right", padx=(0, 6))
        self.current_ip = label(sidebar, "Current IP   Reading…", weight="bold", size=9)
        self.current_ip.pack(anchor="w", pady=(0, 3))
        label(sidebar, f"Test PC {self.host}   /   Switch 2 {self.switch_ip}",
              fg=MUTED, size=9).pack(anchor="w")
        self.port_info_label = label(
            sidebar, f"DNS UDP {self.dns_port}   /   HTTP TCP {self.http_port}", fg=MUTED, size=9
        )
        self.port_info_label.pack(anchor="w", pady=(0, 7))
        self.setup_rows = {}
        for name in SETUP_ROWS:
            row = tk.Frame(sidebar, bg=PANEL)
            row.pack(fill="x", pady=(0, 5))
            line = tk.Frame(row, bg=PANEL)
            line.pack(fill="x")
            label(line, name, weight="bold").pack(side="left")
            state = label(line, "CHECKING", fg=MUTED, size=8, weight="bold")
            state.pack(side="right")
            if name == "Default routes":
                self.manage_adapters_button = button(line, "Manage…", self.open_other_adapters)
                self.manage_adapters_button.configure(font=("Segoe UI", 8, "bold"), padx=8, pady=2)
                self.manage_adapters_button.pack(side="right", padx=(0, 6))
            detail = label(row, "", fg=MUTED, size=9, wraplength=322)
            detail.pack(anchor="w", pady=(1, 0))
            self.setup_rows[name] = (state, detail)

    def build_firewall_controls(self, sidebar):
        controls = tk.Frame(sidebar, bg=PANEL)
        controls.pack(side="bottom", fill="x", pady=(4, 0))
        tk.Frame(controls, height=1, bg=BORDER).pack(fill="x", pady=(0, 6))
        actions = tk.Frame(controls, bg=PANEL)
        actions.pack(fill="x")
        actions.columnconfigure((0, 1), weight=1, uniform="action")
        self.firewall_add = button(actions, "Add firewall rules", lambda: self.firewall("add"))
        self.firewall_add.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.firewall_remove = button(actions, "Remove firewall rules", lambda: self.firewall("remove"))
        self.firewall_remove.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self.firewall_status = label(
            controls, "Changes require administrator approval.", fg=MUTED, size=9, wraplength=322
        )
        self.firewall_status.pack(anchor="w", pady=(6, 0))

    def refresh_buttons(self):
        open_window = not self.closing
        running = self.responders is not None
        transitioning = bool(self.pending & {"start", "stop"})
        lan_closed = self.lan_dialog is None
        sequence_lock = bool(self.sequence_active)
        can_start = (open_window and lan_closed and not running and not sequence_lock
                     and not self.pending & {"start", "stop", "preflight", "test", "lan", "renew"})
        can_stop = open_window and running and not transitioning
        can_test = can_stop and "test" not in self.pending and not sequence_lock
        can_change_rules = (open_window and lan_closed and not sequence_lock
                             and not self.pending & {"firewall", "preflight"})
        self.start_button.configure(
            state="normal" if can_start else "disabled", bg=ACCENT if can_start else "#26364A"
        )
        self.stop_button.configure(state="normal" if can_stop else "disabled")
        self.test_button.configure(state="normal" if can_test else "disabled")
        can_configure_lan = (open_window and lan_closed and not running and not sequence_lock
                             and not self.pending & {"start", "stop", "test", "firewall", "lan", "preflight", "renew"})
        self.lan_button.configure(state="normal" if can_configure_lan else "disabled")
        self.setup_button.configure(state="normal" if can_change_rules else "disabled")
        for control in (self.firewall_add, self.firewall_remove):
            control.configure(state="normal" if can_change_rules else "disabled")
        can_run_sequence = can_start and self.setup_results.get("Ethernet", ("unknown", ""))[0] == "pass"
        self.sequence_button.configure(
            state="normal" if can_run_sequence else "disabled",
            text="Running sequence…" if sequence_lock else "Run full sequence",
        )
        self.advanced_button.configure(
            state="normal" if open_window and lan_closed and not sequence_lock else "disabled"
        )
        self.manage_adapters_button.configure(
            state="normal" if open_window and self.adapters_dialog is None and not sequence_lock else "disabled"
        )
        self.refresh_renew_buttons()
        self.refresh_cleanup_banner()

    def refresh_cleanup_banner(self):
        if self.closing:
            self.cleanup_banner.grid_remove()
            return
        server_off = self.responders is None and not (self.pending & {"start", "stop"})
        firewall_clear = self.firewall_rules_active is False
        lan_clear = not (self.lan_ipv4 is not None and self.lan_ipv4.ip == self.host)
        if server_off and firewall_clear and lan_clear and self.lan_dialog is None and not self.pending:
            self.cleanup_banner.configure(
                text="All clear \u2014 server stopped, no GUI firewall rules installed, and the "
                     "Ethernet profile is not applied. Safe to reconnect your normal network."
            )
            self.cleanup_banner.grid()
        else:
            self.cleanup_banner.grid_remove()

    def renew_availability(self):
        state = self.lan_ipv4
        visible = bool(
            not self.closing and self.router_watch and not self.router_watch.is_set()
            and state and state.dhcp_enabled is True and state.adapter_id == self.lan_adapter_id
        )
        enabled = (visible and state.link_up and self.responders is None
                   and not self.pending & {"start", "stop", "lan", "lan_adapters", "renew"})
        return visible, enabled

    def refresh_renew_buttons(self):
        visible, enabled = self.renew_availability()
        renewing = "renew" in self.pending
        if visible and self.lan_dialog is None:
            self.renew_button.configure(
                text="Renewing…" if renewing else RENEW_TEXT, state="normal" if enabled else "disabled"
            )
            self.renew_button.pack(side="right", padx=(8, 0))
        else:
            self.renew_button.pack_forget()
        if self.lan_dialog is not None:
            selected = self.lan_dialog.selected()
            self.lan_dialog.show_renew(
                visible and self.lan_dialog is self.router_dialog
                and selected is not None and selected.id == self.lan_adapter_id,
                enabled, renewing
            )

    def log(self, line):
        self.events.put(("log", (datetime.now().strftime("%H:%M:%S"), line)))

    def process_events(self):
        lines = []
        for _ in range(200):
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                lines.append(value)
            elif kind == "console":
                self.show_console_activity(*value)
            elif kind == "blocked":
                self.show_blocked_dns(*value)
            elif kind == "ipv4":
                self.show_lan_ipv4(*value)
            elif kind == "firewall_state":
                if value is not None:
                    self.firewall_rules_active = bool(value)
                self.refresh_cleanup_banner()
            elif kind == "router_timeout":
                generation, watch = value
                if (generation is self.ip_generation and watch is self.router_watch and not watch.is_set()
                        and "renew" not in self.pending):
                    self.show_router_status(
                        "Still waiting for router IPv4. Reconnect the router cable and click Refresh.", AMBER
                    )
            elif self.finish(*value):
                return
        if lines:
            self.write_log(lines)
        self.root.after(60, self.process_events)

    def write_log(self, lines):
        view = self.log_view
        at_end = view.yview()[1] >= 0.999
        view.configure(state="normal")
        for stamp, line in lines:
            view.insert("end", f"{stamp}  ", "time")
            tag = "console" if line.startswith((f"DNS  {self.switch_ip}:", f"HTTP {self.switch_ip}:")) else ()
            view.insert("end", f"{line}\n", tag)
        excess = int(view.index("end-1c").split(".")[0]) - 600
        if excess > 0:
            view.delete("1.0", f"{excess + 1}.0")
        view.configure(state="disabled")
        if at_end:
            view.see("end")
        if self.log_file is not None:
            try:
                for stamp, line in lines:
                    self.log_file.write(f"{stamp}  {line}\n")
                self.log_file.flush()
            except OSError:
                pass

    def clear_log(self):
        self.log_view.configure(state="normal")
        self.log_view.delete("1.0", "end")
        self.log_view.configure(state="disabled")

    def copy_log(self):
        text = self.log_view.get("1.0", "end-1c")
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.log("Activity log copied to the clipboard.")

    def build_diagnostics_report(self, tail_lines=40):
        """Assembles a one-shot troubleshooting snapshot from state already
        tracked on the GUI - no new Windows reads, so it is instant and always
        reflects what the app currently believes, which is what you want when
        something (a Restore, a missing gateway) is stuck.
        """
        lines = [
            "Switch 2 Offline DNS GUI - Diagnostics report",
            f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            "",
        ]

        state = self.lan_ipv4
        if state is None:
            lines += ["Current IP:      Unavailable", "Gateway:         Unavailable"]
        else:
            dhcp_note = {True: ", DHCP", False: ", static"}.get(state.dhcp_enabled, "")
            lines += [
                f"Current IP:      {state.ip or 'No IPv4 address'}",
                f"Gateway:         {state.gateway or '(none)'}",
                f"Adapter:         {state.adapter_name} ({'Up' if state.link_up else 'Down'}{dhcp_note})",
            ]
        lines.append("")

        firewall_state, firewall_detail = self.setup_results.get("Firewall", ("unknown", "Not checked yet."))
        firewall_badge = SETUP_STATES.get(firewall_state, SETUP_STATES["unknown"])[0]
        lines.append(f"Firewall check:       {firewall_badge} - {firewall_detail}")
        lines.append(f"Last firewall action: {self.firewall_status['text']}")
        lines.append("")

        if self.last_lan_result is None:
            lines.append("Last LAN action: none run this session.")
        else:
            r = self.last_lan_result
            verb = {"apply": "Apply", "restore": "Restore"}.get(r["action"], "LAN action")
            lines.append(f"Last LAN action ({verb} at {r['when']}): {r['status'].upper()}")
            for message_line in r["message"].splitlines():
                lines.append(f"  {message_line}")
            if r["details"] and r["details"] != r["message"]:
                lines.append("  Details:")
                for detail_line in r["details"].splitlines():
                    lines.append(f"    {detail_line}")
        lines.append("")

        lines.append("Setup check:")
        for name in SETUP_ROWS:
            row_state, row_detail = self.setup_results.get(name, ("unknown", "Not checked yet."))
            badge = SETUP_STATES.get(row_state, SETUP_STATES["unknown"])[0]
            lines.append(f"  {name}: {badge} - {row_detail}")
        lines.append("")

        recent = self.log_view.get("1.0", "end-1c").splitlines()
        tail = recent[-tail_lines:]
        lines.append(f"Recent activity (last {len(tail)} of {len(recent)} lines):")
        lines.extend(tail)

        return "\n".join(lines)

    def copy_diagnostics(self):
        report = self.build_diagnostics_report()
        self.root.clipboard_clear()
        self.root.clipboard_append(report)
        self.log("Diagnostics report copied to the clipboard.")

    def work(self, operation, task):
        self.pending.add(operation)
        self.refresh_buttons()

        def run():
            try:
                result = task()
            except Exception as exc:
                self.log(f"{operation.capitalize()} failed: {exc}")
                result = False
            self.events.put(("finished", (operation, result)))

        threading.Thread(target=run, daemon=True).start()

    def refresh_setup(self):
        for status, detail in self.setup_rows.values():
            status.configure(text="CHECKING", fg=MUTED)
            detail.configure(text="Reading Windows settings…")
        generation = self.ip_generation
        adapter_id = self.lan_adapter_id
        read_at = monotonic()
        self.work("preflight", lambda: run_preflight(
            self.host, self.switch_ip, adapter_id=adapter_id,
            on_ipv4=lambda state: self.events.put(("ipv4", (generation, read_at, state))),
            on_firewall=lambda present: self.events.put(("firewall_state", present)),
        ))

    def report_lan_ipv4(self, generation, adapter_id):
        read_at = monotonic()
        try:
            state = read_lan_ipv4(adapter_id, self.host)
        except RuntimeError:
            state = None
        self.events.put(("ipv4", (generation, read_at, state)))

    def show_lan_ipv4(self, generation, read_at, state):
        if generation is not self.ip_generation or read_at < self.ip_read_at or self.closing:
            return
        self.ip_read_at = read_at
        self.lan_ipv4 = state
        if state is None:
            self.current_ip.configure(text="Current IP   Unavailable")
        else:
            self.current_ip.configure(text=f"Current IP   {state.ip or 'No IPv4 address'}")
        self.refresh_cleanup_banner()
        watch = self.router_watch
        if watch is None:
            self.refresh_renew_buttons()
            return
        if state and state.ready:
            if not watch.is_set():
                self.log(f"Router IPv4 ready on {state.adapter_name} ({state.ip}, gateway {state.gateway}).")
                watch.set()
            self.show_router_status(f"Router IPv4 ready   •   Gateway {state.gateway}", ACCENT)
        elif watch.is_set():
            self.show_router_status("Router IPv4 unavailable. Check the Ethernet link and click Refresh.", AMBER)
        else:
            self.refresh_renew_buttons()

    def show_router_status(self, message, color):
        self.router_status.configure(text=message, fg=color)
        if self.router_dialog is not None and self.router_dialog is self.lan_dialog:
            self.router_dialog.show_feedback(message, color)
        self.refresh_renew_buttons()

    def stop_router_watch(self):
        if self.router_watch is not None:
            self.router_watch.set()
            self.router_watch = None
        self.router_dialog = None
        self.router_status.configure(text=FOOTER_TEXT, fg=MUTED)

    def watch_router_after_restore(self):
        self.router_dialog = self.lan_dialog
        self.start_router_poll()
        self.show_router_status(
            "Settings restored. Waiting for router IPv4… Connect Ethernet to your router.", AMBER
        )

    def start_router_poll(self):
        if self.router_watch is not None:
            self.router_watch.set()
        watch = self.router_watch = threading.Event()
        generation = self.ip_generation
        adapter_id = self.lan_adapter_id

        def poll():
            deadline = monotonic() + ROUTER_CHECK_LIMIT
            while not watch.is_set():
                self.report_lan_ipv4(generation, adapter_id)
                remaining = deadline - monotonic()
                if remaining <= 0:
                    self.events.put(("router_timeout", (generation, watch)))
                    return
                watch.wait(min(ROUTER_CHECK_INTERVAL, remaining))

        threading.Thread(target=poll, daemon=True).start()

    def renew_ipv4(self):
        _, enabled = self.renew_availability()
        if not enabled:
            return
        if self.lan_dialog is not None:
            selected = self.lan_dialog.selected()
            if self.lan_dialog is not self.router_dialog or selected is None or selected.id != self.lan_adapter_id:
                return
            self.lan_dialog.set_busy(True)
        generation = self.ip_generation
        adapter_id = self.lan_adapter_id

        def request_lease():
            status = run_lan("renew", adapter_id, self.log)
            self.report_lan_ipv4(generation, adapter_id)
            return status == "ready"

        self.work("renew", request_lease)
        self.show_router_status("Requesting router IPv4…", AMBER)

    def show_setup(self, checks):
        results = {name: (state, detail) for name, state, detail in checks or ()}
        self.setup_results = results
        for name, (status, detail) in self.setup_rows.items():
            state, message = results.get(name, ("unknown", "Windows did not return this check."))
            badge, color = SETUP_STATES.get(state, SETUP_STATES["unknown"])
            status.configure(text=badge, fg=color)
            detail.configure(text=message)

    def open_lan_settings(self):
        self.lan_dialog = LanSettingsDialog(
            self.root, self.refresh_lan_adapters, self.change_lan, self.dismiss_lan_settings, self.renew_ipv4
        )
        self.lan_dialog.choice.bind("<<ComboboxSelected>>", lambda event: self.refresh_renew_buttons(), add="+")
        if self.router_watch is not None and not self.router_watch.is_set():
            self.router_dialog = self.lan_dialog
            self.show_router_status(self.router_status["text"], self.router_status["fg"])
        self.refresh_lan_adapters()

    def refresh_lan_adapters(self):
        self.lan_dialog.set_busy(True)
        self.lan_dialog.adapter_status.configure(text="Reading Windows adapters…")
        if "lan_adapters" not in self.pending:
            self.work("lan_adapters", list_lan_adapters)
        else:
            self.refresh_buttons()

    def dismiss_lan_settings(self):
        if "lan" in self.pending:
            return
        refresh = self.lan_dialog.attempted_change
        self.router_dialog = None
        self.lan_dialog.window.destroy()
        self.lan_dialog = None
        if refresh:
            self.refresh_setup()
        else:
            self.refresh_buttons()

    def change_lan(self, action, adapter):
        dialog = self.lan_dialog
        self.stop_router_watch()
        self.lan_adapter_id = adapter.id
        self.lan_ipv4 = None
        generation = self.ip_generation = object()
        dialog.attempted_change = True
        dialog.set_busy(True)
        dialog.done.configure(state="disabled")
        dialog.show_feedback("Waiting for Windows…", AMBER)

        def update_adapter():
            messages = []

            def report(message):
                messages.append(message)
                self.log(message)

            self.log(f"Requesting {action} for the Ethernet adapter {adapter.name}.")
            status = run_lan(action, adapter.id, report)
            if action != "restore" or status != "ready":
                self.report_lan_ipv4(generation, adapter.id)
            if status == "ready":
                message = ("CIVSWITCH LAN settings applied." if action == "apply"
                           else "Previous Ethernet settings restored.")
                return status, message, "", action
            details = [line for line in messages if not line.startswith("Waiting for Windows")]
            if not details:
                details = ["LAN action incomplete. See the Activity log."]
            message = details[0]
            if len(details) > 1:
                first_detail = details[1].strip().partition("\n")[0]
                message += "\n" + (first_detail[:177] + "…" if len(first_detail) > 177 else first_detail)
            return status, message, "\n".join(details), action

        self.work("lan", update_adapter)

    def show_console_activity(self, session, protocol, stamp, label=None):
        if session is not self.session:
            return
        if protocol in self.console_steps:
            message = {"dns": "Request received", "http": "Reply sent"}[protocol]
            self.console_steps[protocol].configure(text=f"{message} at {stamp}", fg=ACCENT)
            self.console_hint.configure(text=f"Traffic from Switch 2 at {self.switch_ip}.", fg=MUTED)
            self.wired_test_times[protocol] = stamp
            self.update_wired_summary()
        else:
            # A listen-only diagnostic port saw traffic. This only confirms what
            # else the console tried - it never answers, and it does not affect
            # the DNS/HTTP status above.
            parts = protocol.split(":")
            detail = f"{parts[1].upper()} {parts[2]}" if len(parts) == 3 else protocol
            note = f" ({label})" if label else ""
            self.console_hint.configure(
                text=f"Also saw {detail}{note} traffic from {self.switch_ip} at {stamp} - not answered.",
                fg=AMBER,
            )

    def update_wired_summary(self):
        """Fixed-position summary of the Switch's own wired test, built from
        the two timestamps the console-activity steps above already show -
        this never does a new Windows read, it just restates them together.
        """
        dns_stamp = self.wired_test_times.get("dns")
        http_stamp = self.wired_test_times.get("http")
        if dns_stamp and http_stamp:
            self.wired_summary.configure(
                text=f"Wired test confirmed — DNS request at {dns_stamp}, HTTP reply at {http_stamp}.",
                fg=ACCENT,
            )
        elif dns_stamp:
            self.wired_summary.configure(
                text=f"DNS request seen at {dns_stamp}. Waiting for the HTTP reply.", fg=AMBER
            )
        elif http_stamp:
            self.wired_summary.configure(
                text=f"HTTP reply sent at {http_stamp}. Waiting for the DNS request.", fg=AMBER
            )

    def show_blocked_dns(self, session, hostname, qtype, outcome, stamp):
        if session is not self.session:
            return
        key = (hostname, qtype)
        entry = self.blocked_dns.get(key)
        if entry is None:
            entry = self.blocked_dns[key] = {"hostname": hostname, "qtype": qtype, "count": 0}
        entry["count"] += 1
        entry["last_seen"] = stamp
        entry["outcome"] = outcome
        self.refresh_blocked_dns_panel()

    def refresh_blocked_dns_panel(self):
        for child in self.blocked_rows.winfo_children():
            child.destroy()
        if not self.blocked_dns:
            self.blocked_empty.configure(text="None yet.")
            self.blocked_empty.pack(anchor="w")
            return
        self.blocked_empty.pack_forget()
        entries = sorted(self.blocked_dns.values(), key=lambda entry: entry["last_seen"], reverse=True)
        shown, rest = entries[:6], entries[6:]
        for entry in shown:
            qtype_name = DNS_QTYPE_NAMES.get(entry["qtype"], f"type {entry['qtype']}")
            plural = "" if entry["count"] == 1 else "s"
            label(
                self.blocked_rows,
                f"{entry['hostname']} ({qtype_name}) — {entry['count']} request{plural} blocked, "
                f"last seen {entry['last_seen']}",
                fg=MUTED, size=9,
            ).pack(anchor="w")
        if rest:
            label(self.blocked_rows, f"+ {len(rest)} more", fg=MUTED, size=9).pack(anchor="w")

    def start(self):
        self.status.configure(text="STARTING SERVER", fg=AMBER)
        self.check_status.configure(text="PC self-test pending", fg=MUTED)
        self.console_hint.configure(text=f"Waiting for Switch 2 at {self.switch_ip}.", fg=MUTED)
        for step in self.console_steps.values():
            step.configure(text="Waiting", fg=MUTED)
        self.wired_test_times = {}
        self.wired_summary.configure(text="Waiting for the Switch 2's wired test.", fg=MUTED)
        self.blocked_dns = {}
        self.refresh_blocked_dns_panel()
        session = self.session = object()

        def console_activity(protocol, client_ip, label=None):
            if client_ip == self.switch_ip:
                stamp = datetime.now().strftime("%H:%M:%S")
                self.events.put(("console", (session, protocol, stamp, label)))

        def blocked_dns_event(hostname, qtype, client_ip, outcome):
            if client_ip == self.switch_ip:
                stamp = datetime.now().strftime("%H:%M:%S")
                self.events.put(("blocked", (session, hostname, qtype, outcome, stamp)))

        recognize_switch1 = self.recognize_switch1
        diagnostic_ports = DIAGNOSTIC_PORTS if self.diagnostic_enabled else ()

        def start_responders():
            ethernet, detail = check_ethernet(self.host)
            if ethernet != "pass":
                self.log(f"Ethernet is not ready. {detail}")
                return False
            try:
                responders = Responders(
                    self.host, self.dns_port, self.http_port, self.log,
                    allowed_client_ips={self.host, self.switch_ip}, on_activity=console_activity,
                    recognize_switch1=recognize_switch1, diagnostic_ports=diagnostic_ports,
                    on_blocked=blocked_dns_event,
                )
            except OSError as exc:
                self.log(f"Cannot start listeners: {exc}")
                if getattr(exc, "winerror", None) == 10049:
                    self.log(f"Assign {self.host} to the PC Ethernet adapter, then retry.")
                else:
                    self.log(f"Check whether UDP {self.dns_port} or TCP {self.http_port} is already in use.")
                return False
            try:
                responders.start()
            except Exception:
                responders.close()
                raise
            self.log(f"Listening on {self.host} / UDP {self.dns_port} and TCP {self.http_port}.")
            if responders.diagnostics:
                ports = ", ".join(f"{s.label} {s.server_address[1]}" for s in responders.diagnostics)
                self.log(f"Also watching (listen-only, no replies): {ports}.")
            return responders

        self.work("start", start_responders)

    def stop(self):
        self.status.configure(text="STOPPING SERVER", fg=AMBER)
        self.session = None
        if self.test_cancel is not None:
            self.test_cancel.set()
            self.check_status.configure(text="PC self-test cancelled", fg=MUTED)
        responders = self.responders

        def stop_responders():
            responders.close()
            self.log("Server stopped.")
            return True

        self.work("stop", stop_responders)

    def test(self):
        self.check_status.configure(text="Running PC self-test…", fg=AMBER)
        self.log("Running PC self-test against the local DNS and HTTP listeners.")
        cancelled = self.test_cancel = threading.Event()
        self.work("test", lambda: run_checks(
            self.host, self.dns_port, self.http_port, self.log, cancelled=cancelled
        ))

    def firewall(self, action):
        self.firewall_action = action
        self.firewall_status.configure(text="Waiting for Windows…", fg=AMBER)
        self.work("firewall", lambda: run_firewall(action, self.log))

    def finish(self, operation, result):
        self.pending.remove(operation)
        if operation == "start":
            self.responders = result or None
            self.status.configure(
                text="SERVER RUNNING" if result else "START FAILED", fg=ACCENT if result else RED
            )
            if not result:
                self.session = None
                self.console_hint.configure(text="Start the server to watch for the Switch 2.", fg=MUTED)
        elif operation == "stop":
            if result or self.closing:
                self.responders = None
            if result:
                self.check_status.configure(text="PC self-test pending", fg=MUTED)
                self.console_hint.configure(text="Server stopped. Last activity shown below.", fg=MUTED)
            self.status.configure(
                text="SERVER STOPPED" if result else "STOP FAILED", fg=MUTED if result else RED
            )
        elif operation == "test":
            if not self.test_cancel.is_set():
                self.check_status.configure(
                    text="PC self-test passed" if result else "PC self-test failed",
                    fg=ACCENT if result else RED
                )
            self.test_cancel = None
        elif operation == "preflight":
            self.show_setup(result)
        elif operation == "lan_adapters":
            if self.lan_dialog is not None:
                self.lan_dialog.show_adapters(result)
        elif operation == "renew":
            if self.lan_dialog is not None:
                self.lan_dialog.set_busy(False)
            if not self.closing and self.router_watch and not self.router_watch.is_set():
                self.start_router_poll()
                message = ("Waiting for router IPv4…" if result else
                           "Still waiting for router IPv4. See the Activity log for the renewal result.")
                self.show_router_status(message, AMBER)
        elif operation == "lan":
            status, message, details, action = result or (
                "failed", "LAN action incomplete. See the Activity log.", "", None
            )
            self.last_lan_result = {
                "action": action, "status": status, "message": message, "details": details,
                "when": datetime.now().strftime("%H:%M:%S"),
            }
            color = {"ready": ACCENT, "pending": AMBER, "failed": RED}[status]
            self.lan_dialog.show_feedback(
                message, color, details, "Copy status" if status == "pending" else "Copy error"
            )
            self.lan_dialog.done.configure(state="normal")
            if not self.closing:
                if status == "ready" and action == "restore":
                    self.watch_router_after_restore()
                self.refresh_lan_adapters()
        elif operation == "firewall":
            action = self.firewall_action
            self.firewall_action = None
            self.firewall_status.configure(
                text={"add": "Firewall rules added.", "remove": "Firewall rules removed."}[action]
                if result else "Firewall action incomplete. See log.",
                fg=ACCENT if result else RED
            )
            if not self.closing:
                self.refresh_setup()
        elif operation == "other_adapters":
            if self.adapters_dialog is not None:
                self.adapters_dialog.show_candidates(result)
        elif operation == "adapter_toggle":
            if self.adapters_dialog is not None:
                self.adapters_dialog.show_toggle_result(bool(result))
        if self.sequence_active:
            self.advance_sequence(operation, result)
        self.refresh_buttons()
        return self.closing and self.finish_close()

    def advance_sequence(self, operation, result):
        """Carries "Run full sequence" from Add firewall rules -> Start server
        -> Run PC self-test, reusing the exact same operations a manual click
        on each button would run. Stops (without treating it as an error) the
        moment any step does not succeed.
        """
        if operation == "firewall" and self.sequence_active == "firewall":
            if result:
                self.sequence_active = "start"
                self.start()
            else:
                self.sequence_active = None
                self.log("Full sequence stopped: firewall rules were not added.")
        elif operation == "start" and self.sequence_active == "start":
            if result:
                self.sequence_active = "test"
                self.test()
            else:
                self.sequence_active = None
                self.log("Full sequence stopped: the server did not start.")
        elif operation == "test" and self.sequence_active == "test":
            self.sequence_active = None
            self.log("Full sequence finished.")
        elif operation == "stop":
            # A manual Stop during the sequence is treated as an explicit abort.
            self.sequence_active = None

    def run_sequence(self):
        if self.sequence_active or self.responders is not None:
            return
        if self.setup_results.get("Ethernet", ("unknown", ""))[0] != "pass":
            self.log(
                "Run full sequence needs the Ethernet check to show OK first - open "
                "CIVSWITCH LAN settings and apply the profile to the right adapter."
            )
            return
        self.sequence_active = "firewall"
        self.refresh_buttons()
        self.log("Running full sequence: add firewall rules, start the server, then run the PC self-test.")
        self.firewall("add")

    def open_advanced_settings(self):
        if self.advanced_dialog is not None or self.lan_dialog is not None:
            return
        self.advanced_dialog = AdvancedSettingsDialog(self.root, self)

    def refresh_port_labels(self):
        self.port_info_label.configure(text=f"DNS UDP {self.dns_port}   /   HTTP TCP {self.http_port}")

    def open_other_adapters(self):
        if self.adapters_dialog is not None:
            return
        self.adapters_dialog = OtherAdaptersDialog(self.root, self)
        self.adapters_dialog.refresh()

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.sequence_active = None
        self.stop_router_watch()
        self.refresh_buttons()
        if "firewall" in self.pending:
            self.firewall_status.configure(text="Closing after Windows finishes the firewall request.", fg=AMBER)
        if "lan" in self.pending:
            self.lan_dialog.show_feedback(
                "Closing after Windows finishes the Ethernet settings request.", AMBER
            )
        if "renew" in self.pending:
            self.router_status.configure(text="Closing after Windows finishes the renewal request.", fg=AMBER)
        self.finish_close()

    def finish_close(self):
        if self.pending & {"start", "stop"}:
            return False
        if self.responders is not None:
            self.stop()
            return False
        if self.pending & {"firewall", "lan", "renew", "other_adapters", "adapter_toggle"}:
            return False
        if self.log_file is not None:
            try:
                self.log_file.close()
            except OSError:
                pass
            self.log_file = None
        self.root.destroy()
        return True


if __name__ == "__main__":
    root = tk.Tk()
    SwitchGui(root)
    root.mainloop()
