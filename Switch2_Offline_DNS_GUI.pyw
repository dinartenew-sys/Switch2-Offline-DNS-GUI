import os
import ipaddress
import json
import queue
import re
import socket
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from datetime import datetime
from pathlib import Path
from time import monotonic
import ctypes

# Request admin privileges at startup
def request_admin():
    """Re-launch the script with admin privileges if not already running as admin."""
    if not ctypes.windll.shell32.IsUserAnAdmin():
        # A built exe is its own interpreter, so argv[0] is not a script to pass on.
        arguments = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
        ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, subprocess.list2cmdline(arguments), None, 1
        )
        sys.exit()

DEMO_FLAG = "--demo"
SMOKE_TEST_FLAG = "--smoke-test"
# Demo mode and the build's smoke test change nothing on the PC, so they need no elevation.
if not {DEMO_FLAG, SMOKE_TEST_FLAG} & set(sys.argv[1:]):
    request_admin()

from switch2_build import APP_VERSION, build_id
from switch2_dialogs import (
    ACCENT, AMBER, BG, BORDER, LOG_BG, MUTED, PANEL, RED, RENEW_TEXT, TEXT,
    AdvancedSettingsDialog, LanSettingsDialog, OtherAdaptersDialog, apply_styles, button, card, divider,
    entry, heading, label, style_title_bar,
)
from switch2_theme_enhanced import CHIP_BG, NOTICE_BG, PILL, SELECTION, TIMESTAMP
from switch2_config import (
    DEFAULT_PC_IP, DEFAULT_PREFIX, DEFAULT_SWITCH_IP, LanProfile, app_data_dir, load_console_details,
    load_profile, load_setting,
)
from switch2_firewall import run_firewall
from switch2_lan import any_backup_saved, list_lan_adapters, run_lan
from switch2_offline_dns_http import DIAGNOSTIC_PORTS, Responders
from switch2_preflight import (
    check_ethernet, check_isolation, check_target_route, read_lan_ipv4, run_preflight,
)
from switch2_self_test import run_checks
from switch2_servers import describe
from switch2_link import start_link_watch
from switch2_log_utils import SessionLog, bounded_lines, redact
from switch2_injector import (
    OUTCOMES, InjectionCancelled, TransferInterrupted, check_loader, read_js, send_js, validate_target,
)
from switch2_history import Attempt, append_record
from switch2_payloads import cached_library, find as find_payload, identify, read_library
from switch2_resources import verify as verify_resources
from switch2_tool_dialogs import DiagnosticsDialog, ExportPreviewDialog, HistoryDialog, PayloadLibraryDialog


DNS_PORT = 53
HTTP_PORT = 80
ROUTER_CHECK_INTERVAL = 4
ROUTER_CHECK_LIMIT = 180
# Lines kept in the Activity log panel; older ones stay in the session log file.
MAX_VIEW_LINES = 600
# Windows needs a moment after the cable goes in before the address is usable.
LINK_SETTLE_MS = 2000


# Link and console messages from switch2_link.py, coloured like the setup states they describe.
LINK_LINE_TAGS = (
    ("Ethernet connected", "link_up"),
    ("Ethernet disconnected", "link_down"),
    ("Switch 2 reachable", "link_up"),
    ("Switch 2 no longer answers", "link_down"),
)
SETUP_ROWS = ("Ethernet", "Default routes", "Isolation", "Firewall")
# How often the running server re-checks, in dual-network mode, that nothing links the two networks.
ISOLATION_CHECK_INTERVAL = 30
# Badge text and symbol per setup state; the pill colours come from the theme (PILL).
SETUP_STATES = {
    "pass": ("OK", "✓"),
    "warn": ("CHECK", "⚠"),
    "fail": ("FIX", "✗"),
    "unknown": ("UNKNOWN", "◯"),
}

# The injector's status while a payload operation runs, by stage.
INJECT_STAGES = {
    "checking": "CHECKING ISOLATION…",
    "connecting": "CONNECTING…",
    "sending": "SENDING…",
    "waiting": "WAITING FOR REPLY…",
}
# The status after a send, by outcome (see switch2_injector.OUTCOMES).
SEND_RESULTS = {
    "not_sent": ("NOT SENT", "red"),
    "transmission_started": ("SEND INTERRUPTED", "amber"),
    "send_completed": ("SENT · NO REPLY", "amber"),
    "reply_received": ("SENT · REPLY", "accent"),
}


# The checks that must all read "pass", freshly, before anything talks to the console:
# the injector always, and the responder and the watchdog too in Strict offline mode.
REQUIRED_OFFLINE_CHECKS = ("Ethernet", "Default routes", "Isolation")


def same_version(first, second):
    """Whether two version texts agree as far as the shorter one goes ("20.4" and "20.4.0" do;
    "4.0" and "20.4.0" do not). Texts without numbers are compared as plain text."""
    first_parts, second_parts = re.findall(r"\d+", first), re.findall(r"\d+", second)
    if not first_parts or not second_parts:
        return first.strip().casefold() == second.strip().casefold()
    return all(int(a) == int(b) for a, b in zip(first_parts, second_parts))


def required_checks_problem(checks):
    """The first required check that did not pass, as (name, state, detail), or None.

    A missing or unreadable result counts as not passing.
    """
    states = {name: (state, detail) for name, state, detail in checks or ()}
    for name in REQUIRED_OFFLINE_CHECKS:
        state, detail = states.get(name, ("unknown", "Windows did not return this check."))
        if state != "pass":
            return name, state, detail
    return None


# The named states after a Restore. Each is a reading of Windows settings; none of them
# is a lookup or web test, and a Windows "internet" icon is not taken as recovery.
RESTORE_WAITING = "Configuration restored · waiting for the router's IPv4 lease"
RESTORE_READY = "Configuration restored · router ready · DNS listed"
RESTORE_NO_DNS = "Configuration restored · router ready · DNS unavailable or unverified"
RESTORE_FAILED = "Recovery failed · the backup is kept for another attempt"


# Only the record types a console connectivity test is ever likely to send;
# anything else just falls back to "type N" rather than growing this table.
DNS_QTYPE_NAMES = {
    1: "A", 2: "NS", 5: "CNAME", 6: "SOA", 12: "PTR", 15: "MX",
    16: "TXT", 28: "AAAA", 33: "SRV", 41: "OPT", 65: "HTTPS",
}


class ActivityTally:
    """The console's DNS and HTTP activity in one server session, counted on the
    responder threads.

    A burst of requests becomes one queued GUI event rather than one per request:
    the first record after take() queues ("activity", tally) and later records only
    add to the counts, so every request is still counted and nothing is dropped.
    """

    def __init__(self, session, events):
        self.session = session
        self._events = events
        self._lock = threading.Lock()
        self._first_seen = {}
        self._answered = {}
        self._blocked = {}
        self._queued = False

    def _record(self, change):
        with self._lock:
            change()
            notify = not self._queued
            self._queued = True
        if notify:
            self._events.put(("activity", self))

    def console(self, protocol, stamp):
        def change():
            self._first_seen.setdefault(protocol, stamp)
            self._answered[protocol] = self._answered.get(protocol, 0) + 1
        self._record(change)

    def blocked(self, hostname, qtype, outcome, stamp):
        def change():
            entry = self._blocked.setdefault((hostname, qtype), {"count": 0})
            entry["count"] += 1
            entry["last_seen"] = stamp
            entry["outcome"] = outcome
        self._record(change)

    def take(self):
        """Everything recorded since the last take: (first time per protocol, answered
        counts per protocol, blocked counts)."""
        with self._lock:
            first_seen, answered, blocked = self._first_seen, self._answered, self._blocked
            self._first_seen, self._answered, self._blocked, self._queued = {}, {}, {}, False
        return first_seen, answered, blocked


def gather_diagnostics(host, switch_ip, prefix, dual_network, firewall_interface,
                       dns_port, http_port, server_running):
    """Worker-thread diagnostics: the read-only setup check and, when the server is up,
    the responder self-test, as one list of (group, name, state, detail) rows. Changes
    nothing and never contacts the console.
    """
    rows = [
        ("system", name, state, detail)
        for name, state, detail in run_preflight(
            host, switch_ip, prefix=prefix, dual_network=dual_network,
            firewall_interface=firewall_interface, dns_port=dns_port, http_port=http_port,
        )
    ]
    if server_running:
        responder = []
        run_checks(host, dns_port, http_port, lambda line: None,
                   on_result=lambda ok, name, detail: responder.append(
                       (name, "pass" if ok else "fail", detail)))
        rows.extend(("responder", name, state, detail) for name, state, detail in responder)
    else:
        rows.append(("responder", "Responder self-test", "unknown",
                     "Start the server, then re-run, to test the DNS and HTTP replies."))
    rows.append(("manual", "On the console", "manual",
                 "Verify on the console that the connection test works and the internet is "
                 "unreachable. Passing local checks does not prove the console is isolated."))
    return rows


