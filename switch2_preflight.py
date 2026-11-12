"""Windows network checks and adapter-scoped DHCP renewal."""

import ipaddress
import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from uuid import UUID

from switch2_helper import powershell_exe
from switch2_netapi import best_route, interface_alias_for_guid, ipv4_addresses


ADAPTERS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$adapters = foreach ($adapter in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
    $properties = $adapter.GetIPProperties()
    $ipv6Index = $null
    try { $ipv6Index = $properties.GetIPv6Properties().Index } catch {}
    $addresses = foreach ($entry in $properties.UnicastAddresses) {
        [pscustomobject]@{
            ip = $entry.Address.ToString()
            prefix = $entry.PrefixLength
            state = [string]$entry.DuplicateAddressDetectionState
        }
    }
    $configured = @()
    $ipv4DhcpEnabled = $null
    if ([string]$adapter.NetworkInterfaceType -match 'Ethernet') {
        try { $ipv4DhcpEnabled = $properties.GetIPv4Properties().IsDhcpEnabled } catch {}
        $key = 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\' + $adapter.Id
        $settings = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue
        if ($null -ne $settings -and $settings.EnableDHCP -eq 0) {
            $configured = @($settings.IPAddress | Where-Object { $_ -and $_ -ne '0.0.0.0' })
        }
    }
    [pscustomobject]@{
        id = $adapter.Id
        name = $adapter.Name
        type = [string]$adapter.NetworkInterfaceType
        status = [string]$adapter.OperationalStatus
        ipv4_dhcp_enabled = $ipv4DhcpEnabled
        ipv6_index = $ipv6Index
        addresses = @($addresses | Where-Object { $null -ne $_ })
        ipv4_gateways = @($properties.GatewayAddresses | Where-Object {
            $null -ne $_.Address -and $_.Address.AddressFamily -eq 'InterNetwork'
        } | ForEach-Object { $_.Address.ToString() })
        ipv4_dns = @($properties.DnsAddresses | Where-Object {
            $_.AddressFamily -eq 'InterNetwork'
        } | ForEach-Object { $_.ToString() })
        configured = $configured
    }
}
ConvertTo-Json -InputObject @($adapters) -Depth 4 -Compress
"""


# Windows keeps its persistent firewall store (what Get-NetFirewallRule -PolicyStore
# PersistentStore reads) in this key, one string value per rule, named by the rule's name.
FIREWALL_RULES_KEY = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"
GUI_RULE_NAMES = ("Switch2OfflineDnsGui-53Udp", "Switch2OfflineDnsGui-80Tcp")


def _firewall_rule(name, text, alias_for_guid=None):
    """One stored rule ("v2.33|Action=Allow|Active=TRUE|Dir=In|Protocol=17|LPort=53|...") as the
    row _firewall() checks, worded as Get-NetFirewallRule shows it: a scope the rule does
    not restrict reads "Any", and an interface GUID becomes the adapter's name (or stays a
    bare GUID when no adapter has it any more).
    """
    fields = {}
    for token in text.split("|")[1:]:
        key, separator, value = token.partition("=")
        if separator:
            fields.setdefault(key, []).append(value)

    def first(key, default=""):
        return fields.get(key, [default])[0]

    interfaces = [(alias_for_guid(guid) if alias_for_guid else None) or _bare_guid(guid)
                  for guid in fields.get("IF", ())]
    return {
        "name": name,
        "group": first("EmbedCtxt", None),
        "enabled": {"TRUE": "True", "FALSE": "False"}.get(first("Active").upper(), first("Active")),
        "direction": {"In": "Inbound", "Out": "Outbound"}.get(first("Dir"), first("Dir")),
        "action": first("Action"),
        "protocol": first("Protocol", "Any"),
        "port": " ".join(fields.get("LPort", ["Any"])),
        "local": fields.get("LA4", []) + fields.get("LA6", []) or ["Any"],
        "remote": fields.get("RA4", []) + fields.get("RA6", []) or ["Any"],
        "interface": interfaces or ["Any"],
    }


def _bare_guid(text):
    try:
        return str(UUID(text))
    except ValueError:
        return text


def read_firewall_rules(names=GUI_RULE_NAMES, alias_for_guid=interface_alias_for_guid):
    """The app's rules from the persistent firewall store, read from the registry directly.

    A rule that is not there is simply absent from the result; a store that cannot be
    read raises OSError, so a failed read never passes for "no rules".
    """
    import winreg

    rows = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, FIREWALL_RULES_KEY, 0, winreg.KEY_READ) as key:
        for name in names:
            try:
                text, kind = winreg.QueryValueEx(key, name)
            except FileNotFoundError:
                continue
            if kind != winreg.REG_SZ or not isinstance(text, str):
                raise ValueError(f"Unexpected firewall rule data for {name}")
            rows.append(_firewall_rule(name, text, alias_for_guid))
    return rows


# Everything that could carry traffic between the offline network and the internet:
# the global router flag, per-interface forwarding, Internet Connection Sharing and
# a Windows network bridge (the MAC Bridge miniport, and adapters bound to it).
# The CIM classes are read directly: Get-NetIPInterface and Get-NetAdapter wrap these same
# classes, but loading their modules took most of a second on every check.
ISOLATION_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ns = 'root/StandardCimv2'
$router = Get-ItemProperty -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters' -Name IPEnableRouter -ErrorAction SilentlyContinue
$forwarding = foreach ($interface in Get-CimInstance -Namespace $ns -ClassName MSFT_NetIPInterface) {
    if ($interface.ConnectionState -ne 1) { continue }
    [pscustomobject]@{
        name = $interface.InterfaceAlias
        family = $(if ($interface.AddressFamily -eq 2) { 'IPv4' } elseif ($interface.AddressFamily -eq 23) { 'IPv6' } else { [string]$interface.AddressFamily })
        forwarding = ($interface.Forwarding -eq 1)
    }
}
$shared = @()
$sharingReadable = $true
try {
    $manager = New-Object -ComObject HNetCfg.HNetShare
    foreach ($connection in $manager.EnumEveryConnection) {
        $config = $manager.INetSharingConfigurationForINetConnection($connection)
        if ($config.SharingEnabled) { $shared += $manager.NetConnectionProps($connection).Name }
    }
}
catch { $sharingReadable = $false }
$bridged = @()
$bridgeReadable = $true
try {
    # Get-NetAdapter shows "Disabled" for operational status Down with admin status Down.
    $bridged += @(Get-CimInstance -Namespace $ns -ClassName MSFT_NetAdapter | Where-Object {
        $_.InterfaceDescription -like '*MAC Bridge Miniport*' -and
        -not ($_.InterfaceOperationalStatus -eq 2 -and $_.InterfaceAdminStatus -eq 2)
    } | ForEach-Object { $_.Name })
    $bridged += @(Get-CimInstance -Namespace $ns -ClassName MSFT_NetAdapterBindingSettingData -Filter "ComponentID = 'ms_bridge'" |
        Where-Object { $_.Enabled } | ForEach-Object { $_.Name })
}
catch { $bridgeReadable = $false }
ConvertTo-Json -InputObject @([pscustomobject]@{
    ip_enable_router = [int]($null -ne $router -and $router.IPEnableRouter -eq 1)
    forwarding = @($forwarding | Where-Object { $null -ne $_ })
    shared = @($shared)
    sharing_readable = $sharingReadable
    bridged = @($bridged | Select-Object -Unique)
    bridge_readable = $bridgeReadable
}) -Depth 4 -Compress
"""


