# Claude Code Guide for Switch 2 Offline Toolkit

## Model Preference
Use **Haiku 5.5** as the default model for this project. It provides improved reasoning over Haiku 4.5 while maintaining fast iteration speed. Step up to Sonnet 5.5 or Fable 5.1 only for complex architectural decisions or when stuck on hard problems.

## Project Overview
**Switch 2 Offline Toolkit** (repo `Switch2-Offline-DNS-GUI`, entry point `Switch2_Offline_DNS_GUI.pyw`) is a Windows GUI application that allows users to:
- Configure offline DNS settings for Nintendo Switch 2 testing
- Manage Ethernet adapter IPv4 settings (applying/restoring the CIVSWITCH LAN profile: 192.168.77.1/24 by default, configurable in Advanced settings; `switch2_config.py` holds and validates it, and the LAN, firewall and adapter helpers take it as parameters)
- Monitor pre-flight setup checks (Ethernet, Default Routes, Isolation, Firewall)
- Run a local DNS/HTTP responder to intercept Switch requests
- View real-time logs and network diagnostics

Key tech stack:
- **GUI**: Tkinter (Python)
- **Networking**: PowerShell scripts for Windows adapter management, custom Python DNS/HTTP responder
- **Admin elevation**: Required at startup (ctypes.windll.shell32.IsUserAnAdmin)
- **Builds**: PyInstaller (single-file executable; `build_exe.bat onedir` builds a faster-starting folder)

## Code Style & Patterns

### General
- **No unnecessary comments** — only explain WHY non-obvious things happen (hidden constraints, workarounds, subtle invariants)
- **Prefer explicit over clever** — well-named variables and functions over complex logic
- **Minimal error handling** — trust internal code and framework guarantees; only validate at system boundaries (user input, Windows APIs, external processes)
- **No premature abstraction** — three similar lines is fine; don't design for hypothetical future use

### Python conventions
- Use `snake_case` for functions and variables
- Keep methods focused; break into smaller methods only when truly needed
- Tkinter widgets: use `grid()` or `pack()` consistently within a dialog, not mixed
- Log messages should be user-facing, not developer-facing ("Applied CIVSWITCH LAN settings" not "Setting adapter IPv4 config")

### PowerShell scripts
- Keep in separate `.ps1` files, called via `run_helper()` (never inline PowerShell)
- Use `$ErrorActionPreference = 'Stop'` at the top
- Return exit codes for status: 0 = success, non-zero = error with meaning
- Errors should be logged back to the GUI via stderr

## UI Principles

### Keep it clean
- **Remove duplication** — if two sections show the same information, keep only one (e.g., Setup Check vs. Status Dashboard)
- **Consolidate controls** — don't add options just because; only add settings that users will actually change
- **Minimize dialog clutter** — use reasonable window sizes; don't add minsize unless absolutely necessary for readability