class SwitchGui:
    def __init__(self, root, host=DEFAULT_PC_IP, dns_port=DNS_PORT, http_port=HTTP_PORT,
                 switch_ip=DEFAULT_SWITCH_IP, prefix=DEFAULT_PREFIX, demo=False, loader_port=None):
        self.root = root
        # Demo mode: simulated Windows readings and a loopback loader (switch2_demo.py).
        self.demo = demo
        self.host = host
        self.switch_ip = switch_ip
        self.prefix = prefix
        self.dns_port = dns_port
        self.http_port = http_port
        self.events = queue.Queue()
        # Log lines from any thread wait here and one queued "lines" event carries them
        # all, so a burst of responder lines cannot hold status events back.
        self.pending_lines = []
        self.pending_lines_lock = threading.Lock()
        # Lines taken off the queue in the current tick but not yet written; the file
        # gets them even when that tick closes the window.
        self.unwritten_lines = []
        self.activity_tally = None
        # Running totals for the current (or most recent) server run, shown live in the
        # Activity panel: requests the responder answered and DNS queries it refused.
        self.answered_count = 0
        self.blocked_count = 0
        # Separate, explicit CivSwitch JS sender. Never auto-send on connect.
        self.inject_target_ip = tk.StringVar(value=self.switch_ip)
        self.inject_target_port = tk.StringVar(value=str(loader_port or 9026))
        self.inject_payload_path = tk.StringVar(value="")
        self.inject_cancel = threading.Event()
        self.inject_attempt = None
        self.library_dialog = None
        self.history_dialog = None
        self.diagnostics_dialog = None
        self.lan_attempt = None
        self.sequence_attempt = None
        # Lines dropped from the top of the Activity log panel (the file keeps them).
        self.trimmed_lines = 0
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
        self.link_refresh_timer = None
        # Set while the Setup check shows the LAN profile active: the link
        # watcher pings the Switch 2 only then.
        self.switch_probe_wanted = threading.Event()

        # Local-only responder settings (Advanced settings dialog); changing
        # these never touches Windows Firewall or the Ethernet adapter.
        self.recognize_switch1 = True
        self.diagnostic_enabled = True
        # Dual-network mode: the PC keeps its internet on another adapter, so the
        # Default routes check expects that, Manage is locked, and a watchdog stops
        # the server if forwarding or sharing ever links the two networks.
        self.dual_network = False
        # Strict offline mode: the responder also needs fresh, complete passes of every
        # required check to start, and a watchdog re-checks them in either mode.
        self.strict_offline = load_setting("strict_offline", False)
        # What the user says about their console (Advanced settings); never verified.
        self.console_details = load_console_details()
        self.session_strict = False
        self.isolation_timer = None
        self.advanced_dialog = None

        # Setup-check results as last read, used to gate "Run full sequence"
        # and to tell whether any GUI firewall rule is still present.
        self.setup_results = {}
        self.firewall_rules_active = None
        # Whether Windows still holds a previous-settings backup (the profile is applied
        # somewhere); None until read, or when the read fails.
        self.backup_saved = None
        # Set when a Setup check is asked for while one is still reading Windows.
        self.setup_refresh_queued = False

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
        # The latest named Restore state (RESTORE_*), for the status line and diagnostics.
        self.restore_state = None

        # Blocked DNS queries seen from the Switch 2 this session, grouped by
        # (hostname, qtype) with a running count and last-seen time, and the
        # DNS/HTTP timestamps of the Switch's own connection test (for the
        # "Connection test confirmed" log line) - both reset at the start of each server run.
        self.blocked_dns = {}
        self.wired_test_times = {}
        self.log_line_count = 0

        self.log_path, self.log_file = self._open_session_log()

        mode = "[DEMO - simulated, changes nothing]" if demo else "[Admin]"
        root.title(f"Switch 2 Offline Toolkit v{APP_VERSION} {mode} - build {build_id()}")
        icon = Path(__file__).with_name("app_icon.ico")
        if icon.exists():
            try:
                # default= also applies the icon to every dialog window.
                root.iconbitmap(default=str(icon))
            except tk.TclError:
                pass
        root.configure(bg=BG)
        root.geometry("1220x820")
        root.minsize(1080, 740)
        root.protocol("WM_DELETE_WINDOW", self.close)
        # Tk creates the frame that owns the title bar only when it first lays the window out, so lay it
        # out hidden and style the title bar before showing: the window appears complete and already dark.
        show_when_built = root.state() == "normal"
        root.withdraw()
        self.build()
        root.update_idletasks()
        style_title_bar(root)
        if show_when_built:
            root.deiconify()
        self.log("Ready. Connect the PC to the Switch 2 over Ethernet, through the dock or the router the Switch uses.")
        if self.log_path is not None:
            self.log(f"Session log: {self.log_path}")
        self.log(f"Build {build_id()}.")
        if demo:
            self.log("DEMO MODE: adapters, checks, firewall and LAN changes are simulated, and the loader is a "
                     "local test service on 127.0.0.1. Nothing on this PC or any console is changed.")
        problems = verify_resources()
        if problems:
            self.log("⚠ Packaged files problem: " + " ".join(problems)
                     + " Re-extract or rebuild the app; helper actions may fail.")
        self.link_watch_stop = start_link_watch(
            self.log, on_change=lambda is_up: self.events.put(("link", is_up)),
            switch_ip=self.switch_ip, probe_wanted=self.switch_probe_wanted,
        )
        root.after(60, self.process_events)
        self.refresh_setup()

    def _open_session_log(self):
        """Best-effort session log under the user's local app-data folder, split into
        parts past a size limit. Failures never affect the app: the Activity log panel
        is always the primary record.
        """
        log = SessionLog(app_data_dir() / "logs", prefix="demo-session" if self.demo else "session")
        return (log.path, log) if log.file is not None else (None, None)

    def build(self):
        apply_styles(self.root)
        layout = tk.Frame(self.root, bg=BG, padx=16, pady=14)
        layout.pack(fill="both", expand=True)
        layout.columnconfigure(0, weight=1)
        layout.rowconfigure(3, weight=1)

        header = tk.Frame(layout, bg=BG)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.columnconfigure(0, weight=1)
        title = tk.Frame(header, bg=BG)
        title.grid(row=0, column=0, sticky="w")
        label(title, "Switch 2 Offline Toolkit", bg=BG, size=17, weight="bold").pack(side="left")
        label(title, f"v{APP_VERSION}", bg=BG, fg=MUTED, size=10).pack(side="left", padx=(8, 0), pady=(5, 0))
        label(header, "Local DNS and HTTP responder for the Switch 2 connection test, "
              "with a manual CivSwitch JS sender.", bg=BG, fg=MUTED, size=9).grid(row=1, column=0, sticky="w")
        chip = card(header, bg=CHIP_BG, padx=12, pady=6)
        chip.grid(row=0, column=1, rowspan=2, sticky="e")
        self.status_dot = label(chip, "●", bg=CHIP_BG, fg=MUTED, size=9)
        self.status_dot.pack(side="left", padx=(0, 7))
        self.status = label(chip, "SERVER STOPPED", bg=CHIP_BG, fg=MUTED, size=9, weight="bold")
        self.status.pack(side="left")

        toolbar = card(layout)
        toolbar.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        controls = tk.Frame(toolbar, bg=PANEL, padx=12, pady=10)
        controls.pack(fill="x")
        self.start_button = button(controls, "Start server", self.start, primary=True)
        self.stop_button = button(controls, "Stop server", self.stop)
        self.test_button = button(controls, "Run PC self-test", self.test)
        diagnostics_button = button(controls, "Diagnostics…", self.open_diagnostics)
        for control in (self.start_button, self.stop_button, self.test_button, diagnostics_button):
            control.pack(side="left", padx=(0, 6))

        tk.Frame(controls, bg=BORDER, width=1).pack(side="left", fill="y", padx=(6, 12), pady=3)

        self.lan_button = button(controls, "CIVSWITCH LAN settings…", self.open_lan_settings)
        self.sequence_button = button(controls, "Run full sequence", self.run_sequence)
        self.advanced_button = button(controls, "Advanced settings…", self.open_advanced_settings)
        for control in (self.lan_button, self.sequence_button, self.advanced_button):
            control.pack(side="left", padx=(0, 6))

        self.check_status = label(controls, "PC self-test pending", fg=MUTED, size=9)
        self.check_status.pack(side="right", padx=(6, 2))

        # The warning strip is the toolbar's footer.
        notice = tk.Frame(toolbar, bg=NOTICE_BG)
        notice.pack(fill="x")
        tk.Frame(notice, bg=AMBER, width=3).pack(side="left", fill="y")
        notice_text = ("DEMO MODE  -  every adapter, check, firewall and LAN result is simulated, and Send JS "
                       "goes to a local test loader. Nothing on this PC or any console is changed."
                       if self.demo else
                       "⚠  Use the PC's Ethernet only. Disconnect Wi-Fi and VPN, and keep bridging and "
                       "Internet Connection Sharing off.")
        label(notice, notice_text, bg=NOTICE_BG, fg=AMBER, size=9, weight="bold" if self.demo else "normal",
              padx=10, pady=5).pack(side="left")

        self.build_injector(layout)

        body = tk.Frame(layout, bg=BG)
        body.grid(row=3, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        self.build_activity(left)
        self.build_setup(body)

        # The guide strip: the next step to take, and the all-clear once everything is back.
        footer = card(layout, bg=CHIP_BG, padx=12, pady=7)
        footer.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        footer.columnconfigure(0, weight=1)
        self.cleanup_banner = label(footer, "", bg=CHIP_BG, fg=ACCENT, size=9, weight="bold", wraplength=800)
        self.cleanup_banner.grid(row=0, column=0, sticky="w", pady=(0, 3))
        self.cleanup_banner.grid_remove()
        router_row = tk.Frame(footer, bg=CHIP_BG)
        router_row.grid(row=1, column=0, sticky="ew")
        self.router_status = label(router_row, "", bg=CHIP_BG, size=9, wraplength=760)
        self.router_status.pack(side="left")
        self.renew_button = button(router_row, RENEW_TEXT, self.renew_ipv4)

    def build_injector(self, layout):
        """Keep the payload injector in the same window as DNS/HTTP controls."""
        # One row, laid out with grid so the payload path is what shrinks on a narrow window.
        frame = card(layout, padx=14, pady=8)
        frame.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        frame.columnconfigure(6, weight=1)
        heading(frame, "CivSwitch injector").grid(row=0, column=0, sticky="w", padx=(0, 16))
        label(frame, "Switch IP", fg=MUTED, size=9).grid(row=0, column=1, padx=(0, 6))
        self.inject_ip_entry = entry(frame, self.inject_target_ip, width=14, mono=True)
        self.inject_ip_entry.grid(row=0, column=2, ipady=5, padx=(0, 10))
        label(frame, "Port", fg=MUTED, size=9).grid(row=0, column=3, padx=(0, 6))
        self.inject_port_entry = entry(frame, self.inject_target_port, width=5, mono=True)
        self.inject_port_entry.grid(row=0, column=4, ipady=5, padx=(0, 10))
        label(frame, "Payload", fg=MUTED, size=9).grid(row=0, column=5, padx=(0, 6))
        # The box shows only the file name, so it stays readable when the window is narrow.
        self.inject_payload_name = tk.StringVar(value="")
        self.inject_path_entry = entry(frame, self.inject_payload_name, state="readonly")
        self.inject_path_entry.grid(row=0, column=6, sticky="ew", ipady=5, padx=(0, 8))
        self.inject_browse = button(frame, "Browse JS…", self.browse_payload)
        self.inject_browse.grid(row=0, column=7, padx=(0, 6))
        self.inject_library = button(frame, "Library…", self.open_library)
        self.inject_library.grid(row=0, column=8, padx=(0, 6))
        self.inject_check = button(frame, "Check loader", self.check_injector)
        self.inject_check.grid(row=0, column=9, padx=(0, 6))
        self.inject_send = button(frame, "Send JS", self.send_payload, primary=True)
        self.inject_send.grid(row=0, column=10, padx=(0, 6))
        self.inject_cancel_button = button(frame, "Cancel", self.cancel_injector)
        self.inject_cancel_button.grid(row=0, column=11)
        # Why an injector action is unavailable, or what it will check first, then its status.
        self.inject_hint = label(frame, "", fg=MUTED, size=9)
        self.inject_hint.grid(row=1, column=1, columnspan=9, sticky="w", pady=(4, 0))
        self.inject_status = label(frame, "NOT CHECKED", fg=MUTED, size=9, weight="bold")
        self.inject_status.grid(row=1, column=10, columnspan=2, sticky="e", pady=(4, 0))
        for variable in (self.inject_target_ip, self.inject_target_port):
            variable.trace_add("write", self.injector_target_changed)
        self.inject_payload_path.trace_add("write", lambda *_args: self.payload_changed())

    def payload_changed(self):
        path = self.inject_payload_path.get()
        self.inject_payload_name.set(Path(path).name if path else "")
        self.refresh_buttons()

    def injector_target_changed(self, *_args):
        self.inject_status.configure(text="NOT CHECKED", fg=MUTED)
        self.refresh_buttons()

    def browse_payload(self):
        selected = filedialog.askopenfilename(
            parent=self.root, title="Choose a CivSwitch payload",
            filetypes=[("Payload scripts", "*.js *.py"), ("JavaScript", "*.js"),
                       ("Python", "*.py"), ("All files", "*.*")],
        )
        if selected:
            self.inject_payload_path.set(selected)
            self.log(f"Injector: selected {Path(selected).name} (not sent).")

    def injector_target(self):
        try:
            return validate_target(self.inject_target_ip.get(), self.inject_target_port.get())
        except ValueError as exc:
            self.inject_status.configure(text="INVALID TARGET", fg=RED)
            self.log(f"Injector: {exc}")
            return None

    def verify_injector_isolation(self, target, attempt=None):
        """Fail closed if Windows cannot confirm the isolated wired profile.

        Returns the offline adapter's interface index to pin the connection to.
        """
        try:
            subnet = ipaddress.IPv4Network(f"{self.host}/{self.prefix}", strict=False)
            if ipaddress.IPv4Address(target) not in subnet:
                raise ValueError(f"Switch IP must be on the PC's wired subnet ({subnet}).")
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        # Firewalls' inbound DNS/HTTP allow rules are *not* isolation proof.
        # Fail closed for any unreadable or incomplete Windows networking check.
        checks = self.fresh_checks(self.dual_network, switch_ip=target)
        if attempt is not None:
            attempt.checks(checks)
        problem = required_checks_problem(checks)
        if problem is not None:
            name, state, detail = problem
            raise RuntimeError(f"Offline check failed ({name}: {state}). {detail} "
                               "Confirm the console LAN, default routes, forwarding, "
                               "ICS and bridge settings; retry only when checks pass.")
        # A private target on the right subnet is not enough: confirm Windows would
        # really use the offline adapter, and pin the connection to it.
        route, detail, interface_index = check_target_route(self.host, self.prefix, target)
        if attempt is not None:
            attempt.checks(((f"Route to {target}", route, detail),))
            attempt.add_context(source=self.host, interface_index=interface_index)
        if route != "pass":
            raise RuntimeError(f"Offline check failed (Route to {target}: {route}). {detail}")
        # These are read-only software checks, not absolute proof of physical isolation.
        return interface_index

    def fresh_checks(self, dual_network, switch_ip=None):
        """A new, read-only reading of every pre-flight check; never a cached result."""
        return run_preflight(
            self.host, switch_ip or self.switch_ip, adapter_id=self.lan_adapter_id,
            prefix=self.prefix,
            dual_network=dual_network,
            firewall_interface=self.offline_adapter_name() if dual_network else None,
            dns_port=self.dns_port, http_port=self.http_port,
        )

    def offline_session_check(self, dual_network):
        """The Strict offline watchdog's check, as (state, detail) like a setup row."""
        problem = required_checks_problem(self.fresh_checks(dual_network))
        if problem is None:
            return "pass", "Ethernet, default routes and isolation all pass."
        name, state, detail = problem
        return state, f"{name}: {detail}"

    def injector_busy(self):
        return bool(self.closing or self.pending & {"inject_check", "inject_send", "lan", "renew", "firewall"})

    def start_attempt(self, kind, **context):
        return Attempt(kind, build=build_id(), demo=self.demo, **context)

    def adapter_context(self):
        """Which PC adapter an attempt used, as far as the app knows it."""
        return {"adapter": self.offline_adapter_name(), "adapter_id": self.lan_adapter_id}

    def save_attempt(self, attempt, outcome, detail=""):
        if attempt is not None:
            append_record(attempt.finish(outcome, detail))

    def stage_reporter(self, attempt):
        """A progress callback for a worker thread: records the stage and shows it."""
        def progress(stage):
            attempt.stage(stage)
            self.events.put(("inject_stage", stage))
        return progress

    def check_injector(self):
        if self.injector_busy():
            return
        target = self.injector_target()
        if target is None:
            return
        self.inject_cancel = threading.Event()
        host, port = target
        attempt = self.inject_attempt = self.start_attempt("loader_check", target=f"{host}:{port}",
                                                           **self.adapter_context())
        progress = self.stage_reporter(attempt)
        self.inject_status.configure(text=INJECT_STAGES["checking"], fg=AMBER)

        def task():
            try:
                progress("checking")
                interface_index = self.verify_injector_isolation(host, attempt)
                if self.inject_cancel.is_set():
                    raise InjectionCancelled("Operation cancelled.")
                progress("connecting")
                if check_loader(host, port, source=self.host, interface_index=interface_index):
                    return "open", f"TCP {host}:{port} accepted a connection (loader identity not verified)."
                return "absent", (f"No TCP listener at {host}:{port} yet. Open the Remote JS Loader in "
                                  "CivSwitch on the console, then check again.")
            except (OSError, RuntimeError, InjectionCancelled, ValueError) as exc:
                return "refused", str(exc)

        self.work("inject_check", task)

    def cancel_injector(self):
        if self.pending & {"inject_check", "inject_send"} and not self.inject_cancel.is_set():
            self.inject_cancel.set()
            self.log("Injector: cancel requested. Bytes already delivered cannot be recalled, and nothing "
                     "is sent again.")
            self.refresh_buttons()

    def payload_confirmation(self, identity, target, entry):
        lines = [f"Send {identity.file_name} to {target[0]}:{target[1]}?", "",
                 f"Bytes to send: {identity.sent_size:,}",
                 f"SHA-256 of those bytes: {identity.sent_sha256}"]
        if identity.normalised:
            lines.append(f"Original file: {identity.file_size:,} bytes, SHA-256 {identity.file_sha256} "
                         "(its UTF-8 byte-order mark is removed before sending).")
        if entry is not None:
            trusted = ("matches the trusted digest saved in the library" if entry.expected_sha256
                       else "no trusted digest saved in the library")
            lines.append(f"Library entry: {entry.title} - {trusted}.")
            declared = [f"{name} {value}" for name, value in (
                ("loader", entry.requires_loader), ("firmware", entry.requires_firmware)) if value]
            if declared:
                lines.append(f"Declared requirements (not verified): {', '.join(declared)}.")
        console = [f"{name} {value}" for name, value in self.console_details.items() if value]
        if console:
            lines.append(f"Your console, as you entered it (not verified): {', '.join(console)}.")
        mismatch = self.firmware_mismatch(entry)
        if mismatch:
            lines.append(mismatch)
        lines += ["", "CivSwitch may immediately execute this payload. Only send a file you have reviewed "
                      "and trust. The digest identifies these bytes; it does not show they are safe. A fresh "
                      "Windows network, isolation and route check runs before transfer."]
        return "\n".join(lines)

    def firmware_mismatch(self, entry):
        """A note when the payload's declared firmware differs from the one the user entered."""
        declared = entry.requires_firmware.strip() if entry is not None else ""
        entered = self.console_details.get("firmware", "").strip()
        if declared and entered and not same_version(declared, entered):
            return (f"Note: the payload declares firmware {declared}, but you entered {entered}. Neither is "
                    "verified; check before sending.")
        return ""

    def send_payload(self):
        if self.injector_busy():
            return
        target = self.injector_target()
        if target is None:
            return
        path = self.inject_payload_path.get().strip()
        if not path:
            self.log("Injector: select a .js or .py payload first.")
            return
        try:
            raw, payload = read_js(path)
            identity = identify(path, payload, raw=raw)
        except (OSError, ValueError) as exc:
            self.inject_status.configure(text="INVALID JS FILE", fg=RED)
            self.log(f"Injector: {exc}")
            return
        entries, library_problem = read_library()
        if library_problem is not None:
            self.inject_status.configure(text="LIBRARY UNREADABLE", fg=RED)
            self.log(f"Injector: {library_problem} A trusted digest saved there could not be checked, so "
                     "nothing was sent. Fix or remove that file, then try again.")
            return
        entry = find_payload(entries, path)
        host, port = target
        context = dict(target=f"{host}:{port}", **self.adapter_context(),
                       payload=identity.file_name, bytes=identity.sent_size,
                       sha256=identity.sent_sha256,
                       file_sha256=identity.file_sha256 if identity.normalised else None,
                       library_entry=entry.title if entry else None,
                       console_firmware_declared=self.console_details.get("firmware") or None,
                       payload_firmware_declared=(entry.requires_firmware or None) if entry else None)
        if entry is not None and entry.expected_sha256 and entry.expected_sha256 != identity.sent_sha256:
            self.inject_status.configure(text="DIGEST MISMATCH", fg=RED)
            message = (f"{identity.file_name} no longer matches its trusted digest in the library "
                       f"(expected {entry.expected_sha256}, now {identity.sent_sha256}). Nothing was sent.")
            self.log(f"Injector: {message}")
            attempt = self.start_attempt("payload_send", **context)
            attempt.fail(message)
            self.save_attempt(attempt, "not_sent")
            return
        if not messagebox.askyesno("Confirm payload",
                                   self.payload_confirmation(identity, target, entry), parent=self.root):
            self.log("Injector: send cancelled before connection.")
            return
        self.inject_cancel = threading.Event()
        attempt = self.inject_attempt = self.start_attempt("payload_send", **context)
        report_stage = self.stage_reporter(attempt)
        reached = []

        def progress(stage):
            reached.append(stage)
            report_stage(stage)
        self.inject_status.configure(text=INJECT_STAGES["checking"], fg=AMBER)
        self.log(f"Injector: preparing {identity.file_name} ({identity.sent_size:,} bytes, "
                 f"SHA-256 {identity.sent_sha256}) for {host}:{port}.")

        def task():
            try:
                progress("checking")
                interface_index = self.verify_injector_isolation(host, attempt)
                if self.inject_cancel.is_set():
                    raise InjectionCancelled("Cancelled before connecting.")
                reply = send_js(host, port, path, payload_bytes=payload, cancelled=self.inject_cancel,
                                source=self.host, interface_index=interface_index, progress=progress)
                return {"outcome": reply.outcome, "reply": reply}
            except TransferInterrupted as exc:
                outcome = "transmission_started" if exc.stage == "sending" else "send_completed"
                return {"outcome": outcome, "error": f"Interrupted while {exc.stage}: {exc.cause}"}
            except (OSError, RuntimeError, InjectionCancelled, ValueError) as exc:
                # Nothing has been written to a connection before sending starts.
                return {"outcome": "not_sent", "error": str(exc)}
            except Exception as exc:
                # An unexpected error must not claim "nothing was sent" once sending began.
                started = bool({"sending", "waiting"} & set(reached))
                return {"outcome": "transmission_started" if started else "not_sent",
                        "error": f"Unexpected error: {exc}"}

        self.work("inject_send", task)

    def show_injector_result(self, operation, result):
        attempt, self.inject_attempt = self.inject_attempt, None
        if operation == "inject_check":
            state, detail = result if isinstance(result, tuple) and len(result) == 2 else ("refused", "No result")
            text, color = {"open": ("TCP OPEN", ACCENT), "absent": ("NO LOADER YET", AMBER)}.get(
                state, ("CHECK FAILED", RED))
            self.inject_status.configure(text=text, fg=color)
            self.log(f"Injector check: {detail}")
            if state == "refused" and attempt is not None:
                attempt.fail(detail)
            self.save_attempt(attempt, state, detail)
            return
        result = result if isinstance(result, dict) else {"outcome": "not_sent", "error": "No result."}
        outcome = result.get("outcome", "not_sent")
        text, color = SEND_RESULTS[outcome]
        self.inject_status.configure(text=text, fg={"red": RED, "amber": AMBER, "accent": ACCENT}[color])
        if result.get("error"):
            self.log(f"Injector: {result['error']}")
            if attempt is not None:
                attempt.fail(result["error"])
        self.log(f"Injector: {OUTCOMES[outcome]}")
        if outcome == "transmission_started":
            self.log("Injector: it will not be sent again automatically. Check the console before deciding "
                     "whether to send it again yourself.")
        reply = result.get("reply")
        if reply is not None:
            self.log(f"Injector: sent {reply.bytes_sent:,} UTF-8 bytes to the loader.")
            lines = reply.text.splitlines()
            for line in lines[:120]:
                self.log(f"  Loader: {line[:500]}")
            if len(lines) > 120:
                self.log(f"Injector: {len(lines) - 120} additional reply line(s) omitted from the activity log.")
            if reply.truncated:
                self.log("Injector: reply was truncated to its size limit.")
            if reply.timed_out:
                self.log("Injector: response timed out after send; this does not prove execution failed.")
            if attempt is not None:
                attempt.add_context(reply_lines=len(lines), reply_timed_out=reply.timed_out)
        if outcome != "not_sent":
            self.log("Injector: console execution is not confirmed by this app.")
        self.save_attempt(attempt, outcome)

    def injector_hint(self):
        if self.closing:
            return ""
        if self.pending & {"inject_check", "inject_send"}:
            return "Cancel stops the operation; it cannot recall bytes already delivered."
        if self.lan_dialog is not None:
            return "Close CIVSWITCH LAN settings to use the injector."
        if self.sequence_active:
            return "Waiting for Run full sequence to finish."
        if self.pending & {"lan", "renew", "firewall", "start", "stop", "preflight"}:
            return "Waiting for Windows to finish the current request."
        if not self.inject_payload_path.get():
            return "Send JS: choose a .js or .py file with Browse JS or Library first."
        entry = find_payload(cached_library(), self.inject_payload_path.get())
        mismatch = self.firmware_mismatch(entry)
        if mismatch:
            return mismatch.removeprefix("Note: ")
        rows = [(name, *self.setup_results[name]) for name in self.setup_results]
        problem = required_checks_problem(rows)
        if problem is not None:
            name, state, _detail = problem
            badge = SETUP_STATES.get(state, SETUP_STATES["unknown"])[0]
            return f"Send JS will re-check and refuse while {name} shows {badge}."
        return "Send JS re-checks Ethernet, routes, isolation and the route to the Switch before connecting."

    def next_step(self):
        """Guided setup: the next thing to do, from what the app can observe."""
        results = self.setup_results
        if not results:
            return "Next: wait for the pre-flight check to finish."
        if results.get("Ethernet", ("unknown", ""))[0] != "pass":
            return ("Next (1 of 5): connect the PC to the Switch's dock or offline access point, then apply "
                    "the profile in CIVSWITCH LAN settings.")
        problem = required_checks_problem([(name, *results[name]) for name in results])
        if problem is not None:
            name, state, _detail = problem
            badge = SETUP_STATES.get(state, SETUP_STATES["unknown"])[0]
            return (f"Next (2 of 5): fix {name} ({badge}). The app cannot see a router's internet cable; "
                    "unplug it yourself if one is connected.")
        if self.responders is None:
            return "Next (3 of 5): click Run full sequence (firewall rules, server, PC self-test)."
        if len(self.wired_test_times) < 2:
            return "Next (4 of 5): run the local connection test on the Switch 2."
        return ("Next (5 of 5): optionally send a payload you have reviewed. When finished, stop the server "
                "and Restore previous settings (it removes the firewall rules too).")

    def refresh_guide(self):
        if self.router_watch is None and not self.closing:
            self.router_status.configure(text=self.next_step(), fg=TEXT)

    def open_library(self):
        if self.library_dialog is None and not self.injector_busy():
            self.library_dialog = PayloadLibraryDialog(self.root, self)
            self.refresh_buttons()

    def open_history(self):
        if self.history_dialog is None:
            self.history_dialog = HistoryDialog(self.root, self)

    def build_activity(self, left):
        activity = card(left, padx=14, pady=12)
        activity.grid(row=0, column=0, sticky="nsew")
        activity.columnconfigure(0, weight=1)
        activity.rowconfigure(1, weight=1)
        activity_header = tk.Frame(activity, bg=PANEL)
        activity_header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        heading(activity_header, "Activity log").pack(side="left")
        # A live, at-a-glance tally of the console's requests for the current server run,
        # beside the title: how many connection-check requests the responder answered, and
        # how many DNS queries it refused. A rising blocked count is the block working.
        self.activity_counts = label(activity_header, "", fg=MUTED, size=9)
        self.activity_counts.pack(side="left", padx=(12, 0))
        button(activity_header, "History…", self.open_history, small=True).pack(side="left", padx=(12, 0))
        button(activity_header, "Clear", self.clear_log, small=True).pack(side="right")
        button(activity_header, "Copy log", self.copy_log, small=True).pack(side="right", padx=(0, 6))
        button(activity_header, "Export", self.export_log, small=True).pack(side="right", padx=(0, 6))
        self.diagnostics_button = button(activity_header, "Copy diagnostics", self.copy_diagnostics, small=True)
        self.diagnostics_button.pack(side="right", padx=(0, 6))
        self.refresh_activity_counts()

        log_panel = tk.Frame(activity, bg=LOG_BG, highlightthickness=1, highlightbackground=BORDER)
        log_panel.grid(row=1, column=0, sticky="nsew")
        self.log_view = tk.Text(
            log_panel, bg=LOG_BG, fg=TEXT, font=("Consolas", 10), wrap="word", width=1, height=1,
            selectbackground=SELECTION, selectforeground=TEXT, relief="flat", bd=0,
            padx=12, pady=10, highlightthickness=0, state="disabled", spacing1=1, spacing3=1,
        )
        scroll = ttk.Scrollbar(log_panel, orient="vertical", command=self.log_view.yview)
        self.log_view.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_view.pack(side="left", fill="both", expand=True)
        self.log_view.tag_configure("time", foreground=TIMESTAMP)
        self.log_view.tag_configure("console", foreground=ACCENT)
        self.log_view.tag_configure("link_up", foreground=ACCENT)
        self.log_view.tag_configure("link_down", foreground=RED)

    def refresh_activity_counts(self):
        """Update the Activity panel's live tally of answered vs blocked console requests."""
        self.activity_counts.configure(
            text=f"Answered {self.answered_count} · Blocked {self.blocked_count}")

    def build_setup(self, body):
        sidebar = card(body, padx=14, pady=12, width=360)
        sidebar.grid(row=0, column=1, sticky="nsew")
        sidebar.pack_propagate(False)

        header = tk.Frame(sidebar, bg=PANEL)
        header.pack(fill="x")
        heading(header, "Pre-flight check").pack(side="left")
        self.setup_button = button(header, "Refresh", self.refresh_setup, small=True)
        self.setup_button.pack(side="right")

        facts = tk.Frame(sidebar, bg=PANEL)
        facts.pack(fill="x", pady=(8, 0))
        self.current_ip = label(facts, "Reading…", weight="bold", size=10)
        self.port_info_label = label(facts, "", size=9)
        self.mode_label = label(facts, "", size=9)
        rows = (("Current IP", self.current_ip),
                ("Profile", label(facts, f"PC {self.host}  ·  Switch 2 {self.switch_ip}", size=9)),
                ("Listeners", self.port_info_label), ("Mode", self.mode_label))
        for row, (name, value) in enumerate(rows):
            label(facts, name, fg=MUTED, size=9, width=10).grid(row=row, column=0, sticky="w", pady=1)
            value.grid(row=row, column=1, sticky="w", padx=(6, 0), pady=1)
        self.refresh_port_labels()
        self.refresh_mode_label()
        divider(sidebar).pack(fill="x", pady=(8, 0))

        # Packed before the rows, so on a short window the rows give way, never the buttons.
        self.build_firewall_controls(sidebar)

        self.setup_rows = {}
        self.setup_icons = {}
        for name in SETUP_ROWS:
            row = tk.Frame(sidebar, bg=PANEL)
            row.pack(fill="x", pady=(6, 0))
            line = tk.Frame(row, bg=PANEL)
            line.pack(fill="x")
            icon = label(line, SETUP_STATES["unknown"][1], fg=MUTED, size=10, width=2)
            icon.pack(side="left")
            label(line, name, weight="bold", size=10).pack(side="left")
            pill_fg, pill_bg = PILL["unknown"]
            state = label(line, "CHECKING", fg=pill_fg, bg=pill_bg, size=8, weight="bold", padx=8, pady=2)
            state.pack(side="right")
            if name == "Default routes":
                self.manage_adapters_button = button(line, "Manage…", self.open_other_adapters, small=True)
                self.manage_adapters_button.pack(side="right", padx=(0, 6))
            detail = label(row, "", fg=MUTED, size=8, wraplength=300)
            detail.pack(anchor="w", padx=(24, 0), pady=(1, 0))
            self.setup_rows[name] = (state, detail)
            self.setup_icons[name] = icon

    def show_setup_row(self, name, state, message, badge=None):
        status, detail = self.setup_rows[name]
        text, symbol = SETUP_STATES.get(state, SETUP_STATES["unknown"])
        pill_fg, pill_bg = PILL.get(state, PILL["unknown"])
        status.configure(text=badge or text, fg=pill_fg, bg=pill_bg)
        self.setup_icons[name].configure(text=symbol, fg=pill_fg)
        detail.configure(text=message)

    def build_firewall_controls(self, sidebar):
        controls = tk.Frame(sidebar, bg=PANEL)
        controls.pack(side="bottom", fill="x")
        divider(controls).pack(fill="x", pady=(6, 8))
        actions = tk.Frame(controls, bg=PANEL)
        actions.pack(fill="x")
        actions.columnconfigure((0, 1), weight=1, uniform="action")
        self.firewall_add = button(actions, "Add firewall rules", lambda: self.firewall("add"), small=True)
        self.firewall_add.configure(pady=6)
        self.firewall_add.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.firewall_remove = button(actions, "Remove firewall rules", lambda: self.firewall("remove"), small=True)
        self.firewall_remove.configure(pady=6)
        self.firewall_remove.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self.firewall_status = label(controls, "None yet this session.", fg=MUTED, size=9, wraplength=320)
        self.firewall_status.pack(anchor="w", pady=(6, 0))

    def refresh_buttons(self):
        open_window = not self.closing
        running = self.responders is not None
        transitioning = bool(self.pending & {"start", "stop"})
        lan_closed = self.lan_dialog is None
        sequence_lock = bool(self.sequence_active)
        inject_busy = bool(self.pending & {"inject_check", "inject_send"})
        can_start = (open_window and lan_closed and not running and not sequence_lock
                     and not self.pending & {"start", "stop", "preflight", "test", "lan", "renew"}
                     and not inject_busy)
        can_stop = open_window and running and not transitioning and not inject_busy
        can_test = can_stop and "test" not in self.pending and not sequence_lock
        can_change_rules = (open_window and lan_closed and not sequence_lock
                             and not self.pending & {"firewall", "preflight"} and not inject_busy)
        self.start_button.configure(state="normal" if can_start else "disabled")
        self.stop_button.configure(state="normal" if can_stop else "disabled")
        self.test_button.configure(state="normal" if can_test else "disabled")
        can_configure_lan = (open_window and lan_closed and not running and not sequence_lock
                             and not self.pending & {"start", "stop", "test", "firewall", "lan", "preflight", "renew"}
                             and not inject_busy)
        self.lan_button.configure(state="normal" if can_configure_lan else "disabled")
        self.setup_button.configure(state="normal" if can_change_rules else "disabled")
        for control in (self.firewall_add, self.firewall_remove):
            control.configure(state="normal" if can_change_rules else "disabled")
        # The sequence opens with Add firewall rules, so it waits for a running firewall request.
        can_run_sequence = (can_start and can_change_rules
                            and self.setup_results.get("Ethernet", ("unknown", ""))[0] == "pass")
        self.sequence_button.configure(
            state="normal" if can_run_sequence else "disabled",
            text="Running sequence…" if sequence_lock else "Run full sequence",
        )
        self.advanced_button.configure(
            state="normal" if open_window and lan_closed and not sequence_lock and not inject_busy else "disabled"
        )
        can_inject = (open_window and lan_closed and not sequence_lock and not self.pending & {
            "inject_check", "inject_send", "lan", "renew", "firewall", "start", "stop", "preflight",
        })
        self.inject_check.configure(state="normal" if can_inject else "disabled")
        self.inject_send.configure(
            state="normal" if can_inject and bool(self.inject_payload_path.get()) else "disabled"
        )
        self.inject_browse.configure(state="normal" if can_inject else "disabled")
        self.inject_library.configure(
            state="normal" if can_inject and self.library_dialog is None else "disabled")
        self.inject_cancel_button.configure(
            state="normal" if (open_window and inject_busy and not self.inject_cancel.is_set()) else "disabled")
        self.inject_hint.configure(text=self.injector_hint())
        self.refresh_guide()
        self.inject_ip_entry.configure(state="normal" if can_inject else "disabled")
        self.inject_port_entry.configure(state="normal" if can_inject else "disabled")
        self.manage_adapters_button.configure(
            state="normal" if (open_window and self.adapters_dialog is None and not sequence_lock
                               and not self.dual_network) else "disabled"
        )
        self.refresh_renew_buttons()
        self.refresh_cleanup_banner()

    def refresh_cleanup_banner(self):
        if self.closing:
            self.cleanup_banner.grid_remove()
            return
        server_off = self.responders is None and not (self.pending & {"start", "stop"})
        firewall_clear = self.firewall_rules_active is False
        if not (server_off and firewall_clear and self.lan_dialog is None and not self.pending):
            self.cleanup_banner.grid_remove()
            return
        # "All clear" needs a confirmed reading: a failed Windows read must never look
        # like a cleared profile.
        lan_known = self.lan_ipv4 is not None and self.backup_saved is not None
        if lan_known and self.lan_ipv4.ip != self.host and self.backup_saved is False:
            self.cleanup_banner.configure(
                text="All clear \u2014 server stopped, no GUI firewall rules installed, and the "
                     "Ethernet profile is not applied. Safe to reconnect your normal network.", fg=ACCENT
            )
            self.cleanup_banner.grid()
        elif not lan_known:
            self.cleanup_banner.configure(
                text="Unable to verify Ethernet settings, so the app cannot confirm the profile is removed. "
                     "Click Refresh, or open CIVSWITCH LAN settings to check.", fg=AMBER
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
        entry = (datetime.now().strftime("%H:%M:%S"), line)
        with self.pending_lines_lock:
            self.pending_lines.append(entry)
            first = len(self.pending_lines) == 1
        if first:
            self.events.put(("lines", None))

    def show_status(self, text, color):
        """The server status chip: its text and its dot share the state's colour."""
        self.status.configure(text=text, fg=color)
        self.status_dot.configure(fg=color)

    def process_events(self):
        lines = self.unwritten_lines = []
        for _ in range(200):
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "lines":
                with self.pending_lines_lock:
                    lines.extend(self.pending_lines)
                    self.pending_lines = []
            elif kind == "log":
                lines.append(value)
            elif kind == "activity":
                self.merge_activity(value)
            elif kind == "ipv4":
                self.show_lan_ipv4(*value)
            elif kind == "firewall_state":
                if value is not None:
                    self.firewall_rules_active = bool(value)
                self.refresh_cleanup_banner()
            elif kind == "inject_stage":
                if self.pending & {"inject_check", "inject_send"}:
                    self.inject_status.configure(text=INJECT_STAGES.get(value, value), fg=AMBER)
            elif kind == "backup_state":
                self.backup_saved = value
                self.refresh_cleanup_banner()
            elif kind == "link":
                self.link_changed(value)
            elif kind == "router_timeout":
                generation, watch = value
                if (generation is self.ip_generation and watch is self.router_watch and not watch.is_set()
                        and "renew" not in self.pending):
                    self.restore_state = RESTORE_WAITING
                    self.show_router_status(
                        f"{RESTORE_WAITING}. Still waiting: reconnect the router cable and click Refresh.", AMBER
                    )
            elif self.finish(*value):
                return
        if lines:
            self.write_log(lines)
        self.unwritten_lines = []
        self.root.after(60, self.process_events)

    def write_log(self, lines):
        view = self.log_view
        at_end = view.yview()[1] >= 0.999
        # The panel only ever shows the newest MAX_VIEW_LINES, so a larger batch skips
        # its older lines here instead of inserting and deleting them; the file gets all.
        hidden = max(0, len(lines) - MAX_VIEW_LINES)
        view.configure(state="normal")
        for stamp, line in lines[hidden:]:
            view.insert("end", f"{stamp}  ", "time")
            tag = "console" if line.startswith(
                (f"DNS  {self.switch_ip}:", f"HTTP {self.switch_ip}:", "Connection test confirmed")
            ) else next((name for prefix, name in LINK_LINE_TAGS if line.startswith(prefix)), ())
            view.insert("end", f"{line}\n", tag)
            self.log_line_count += 1
        excess = max(0, self.log_line_count - MAX_VIEW_LINES)
        if excess or hidden:
            first = 2 if self.trimmed_lines else 1  # line 1 holds the "removed" note once there is one
            if excess:
                view.delete(f"{first}.0", f"{first + excess}.0")
            if self.trimmed_lines:
                view.delete("1.0", "2.0")
            self.trimmed_lines += excess + hidden
            self.log_line_count -= excess
            view.insert("1.0", f"[{self.trimmed_lines:,} earlier line(s) removed from this view; the session "
                               "log file keeps them.]\n", "time")
        view.configure(state="disabled")
        if at_end:
            view.see("end")
        self.write_log_file(lines)

    def write_log_file(self, lines):
        if self.log_file is not None and lines:
            try:
                self.log_file.write("".join(f"{stamp}  {line}\n" for stamp, line in lines))
            except OSError:
                pass

    def clear_log(self):
        self.log_view.configure(state="normal")
        self.log_view.delete("1.0", "end")
        self.log_view.configure(state="disabled")
        self.log_line_count = 0
        self.trimmed_lines = 0

    def copy_log(self):
        text = self.log_view.get("1.0", "end-1c")
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.log("Activity log copied to the clipboard.")

    def export_log(self):
        """Preview, with redaction on by default, before anything is saved or copied."""
        lines, omitted = bounded_lines(self.log_view.get("1.0", "end-1c").splitlines())
        text = "\n".join(lines)
        ExportPreviewDialog(self.root, "Export activity log",
                            lambda redacted: (redact(text) if redacted else text, omitted))

    def build_diagnostics_report(self, tail_lines=40):
        """Assembles a one-shot troubleshooting snapshot from state already
        tracked on the GUI - no new Windows reads, so it is instant and always
        reflects what the app currently believes, which is what you want when
        something (a Restore, a missing gateway) is stuck.
        """
        lines = [
            "Switch 2 Offline DNS GUI - Diagnostics report",
            f"Build:     {build_id()}",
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

        lines.append(f"Restore state:   {self.restore_state or 'No restore this session.'}")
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
        report = redact(self.build_diagnostics_report())
        self.root.clipboard_clear()
        self.root.clipboard_append(report)
        self.log("Diagnostics report copied to the clipboard, with personal folder names, credential-like "
                 "text and loader replies redacted (best effort; review before sharing).")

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
        if "preflight" in self.pending:
            # The running check may have read Windows before the change that asked for this one.
            self.setup_refresh_queued = True
            return
        for name in self.setup_rows:
            self.show_setup_row(name, "unknown", "Reading Windows settings…", badge="CHECKING")
        generation = self.ip_generation
        adapter_id = self.lan_adapter_id
        read_at = monotonic()
        firewall_interface = self.offline_adapter_name() if self.dual_network else None
        dual_network = self.dual_network
        ports = self.dns_port, self.http_port

        def check():
            rows = run_preflight(
                self.host, self.switch_ip, adapter_id=adapter_id, prefix=self.prefix,
                dual_network=dual_network,
                firewall_interface=firewall_interface, dns_port=ports[0], http_port=ports[1],
                on_ipv4=lambda state: self.events.put(("ipv4", (generation, read_at, state))),
                on_firewall=lambda present: self.events.put(("firewall_state", present)),
            )
            self.events.put(("backup_state", any_backup_saved()))
            return rows

        self.work("preflight", check)

    def link_changed(self, is_up):
        if self.link_refresh_timer is not None:
            self.root.after_cancel(self.link_refresh_timer)
            self.link_refresh_timer = None
        if is_up:
            self.link_refresh_timer = self.root.after(LINK_SETTLE_MS, self.refresh_after_link)
        else:
            self.refresh_after_link()

    def refresh_after_link(self):
        self.link_refresh_timer = None
        # The LAN dialog runs its own check once its apply or restore finishes.
        if self.closing or "lan" in self.pending:
            return
        self.refresh_setup()
        # A cable change can change routes and the offline adapter, so a watched
        # session re-checks now instead of waiting for the next 30-second check.
        if self.responders is not None and self.isolation_timer is not None:
            self.cancel_isolation_check()
            self.run_isolation_check()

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
        self.current_ip.configure(text="Unavailable" if state is None else state.ip or "No IPv4 address")
        self.refresh_cleanup_banner()
        watch = self.router_watch
        if watch is None:
            self.refresh_renew_buttons()
            return
        if state and state.ready:
            dns = ", ".join(state.dns_servers[:2])
            if not watch.is_set():
                self.log(f"Router IPv4 ready on {state.adapter_name} ({state.ip}, gateway {state.gateway}).")
                if dns:
                    self.log(f"Windows lists DNS {dns} for {state.adapter_name}. This reads the settings; "
                             "it is not a lookup test.")
                    self.log("If one website still will not load in your browser while others do, "
                             "restart the browser: Windows networking is restored.")
                else:
                    self.log(f"{state.adapter_name} has no DNS server listed yet, so names may not resolve. "
                             "Check that the router hands out DNS, then click Refresh.")
                watch.set()
            if dns:
                self.restore_state = RESTORE_READY
                self.show_router_status(f"{RESTORE_READY}: {dns} (gateway {state.gateway}; settings read, "
                                        "not a lookup test)", ACCENT)
            else:
                self.restore_state = RESTORE_NO_DNS
                self.show_router_status(f"{RESTORE_NO_DNS}: no DNS server listed (gateway {state.gateway}).",
                                        AMBER)
        elif watch.is_set():
            self.restore_state = RESTORE_WAITING
            self.show_router_status(f"{RESTORE_WAITING}: the router address went away. Check the Ethernet "
                                    "link and click Refresh.", AMBER)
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
        self.refresh_guide()

    def watch_router_after_restore(self):
        self.router_dialog = self.lan_dialog
        self.restore_state = RESTORE_WAITING
        self.start_router_poll()
        self.show_router_status(
            f"{RESTORE_WAITING}… Connect Ethernet to your router.", AMBER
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
        if results.get("Ethernet", ("unknown", ""))[0] == "pass":
            self.switch_probe_wanted.set()
        else:
            self.switch_probe_wanted.clear()
        for name in self.setup_rows:
            state, message = results.get(name, ("unknown", "Windows did not return this check."))
            self.show_setup_row(name, state, message)
        self.inject_hint.configure(text=self.injector_hint())
        self.refresh_guide()

    def open_lan_settings(self):
        profile_mask = LanProfile(self.host, self.switch_ip, self.prefix).mask
        self.lan_dialog = LanSettingsDialog(
            self.root, self.refresh_lan_adapters, self.change_lan, self.dismiss_lan_settings, self.renew_ipv4,
            profile_text=f"{self.host} / {profile_mask}    •    No IPv4 gateway or DNS servers",
            dual_network=self.dual_network,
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
        refuse_internet_adapter = self.dual_network
        attempt = self.lan_attempt = self.start_attempt(
            "lan_apply" if action == "apply" else "lan_restore", adapter=adapter.name, adapter_id=adapter.id,
            profile=f"{self.host}/{self.prefix}", dual_network=self.dual_network)

        def update_adapter():
            messages = []

            def report(message):
                messages.append(message)
                attempt.stage("windows", message)
                self.log(message)

            self.log(f"Requesting {action} for the Ethernet adapter {adapter.name}.")
            status = run_lan(action, adapter.id, report, target_ip=self.host, prefix=self.prefix,
                             refuse_internet_adapter=refuse_internet_adapter)
            if action != "restore" or status != "ready":
                self.report_lan_ipv4(generation, adapter.id)
            if status == "ready":
                message = ("CIVSWITCH LAN settings applied." if action == "apply"
                           else "Previous Ethernet settings restored.")
                return status, message, "", action
            # run_lan's progress lines end with an ellipsis; after the last one come the outcome and its detail.
            details = messages
            for index, line in enumerate(messages):
                if line.endswith("…"):
                    details = messages[index + 1:]
            if not details:
                details = ["LAN action incomplete. See the Activity log."]
            message = details[0]
            if len(details) > 1:
                first_detail = details[1].strip().partition("\n")[0]
                message += "\n" + (first_detail[:177] + "…" if len(first_detail) > 177 else first_detail)
            return status, message, "\n".join(details), action

        self.work("lan", update_adapter)

    def merge_activity(self, tally, *, ended_session=False):
        """Fold a tally into this session's counts; `ended_session` accepts the tally of a
        server run that has just stopped, which is no longer the current session."""
        first_seen, answered, blocked = tally.take()
        if tally.session is not self.session and not ended_session:
            return
        self.answered_count += sum(answered.values())
        for protocol, stamp in first_seen.items():
            self.show_console_activity(tally.session, protocol, stamp)
        for (hostname, qtype), seen in blocked.items():
            entry = self.blocked_dns.setdefault(
                (hostname, qtype), {"hostname": hostname, "qtype": qtype, "count": 0})
            entry["count"] += seen["count"]
            entry["last_seen"] = seen["last_seen"]
            entry["outcome"] = seen["outcome"]
            self.blocked_count += seen["count"]
        self.refresh_activity_counts()

    def show_console_activity(self, session, protocol, stamp):
        """Log once per server run, when the Switch's own DNS request and the
        HTTP reply to it have both been seen.
        """
        if session is not self.session or protocol in self.wired_test_times:
            return
        self.wired_test_times[protocol] = stamp
        if len(self.wired_test_times) == 2:
            self.log(
                f"Connection test confirmed — DNS request at {self.wired_test_times['dns']}, "
                f"HTTP reply at {self.wired_test_times['http']}."
            )

    def log_blocked_dns_summary(self, tally=None):
        """Write the session's unanswered DNS names, with repeat counts, to the Activity log.

        The responder already logs each name the first time it is seen; this
        adds how often the console retried each one, without a line per retry.
        """
        if tally is not None:
            # Counts recorded since the last GUI tick belong in this summary too.
            self.merge_activity(tally, ended_session=True)
        if not self.blocked_dns:
            return
        entries = sorted(self.blocked_dns.values(), key=lambda entry: entry["count"], reverse=True)
        total = sum(entry["count"] for entry in entries)
        names = len({entry["hostname"] for entry in entries})
        # These are refusals by this responder, not proof of isolation: a console with a
        # cached address, its own DNS or another path out would never ask this PC.
        self.log(f"Other DNS queries this session: {names} name(s), {total} request(s), none answered "
                 "by this responder. Labels below describe each name; they block nothing extra.")
        for entry in entries:
            qtype_name = DNS_QTYPE_NAMES.get(entry["qtype"], f"type {entry['qtype']}")
            plural = "" if entry["count"] == 1 else "s"
            label = describe(entry["hostname"])
            suffix = f" - {label}" if label else ""
            self.log(f"  {entry['hostname']} ({qtype_name}) - {entry['count']} request{plural}, "
                     f"last {entry['last_seen']}{suffix}")
        self.blocked_dns = {}

    def start(self):
        self.show_status("STARTING SERVER", AMBER)
        self.check_status.configure(text="PC self-test pending", fg=MUTED)
        self.wired_test_times = {}
        self.blocked_dns = {}
        self.answered_count = 0
        self.blocked_count = 0
        self.refresh_activity_counts()
        session = self.session = object()
        tally = self.activity_tally = ActivityTally(session, self.events)

        def console_activity(protocol, client_ip, label=None):
            # Traffic on a listen-only diagnostic port is already in the responder's own log line.
            if client_ip == self.switch_ip and protocol in ("dns", "http"):
                tally.console(protocol, datetime.now().strftime("%H:%M:%S"))

        def blocked_dns_event(hostname, qtype, client_ip, outcome):
            if client_ip == self.switch_ip:
                tally.blocked(hostname, qtype, outcome, datetime.now().strftime("%H:%M:%S"))

        recognize_switch1 = self.recognize_switch1
        dual_network = self.dual_network
        strict = self.session_strict = self.strict_offline
        diagnostic_ports = DIAGNOSTIC_PORTS if self.diagnostic_enabled else ()

        def start_responders():
            if strict:
                problem = required_checks_problem(self.fresh_checks(dual_network))
                if problem is not None:
                    name, state, detail = problem
                    self.log(f"Strict offline: {name} is {SETUP_STATES.get(state, SETUP_STATES['unknown'])[0]}, "
                             f"so the server was not started. {detail}")
                    return False
                self.log("Strict offline: Ethernet, default routes and isolation all pass.")
            ethernet, detail = check_ethernet(self.host, self.prefix)
            if ethernet != "pass":
                self.log(f"Ethernet is not ready. {detail}")
                return False
            if dual_network:
                isolation, detail = check_isolation(self.host)
                if isolation != "pass":
                    self.log(f"Isolation check did not pass, so the server was not started. {detail}")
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

    def schedule_isolation_check(self):
        if self.isolation_timer is not None:
            self.root.after_cancel(self.isolation_timer)
        self.isolation_timer = self.root.after(
            int(ISOLATION_CHECK_INTERVAL * 1000), self.run_isolation_check
        )

    def run_isolation_check(self):
        self.isolation_timer = None
        if self.responders is None or self.closing or "isolation" in self.pending:
            return
        if self.session_strict:
            dual_network = self.dual_network
            self.work("isolation", lambda: self.offline_session_check(dual_network))
        else:
            self.work("isolation", lambda: check_isolation(self.host))

    def cancel_isolation_check(self):
        if self.isolation_timer is not None:
            self.root.after_cancel(self.isolation_timer)
            self.isolation_timer = None

    def stop(self):
        # One worker owns shutdown: a watchdog stop arriving while a manual stop is
        # still running (or after the server is gone) has nothing left to do.
        if self.responders is None or "stop" in self.pending:
            return
        self.show_status("STOPPING SERVER", AMBER)
        self.cancel_isolation_check()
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

    def open_diagnostics(self):
        if self.diagnostics_dialog is None:
            self.diagnostics_dialog = DiagnosticsDialog(self.root, self)
            self.run_diagnostics()

    def run_diagnostics(self):
        if "diagnostics" in self.pending:
            return
        firewall_interface = self.offline_adapter_name() if self.dual_network else None
        host, switch_ip, prefix = self.host, self.switch_ip, self.prefix
        dual_network = self.dual_network
        dns_port, http_port = self.dns_port, self.http_port
        server_running = self.responders is not None
        self.work("diagnostics", lambda: gather_diagnostics(
            host, switch_ip, prefix, dual_network, firewall_interface,
            dns_port, http_port, server_running,
        ))

    def offline_adapter_name(self):
        """The adapter currently holding the profile address, or None until the profile is applied."""
        state = self.lan_ipv4
        return state.adapter_name if state is not None and state.ip == self.host else None

    def firewall(self, action):
        interface_alias = None
        if action == "add" and self.dual_network:
            # Fail closed: rules tied to no adapter would also open the internet-connected one.
            interface_alias = self.offline_adapter_name()
            if interface_alias is None:
                self.log("Dual-network mode: apply the CIVSWITCH LAN profile to the offline adapter first, "
                         "so the firewall rules can be tied to that adapter only.")
                self.firewall_status.configure(text="Apply the LAN profile before adding rules.", fg=AMBER)
                if self.sequence_active == "firewall":
                    self.sequence_active = None
                    self.refresh_buttons()
                return
        self.firewall_action = action
        self.firewall_status.configure(text="Waiting for Windows…", fg=AMBER)
        ports = self.dns_port, self.http_port
        self.work("firewall", lambda: run_firewall(
            action, self.log, interface_alias=interface_alias, local_ip=self.host, remote_ip=self.switch_ip,
            dns_port=ports[0], http_port=ports[1]))

    def remove_firewall_after_restore(self):
        """The rules only serve the offline profile that Restore just took off, so remove them too.

        Rules that could not be read (None) are removed as well: removal only touches this
        app's own rule names. A failed removal stays visible and Remove still works by hand.
        """
        if self.firewall_rules_active is False or self.responders is not None or "firewall" in self.pending:
            return
        self.log("Removing the app's firewall rules too, since the offline LAN profile is no longer applied.")
        self.firewall("remove")

    def finish(self, operation, result):
        self.pending.discard(operation)
        if operation == "start":
            self.responders = result or None
            if result and (self.dual_network or self.session_strict):
                self.schedule_isolation_check()
            self.show_status("SERVER RUNNING" if result else "START FAILED", ACCENT if result else RED)
            if not result:
                self.session = None
        elif operation == "stop":
            if result:
                # The listeners are closed now, so the tally holds every request they saw.
                tally, self.activity_tally = self.activity_tally, None
                self.log_blocked_dns_summary(tally)
            if result or self.closing:
                self.responders = None
            if result:
                self.check_status.configure(text="PC self-test pending", fg=MUTED)
            self.show_status("SERVER STOPPED" if result else "STOP FAILED", MUTED if result else RED)
        elif operation == "test":
            if not self.test_cancel.is_set():
                self.check_status.configure(
                    text="PC self-test passed" if result else "PC self-test failed",
                    fg=ACCENT if result else RED
                )
            self.test_cancel = None
        elif operation == "diagnostics":
            if self.diagnostics_dialog is not None:
                self.diagnostics_dialog.show_results(result or [])
        elif operation == "isolation":
            state, detail = result or ("unknown", "The isolation check did not run.")
            if self.responders is not None and not self.closing:
                # The same confirmed-pass rule as startup: a check that cannot confirm
                # isolation (unknown, warn, or a failed read) stops the server too.
                if state != "pass":
                    reason = "failed" if state == "fail" else "could not confirm isolation"
                    self.log(f"Isolation check {reason}: {detail} Stopping the server.")
                    self.stop()
                else:
                    self.schedule_isolation_check()
        elif operation == "preflight":
            if self.setup_refresh_queued and not self.closing:
                self.setup_refresh_queued = False
                self.refresh_setup()
            else:
                self.show_setup(result)
        elif operation == "lan_adapters":
            if self.lan_dialog is not None:
                self.lan_dialog.show_adapters(result)
        elif operation == "renew":
            if self.lan_dialog is not None:
                self.lan_dialog.set_busy(False)
            if not self.closing and self.router_watch and not self.router_watch.is_set():
                self.start_router_poll()
                message = (f"{RESTORE_WAITING}…" if result else
                           f"{RESTORE_WAITING}. See the Activity log for the renewal result.")
                self.show_router_status(message, AMBER)
        elif operation == "lan":
            status, message, details, action = result or (
                "failed", "LAN action incomplete. See the Activity log.", "", None
            )
            self.last_lan_result = {
                "action": action, "status": status, "message": message, "details": details,
                "when": datetime.now().strftime("%H:%M:%S"),
            }
            attempt, self.lan_attempt = self.lan_attempt, None
            if attempt is not None and status == "failed":
                attempt.fail(message)
            if action == "restore" and status == "failed":
                self.restore_state = RESTORE_FAILED
                self.log(f"{RESTORE_FAILED}.")
            self.save_attempt(attempt, status)
            color = {"ready": ACCENT, "pending": AMBER, "failed": RED}[status]
            self.lan_dialog.show_feedback(
                message, color, details, "Copy status" if status == "pending" else "Copy error"
            )
            self.lan_dialog.done.configure(state="normal")
            if not self.closing:
                if status == "ready" and action == "restore":
                    self.watch_router_after_restore()
                    self.remove_firewall_after_restore()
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
        elif operation in ("inject_check", "inject_send"):
            if not self.closing:
                self.show_injector_result(operation, result)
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
                self.sequence_stage("firewall rules added")
                self.sequence_active = "start"
                self.start()
            else:
                self.end_sequence("Full sequence stopped: firewall rules were not added.")
        elif operation == "start" and self.sequence_active == "start":
            if result:
                self.sequence_stage("server started")
                self.sequence_active = "test"
                self.test()
            else:
                self.end_sequence("Full sequence stopped: the server did not start.")
        elif operation == "test" and self.sequence_active == "test":
            self.sequence_stage("PC self-test " + ("passed" if result else "failed"))
            self.end_sequence("Full sequence finished." if result else
                              "Full sequence finished, but the PC self-test failed.", completed=bool(result))
        elif operation == "stop":
            # A manual Stop during the sequence is treated as an explicit abort.
            self.end_sequence("Full sequence stopped: the server was stopped.")

    def sequence_stage(self, name):
        if self.sequence_attempt is not None:
            self.sequence_attempt.stage(name)

    def end_sequence(self, message, completed=False):
        self.sequence_active = None
        self.log(message)
        attempt, self.sequence_attempt = self.sequence_attempt, None
        if attempt is not None and not completed:
            attempt.fail(message)
        self.save_attempt(attempt, "completed" if completed else "stopped")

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
        self.sequence_attempt = self.start_attempt(
            "full_sequence", profile=f"{self.host}/{self.prefix}", strict_offline=self.strict_offline,
            dual_network=self.dual_network)
        self.sequence_attempt.checks([(name, *self.setup_results[name]) for name in self.setup_results])
        self.refresh_buttons()
        self.log("Running full sequence: add firewall rules, start the server, then run the PC self-test.")
        self.firewall("add")

    def open_advanced_settings(self):
        if self.advanced_dialog is not None or self.lan_dialog is not None:
            return
        self.advanced_dialog = AdvancedSettingsDialog(self.root, self)

    def refresh_mode_label(self):
        mode = "Dual-network" if self.dual_network else "Direct cable"
        strict = "  •  Strict offline" if self.strict_offline else ""
        self.mode_label.configure(text=f"{mode}{strict}", fg=ACCENT if self.strict_offline else TEXT)

    def refresh_port_labels(self):
        self.port_info_label.configure(text=f"DNS UDP {self.dns_port}  ·  HTTP TCP {self.http_port}")

    def open_other_adapters(self):
        if self.adapters_dialog is not None:
            return
        self.adapters_dialog = OtherAdaptersDialog(self.root, self)
        self.adapters_dialog.refresh()

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.inject_cancel.set()
        for dialog in (self.library_dialog, self.history_dialog):
            if dialog is not None:
                dialog.dismiss()
        self.link_watch_stop.set()
        self.cancel_isolation_check()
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
        if self.pending & {"firewall", "lan", "renew", "other_adapters", "adapter_toggle",
                           "inject_check", "inject_send"}:
            return False
        if self.log_file is not None:
            # The panel is going away, but the file still gets this tick's lines and
            # anything logged since.
            with self.pending_lines_lock:
                remaining, self.pending_lines = self.pending_lines, []
            self.write_log_file(self.unwritten_lines + remaining)
            self.unwritten_lines = []
            try:
                self.log_file.close()
            except OSError:
                pass
            self.log_file = None
        self.root.destroy()
        return True


def smoke_test(output):
    """Start-up check for a built exe, run by build_exe.bat: imports, bundled files, Tk.

    It writes its result as JSON to `output` (a windowed exe has no console) and
    changes nothing: no window is shown, nothing is elevated, no network is touched.
    """
    result = {"build": build_id(), "python": sys.version.split()[0], "frozen": bool(getattr(sys, "frozen", False))}
    problems = verify_resources()
    result["resources"] = problems or "ok"
    try:
        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
        result["tk"] = "ok"
    except tk.TclError as exc:
        result["tk"] = str(exc)
        problems = [*problems, "tk"]
    Path(output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 1 if problems else 0


def free_loopback_port(kind):
    with socket.socket(socket.AF_INET, kind) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


if __name__ == "__main__":
    if SMOKE_TEST_FLAG in sys.argv[1:]:
        position = sys.argv.index(SMOKE_TEST_FLAG)
        target = sys.argv[position + 1] if len(sys.argv) > position + 1 else "smoke-test.json"
        raise SystemExit(smoke_test(target))
    if os.name == "nt":
        try:
            # Own taskbar identity, so Windows shows this app's icon rather than Python's.
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Switch2OfflineDnsGui")
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    if DEMO_FLAG in sys.argv[1:]:
        import switch2_demo

        loader = switch2_demo.install(globals(), "127.0.0.1")
        SwitchGui(root, host="127.0.0.1", switch_ip="127.0.0.1", prefix=24,
                  dns_port=free_loopback_port(socket.SOCK_DGRAM), http_port=free_loopback_port(socket.SOCK_STREAM),
                  demo=True, loader_port=loader.port)
    else:
        profile = load_profile()
        SwitchGui(root, host=profile.pc_ip, switch_ip=profile.switch_ip, prefix=profile.prefix)
    root.mainloop()