def _windows_command(arguments, *, timeout):
    result = subprocess.run(
        [str(argument) for argument in arguments],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=timeout,
        check=True,
    )
    return result.stdout


def _read_json(script, *, single=False, timeout=6):
    """Run a PowerShell snippet that prints JSON and return a list of objects, or one object."""
    output = _windows_command(
        [powershell_exe(), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); " + script],
        timeout=timeout,
    )
    result = json.loads(output)
    if single:
        if isinstance(result, list) and len(result) == 1:
            result = result[0]
        if not isinstance(result, dict):
            raise ValueError("Unexpected PowerShell output")
        return result
    if not isinstance(result, list) or any(not isinstance(row, dict) for row in result):
        raise ValueError("Unexpected PowerShell output")
    return result


def _ethernet(adapters, host, prefix=24):
    matching = [
        (adapter, address)
        for adapter in adapters
        for address in adapter["addresses"]
        if address["ip"] == host
    ]
    if not matching:
        saved = [adapter for adapter in adapters if host in adapter.get("configured", ())]
        if len(saved) == 1:
            name = saved[0]["name"]
            if saved[0]["status"] != "Up":
                return "warn", f"{host} is saved on {name}. Check the cable and that the dock or router is on."
            return "warn", f"{host} is saved on {name}. Waiting for Windows to activate it."
        if len(saved) > 1:
            return "fail", f"{host} is saved on multiple adapters. Use it on the wired adapter only."
        available = [adapter["name"] for adapter in adapters if "ethernet" in adapter["type"].lower()]
        if len(available) == 1:
            return "fail", f"Assign {host}/{prefix} to {available[0]}."
        hint = f" Available: {', '.join(available[:3])}." if available else ""
        return "fail", f"Assign {host}/{prefix} to the wired adapter.{hint}"
    if len(matching) > 1:
        return "fail", f"{host} is assigned to multiple adapters. Use it on the wired adapter only."
    adapter, address = matching[0]
    name = adapter["name"]
    if "ethernet" not in adapter["type"].lower():
        return "fail", f"{host} is on {name} ({adapter['type']}). Use the wired Ethernet adapter."
    if address["prefix"] != prefix:
        mask = ipaddress.IPv4Network(f"0.0.0.0/{prefix}").netmask
        return "fail", f"{name} has {host}/{address['prefix']}. Use subnet mask {mask} (/{prefix})."
    if adapter["status"] != "Up":
        return "fail", f"{name} has {host}/{prefix} but is {adapter['status'].lower()}. Check the cable and that the dock or router is on."
    state = address.get("state")
    if state == "Tentative":
        return "warn", f"Windows is checking {host}/{prefix} on {name}. Refresh in a few seconds."
    if state == "Duplicate":
        return "fail", f"Windows detected an address conflict for {host} on {name}."
    if state in ("Invalid", "Deprecated"):
        return "fail", f"Windows reports {host} on {name} as {state.lower()}."
    if state != "Preferred":
        return "unknown", f"Windows did not confirm that {host}/{prefix} is usable on {name}."
    return "pass", f"{name} is up with {host}/{prefix}."


