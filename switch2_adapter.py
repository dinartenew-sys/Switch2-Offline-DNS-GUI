"""Request Windows to disable or enable one *other* network adapter.

This is only ever meant to be used on an adapter the Setup check has flagged
as having its own active default route (Wi-Fi, a VPN, etc.) - never on the
adapter carrying the Switch 2 profile address. The PowerShell helper refuses
to act on an adapter that currently holds 192.168.77.1 as a second,
independent check, even if the caller's own list were somehow stale.
"""

import os
from collections.abc import Callable
from uuid import UUID

from switch2_helper import elevation_errors, run_helper


ERRORS = {
    **elevation_errors("adapter request"),
    60: "Windows could not find the selected network adapter. Refresh and try again.",
    61: "Windows could not change the adapter's state.",
    64: "Another adapter operation is in progress. Wait for it to finish, then try again.",
    65: "Refused: the selected adapter currently holds the Switch 2 profile address.",
    66: "The adapter helper failed unexpectedly.",
}


def run_adapter_action(action: str, adapter_id: str, log: Callable[[str], None], *,
                       profile_ip: str = "192.168.77.1") -> bool:
    """Disable or enable one network adapter, returning whether it succeeded.

    Never call this with the adapter that currently holds the Switch 2 profile
    address (profile_ip, 192.168.77.1 by default) - the helper also refuses that
    itself, but the caller should not rely on that as the only safeguard.
    """
    if action not in {"disable", "enable"}:
        raise ValueError(f"Unsupported adapter action: {action}")
    adapter_id = str(UUID(adapter_id))
    if os.name != "nt":
        log("Adapter actions are available on Windows.")
        return False

    log(f"Asking Windows to {action} the adapter\u2026")
    try:
        result = run_helper(__file__, "-Action", action, "-AdapterId", adapter_id, "-ProfileIp", profile_ip)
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
