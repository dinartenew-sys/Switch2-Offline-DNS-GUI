"""Watch the physical wired Ethernet link and report when it comes up or goes down,
and, while the link is up and the LAN profile is active, whether the Switch 2 answers.

Reads the Windows interface table directly (one iphlpapi call, no PowerShell),
so polling it once a second costs next to nothing. The Switch 2 probe is a single
ICMP echo through the same library.
"""

import ctypes
import socket
import threading
from time import monotonic

IF_TYPE_ETHERNET_CSMACD = 6
IF_OPER_STATUS_UP = 1
HARDWARE_INTERFACE_BIT = 0x01
IF_STRING_SIZE = 257
PHYSICAL_ADDRESS_SIZE = 32
LINK_POLL_INTERVAL = 1.0

# One echo every few seconds is unnoticeable on a direct cable; three misses in a
# row rule out a single dropped reply before the console is declared gone.
PROBE_INTERVAL = 3.0
PROBE_TIMEOUT_MS = 1000
PROBES_MISSED_BEFORE_LOST = 3
IP_SUCCESS = 0
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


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


class IP_OPTION_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("Ttl", ctypes.c_ubyte),
        ("Tos", ctypes.c_ubyte),
        ("Flags", ctypes.c_ubyte),
        ("OptionsSize", ctypes.c_ubyte),
        ("OptionsData", ctypes.c_void_p),
    ]


class ICMP_ECHO_REPLY(ctypes.Structure):
    # Field order and types follow ICMP_ECHO_REPLY in ipexport.h (x64).
    _fields_ = [
        ("Address", ctypes.c_uint32),
        ("Status", ctypes.c_uint32),
        ("RoundTripTime", ctypes.c_uint32),
        ("DataSize", ctypes.c_uint16),
        ("Reserved", ctypes.c_uint16),
        ("Data", ctypes.c_void_p),
        ("Options", IP_OPTION_INFORMATION),
    ]


_iphlpapi = ctypes.WinDLL("iphlpapi")
_iphlpapi.GetIfTable2.argtypes = [ctypes.POINTER(ctypes.POINTER(MIB_IF_TABLE2))]
_iphlpapi.GetIfTable2.restype = ctypes.c_uint32
_iphlpapi.FreeMibTable.argtypes = [ctypes.c_void_p]
_iphlpapi.FreeMibTable.restype = None
_iphlpapi.IcmpCreateFile.argtypes = []
_iphlpapi.IcmpCreateFile.restype = ctypes.c_void_p
_iphlpapi.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
_iphlpapi.IcmpCloseHandle.restype = ctypes.c_int
_iphlpapi.IcmpSendEcho.argtypes = [
    ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint16,
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
]
_iphlpapi.IcmpSendEcho.restype = ctypes.c_uint32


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


def ping(address, timeout_ms=PROBE_TIMEOUT_MS):
    """True when `address` answers one ICMP echo within the timeout.

    Never raises: a console that is off, unplugged, or does not reply to pings
    simply gives False.
    """
    try:
        # IPAddr holds the four octets in wire order, which x64 reads as a little-endian int.
        destination = int.from_bytes(socket.inet_aton(address), "little")
    except OSError:
        return False
    handle = _iphlpapi.IcmpCreateFile()
    if handle is None or handle == INVALID_HANDLE_VALUE:
        return False
    try:
        payload = b"Switch2OfflineDnsGui"
        # The API wants room for one reply, the echoed payload and an 8-byte ICMP error.
        reply = ctypes.create_string_buffer(ctypes.sizeof(ICMP_ECHO_REPLY) + len(payload) + 8)
        replies = _iphlpapi.IcmpSendEcho(
            handle, destination, payload, len(payload), None, reply, len(reply), timeout_ms
        )
        if replies == 0:
            return False
        # A router can answer "host unreachable" on the console's behalf; only its own echo counts.
        first = ICMP_ECHO_REPLY.from_buffer(reply)
        return first.Status == IP_SUCCESS and first.Address == destination
    finally:
        _iphlpapi.IcmpCloseHandle(handle)


def link_transitions(previous, current):
    """The new link state of each wired adapter whose link changed, in the order
    link_changes reports them."""
    return [is_up for name, is_up in current.items() if name in previous and previous[name] != is_up]


def link_changes(previous, current):
    """Plain-language messages for each wired adapter whose link state changed."""
    messages = []
    for name, is_up in current.items():
        if name not in previous or previous[name] == is_up:
            continue
        if is_up:
            messages.append("Ethernet connected")
        else:
            messages.append("Ethernet disconnected. Check the PC's cable and that the dock or router is on.")
    return messages


class SwitchPresence:
    """Logs when the Switch 2 starts and stops answering pings.

    Probes only while a wired link is up and `wanted` is set (the GUI sets it
    while the Setup check shows the LAN profile active): before that the PC is
    not on the console's network and an echo could only miss.
    """

    def __init__(self, switch_ip, log, wanted, probe, interval=PROBE_INTERVAL, clock=monotonic):
        self.switch_ip = switch_ip
        self.log = log
        self.wanted = wanted
        self.probe = probe
        self.interval = interval
        self.clock = clock
        self.reachable = False
        self.missed = 0
        self.next_probe = 0.0

    def tick(self, link_up):
        """Called once per watcher cycle; sends at most one echo per `interval`."""
        if not (link_up and self.wanted.is_set()):
            # Pausing forgets the old answer, so the first reply after the cable
            # or the profile comes back is reported as news again.
            self.reachable = False
            self.missed = 0
            self.next_probe = 0.0
            return
        now = self.clock()
        if now < self.next_probe:
            return
        self.next_probe = now + self.interval
        if self.probe(self.switch_ip):
            self.missed = 0
            if not self.reachable:
                self.reachable = True
                self.log(f"Switch 2 reachable at {self.switch_ip}.")
        elif self.reachable:
            self.missed += 1
            if self.missed >= PROBES_MISSED_BEFORE_LOST:
                self.reachable = False
                self.missed = 0
                self.log(f"Switch 2 no longer answers at {self.switch_ip}.")


def watch_wired_links(log, stop, interval=LINK_POLL_INTERVAL, read=read_wired_links,
                      on_change=None, presence=None):
    """Log each wired link change until `stop` is set, passing the new state to
    `on_change(is_up)`, and let `presence` probe the Switch 2 while a link is up."""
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
        if on_change is not None:
            for is_up in link_transitions(previous, current):
                on_change(is_up)
        previous = current
        if presence is not None:
            presence.tick(any(current.values()))


def start_link_watch(log, on_change=None, switch_ip=None, probe_wanted=None):
    """Start the watcher on a daemon thread and return the event that stops it.

    Given `switch_ip` and `probe_wanted`, the same thread also pings the console
    while a link is up and `probe_wanted` is set.
    """
    stop = threading.Event()
    presence = None
    if switch_ip is not None and probe_wanted is not None:
        presence = SwitchPresence(switch_ip, log, probe_wanted, ping, PROBE_INTERVAL)
    threading.Thread(
        target=watch_wired_links,
        args=(log, stop, LINK_POLL_INTERVAL, read_wired_links, on_change, presence),
        daemon=True,
    ).start()
    return stop
