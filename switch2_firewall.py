"""Request the app's scoped Windows Firewall changes."""

import os
from collections.abc import Callable

from switch2_helper import elevation_errors, run_helper


ERRORS = {
    **elevation_errors("firewall request"),
    20: "Windows could not add the firewall rules. Any rule added by this request was removed.",
    21: "Adding the firewall rules failed and rollback was incomplete. Try Remove firewall rules.",
    22: "Windows could not remove all GUI firewall rules. Try again or check Windows Firewall.",
    23: "A GUI firewall rule was modified. Remove the GUI rules, then add them again.",
    24: "Windows could not read the local firewall rules. Check the Windows Firewall service.",
    25: "A firewall rule uses one of the GUI's internal names. No rules were changed.",
    26: "The firewall helper could not reserve access. Close any other firewall request and try again.",
}


def run_firewall(action: str, log: Callable[[str], None], *, interface_alias: str | None = None) -> bool:
    """Add or remove only the GUI-managed rules, returning whether it succeeded.

    interface_alias ties new rules to one adapter (dual-network mode), so the
    listeners are never reachable through the internet-connected adapter.
    """
    if action not in {"add", "remove"}:
        raise ValueError(f"Unsupported firewall action: {action}")
    if os.name != "nt":
        log("Firewall actions are available on Windows.")
        return False

    log(f"Asking Windows to {action} the firewall rules…")
    try:
        # The firewall helper writes in the Windows code page, not UTF-8.
        arguments = ["-Action", action]
        if action == "add" and interface_alias:
            arguments += ["-InterfaceAlias", interface_alias]
        result = run_helper(__file__, *arguments, encoding=None)
    except OSError as error:
        log(f"Could not start the firewall helper: {error}")
        return False

    if result.returncode == 0:
        if action == "add" and interface_alias:
            log(f"GUI firewall rules installed (UDP 53, TCP 80) on {interface_alias} only.")
        elif action == "add":
            log("GUI firewall rules installed (UDP 53, TCP 80).")
        else:
            log("GUI firewall rules removed.")
        return True

    log(ERRORS.get(result.returncode, f"Firewall helper failed (exit {result.returncode})."))
    if result.stderr.strip():
        log(result.stderr.strip())
    return False