def _read_route_interfaces(system32, family):
    output = _windows_command([system32 / "route.exe", "print", f"-{family}"], timeout=3)
    lines = output.splitlines()
    separators = [i for i, line in enumerate(lines) if line.strip().startswith("====")]
    if len(separators) < 4:
        raise ValueError("Unexpected route table format")
    # The separator layout is independent of the language of the column headings.
    active_rows = lines[separators[2] + 1:separators[3]]
    interfaces = set()
    for line in active_rows:
        fields = line.split()
        if family == 4 and fields[:2] == ["0.0.0.0", "0.0.0.0"]:
            interfaces.add(str(ipaddress.IPv4Address(fields[-2])))
        if family == 6 and len(fields) >= 3 and fields[2] == "::/0":
            interfaces.add(int(fields[0]))
    return interfaces


def _match_other_adapters_with_default_route(adapters, route_interfaces_by_family, host):
    """Pure matching logic (no I/O), kept separate so it can be tested directly."""
    host_adapter_id = next(
        (adapter.get("id") for adapter in adapters
         for address in adapter["addresses"] if address["ip"] == host),
        None,
    )
    ipv4_owners = {
        address["ip"]: adapter for adapter in adapters for address in adapter["addresses"]
    }
    ipv6_owners = {adapter["ipv6_index"]: adapter for adapter in adapters}
    found = {}
    for family, owners in ((4, ipv4_owners), (6, ipv6_owners)):
        for interface in route_interfaces_by_family.get(family, ()):
            adapter = owners.get(interface)
            if adapter is None or not adapter.get("id") or adapter["id"] == host_adapter_id:
                continue
            found[adapter["id"]] = (adapter["id"], adapter["name"], adapter.get("status", "Unknown"))
    return tuple(sorted(found.values(), key=lambda row: row[1].casefold()))


