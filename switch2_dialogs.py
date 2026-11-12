"""Shared theme, widget helpers, and the secondary dialogs for the Switch 2 GUI."""

import ctypes
import os
import tkinter as tk
from tkinter import ttk

from switch2_adapter import run_adapter_action
from switch2_config import (
    LanProfile, MAX_PREFIX, MIN_PREFIX, load_console_details, load_profile, save_console_details, save_profile,
    save_setting, validate_console_text, validate_profile,
)
from switch2_lan import any_backup_saved
from switch2_offline_dns_http import DIAGNOSTIC_PORTS
from switch2_preflight import list_other_adapters_with_default_route
from switch2_theme_enhanced import (
    ACCENT, ACCENT_HOVER, ACCENT_TEXT, AMBER, BG, BORDER, BUTTON, BUTTON_ACTIVE, BUTTON_BORDER,
    BUTTON_DISABLED, BUTTON_HOVER, ENTRY_DISABLED, LOG_BG, MUTED, PANEL, RED, SELECTION, TEXT, TEXT_DISABLED,
    get_theme,
)


RENEW_TEXT = "Renew Ethernet IPv4"
FONT = "Segoe UI"


def label(parent, text, *, bg=PANEL, fg=TEXT, size=10, weight="normal", **kwargs):
    return tk.Label(
        parent, text=text, bg=bg, fg=fg, font=(FONT, size, weight),
        anchor="w", justify="left", **kwargs
    )


def heading(parent, text, *, bg=PANEL):
    """A section heading: bold, left-aligned, one size for every panel and dialog."""
    return label(parent, text, bg=bg, size=12, weight="bold")


class FlatButton(tk.Button):
    """A flat, outlined button whose colours follow its state.

    Tk keeps a disabled button's background, so without this a disabled button looks
    almost the same as an enabled one. Colours are repainted whenever the state
    changes, and on hover, so call sites only ever set state. The one-pixel outline
    turns accent-coloured while the button has keyboard focus.
    """

    def __init__(self, parent, text, command, *, primary=False, small=False):
        self.primary = primary
        self.hovered = False
        super().__init__(
            parent, text=text, command=command, font=(FONT, 9 if small else 10, "bold" if primary else "normal"),
            relief="flat", bd=0, highlightthickness=1, highlightcolor=ACCENT, padx=10 if small else 14,
            pady=3 if small else 6, disabledforeground=TEXT_DISABLED,
        )
        self.bind("<Enter>", lambda event: self.set_hover(True), add="+")
        self.bind("<Leave>", lambda event: self.set_hover(False), add="+")
        self.paint()

    def set_hover(self, hovered):
        self.hovered = hovered
        self.paint()

    def paint(self):
        if str(self.cget("state")) == "disabled":
            colours = dict(bg=BUTTON_DISABLED, fg=TEXT_DISABLED, activebackground=BUTTON_DISABLED,
                           activeforeground=TEXT_DISABLED, highlightbackground=BORDER, cursor="arrow")
        elif self.primary:
            fill = ACCENT_HOVER if self.hovered else ACCENT
            colours = dict(bg=fill, fg=ACCENT_TEXT, activebackground=ACCENT_HOVER, activeforeground=ACCENT_TEXT,
                           highlightbackground=fill, cursor="hand2")
        else:
            colours = dict(bg=BUTTON_HOVER if self.hovered else BUTTON, fg=TEXT,
                           activebackground=BUTTON_ACTIVE, activeforeground=TEXT,
                           highlightbackground=BUTTON_BORDER, cursor="hand2")
        super().configure(**colours)

    def configure(self, cnf=None, **kwargs):
        result = super().configure(cnf, **kwargs)
        if "state" in kwargs or (isinstance(cnf, dict) and "state" in cnf):
            self.paint()
        return result

    config = configure


def button(parent, text, command, *, primary=False, small=False):
    return FlatButton(parent, text, command, primary=primary, small=small)


def entry(parent, variable, *, width=None, mono=False, state="normal", bg=LOG_BG):
    """A dark, flat text box with an accent outline while it has focus."""
    options = dict(width=width) if width is not None else {}
    return tk.Entry(
        parent, textvariable=variable, font=("Consolas", 10) if mono else (FONT, 10),
        bg=bg, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
        highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
        disabledbackground=ENTRY_DISABLED, disabledforeground=TEXT_DISABLED,
        readonlybackground=bg, selectbackground=SELECTION, selectforeground=TEXT,
        state=state, **options
    )


