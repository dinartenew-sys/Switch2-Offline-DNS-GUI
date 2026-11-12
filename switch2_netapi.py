"""Direct, read-only Windows networking reads through iphlpapi (ctypes).

Each call takes about a millisecond and starts no process, where the PowerShell
cmdlets that read the same tables took half a second. Nothing here changes a setting.
"""

import ctypes
import os
import socket
import uuid

AF_INET = 2
AF_INET6 = 23
IF_MAX_STRING_SIZE = 256


class SOCKADDR_IN(ctypes.Structure):
    _fields_ = [
        ("sin_family", ctypes.c_ushort),
        ("sin_port", ctypes.c_ushort),
        ("sin_addr", ctypes.c_ubyte * 4),
        ("sin_zero", ctypes.c_ubyte * 8),
    ]


class SOCKADDR_IN6(ctypes.Structure):
    _fields_ = [
        ("sin6_family", ctypes.c_ushort),
        ("sin6_port", ctypes.c_ushort),
        ("sin6_flowinfo", ctypes.c_uint32),
        ("sin6_addr", ctypes.c_ubyte * 16),
        ("sin6_scope_id", ctypes.c_uint32),
    ]


class SOCKADDR_INET(ctypes.Union):
    _fields_ = [("Ipv4", SOCKADDR_IN), ("Ipv6", SOCKADDR_IN6), ("si_family", ctypes.c_ushort)]

    def text(self):
        """The address as text, or None for an address family this app does not use."""
        if self.si_family == AF_INET:
            return socket.inet_ntop(socket.AF_INET, bytes(self.Ipv4.sin_addr))
        if self.si_family == AF_INET6:
            return socket.inet_ntop(socket.AF_INET6, bytes(self.Ipv6.sin6_addr))
        return None


class IP_ADDRESS_PREFIX(ctypes.Structure):
    _fields_ = [("Prefix", SOCKADDR_INET), ("PrefixLength", ctypes.c_ubyte)]


class MIB_IPFORWARD_ROW2(ctypes.Structure):
    # Field order and types follow MIB_IPFORWARD_ROW2 in netioapi.h (x64).
    _fields_ = [
        ("InterfaceLuid", ctypes.c_uint64),
        ("InterfaceIndex", ctypes.c_uint32),
        ("DestinationPrefix", IP_ADDRESS_PREFIX),
        ("NextHop", SOCKADDR_INET),
        ("SitePrefixLength", ctypes.c_ubyte),
        ("ValidLifetime", ctypes.c_uint32),
        ("PreferredLifetime", ctypes.c_uint32),
        ("Metric", ctypes.c_uint32),
        ("Protocol", ctypes.c_uint32),
        ("Loopback", ctypes.c_ubyte),
        ("AutoconfigureAddress", ctypes.c_ubyte),
        ("Publish", ctypes.c_ubyte),
        ("Immortal", ctypes.c_ubyte),
        ("Age", ctypes.c_uint32),
        ("Origin", ctypes.c_uint32),
    ]


class MIB_UNICASTIPADDRESS_ROW(ctypes.Structure):
    # Field order and types follow MIB_UNICASTIPADDRESS_ROW in netioapi.h (x64).
    _fields_ = [
        ("Address", SOCKADDR_INET),
        ("InterfaceLuid", ctypes.c_uint64),
        ("InterfaceIndex", ctypes.c_uint32),
        ("PrefixOrigin", ctypes.c_uint32),
        ("SuffixOrigin", ctypes.c_uint32),
        ("ValidLifetime", ctypes.c_uint32),
        ("PreferredLifetime", ctypes.c_uint32),
        ("OnLinkPrefixLength", ctypes.c_ubyte),
        ("SkipAsSource", ctypes.c_ubyte),
        ("DadState", ctypes.c_uint32),
        ("ScopeId", ctypes.c_uint32),
        ("CreationTimeStamp", ctypes.c_int64),
    ]


class MIB_UNICASTIPADDRESS_TABLE(ctypes.Structure):
    _fields_ = [("NumEntries", ctypes.c_uint32), ("Table", MIB_UNICASTIPADDRESS_ROW * 1)]


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


# The structure sizes the Windows SDK defines; a wrong field type would shift every later field.
EXPECTED_SIZES = {SOCKADDR_INET: 28, MIB_IPFORWARD_ROW2: 104, MIB_UNICASTIPADDRESS_ROW: 80}