def list_other_adapters_with_default_route(host):
    """Read-only: adapters other than the one holding `host` that currently have
    an active default route (IPv4 or IPv6). Never changes anything; used only to
    offer a per-adapter Disable button for networks the README says to disconnect.
    """
    if os.name != "nt":
        return ()
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    try:
        adapters = _read_json(ADAPTERS_SCRIPT)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return ()
    route_interfaces_by_family = {}
    for family in (4, 6):
        try:
            route_interfaces_by_family[family] = _read_route_interfaces(system32, family)
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            route_interfaces_by_family[family] = ()
    return _match_other_adapters_with_default_route(adapters, route_interfaces_by_family, host)


def _routes(system32, adapters, host=None, dual_network=False):
    ipv4_names = {
        address["ip"]: adapter["name"]
        for adapter in adapters
        for address in adapter["addresses"]
    }
    ipv6_names = {adapter["ipv6_index"]: adapter["name"] for adapter in adapters}
    found = set()
    unreadable = []
    for family, names in ((4, ipv4_names), (6, ipv6_names)):
        try:
            interfaces = _read_route_interfaces(system32, family)
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            unreadable.append(f"IPv{family}")
            continue
        found.update(f"IPv{family} on {names.get(interface, interface)}" for interface in interfaces)
    if dual_network:
        return _dual_network_routes(found, _adapter_name_for(adapters, host), unreadable)
    return _direct_cable_routes(found, _adapter_name_for(adapters, host), unreadable)


def _adapter_name_for(adapters, host):
    return next((adapter["name"] for adapter in adapters
                 for address in adapter["addresses"] if address["ip"] == host), None)


def _families(entries):
    return " and ".join(sorted({entry.partition(" on ")[0] for entry in entries}))


def _ipv6_note(entries):
    # Apply sets IPv4 only, so a router's IPv6 advertisement survives it and "clear the
    # gateway" advice cannot help; say why instead. Kept short: the setup panel is narrow.
    if any(entry.startswith("IPv6 ") for entry in entries):
        return " that Apply can't remove"
    return ""


def _direct_cable_routes(found, switch_adapter, unreadable):
    """Direct-cable mode: no adapter should have a default route, least of all the Switch's own."""
    suffix = f" Unable to read {' and '.join(unreadable)}." if unreadable else ""
    on_switch = sorted(entry for entry in found if switch_adapter and entry.endswith(f" on {switch_adapter}"))
    others = sorted(found - set(on_switch))
    if on_switch:
        also = f" Also: {', '.join(others[:3])}." if others else ""
        return "warn", (f"A router on the Switch's cable gives {switch_adapter} an {_families(on_switch)} "
                        f"internet route{_ipv6_note(on_switch)}. Connect the dock straight to this PC, "
                        f"or unplug that router's internet.{also}{suffix}")
    if others:
        detail = ", ".join(others[:3])
        if len(others) > 3:
            detail += f" and {len(others) - 3} more"
        return "warn", f"{detail}. Disconnect other networks and clear the wired gateway.{suffix}"
    if unreadable:
        return "unknown", f"Unable to read {' and '.join(unreadable)} default routes."
    return "pass", "No active IPv4 or IPv6 default routes found."


def _dual_network_routes(found, offline_name, unreadable):
    """Dual-network mode: the internet route belongs on another adapter, never on the offline one."""
    suffix = f" Unable to read {' and '.join(unreadable)}." if unreadable else ""
    on_offline = sorted(entry for entry in found if offline_name and entry.endswith(f" on {offline_name}"))
    if on_offline:
        return "fail", (f"The offline adapter {offline_name} has a default route ({_families(on_offline)})"
                        f"{_ipv6_note(on_offline)}, so its access point may reach the internet. Use one "
                        f"with nothing in its internet port.{suffix}")
    if unreadable:
        # An unread family could hold a route on the offline adapter, so an allowed
        # route in the other family is not enough to pass.
        return "unknown", (f"Unable to read {' and '.join(unreadable)} default routes, so the offline "
                           "adapter cannot be confirmed route-free.")
    if found:
        carriers = sorted({entry.partition(" on ")[2] for entry in found})
        return "pass", f"Internet stays on {', '.join(carriers[:3])}; the offline adapter has no default route."
    return "pass", "No default routes found; the offline adapter cannot reach the internet."


