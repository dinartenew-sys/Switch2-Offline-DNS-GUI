"""Discover wired adapters and request selected Windows IPv4 changes."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from switch2_helper import elevation_errors, powershell_exe, run_helper


ADAPTERS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

# The same physical-Ethernet filter the LAN helper applies, so the dialog never
# offers an adapter (Hyper-V switch, Bluetooth, kernel debugger) the helper then refuses.
$adapters = foreach ($adapter in Get-NetAdapter -Physical) {
    if ($adapter.InterfaceType -ne 6 -or -not $adapter.HardwareInterface -or $adapter.Virtual -or
        $adapter.NdisPhysicalMedium -notin @(0, 14)) { continue }
    $id = [guid]::Empty
    if (-not [guid]::TryParse([string]$adapter.InterfaceGuid, [ref]$id)) { continue }
    # A default route (IPv4 or IPv6) means this adapter carries the PC's internet connection.
    $routes = @(Get-NetRoute -InterfaceIndex $adapter.ifIndex -DestinationPrefix '0.0.0.0/0', '::/0' -PolicyStore ActiveStore -ErrorAction SilentlyContinue)
    [pscustomobject]@{
        id = $id.ToString('D')
        name = $adapter.Name
        status = [string]$adapter.Status
        has_default_route = ($routes.Count -gt 0)
    }
}
ConvertTo-Json -InputObject @($adapters | Where-Object { $null -ne $_ }) -Compress
"""


ERRORS = {
    **elevation_errors("LAN request"),
    30: "Windows could not find the selected physical Ethernet adapter. Refresh the adapter list.",
    31: "The adapter uses IPv4 settings the app cannot safely save or verify. Windows settings were left as they were.",
    32: "The saved adapter settings could not be accessed or verified.",
    33: "A backup already exists for this adapter. Restore the saved settings before applying again.",
    34: "Applying the LAN settings failed. The previous IPv4 settings were restored.",
    35: "Applying the LAN settings failed and rollback was incomplete. Use Restore previous settings to retry.",
    36: "Windows could not restore the IPv4 settings. The backup is still available for another attempt.",
    37: "Another LAN operation is in progress. Wait for it to finish, then try again.",
    38: "Another adapter already has the profile IP address. Review the adapters before trying again.",
    39: "Windows changed the IPv4 settings, but the app could not remove the previous-settings backup.",
    42: "Dual-network mode: the selected adapter carries your internet connection (it has a "
        "default gateway). Choose the adapter connected to the offline access point.",
    43: "The configured LAN profile address is not a valid IPv4 address. Check Advanced settings.",
    50: "Windows could not prepare the restored Ethernet adapter for IPv4 renewal.",
    51: "Windows could not renew Ethernet IPv4.",
    52: "Windows timed out while renewing Ethernet IPv4.",
}

# The helper renews DHCP only after a restore or cleanup has itself completed, so for
# those two actions these codes mean the settings changed and only the router address is missing.
NO_ROUTER_ADDRESS = {50, 51, 52}

PENDING = {
    ("apply", 40): "CIVSWITCH LAN settings were saved. Waiting for Windows to activate the LAN profile.",
    ("restore", 41): "Previous IPv4 settings were saved. Retry Restore previous settings after the adapter reconnects.",
}

LanStatus = Literal["ready", "pending", "failed"]


@dataclass(frozen=True)
class LanAdapter:
    id: str
    name: str
    status: str
    has_backup: bool | None
    carries_internet: bool | None = None


def _has_backup(adapter_id: str) -> bool | None:
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\CivSwitchLan", 0,
            winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY,
        ) as key:
            winreg.QueryValueEx(key, adapter_id)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    return True


def any_backup_saved() -> bool | None:
    """Whether any adapter still holds the LAN profile with a previous-settings backup.

    Read-only. None means Windows could not be read, which callers treat as "maybe".
    """
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\CivSwitchLan", 0,
            winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY,
        ) as key:
            return winreg.QueryInfoKey(key)[1] > 0
    except FileNotFoundError:
        return False
    except OSError:
        return None