def checkbox(parent, text, variable, *, bg=BG, wraplength=470):
    return tk.Checkbutton(
        parent, text=text, variable=variable, bg=bg, fg=TEXT, selectcolor=LOG_BG,
        activebackground=bg, activeforeground=TEXT, anchor="w", justify="left",
        wraplength=wraplength, highlightthickness=0, font=(FONT, 10),
    )


def divider(parent, *, bg=BORDER):
    return tk.Frame(parent, height=1, bg=bg)


def card(parent, *, bg=PANEL, **options):
    """A panel with the theme's one-pixel outline; `options` are the frame's padx, pady or width."""
    return tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=BORDER, **options)


def style_title_bar(window):
    """A dark title bar on Windows 10 and 11 while the theme is dark; elsewhere nothing changes."""
    if os.name != "nt" or get_theme().mode != "dark":
        return
    try:
        user32, dwmapi = ctypes.windll.user32, ctypes.windll.dwmapi
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetParent.restype = ctypes.c_void_p
        dwmapi.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_int32
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_uint32]
        # Tk's toplevel widget sits inside the window that owns the title bar.
        handle = user32.GetParent(window.winfo_id())
        dark = ctypes.c_int32(1)
        # 20 is DWMWA_USE_IMMERSIVE_DARK_MODE; Windows 10 builds before 20H1 used 19.
        for attribute in (20, 19):
            if dwmapi.DwmSetWindowAttribute(handle, attribute, ctypes.byref(dark), ctypes.sizeof(dark)) == 0:
                # Redraw the frame now; otherwise the change waits for the next frame repaint.
                user32.SetWindowPos(handle, None, 0, 0, 0, 0, 0x0027)  # NOSIZE, NOMOVE, NOZORDER, FRAMECHANGED
                return
    except (AttributeError, OSError):
        pass


def apply_styles(root):
    """Dark ttk styles for the adapter drop-down and the scrollbars (the native ones are white)."""
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(
        "TCombobox", fieldbackground=LOG_BG, background=BUTTON, foreground=TEXT, arrowcolor=TEXT,
        bordercolor=BORDER, lightcolor=LOG_BG, darkcolor=LOG_BG, padding=5,
        selectbackground=LOG_BG, selectforeground=TEXT,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", LOG_BG), ("disabled", ENTRY_DISABLED)],
        foreground=[("disabled", TEXT_DISABLED)],
        background=[("disabled", BUTTON_DISABLED), ("active", BUTTON_HOVER), ("readonly", BUTTON)],
        bordercolor=[("focus", ACCENT)],
    )
    root.option_add("*TCombobox*Listbox.background", LOG_BG)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", SELECTION)
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
    root.option_add("*TCombobox*Listbox.font", (FONT, 10))
    style.configure(
        "Vertical.TScrollbar", background=BUTTON, troughcolor=LOG_BG, bordercolor=LOG_BG,
        arrowcolor=MUTED, lightcolor=BUTTON, darkcolor=BUTTON, gripcount=0, width=10, arrowsize=10,
    )
    style.map("Vertical.TScrollbar", background=[("active", BUTTON_HOVER)])


def open_dialog(root, title, on_close):
    """Create a themed modal window with its heading; returns (window, content panel)."""
    window = tk.Toplevel(root)
    # Built hidden; show_dialog() shows it once it is laid out, centred and styled.
    window.withdraw()
    window.title(title)
    window.configure(bg=BG)
    window.transient(root)
    window.resizable(False, False)
    window.protocol("WM_DELETE_WINDOW", on_close)
    window.bind("<Escape>", lambda event: on_close())
    panel = tk.Frame(window, bg=BG, padx=22, pady=18)
    panel.pack(fill="both", expand=True)
    label(panel, title, bg=BG, size=16, weight="bold").pack(anchor="w")
    return window, panel