### Visual hierarchy
- Use accent color (#66E0CA) sparingly for primary buttons and important status
- Dark theme (#101722 bg, #F0F4F8 text) is the standard
- Section headers should be bold and left-aligned
- Panels are outlined cards (`card()` in `switch2_dialogs.py`), buttons are flat with a one-pixel outline (bold only for the primary one), and the window and dialogs get a dark title bar through `style_title_bar()`; keep new panels and buttons on those helpers so both palettes stay consistent
- Status indicators use symbols: ✓ (success), ⚠ (warning), ✗ (error), ◯ (unknown)

### User-facing language
- Avoid jargon; use plain language ("Ethernet" not "NIC", "IPv4" is OK since users know it)
- Status messages should be clear about what happened and what's next
- Error messages should suggest the fix: "Windows could not restore the IPv4 settings. The backup is still available for another attempt."

## Known Issues & Workarounds

### IPv4 conflicts on Restore
Exit 36 means any restore failure, so it must never trigger a cleanup. Only exit 44 (automatic IPv4 back on, but the toolkit's own profile address left behind) is recovered automatically: `run_lan()` runs `cleanup`, which needs a verified backup and removes only that profile address (exit 45 if anything else is there), then retries Restore once. After a confirmed Restore, the helper always renews a DHCP adapter, and `flush_dns_cache()` clears the PC-wide DNS cache as a separate best-effort step. Never broaden cleanup to other addresses or force DHCP.

### Admin elevation hanging
If the app doesn't run with admin privileges from startup, Windows UAC prompts can hang the GUI. **Solution**: Add admin check at startup using `ctypes.windll.shell32.IsUserAnAdmin()` and request elevation early. Never try to request elevation for individual operations mid-session.

### Firewall rules
"Add firewall rules" opens the listener ports set in Advanced settings (`-DnsPort`/`-HttpPort`); the rule names stay fixed so Remove always finds them. Ports, the network mode and Strict offline mode cannot change while rules are installed or the server runs. A successful Restore also removes the rules (`remove_firewall_after_restore()`), unless they are confirmed absent; Restore is only possible with the server stopped.

### Dark title bar
`style_title_bar()` sets DWM immersive dark mode on the frame window that owns the title bar, which it finds with `GetParent(winfo_id())`. Tk creates that frame only when a toplevel is first laid out, so call it after `update_idletasks()`, never before: the main window and every dialog are built withdrawn, laid out, styled, then shown (`show_dialog()` does this for dialogs). Styling before layout is a silent no-op that leaves a light bar; showing before styling flashes a light bar.

### Offline checks (fail closed)
`required_checks_problem()` in the main window is the single rule: Ethernet, Default routes and Isolation must each read "pass" from a fresh read; unknown, warn or a missing row refuses. The injector always applies it and then `check_target_route()` (the real Windows route to the console) and binds/pins the socket to the offline adapter. Strict offline mode applies it to Start server and to the watchdog in both modes. DNS refusals are not isolation evidence; never word them as if they were.

### Windows reads stay cheap
`run_preflight()` reads the firewall store from the registry (`read_firewall_rules()`, the key behind `Get-NetFirewallRule -PolicyStore PersistentStore`) and routes and addresses through iphlpapi (`switch2_netapi.py`), both in-process in about a millisecond; the isolation read queries the CIM classes directly. The NetSecurity, NetTCPIP and NetAdapter cmdlets wrap those same sources but took about a second each just to load, so don't bring them back into a check. PowerShell stays only where there is no cheaper read: the adapters read (.NET) and Internet Connection Sharing (COM). Measure with `python tools\benchmark.py preflight`.

### Tests that touch Windows
Never let a test change real networking or write to the real app-data folder: GUI tests patch `LOCALAPPDATA`, the prefs file and every Windows read. PowerShell helper logic is tested through `tests/support.py:run_ps_functions`, which extracts named functions from a `.ps1` with the PowerShell parser and runs them against fakes. Demo mode (`--demo`) and `--smoke-test` run without elevation, so they are the safe way to launch the app or the built exe from an agent shell.

### GUI event queue
`log()` appends to a locked line buffer and queues one `"lines"` event per batch, and responder DNS/HTTP activity is counted in an `ActivityTally` that queues one `"activity"` event per batch. Keep it that way: a per-request event let a 20,000-request loopback burst delay other events by 7 s. Status, completion and safety events still go through the queue one by one, in order.

## Workflow Preferences

### Testing
- Always test changes in the running app before considering them done
- For LAN operations, test both apply and restore; test with the actual Ethernet adapter
- For UI changes, verify the golden path and edge cases (empty states, error states, long text wrapping)

### Git commits
- Commit logically related changes together
- Write clear commit messages that explain the WHY, not just the WHAT
- Keep commits focused; don't batch unrelated fixes

### Building
- Build with `build_exe.bat`. It runs the lints and unit tests, writes the resource manifest (`switch2_resources.py`), then PyInstaller `--onefile --windowed` with every `.ps1` helper, the icon, README and manifest bundled, then smoke-tests the new exe (`--smoke-test`, checked by `tools/check_smoke.py`). Don't run PyInstaller by hand; a manual run omits those files. Tool versions are pinned in `requirements-build.txt`; CI runs the same `build_exe.bat` in one job. `build_exe.bat onedir` runs the same gates and builds `dist\Switch2_Offline_Toolkit_v<version>\` (one folder, starts about 4x faster because nothing is unpacked at launch); CI and releases stay single-file.
- Measure before optimising: `python tools\benchmark.py all --exe <exe>` (loopback DNS burst on the hidden demo window, payload preparation, window build, the read-only setup check, and exe launch/idle use). It changes nothing on Windows.
- Output is `dist\Switch2_Offline_Toolkit_v<version>.exe`. The version is set once, as `APP_VERSION` in `switch2_build.py`; the window title and the exe name both read it, so bump it there for a new version. Close the running app before rebuilding, or the exe is locked.
- Don't commit `.spec`, `build/`, or `dist/`; they're gitignored.

### No destructive shortcuts
- Don't force-push or rewrite history without good reason
- Don't delete files unless certain they're unused (check git blame and grep)
- If something breaks, investigate root cause rather than working around it

## Development Tips

- The main entry point is `Switch2_Offline_DNS_GUI.pyw`; it initializes the GUI, responder, and background listeners
- Dialog classes are in `switch2_dialogs.py`; keep dialogs modal and simple
- The setup check (pre-flight verification) is the source of truth for system readiness; keep it accurate
- Log messages go through `self.gui.log()` which queues them for thread-safe display
- PowerShell operations request elevation via `run_helper()`, which runs the script with admin privileges

---

**Last updated**: 2026-11-12
