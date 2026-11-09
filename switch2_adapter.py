"""Request Windows to disable or enable one *other* network adapter.

This is only ever meant to be used on an adapter the Setup check has flagged
as having its own active default route (Wi-Fi, a VPN, etc.) - never on the
adapter carrying the Switch 2 profile address. The PowerShell helper refuses
to act on an adapter that currently holds 192.168.77.1 as a second,
independent check, even if the caller's own list were somehow stale.
"""

import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from uuid import UUID


ERRORS = {
    10: "Adapter request cancelled at the Windows administrator prompt.",
    11: "Windows could not open the administrator prompt for the adapter request.",
    12: "Windows did not grant administrator rights for the adapter request.",
    60: "Windows could not find the selected network adapter. Refresh and try again.",
    61: "Windows could not change the adapter's state.",
    64: "Another adapter operation is in progress. Wait for it to finish, then try again.",
    65: "Refused: the selected adapter currently holds the Switch 2 profile address.",
    66: "The adapter helper failed unexpectedly.",
}


def _powershell() -> Path:
    return (
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    )


def run_adapter_action(action: str, adapter_id: str, log: Callable[[str], None]) -> bool:
    """Disable or enable one network adapter, returning whether it succeeded.

    Never call this with the adapter that currently holds the Switch 2 profile
    address (192.168.77.1) - the helper also refuses that itself, but the
    caller should not rely on that as the only safeguard.
    """
    if action not in {"disable", "enable"}:
        raise ValueError(f"Unsupported adapter action: {action}")
    adapter_id = str(UUID(adapter_id))
    if os.name != "nt":
        log("Adapter actions are available on Windows.")
        return False

    log(f"Waiting for Windows administrator approval to {action} the adapter\u2026")
    helper = Path(__file__).with_suffix(".ps1")
    try:
        result = subprocess.run(
            [str(_powershell()), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(helper), "-Action", action, "-AdapterId", adapter_id],
            creationflags=subprocess.CREATE_NO_WINDOW,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as error:
        log(f"Could not start the adapter helper: {error}")
        return False

    if result.returncode == 0:
        log(f"Adapter {'disabled' if action == 'disable' else 'enabled'}.")
        return True

    log(ERRORS.get(result.returncode, f"Adapter helper failed (exit {result.returncode})."))
    if result.stderr.strip():
        log(result.stderr.strip())
    return False