def show_dialog(window, root):
    """Show a finished dialog centred over the main window, with the themed title bar, and make it modal."""
    # Laying the hidden window out creates the frame that owns the title bar, so it is dark before it shows.
    window.update_idletasks()
    style_title_bar(window)
    x = root.winfo_rootx() + max(0, (root.winfo_width() - window.winfo_reqwidth()) // 2)
    y = root.winfo_rooty() + max(0, (root.winfo_height() - window.winfo_reqheight()) // 3)
    window.geometry(f"+{x}+{y}")
    window.deiconify()
    window.grab_set()


class LanSettingsDialog:
    def __init__(self, root, refresh, change, dismiss, renew, profile_text=None, dual_network=False):
        self.adapters = ()
        self.busy = False
        # Only dual-network mode refuses an adapter with a gateway: there it is the
        # internet adapter. Otherwise the dock's router gives the adapter a gateway,
        # and applying (then Restore) is the normal flow.
        self.dual_network = dual_network
        self.attempted_change = False
        self.error_text = ""
        self.change = change
        self.window, panel = open_dialog(root, "CIVSWITCH LAN settings", dismiss)
        label(
            panel, "Connect the PC's Ethernet cable to the Switch 2 dock or its router first. "
            "Applying the profile can disconnect the selected adapter from its current network.",
            bg=BG, fg=MUTED, wraplength=510
        ).pack(anchor="w", pady=(4, 13))
        label(panel, "PC Ethernet adapter", bg=BG, size=11, weight="bold").pack(anchor="w")
        adapter_row = tk.Frame(panel, bg=BG)
        adapter_row.pack(fill="x", pady=(5, 4))
        self.choice = ttk.Combobox(adapter_row, state="disabled", width=48, font=("Segoe UI", 10))
        self.choice.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.choice.bind("<<ComboboxSelected>>", lambda event: self.update_controls())
        self.refresh = button(adapter_row, "Refresh", refresh)
        self.refresh.pack(side="right")
        self.adapter_status = label(panel, "Reading Windows adapters…", bg=BG, fg=MUTED, size=9,
                                    wraplength=510)
        self.adapter_status.pack(anchor="w")
        label(panel, "Profile applied", bg=BG, size=11, weight="bold").pack(anchor="w", pady=(14, 2))
        label(panel, profile_text or "192.168.77.1 / 255.255.255.0    •    No IPv4 gateway or DNS servers",
              bg=BG, fg=ACCENT, size=9).pack(anchor="w", pady=(0, 10))
        divider(panel).pack(fill="x", pady=(0, 10))
        feedback_row = tk.Frame(panel, bg=BG)
        feedback_row.pack(fill="x", pady=(0, 8))
        feedback_row.columnconfigure(0, weight=1)
        self.feedback = label(
            feedback_row, "Apply and Restore change the selected adapter's IPv4 settings immediately.",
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
        show_dialog(self.window, root)

    def selected(self):
        index = self.choice.current()
        return self.adapters[index] if 0 <= index < len(self.adapters) else None

    def update_controls(self):
        adapter = self.selected()
        refused = adapter is not None and self.dual_network and adapter.carries_internet
        can_apply = (not self.busy and adapter is not None and adapter.has_backup is not True
                     and not refused)
        can_restore = not self.busy and adapter is not None and adapter.has_backup is not False
        self.apply.configure(
            state="normal" if can_apply else "disabled"
        )
        self.restore.configure(state="normal" if can_restore else "disabled")
        if adapter is not None:
            message = {
                True: "Saved settings are available. Restore them before applying again.",
                False: "The current IPv4 settings will be saved before applying.",
                None: "Backup status is unavailable. Windows will check before making changes.",
            }[adapter.has_backup]
            color = MUTED
            if refused and adapter.has_backup is not True:
                message = ("Dual-network mode: this adapter carries your internet connection. "
                           "Choose the adapter connected to the offline access point.")
                color = AMBER
            self.adapter_status.configure(text=message, fg=color)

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
                message = "Choose the Ethernet adapter connected to the dock or router."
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
        self.window, panel = open_dialog(root, "Advanced settings", self.dismiss)

        def section(title, top=6):
            label(panel, title, bg=BG, size=11, weight="bold").pack(anchor="w", pady=(top, 4))

        def field(parent, column, title, variable, width, state="normal", last=False):
            label(parent, title, bg=BG, fg=MUTED, size=9).grid(row=0, column=column, sticky="w")
            entry(parent, variable, width=width, mono=True, state=state).grid(
                row=1, column=column, sticky="w", padx=(0, 0 if last else 12), pady=(3, 0), ipady=4
            )

        section("Listeners", top=8)
        can_edit = gui.responders is None
        ports_row = tk.Frame(panel, bg=BG)
        ports_row.pack(fill="x")
        self.dns_var = tk.StringVar(value=str(gui.dns_port))
        self.http_var = tk.StringVar(value=str(gui.http_port))
        entry_state = "normal" if can_edit else "disabled"
        field(ports_row, 0, "DNS port (UDP)", self.dns_var, 10, entry_state)
        field(ports_row, 1, "HTTP port (TCP)", self.http_var, 10, entry_state, last=True)
        label(
            panel, "The firewall rules open these ports. The Switch 2 always uses 53 and 80; others are "
            "for testing on this PC."
            + ("" if can_edit else " Stop the server to change ports."),
            bg=BG, fg=MUTED, size=9, wraplength=640
        ).pack(anchor="w", pady=(6, 0))

        section("Responder")
        self.switch1_var = tk.BooleanVar(value=gui.recognize_switch1)
        checkbox(panel, "Also answer the original Nintendo Switch test hostname (ctest.cdn.nintendo.net)",
                 self.switch1_var, wraplength=640).pack(anchor="w", fill="x", pady=(0, 2))
        self.diagnostics_var = tk.BooleanVar(value=gui.diagnostic_enabled)
        diag_ports_text = ", ".join(f"{label_text} {port}" for _transport, port, label_text in DIAGNOSTIC_PORTS)
        checkbox(panel, f"Watch extra ports ({diag_ports_text}) that never answer, to confirm nothing "
                        "besides DNS and HTTP leaves this PC",
                 self.diagnostics_var, wraplength=640).pack(anchor="w", fill="x")

        section("Network mode")
        self.dual_var = tk.BooleanVar(value=gui.dual_network)
        dual_box = checkbox(panel, "Dual-network mode: the PC keeps its internet on another adapter (never "
                                   "changed by the app) while the Switch 2 joins an offline access point on the "
                                   "profile adapter. The server stops if forwarding or sharing links them.",
                            self.dual_var, wraplength=640)
        dual_box.pack(anchor="w", fill="x")
        self.strict_var = tk.BooleanVar(value=gui.strict_offline)
        strict_box = checkbox(panel, "Strict offline mode: Start server needs fresh passes of Ethernet, Default "
                                     "routes and Isolation, and the server stops if a later check fails or "
                                     "cannot be read. (Check loader and Send JS always need them.)",
                              self.strict_var, wraplength=640)
        strict_box.pack(anchor="w", fill="x", pady=(2, 0))
        if not can_edit:
            # The startup checks and the watchdog belong to the mode the server started in.
            dual_box.configure(state="disabled")
            strict_box.configure(state="disabled")
            label(panel, "Stop the server to change the network mode.", bg=BG, fg=MUTED, size=9).pack(
                anchor="w", padx=(24, 0))

        # Custom LAN profile. The PC uses the first address; the Switch's is entered
        # on the console. Changes apply on restart, so editing them never rewrites
        # a live adapter here.
        section("CIVSWITCH LAN profile (applies on restart)")
        profile_row = tk.Frame(panel, bg=BG)
        profile_row.pack(fill="x")
        # Show the saved profile, which may be waiting for a restart, not only the one in use.
        self.saved_profile = load_profile()
        self.running_profile = LanProfile(gui.host, gui.switch_ip, gui.prefix)
        self.pc_ip_var = tk.StringVar(value=self.saved_profile.pc_ip)
        self.switch_ip_var = tk.StringVar(value=self.saved_profile.switch_ip)
        self.prefix_var = tk.StringVar(value=str(self.saved_profile.prefix))
        field(profile_row, 0, "PC IP", self.pc_ip_var, 16)
        field(profile_row, 1, "Switch IP", self.switch_ip_var, 16)
        field(profile_row, 2, f"Prefix (/{MIN_PREFIX}-/{MAX_PREFIX})", self.prefix_var, 6, last=True)
        label(
            panel, "Private, in one subnet (default 192.168.77.1 / .2 / 24). Restore the adapter and remove "
            "the firewall rules before changing; after restarting, apply the profile, add the rules and "
            "update the console.",
            bg=BG, fg=MUTED, size=9, wraplength=640
        ).pack(anchor="w", pady=(6, 0))
        if self.saved_profile != self.running_profile:
            label(
                panel, f"⚠  Saved profile {self.describe(self.saved_profile)} is waiting for a restart; "
                f"this session still uses {self.describe(self.running_profile)}.",
                bg=BG, fg=AMBER, size=9, wraplength=640
            ).pack(anchor="w", pady=(4, 0))

        section("Your console (declared by you, not verified)")
        console_row = tk.Frame(panel, bg=BG)
        console_row.pack(fill="x")
        self.saved_console = load_console_details()
        self.firmware_var = tk.StringVar(value=self.saved_console["firmware"])
        self.loader_var = tk.StringVar(value=self.saved_console["loader"])
        field(console_row, 0, "Firmware, e.g. 20.4.0", self.firmware_var, 16)
        field(console_row, 1, "Loader, e.g. CivSwitch Remote JS Loader", self.loader_var, 36, last=True)

        theme = get_theme()
        theme_row = tk.Frame(panel, bg=BG)
        theme_row.pack(fill="x", pady=(10, 0))
        label(theme_row, "Appearance", bg=BG, size=11, weight="bold").pack(side="left", padx=(0, 12))
        theme_mode_text = f"Dark mode ({'ON' if theme.mode == 'dark' else 'OFF'})"
        self.theme_button = button(theme_row, theme_mode_text, self.toggle_theme, small=True)
        self.theme_button.pack(side="left")
        label(theme_row, "Takes effect after a restart.", bg=BG, fg=MUTED, size=9).pack(
            side="left", padx=(10, 0)
        )

        self.feedback = label(panel, "", bg=BG, fg=RED, size=9, wraplength=640)
        self.feedback.pack(anchor="w", pady=(6, 4))

        divider(panel).pack(fill="x", pady=(0, 12))
        actions = tk.Frame(panel, bg=BG)
        actions.pack(fill="x")
        button(actions, "Apply", self.apply, primary=True).pack(side="left", padx=(0, 7))
        button(actions, "Close", self.dismiss).pack(side="right")

        show_dialog(self.window, root)

    @staticmethod
    def describe(profile):
        return f"{profile.pc_ip} / {profile.switch_ip} / {profile.prefix}"

    def profile_change_blocker(self):
        """Why a different profile cannot be saved yet, or None.

        The LAN helper recognises the address it applied by the profile in use, so
        the profile must stay put while that address (and its backup) is on an
        adapter; firewall rules scoped to the old addresses would be left behind too.
        """
        if self.gui.firewall_rules_active:
            return ("Remove the firewall rules first, then change the LAN profile. "
                    "Add them again after restarting.")
        applied = any_backup_saved()
        if applied is None:
            return ("Windows could not confirm whether the LAN profile is still applied. "
                    "Restore the adapter's previous settings, then try again.")
        if applied:
            return ("Restore the adapter's previous settings first (CIVSWITCH LAN settings, "
                    "Restore previous settings), then change the LAN profile.")
        return None

    def mode_change_blocker(self):
        """Why the network mode cannot change yet, or None.

        A running server keeps the checks of the mode it started in, and installed
        firewall rules keep the scope of the old mode, so both must be cleared first.
        """
        if self.gui.responders is not None or self.gui.pending & {"start", "stop"}:
            return "Stop the server first, then change the network mode."
        if self.gui.firewall_rules_active is True:
            return ("Remove the firewall rules first, then change the network mode and add them "
                    "again, so their scope matches the new mode.")
        if self.gui.firewall_rules_active is None:
            return ("Windows has not confirmed whether the firewall rules are installed. Click Refresh "
                    "in the Pre-flight check, then try again.")
        return None

    def apply(self):
        # Every check runs before anything changes, so a refused Apply changes nothing.
        try:
            profile = validate_profile(
                self.pc_ip_var.get(), self.switch_ip_var.get(), self.prefix_var.get())
        except ValueError as exc:
            self.feedback.configure(text=str(exc))
            return
        try:
            console = {"firmware": validate_console_text(self.firmware_var.get()),
                       "loader": validate_console_text(self.loader_var.get())}
        except ValueError as exc:
            self.feedback.configure(text=str(exc))
            return
        mode_changed = self.dual_var.get() != self.gui.dual_network
        strict_changed = self.strict_var.get() != self.gui.strict_offline
        if strict_changed and (self.gui.responders is not None or self.gui.pending & {"start", "stop"}):
            self.feedback.configure(text="Stop the server first, then change Strict offline mode.")
            return
        if mode_changed:
            blocker = self.mode_change_blocker()
            if blocker:
                self.feedback.configure(text=blocker)
                return
        ports = None
        if self.gui.responders is None:
            try:
                ports = int(self.dns_var.get()), int(self.http_var.get())
            except ValueError:
                self.feedback.configure(text="Ports must be whole numbers.")
                return
            if not all(1 <= port <= 65535 for port in ports):
                self.feedback.configure(text="Ports must be between 1 and 65535.")
                return
            if ports[0] == ports[1]:
                self.feedback.configure(text="DNS and HTTP ports must be different.")
                return
            if ports != (self.gui.dns_port, self.gui.http_port) and self.gui.firewall_rules_active is not False:
                # Installed rules open the old ports; changing ports under them would leave a mismatch.
                self.feedback.configure(text="Remove the firewall rules first, then change the ports and add "
                                             "the rules again.")
                return
        if profile != self.saved_profile:
            if profile != self.running_profile:
                blocker = self.profile_change_blocker()
                if blocker:
                    self.feedback.configure(text=blocker)
                    return
            if not save_profile(profile):
                self.feedback.configure(text="Could not save the LAN profile to disk.")
                return
            self.saved_profile = profile
            if profile == self.running_profile:
                self.gui.log(f"LAN profile set back to {self.describe(profile)}, the one in use.")
            else:
                self.gui.log(
                    f"LAN profile saved: PC {profile.pc_ip}, Switch {profile.switch_ip}, /{profile.prefix}. "
                    "Restart the app to use it, then apply the LAN profile, add the firewall rules, "
                    "and set the same addresses on the console."
                )

        if ports is not None:
            dns_port, http_port = ports
            changed_ports = dns_port != self.gui.dns_port or http_port != self.gui.http_port
            self.gui.dns_port = dns_port
            self.gui.http_port = http_port
            if changed_ports:
                self.gui.log(f"Listener ports changed to UDP {dns_port} / TCP {http_port}. Add firewall rules "
                             "opens these ports.")
            self.gui.refresh_port_labels()
        self.gui.recognize_switch1 = self.switch1_var.get()
        self.gui.diagnostic_enabled = self.diagnostics_var.get()
        if mode_changed:
            self.gui.dual_network = self.dual_var.get()
            self.gui.log("Dual-network mode " + ("on." if self.gui.dual_network else "off."))
            self.gui.refresh_setup()
        if strict_changed:
            self.gui.strict_offline = self.strict_var.get()
            if not save_setting("strict_offline", self.gui.strict_offline):
                self.gui.log("Could not save the Strict offline setting; it applies to this session only.")
            self.gui.log("Strict offline mode " + ("on." if self.gui.strict_offline else "off."))
        if mode_changed or strict_changed:
            self.gui.refresh_mode_label()
        if console != self.saved_console:
            if save_console_details(**console):
                self.gui.console_details = console
                shown = ", ".join(f"{name} {value}" for name, value in console.items() if value) or "none"
                self.gui.log(f"Console details saved (declared by you, not verified): {shown}.")
            else:
                self.gui.log("Could not save the console details.")
        self.gui.log("Advanced settings applied.")
        self.dismiss()

    def toggle_theme(self):
        """Toggle between dark and light mode."""
        theme = get_theme()
        theme.toggle()
        # Update button text
        theme_mode_text = f"Dark mode ({'ON' if theme.mode == 'dark' else 'OFF'})"
        self.theme_button.configure(text=theme_mode_text)
        self.gui.log(f"Theme changed to {theme.mode} mode. Restart the app to apply it.")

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
        self.window, panel = open_dialog(root, "Other network adapters", self.dismiss)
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

        show_dialog(self.window, root)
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
        if self.busy:
            return
        self.set_busy(True)
        self.pending_toggle = (action, adapter_id, name)
        self.feedback.configure(
            text=f"Asking Windows to {action} {name}\u2026", fg=AMBER
        )
        self.gui.work("adapter_toggle", lambda: run_adapter_action(
            action, adapter_id, self.gui.log, profile_ip=self.gui.host))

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
