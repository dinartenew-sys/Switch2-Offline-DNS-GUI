# Claude Code Guide for Switch 2 Offline DNS GUI

## Model Preference
Use **Haiku 5.5** as the default model for this project. It provides improved reasoning over Haiku 4.5 while maintaining fast iteration speed. Step up to Sonnet 5.5 or Fable 5.1 only for complex architectural decisions or when stuck on hard problems.

## Project Overview
**Switch 2 Offline DNS GUI** is a Windows GUI application that allows users to:
- Configure offline DNS settings for Nintendo Switch 2 testing
- Manage Ethernet adapter IPv4 settings (applying/restoring the CIVSWITCH LAN profile: 192.168.77.1/24 by default, configurable in Advanced settings; `switch2_config.py` holds and validates it, and the LAN, firewall and adapter helpers take it as parameters)
- Monitor pre-flight setup checks (Ethernet, Default Routes, Firewall)
- Run a local DNS/HTTP responder to intercept Switch requests
- View real-time logs and network diagnostics

Key tech stack:
- **GUI**: Tkinter (Python)
- **Networking**: PowerShell scripts for Windows adapter management, custom Python DNS/HTTP responder
- **Admin elevation**: Required at startup (ctypes.windll.shell32.IsUserAnAdmin)
- **Builds**: PyInstaller (single-file executable)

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
- Status indicators use symbols: ✓ (success), ⚠ (warning), ✗ (error), ◯ (unknown)

### User-facing language
- Avoid jargon; use plain language ("Ethernet" not "NIC", "IPv4" is OK since users know it)
- Status messages should be clear about what happened and what's next
- Error messages should suggest the fix: "Windows could not restore the IPv4 settings. The backup is still available for another attempt."

## Known Issues & Workarounds

### IPv4 conflicts
When restoring to DHCP, if the adapter has leftover manual IPv4 addresses, the restore fails with exit code 36. **Solution**: Auto-detect and auto-fix by running cleanup (remove manual IPs, force DHCP renewal) then retry restore. This is handled in `run_lan()` in `switch2_lan.py`.

### Admin elevation hanging
If the app doesn't run with admin privileges from startup, Windows UAC prompts can hang the GUI. **Solution**: Add admin check at startup using `ctypes.windll.shell32.IsUserAnAdmin()` and request elevation early. Never try to request elevation for individual operations mid-session.

### Firewall rules
The firewall rule added by "Add firewall rules" is locked to UDP 53 / TCP 80. If listener ports are changed in Advanced Settings, the firewall rule won't update. **Solution**: Document this clearly in the UI warning.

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
- Build with `build_exe.bat`. It runs the unit tests, then PyInstaller `--onefile --windowed` with every `.ps1` helper, the icon and README bundled. Don't run PyInstaller by hand; a manual run omits those files.
- Output is `dist\Switch2_Offline_DNS_GUI.exe`. Close the running app before rebuilding, or the exe is locked.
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

**Last updated**: 2026-11-09