def list_lan_adapters() -> tuple[LanAdapter, ...]:
    """Read current wired adapter choices without requesting elevation."""
    if os.name != "nt":
        return ()
    try:
        result = subprocess.run(
            [str(powershell_exe()), "-NoLogo", "-NoProfile", "-NonInteractive",
             "-Command", ADAPTERS_SCRIPT],
            capture_output=True,
            encoding="utf-8",
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=6,
            check=True,
        )
        data = json.loads(result.stdout)
        if not isinstance(data, list):
            raise ValueError("Unexpected adapter list")
        adapters = []
        for row in data:
            adapter_id = str(UUID(row["id"]))
            name, status = row["name"], row["status"]
            if not isinstance(name, str) or not isinstance(status, str):
                raise ValueError("Unexpected adapter name or status")
            carries_internet = row.get("has_default_route")
            if carries_internet is not None and not isinstance(carries_internet, bool):
                raise ValueError("Unexpected adapter route flag")
            adapters.append(LanAdapter(adapter_id, name, status, _has_backup(adapter_id), carries_internet))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        raise RuntimeError("Windows could not list wired Ethernet adapters.") from error
    return tuple(sorted(adapters, key=lambda adapter: (adapter.status != "Up", adapter.name.casefold())))


def run_lan(
    action: str, adapter_id: str, log: Callable[[str], None], *,
    target_ip: str = "192.168.77.1", prefix: int = 24, retry_restore: bool = True,
    refuse_internet_adapter: bool = False,
) -> LanStatus:
    """Request a LAN operation for one wired adapter.

    target_ip/prefix are the profile address and subnet to apply; they default to
    the historical 192.168.77.1/24 and are ignored by the renew and cleanup actions.
    refuse_internet_adapter (dual-network mode) makes Apply refuse an adapter that
    has a default gateway, since there that adapter carries the PC's internet.
    """
    if action not in {"apply", "restore", "renew", "cleanup"}:
        raise ValueError(f"Unsupported LAN action: {action}")
    adapter_id = str(UUID(adapter_id))
    if os.name != "nt":
        log("LAN settings are available on Windows.")
        return "failed"

    if action == "apply":
        log("Applying the CIVSWITCH LAN settings…")
    elif action == "restore":
        log("Restoring the adapter's previous IPv4 settings…")
    elif action == "cleanup":
        log("Cleaning up conflicting IPv4 addresses on the Ethernet adapter…")
    else:
        log("Renewing Ethernet IPv4…")
    try:
        arguments = ["-Action", action, "-AdapterId", adapter_id,
                     "-TargetIp", target_ip, "-TargetPrefix", str(prefix)]
        if action == "apply" and refuse_internet_adapter:
            arguments.append("-RefuseInternetAdapter")
        result = run_helper(__file__, *arguments)
    except OSError as error:
        log(f"Could not start the LAN helper: {error}")
        return "failed"

    detail = result.stderr.strip()

    def report(outcome: str) -> None:
        # The outcome before the helper's detail: the LAN dialog's headline is the first line after a progress line.
        log(outcome)
        if detail:
            log(detail)

    if result.returncode == 0:
        if action == "apply":
            report(f"Applied CIVSWITCH LAN settings. The adapter uses {target_ip}/{prefix}.")
        elif action == "restore":
            report("Restored the adapter's previous IPv4 settings.")
        elif action == "cleanup":
            report("IPv4 cleanup complete. Extra addresses removed and DHCP renewed.")
        else:
            report("IPv4 renewal check finished. Checking for the router's address and gateway.")
        return "ready"

    if action in {"restore", "cleanup"} and result.returncode in NO_ROUTER_ADDRESS:
        if action == "restore":
            report("Restored the adapter's previous IPv4 settings. Windows has no router address yet; "
                   "connect the cable to your router.")
        else:
            report("IPv4 cleanup complete. Extra addresses removed.")
        return "ready"

    # Auto-fix: if restore fails with IPv4 conflicts, clean up and retry once.
    # A second failure is reported, so a problem cleanup cannot fix does not loop.
    if action == "restore" and result.returncode == 36 and retry_restore:
        report("Detected conflicting IPv4 addresses. Auto-fixing and retrying restore…")
        if run_lan("cleanup", adapter_id, log, target_ip=target_ip, prefix=prefix) == "ready":
            log("IPv4 fixed. Retrying restore…")
            return run_lan("restore", adapter_id, log, target_ip=target_ip, prefix=prefix,
                           retry_restore=False)
        return "failed"

    pending = PENDING.get((action, result.returncode))
    report(pending or ERRORS.get(result.returncode, f"LAN helper failed (exit {result.returncode})."))
    return "pending" if pending else "failed"