def _target_route(data, host, prefix, target):
    """Pure check that Windows reaches `target` directly from `host` on the offline adapter.

    Returns (state, detail, interface_index); the index is set only on a pass, for
    binding the connection to that interface. A private target or a matching subnet
    alone is not enough: an overlapping subnet or a more specific route (a VPN, say)
    elsewhere can make Windows pick another adapter.
    """
    target_address = ipaddress.IPv4Address(target)
    addresses = data.get("addresses") or ()
    owners = [row for row in addresses if row.get("ip") == host]
    if len(owners) != 1:
        return "fail", f"{host} is not on exactly one adapter, so the route to {target} cannot be confirmed.", None
    offline = owners[0]
    offline_network = ipaddress.IPv4Network(f"{host}/{prefix}", strict=False)
    overlapping = set()
    for row in addresses:
        if row.get("index") == offline["index"] or not row.get("ip"):
            continue
        network = ipaddress.IPv4Network(f"{row['ip']}/{row['prefix']}", strict=False)
        if target_address in network or network.overlaps(offline_network):
            overlapping.add(row.get("alias") or str(row.get("index")))
    if overlapping:
        names = ", ".join(sorted(overlapping)[:3])
        return "fail", (f"{names} also has an address in the Switch's subnet, so Windows could send to "
                        f"{target} through it. Disconnect it or change the LAN profile."), None
    if data.get("index") is None or data.get("source_ip") is None:
        return "unknown", f"Windows did not report a route to {target}.", None
    if data["index"] != offline["index"] or data["source_ip"] != host:
        via = data.get("alias") or f"interface {data['index']}"
        return "fail", (f"Windows would reach {target} through {via} from {data['source_ip']}, not from "
                        f"{host} on {offline.get('alias')}. Check for a VPN or another adapter's route."), None
    if data.get("next_hop") not in ("0.0.0.0", None, ""):
        return "fail", f"Windows would send traffic for {target} through the gateway {data['next_hop']}.", None
    return "pass", f"{target} is reached directly from {host} on {offline.get('alias')}.", offline["index"]


def check_target_route(host, prefix, target):
    """Read-only: confirm the route to the console immediately before connecting to it."""
    if os.name != "nt":
        return "unknown", "Route checks are available on Windows.", None
    try:
        target = str(ipaddress.IPv4Address(target))
        # Windows' own choice of route and source address for the console, plus every
        # IPv4 address on the PC so an overlapping subnet elsewhere can be spotted.
        data = {**best_route(target), "addresses": ipv4_addresses()}
        return _target_route(data, host, prefix, target)
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown", f"Unable to read the Windows route to {target}.", None


def _isolation(data, offline_name=None):
    """Pure check of the isolation read: forwarding, the router flag and connection sharing."""
    problems = []
    if data.get("ip_enable_router"):
        problems.append("IP routing is enabled on this PC (IPEnableRouter)")
    forwarding = sorted({f"{row['name']} ({row['family']})" for row in data.get("forwarding", ())
                         if row.get("forwarding")})
    if forwarding:
        problems.append(f"forwarding is enabled on {', '.join(forwarding[:3])}")
    shared = sorted(set(data.get("shared", ())))
    if shared:
        problems.append(f"Internet Connection Sharing is on for {', '.join(shared[:3])}")
    bridged = sorted(set(data.get("bridged", ())))
    if bridged:
        problems.append(f"a Windows network bridge includes {', '.join(bridged[:3])}")
    if problems:
        text = "; ".join(problems)
        return "fail", f"{text[0].upper()}{text[1:]}. Turn it off before using the Switch 2 offline."
    unread = [name for name, key in (("Internet Connection Sharing", "sharing_readable"),
                                     ("network bridging", "bridge_readable")) if not data.get(key, True)]
    if unread:
        return "warn", f"Forwarding is off, but Windows did not report {' or '.join(unread)}."
    return "pass", "Forwarding, Internet Connection Sharing and bridging are off; nothing links the two networks."


