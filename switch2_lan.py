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

# NCF_PHYSICAL marks the network device drivers that bind physical hardware.
$physical = @{}
$canReadPhysical = $true
try {
    $adapterClass = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}'
    foreach ($key in Get-ChildItem -LiteralPath $adapterClass) {
        if ($key.PSChildName -notmatch '^\d{4}$') { continue }
        $driver = Get-ItemProperty -LiteralPath $key.PSPath
        if ($driver.NetCfgInstanceId -and ($driver.Characteristics -band 4)) {
            $physical[([guid]$driver.NetCfgInstanceId).ToString('D')] = $true
        }
    }
}
catch { $canReadPhysical = $false }

$wiredTypes = 'Ethernet', 'Ethernet3Megabit', 'FastEthernetT', 'FastEthernetFx', 'GigabitEthernet'
$adapters = foreach ($adapter in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
    if ([string]$adapter.NetworkInterfaceType -notin $wiredTypes) { continue }
    $id = [guid]::Empty
    if (-not [guid]::TryParse($adapter.Id, [ref]$id)) { continue }
    $adapterId = $id.ToString('D')
    if ($canReadPhysical -and -not $physical.ContainsKey($adapterId)) { continue }
    # A default gateway (IPv4 or IPv6) means this adapter carries the PC's internet connection.
    $gateways = @($adapter.GetIPProperties().GatewayAddresses | Where-Object {
        $null -ne $_.Address -and $_.Address.ToString() -ne '0.0.0.0'
    })
    [pscustomobject]@{
        id = $adapterId
        name = $adapter.Name
        status = [string]$adapter.OperationalStatus
        has_default_route = ($gateways.Count -gt 0)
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
    38: "Another adapter already has 192.168.77.1. Review the adapters before trying again.",
    39: "Windows changed the IPv4 settings, but the app could not remove the previous-settings backup.",
    42: "The selected adapter carries your internet connection (it has a default gateway). "
        "Choose the adapter connected to the dock or the offline access point.",
    50: "Windows could not prepare the restored Ethernet adapter for IPv4 renewal.",
    51: "Windows could not renew Ethernet IPv4.",
    52: "Windows timed out while renewing Ethernet IPv4.",
}

# The helper renews DHCP only after a restore or cleanup has itself completed, so for
# those two actions these codes mean the settings changed and only the router address is missing.
NO_ROUTER_ADDRESS = {50, 51, 52}

PENDING = {
    ("apply", 40): "CIVSWITCH LAN settings were saved. Waiting for Windows to activate 192.168.77.1/24.",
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
    action: str, adapter_id: str, log: Callable[[str], None], *, retry_restore: bool = True
) -> LanStatus:
    """Request a LAN operation for one wired adapter."""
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
        result = run_helper(__file__, "-Action", action, "-AdapterId", adapter_id)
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
            report("Applied CIVSWITCH LAN settings. The adapter uses 192.168.77.1/24.")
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
        if run_lan("cleanup", adapter_id, log) == "ready":
            log("IPv4 fixed. Retrying restore…")
            return run_lan("restore", adapter_id, log, retry_restore=False)
        return "failed"

    pending = PENDING.get((action, result.returncode))
    report(pending or ERRORS.get(result.returncode, f"LAN helper failed (exit {result.returncode})."))
    return "pending" if pending else "failed"
