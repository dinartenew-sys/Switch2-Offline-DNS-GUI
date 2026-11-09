"""Request the app's scoped Windows Firewall changes through UAC."""

import os
import subprocess
from collections.abc import Callable
from pathlib import Path


ERRORS = {
    10: "Firewall request cancelled at the Windows administrator prompt.",
    11: "Windows could not open the administrator prompt for the firewall request.",
    12: "Windows did not grant administrator rights for the firewall request.",
    20: "Windows could not add the firewall rules. Any rule added by this request was removed.",
    21: "Adding the firewall rules failed and rollback was incomplete. Try Remove firewall rules.",
    22: "Windows could not remove all GUI firewall rules. Try again or check Windows Firewall.",
    23: "A GUI firewall rule was modified. Remove the GUI rules, then add them again.",
    24: "Windows could not read the local firewall rules. Check the Windows Firewall service.",
    25: "A firewall rule uses one of the GUI's internal names. No rules were changed.",
    26: "The firewall helper could not reserve access. Close any other firewall request and try again.",
}


def run_firewall(action: str, log: Callable[[str], None]) -> bool:
    """Add or remove only the GUI-managed rules, returning whether it succeeded."""
    if action not in {"add", "remove"}:
        raise ValueError(f"Unsupported firewall action: {action}")
    if os.name != "nt":
        log("Firewall actions are available on Windows.")
        return False

    helper = Path(__file__).with_suffix(".ps1")
    powershell = (
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    )
    log("Waiting for Windows administrator approval for the firewall request…")
    try:
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(helper), "-Action", action],
            creationflags=subprocess.CREATE_NO_WINDOW,
            capture_output=True,
            text=True,
            errors="replace",
        )
    except OSError as error:
        log(f"Could not start the firewall helper: {error}")
        return False

    if result.returncode == 0:
        if action == "add":
            log("GUI firewall rules installed for 192.168.77.2 → 192.168.77.1 (UDP 53, TCP 80).")
        else:
            log("GUI firewall rules removed.")
        return True

    log(ERRORS.get(result.returncode, f"Firewall helper failed (exit {result.returncode})."))
    if result.stderr.strip():
        log(result.stderr.strip())
    return False
