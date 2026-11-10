"""Watch the physical wired Ethernet link and report when it comes up or goes down.

Reads the Windows interface table directly (one iphlpapi call, no PowerShell),
so polling it once a second costs next to nothing.
"""

import ctypes
import threading

IF_TYPE_ETHERNET_CSMACD = 6
IF_OPER_STATUS_UP = 1
HARDWARE_INTERFACE_BIT = 0x01
IF_STRING_SIZE = 257
PHYSICAL_ADDRESS_SIZE = 32


class MIB_IF_ROW2(ctypes.Structure):
    # Field order and types follow MIB_IF_ROW2 in netioapi.h (x64). The stride
    # matters: GetIfTable2 returns the rows back to back.
    _fields_ = [
        ("InterfaceLuid", ctypes.c_uint64),
        ("InterfaceIndex", ctypes.c_uint32),
        ("InterfaceGuid", ctypes.c_ubyte * 16),
        ("Alias", ctypes.c_wchar * IF_STRING_SIZE),
        ("Description", ctypes.c_wchar * IF_STRING_SIZE),
        ("PhysicalAddressLength", ctypes.c_uint32),
        ("PhysicalAddress", ctypes.c_ubyte * PHYSICAL_ADDRESS_SIZE),
        ("PermanentPhysicalAddress", ctypes.c_ubyte * PHYSICAL_ADDRESS_SIZE),
        ("Mtu", ctypes.c_uint32),
        ("Type", ctypes.c_uint32),
        ("TunnelType", ctypes.c_uint32),
        ("MediaType", ctypes.c_uint32),
        ("PhysicalMediumType", ctypes.c_uint32),
        ("AccessType", ctypes.c_uint32),
        ("DirectionType", ctypes.c_uint32),
        ("InterfaceAndOperStatusFlags", ctypes.c_ubyte),
        ("OperStatus", ctypes.c_uint32),
        ("AdminStatus", ctypes.c_uint32),
        ("MediaConnectState", ctypes.c_uint32),
        ("NetworkGuid", ctypes.c_ubyte * 16),
        ("ConnectionType", ctypes.c_uint32),
        ("TransmitLinkSpeed", ctypes.c_uint64),
        ("ReceiveLinkSpeed", ctypes.c_uint64),
        ("InOctets", ctypes.c_uint64),
        ("InUcastPkts", ctypes.c_uint64),
        ("InNUcastPkts", ctypes.c_uint64),
        ("InDiscards", ctypes.c_uint64),
        ("InErrors", ctypes.c_uint64),
        ("InUnknownProtos", ctypes.c_uint64),
        ("InUcastOctets", ctypes.c_uint64),
        ("InMulticastOctets", ctypes.c_uint64),
        ("InBroadcastOctets", ctypes.c_uint64),
        ("OutOctets", ctypes.c_uint64),
        ("OutUcastPkts", ctypes.c_uint64),
        ("OutNUcastPkts", ctypes.c_uint64),
        ("OutDiscards", ctypes.c_uint64),
        ("OutErrors", ctypes.c_uint64),
        ("OutUcastOctets", ctypes.c_uint64),
        ("OutMulticastOctets", ctypes.c_uint64),
        ("OutBroadcastOctets", ctypes.c_uint64),
        ("OutQLen", ctypes.c_uint64),
    ]


class MIB_IF_TABLE2(ctypes.Structure):
    _fields_ = [("NumEntries", ctypes.c_uint32), ("Table", MIB_IF_ROW2 * 1)]


_iphlpapi = ctypes.WinDLL("iphlpapi")
_iphlpapi.GetIfTable2.argtypes = [ctypes.POINTER(ctypes.POINTER(MIB_IF_TABLE2))]
_iphlpapi.GetIfTable2.restype = ctypes.c_uint32
_iphlpapi.FreeMibTable.argtypes = [ctypes.c_void_p]
_iphlpapi.FreeMibTable.restype = None


def read_wired_links():
    """Return {adapter name: link is up} for each physical wired Ethernet adapter."""
    table_pointer = ctypes.POINTER(MIB_IF_TABLE2)()
    status = _iphlpapi.GetIfTable2(ctypes.byref(table_pointer))
    if status != 0:
        raise OSError(status, "GetIfTable2 failed")
    try:
        table = table_pointer.contents
        first_row = ctypes.addressof(table) + MIB_IF_TABLE2.Table.offset
        rows = (MIB_IF_ROW2 * table.NumEntries).from_address(first_row)
        return {
            row.Alias: row.OperStatus == IF_OPER_STATUS_UP
            for row in rows
            if row.Type == IF_TYPE_ETHERNET_CSMACD
            and row.InterfaceAndOperStatusFlags & HARDWARE_INTERFACE_BIT
        }
    finally:
        _iphlpapi.FreeMibTable(table_pointer)


def link_changes(previous, current):
    """Plain-language messages for each wired adapter whose link state changed."""
    messages = []
    for name, is_up in current.items():
        if name not in previous or previous[name] == is_up:
            continue
        if is_up:
            messages.append(f"Ethernet connected on {name}.")
        else:
            messages.append(f"Ethernet disconnected from {name}. Check the cable and that the dock is on.")
    return messages


def watch_wired_links(log, stop, interval=1.0, read=read_wired_links):
    """Log each wired link change until `stop` is set."""
    try:
        previous = read()
    except OSError:
        log("Could not read the Ethernet link state, so cable changes will not be logged.")
        return
    while not stop.wait(interval):
        try:
            current = read()
        except OSError:
            continue
        for message in link_changes(previous, current):
            log(message)
        previous = current


def start_link_watch(log):
    """Start the watcher on a daemon thread and return the event that stops it."""
    stop = threading.Event()
    threading.Thread(target=watch_wired_links, args=(log, stop), daemon=True).start()
    return stop