def check_isolation(host=None):
    """Read-only isolation check for the running-server watchdog; (state, detail) like a setup row."""
    if os.name != "nt":
        return "unknown", "Available on Windows."
    try:
        data = _read_json(ISOLATION_SCRIPT, single=True, timeout=8)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return "unknown", "Unable to read the forwarding and sharing settings."
    return _isolation(data, host)



def _firewall(rules, host, switch_ip, interface_alias=None, dns_port=53, http_port=80):
    """interface_alias (dual-network mode) requires each rule to be tied to that adapter.

    The rules must open the listener ports in use; the names stay fixed whatever the ports.
    """
    by_name = {rule["name"]: rule for rule in rules}
    expected = (
        ("Switch2OfflineDnsGui-53Udp", str(dns_port), ("UDP", "17")),
        ("Switch2OfflineDnsGui-80Tcp", str(http_port), ("TCP", "6")),
    )
    missing = []
    changed = []
    present_names = set()
    for name, port, protocols in expected:
        rule = by_name.get(name)
        if rule is None:
            missing.append(f"{protocols[0]} {port}")
            continue
        present_names.add(name)
        if (
            rule["group"] != "Switch2 Offline DNS GUI"
            or rule["enabled"] != "True"
            or rule["direction"] != "Inbound"
            or rule["action"] != "Allow"
            or rule["protocol"] not in protocols
            or rule["port"] != port
            or not _single_host(rule["local"], host)
            or not _single_host(rule["remote"], switch_ip)
            or (interface_alias is not None and list(rule.get("interface", ())) != [interface_alias])
        ):
            changed.append(f"{protocols[0]} {port}")
    details = []
    if missing:
        details.append(f"Missing: {', '.join(missing)}.")
    if changed:
        details.append(f"Disabled or scope changed: {', '.join(changed)}.")
    # present_names is a clean structural signal (which rule names exist at all)
    # for callers that just need to know "are any GUI rules present right now",
    # such as the cleanup-confirmation banner - no string parsing required.
    if details:
        return "warn", " ".join(details), frozenset(present_names)
    where = f" on {interface_alias} only" if interface_alias else ""
    return ("pass", f"Both GUI rules are installed and scoped to {switch_ip} → {host}{where}.",
            frozenset(present_names))


def _single_host(addresses, host):
    return len(addresses) == 1 and addresses[0] in (host, f"{host}/32", f"{host}/255.255.255.255")


@dataclass(frozen=True)
class LanIPv4Status:
    adapter_id: str
    adapter_name: str
    ip: str | None
    gateway: str | None
    ready: bool
    dhcp_enabled: bool | None = None
    link_up: bool = False
    # IPv4 DNS servers Windows lists for the adapter: configuration only, never a lookup test.
    dns_servers: tuple[str, ...] = ()


def _usable_ipv4(value):
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv4Address) and not (
        address.is_unspecified or address.is_loopback or address.is_multicast or address.is_reserved
    ):
        return address
    return None


def _select_lan_ipv4(adapters, adapter_id=None, profile_ip="192.168.77.1"):
    selected_id = str(UUID(adapter_id)) if adapter_id is not None else None
    choices = []
    for adapter in adapters:
        if "ethernet" not in adapter["type"].lower() or not adapter.get("id"):
            continue
        try:
            current_id = str(UUID(adapter["id"]))
        except ValueError:
            continue
        if selected_id is not None and selected_id != current_id:
            continue

        up = adapter["status"] == "Up"
        preferred = [
            address for row in adapter["addresses"]
            if up and row["state"] == "Preferred" and (address := _usable_ipv4(row["ip"])) is not None
        ]
        routed_ip = next((address for address in preferred if not address.is_link_local), None)
        profile = next((address for address in preferred if str(address) == profile_ip), None)
        current_ip = profile or routed_ip or next(iter(preferred), None)
        gateway = next((
            address for value in adapter.get("ipv4_gateways", ())
            if up and (address := _usable_ipv4(value)) is not None and not address.is_link_local
        ), None)
        choices.append(LanIPv4Status(
            current_id, adapter["name"], str(current_ip) if current_ip is not None else None,
            str(gateway) if gateway is not None else None,
            routed_ip is not None and gateway is not None,
            dhcp_enabled=adapter.get("ipv4_dhcp_enabled"),
            link_up=up,
            dns_servers=tuple(str(value) for value in adapter.get("ipv4_dns", ()) if up),
        ))

    if selected_id is not None:
        return choices[0] if len(choices) == 1 else None
    active = [status for status in choices if status.link_up]
    profiles = [status for status in active if status.ip == profile_ip]
    if profiles:
        return profiles[0] if len(profiles) == 1 else None
    routed = [status for status in active if status.ready]
    if routed:
        return routed[0] if len(routed) == 1 else None
    if len(active) == 1:
        return active[0]
    return choices[0] if len(choices) == 1 else None


