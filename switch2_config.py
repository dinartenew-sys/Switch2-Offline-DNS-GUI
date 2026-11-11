"""The custom LAN profile: the PC IP, the Switch 2 IP and the subnet prefix.

The app sets only the PC adapter's IPv4. The Switch 2's address is entered on the
console; the app just needs to know it, to scope the firewall, probe the console
and accept its traffic. The profile is stored in the same ~/.switch2_prefs.json
file the theme uses; reads fall back to the default when it is missing or invalid.
"""

import ipaddress
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

PREFS_FILE = Path.home() / ".switch2_prefs.json"
APP_FOLDER_NAME = "Switch2OfflineDnsGui"


def app_data_dir() -> Path:
    """The per-user folder for logs, history and the payload library (not created here)."""
    return Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / APP_FOLDER_NAME

DEFAULT_PC_IP = "192.168.77.1"
DEFAULT_SWITCH_IP = "192.168.77.2"
DEFAULT_PREFIX = 24

# A direct PC-to-Switch link never needs a prefix outside this range; /30 is the
# smallest subnet that still fits two hosts plus a network and broadcast address.
MIN_PREFIX = 16
MAX_PREFIX = 30


@dataclass(frozen=True)
class LanProfile:
    pc_ip: str
    switch_ip: str
    prefix: int

    @property
    def mask(self) -> str:
        return str(ipaddress.IPv4Network(f"0.0.0.0/{self.prefix}").netmask)


DEFAULT_PROFILE = LanProfile(DEFAULT_PC_IP, DEFAULT_SWITCH_IP, DEFAULT_PREFIX)


def _usable_private(value):
    """Parse a private, assignable IPv4 host address or raise ValueError."""
    try:
        address = ipaddress.IPv4Address(str(value).strip())
    except (ipaddress.AddressValueError, ValueError):
        raise ValueError("Enter valid IPv4 addresses for the PC and the Switch.")
    if (address.is_loopback or address.is_link_local or address.is_multicast
            or address.is_reserved or address.is_unspecified or not address.is_private):
        raise ValueError("Use private IPv4 addresses, for example 192.168.x.x or 10.x.x.x.")
    return address


def validate_profile(pc_ip, switch_ip, prefix) -> LanProfile:
    """Return a LanProfile, or raise ValueError with a message fit for the dialog."""
    try:
        prefix = int(str(prefix).strip())
    except (TypeError, ValueError):
        raise ValueError("The subnet prefix length must be a whole number.")
    if not MIN_PREFIX <= prefix <= MAX_PREFIX:
        raise ValueError(f"The subnet prefix length must be between /{MIN_PREFIX} and /{MAX_PREFIX}.")
    pc = _usable_private(pc_ip)
    switch = _usable_private(switch_ip)
    if pc == switch:
        raise ValueError("The PC and Switch addresses must be different.")
    network = ipaddress.ip_network(f"{pc}/{prefix}", strict=False)
    if switch not in network:
        raise ValueError(f"The Switch IP must be in the PC's subnet ({network}).")
    for role, address in (("PC", pc), ("Switch", switch)):
        if address == network.network_address:
            raise ValueError(f"The {role} IP cannot be the network address ({network.network_address}).")
        if address == network.broadcast_address:
            raise ValueError(f"The {role} IP cannot be the broadcast address ({network.broadcast_address}).")
    return LanProfile(str(pc), str(switch), prefix)


def load_profile() -> LanProfile:
    """Return the saved profile, or the default when the file is missing or invalid."""
    try:
        data = json.loads(PREFS_FILE.read_text(encoding="utf-8"))
        saved = data["lan_profile"]
        return validate_profile(saved["pc_ip"], saved["switch_ip"], saved["prefix"])
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return DEFAULT_PROFILE


def load_setting(name: str, default: bool) -> bool:
    """A saved on/off preference, or `default` when it is missing or unreadable."""
    try:
        value = json.loads(PREFS_FILE.read_text(encoding="utf-8"))["settings"][name]
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return default
    return value if isinstance(value, bool) else default


def save_setting(name: str, value: bool) -> bool:
    """Persist one on/off preference, keeping every other key."""
    data = _read_prefs()
    settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    settings[name] = bool(value)
    data["settings"] = settings
    return _write_prefs(data)


# Console details the user types in. The app cannot read them from the console, so
# they are shown everywhere as declared, never as verified.
CONSOLE_FIELDS = ("firmware", "loader")
MAX_CONSOLE_TEXT = 64


def validate_console_text(value) -> str:
    """Plain, short text for a declared console detail; ValueError otherwise."""
    text = " ".join(str(value).split())
    if len(text) > MAX_CONSOLE_TEXT:
        raise ValueError(f"Keep console details under {MAX_CONSOLE_TEXT} characters.")
    if any(not character.isprintable() for character in text):
        raise ValueError("Console details can only contain ordinary text.")
    return text


def load_console_details() -> dict:
    """The declared console details, each "" when not entered or unreadable."""
    try:
        saved = json.loads(PREFS_FILE.read_text(encoding="utf-8"))["console"]
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        saved = {}
    details = {}
    for name in CONSOLE_FIELDS:
        try:
            details[name] = validate_console_text(saved.get(name, "")) if isinstance(saved, dict) else ""
        except ValueError:
            details[name] = ""
    return details


def save_console_details(**details) -> bool:
    data = _read_prefs()
    data["console"] = {name: validate_console_text(details.get(name, "")) for name in CONSOLE_FIELDS}
    return _write_prefs(data)


def _read_prefs() -> dict:
    try:
        if PREFS_FILE.exists():
            loaded = json.loads(PREFS_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return loaded
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _write_prefs(data: dict) -> bool:
    try:
        PREFS_FILE.write_text(json.dumps(data), encoding="utf-8")
        return True
    except OSError:
        return False


def save_profile(profile: LanProfile) -> bool:
    """Persist the profile, keeping any other preference keys (such as the theme)."""
    data = _read_prefs()
    data["lan_profile"] = {
        "pc_ip": profile.pc_ip, "switch_ip": profile.switch_ip, "prefix": profile.prefix,
    }
    return _write_prefs(data)