_iphlpapi = None
if os.name == "nt":
    _iphlpapi = ctypes.WinDLL("iphlpapi")
    _iphlpapi.GetBestRoute2.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(SOCKADDR_INET), ctypes.c_uint32,
        ctypes.POINTER(MIB_IPFORWARD_ROW2), ctypes.POINTER(SOCKADDR_INET),
    ]
    _iphlpapi.GetBestRoute2.restype = ctypes.c_uint32
    _iphlpapi.GetUnicastIpAddressTable.argtypes = [
        ctypes.c_ushort, ctypes.POINTER(ctypes.POINTER(MIB_UNICASTIPADDRESS_TABLE)),
    ]
    _iphlpapi.GetUnicastIpAddressTable.restype = ctypes.c_uint32
    _iphlpapi.FreeMibTable.argtypes = [ctypes.c_void_p]
    _iphlpapi.FreeMibTable.restype = None
    _iphlpapi.ConvertInterfaceLuidToAlias.argtypes = [
        ctypes.POINTER(ctypes.c_uint64), ctypes.c_wchar_p, ctypes.c_size_t,
    ]
    _iphlpapi.ConvertInterfaceLuidToAlias.restype = ctypes.c_uint32
    _iphlpapi.ConvertInterfaceGuidToLuid.argtypes = [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_uint64)]
    _iphlpapi.ConvertInterfaceGuidToLuid.restype = ctypes.c_uint32


def _api():
    if _iphlpapi is None:
        raise OSError("Windows networking reads are available on Windows.")
    return _iphlpapi


def _ipv4_sockaddr(address):
    sockaddr = SOCKADDR_INET()
    sockaddr.Ipv4.sin_family = AF_INET
    sockaddr.Ipv4.sin_addr[:] = socket.inet_aton(address)
    return sockaddr


def interface_alias(luid):
    """The interface's friendly name ("Ethernet"), or None when Windows has none for it."""
    buffer = ctypes.create_unicode_buffer(IF_MAX_STRING_SIZE + 1)
    status = _api().ConvertInterfaceLuidToAlias(ctypes.byref(ctypes.c_uint64(luid)), buffer, len(buffer))
    return buffer.value if status == 0 else None


def interface_alias_for_guid(text):
    """The friendly name of the interface with this GUID ("{...}" or bare), or None."""
    try:
        guid = GUID.from_buffer_copy(uuid.UUID(text).bytes_le)
    except ValueError:
        return None
    luid = ctypes.c_uint64()
    if _api().ConvertInterfaceGuidToLuid(ctypes.byref(guid), ctypes.byref(luid)) != 0:
        return None
    return interface_alias(luid.value)


NO_ROUTE = {"source_ip": None, "index": None, "alias": None, "destination": None, "next_hop": None}


def best_route(destination):
    """Which interface and source address Windows would use for an IPv4 destination.

    The same answer as Find-NetRoute: source_ip, index, alias, destination (the
    route's prefix) and next_hop ("0.0.0.0" when the destination is on-link), or
    every value None when Windows has no route to it.
    """
    route = MIB_IPFORWARD_ROW2()
    source = SOCKADDR_INET()
    status = _api().GetBestRoute2(
        None, 0, None, ctypes.byref(_ipv4_sockaddr(destination)), 0, ctypes.byref(route), ctypes.byref(source)
    )
    # A destination Windows cannot place (a link-local or multicast address with no
    # on-link route) comes back with interface 0 rather than an error.
    if status != 0 or route.InterfaceIndex == 0:
        return dict(NO_ROUTE)
    prefix = route.DestinationPrefix
    return {
        "source_ip": source.text(),
        "index": route.InterfaceIndex,
        "alias": interface_alias(route.InterfaceLuid),
        "destination": f"{prefix.Prefix.text()}/{prefix.PrefixLength}",
        "next_hop": route.NextHop.text(),
    }


def ipv4_addresses():
    """Every IPv4 address on the PC as {ip, prefix, index, alias}, like Get-NetIPAddress."""
    table_pointer = ctypes.POINTER(MIB_UNICASTIPADDRESS_TABLE)()
    status = _api().GetUnicastIpAddressTable(AF_INET, ctypes.byref(table_pointer))
    if status != 0:
        raise OSError(status, "GetUnicastIpAddressTable failed")
    try:
        table = table_pointer.contents
        first_row = ctypes.addressof(table) + MIB_UNICASTIPADDRESS_TABLE.Table.offset
        rows = (MIB_UNICASTIPADDRESS_ROW * table.NumEntries).from_address(first_row)
        return [
            {"ip": row.Address.text(), "prefix": row.OnLinkPrefixLength, "index": row.InterfaceIndex,
             "alias": interface_alias(row.InterfaceLuid)}
            for row in rows
        ]
    finally:
        _api().FreeMibTable(table_pointer)