def read_lan_ipv4(adapter_id: str | None = None, profile_ip: str = "192.168.77.1") -> LanIPv4Status | None:
    """Read current wired IPv4 status without changing the adapter or requesting elevation."""
    if os.name != "nt":
        return None
    try:
        return _select_lan_ipv4(_read_json(ADAPTERS_SCRIPT), adapter_id, profile_ip)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        raise RuntimeError("Windows could not read current wired IPv4 settings.") from error


def check_ethernet(host, prefix=24):
    """Read the Windows address state immediately before binding the server."""
    if os.name != "nt":
        return "unknown", "Ethernet status is available on Windows."
    try:
        return _ethernet(_read_json(ADAPTERS_SCRIPT), host, prefix)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return "unknown", "Unable to read Windows adapter details."


def run_preflight(
    host: str, switch_ip: str, *, adapter_id: str | None = None,
    prefix: int = 24,
    on_ipv4: Callable[[LanIPv4Status | None], None] | None = None,
    on_firewall: Callable[[frozenset], None] | None = None,
    dual_network: bool = False,
    firewall_interface: str | None = None,
    dns_port: int = 53,
    http_port: int = 80,
) -> tuple[tuple[str, str, str], ...]:
    """Return (name, status, detail) rows without elevating or changing settings.

    If given, on_firewall is called once with the set of GUI firewall rule
    names currently present (empty when neither exists) - a clean side-channel
    for callers that just want to know whether any GUI rule is still installed,
    mirroring on_ipv4's existing role for the LAN profile.
    """
    names = ("Ethernet", "Default routes", "Isolation", "Firewall")
    if os.name != "nt":
        if on_ipv4 is not None:
            on_ipv4(None)
        if on_firewall is not None:
            on_firewall(frozenset())
        return tuple((name, "unknown", "Available on Windows.") for name in names)

    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    read_errors = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)
    firewall = "unknown", "Windows did not provide the app's firewall rule status.", None
    try:
        firewall = _firewall(read_firewall_rules(), host, switch_ip, firewall_interface, dns_port, http_port)
    except read_errors:
        pass

    isolation = "unknown", "Windows did not report the forwarding and sharing settings."

    def read_isolation():
        nonlocal isolation
        try:
            isolation = _isolation(_read_json(ISOLATION_SCRIPT, single=True, timeout=8), host)
        except read_errors:
            pass

    # The isolation read is independent of the adapter and route checks.
    isolation_worker = Thread(target=read_isolation, daemon=True)
    isolation_worker.start()
    try:
        adapters = _read_json(ADAPTERS_SCRIPT)
        ethernet = _ethernet(adapters, host, prefix)
        # Validate the two data fields used when looking up route interfaces.
        for adapter in adapters:
            adapter["name"], adapter["ipv6_index"]
    except read_errors:
        adapters = []
        ethernet = "unknown", "Unable to read Windows adapter details."

    if on_ipv4 is not None:
        try:
            status = _select_lan_ipv4(adapters, adapter_id, host)
        except read_errors:
            status = None
        on_ipv4(status)

    routes = _routes(system32, adapters, host, dual_network)
    isolation_worker.join()
    if on_firewall is not None:
        # None (the read failed or never ran) is reported as "unknown": not present
        # but not confirmed absent either, so callers shouldn't treat it as clear.
        on_firewall(firewall[2] if len(firewall) > 2 and firewall[2] is not None else None)

    return tuple((name, *check[:2]) for name, check in zip(names, (ethernet, routes, isolation, firewall)))
