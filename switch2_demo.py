"""Demo mode: the whole window with simulated Windows readings and a loopback loader.

Started with --demo. It needs no administrator rights and changes nothing: every
adapter, route, firewall and LAN call is replaced with a fake that only updates the
in-memory state below, the DNS/HTTP listeners bind 127.0.0.1 on free high ports, and
the "console" is a local test loader that only counts and hashes what it receives.
Every simulated reading says "(simulated)", so it can never pass for a real one.
"""

import hashlib
import socket
import threading

from switch2_lan import LanAdapter
from switch2_preflight import LanIPv4Status

SIMULATED = "(simulated)"
DEMO_ADAPTER_ID = "00000000-0000-4000-8000-00000000d3e0"
DEMO_ADAPTER = "Demo Ethernet"
MAX_DEMO_PAYLOAD = 4 * 1024 * 1024 + 16


class LoopbackLoader:
    """A local stand-in for the CivSwitch loader: reads a payload to EOF, replies, closes.

    It never evaluates what it receives; the reply states its size and SHA-256.
    """

    def __init__(self):
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(4)
        self.port = self.server.getsockname()[1]
        self.received = []
        self.thread = threading.Thread(target=self.serve, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def serve(self):
        while True:
            try:
                connection, _peer = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(connection,), daemon=True).start()

    def handle(self, connection):
        with connection:
            connection.settimeout(10)
            data = bytearray()
            try:
                while len(data) <= MAX_DEMO_PAYLOAD:
                    piece = connection.recv(65536)
                    if not piece:
                        break
                    data.extend(piece)
                if not data:
                    return  # a bare connection, as from Check loader
                self.received.append(bytes(data))
                digest = hashlib.sha256(data).hexdigest()
                connection.sendall(
                    f"Demo loader {SIMULATED}: received {len(data)} bytes, SHA-256 {digest}.\n"
                    "Nothing was executed; this is not a console.\n".encode("utf-8")
                )
                # Send our FIN and wait for the client to finish and close, so its
                # pending recv sees a clean EOF. A plain close() under load can reach
                # the client as an RST (WinError 10054) even though every byte arrived.
                connection.shutdown(socket.SHUT_WR)
                while connection.recv(65536):
                    pass
            except OSError:
                pass

    def close(self):
        try:
            self.server.close()
        except OSError:
            pass


class DemoWorld:
    """The simulated PC: whether the profile and the firewall rules are 'applied'."""

    def __init__(self, host):
        self.host = host
        self.applied = False
        self.firewall = False

    def lan_status(self):
        if self.applied:
            return LanIPv4Status(DEMO_ADAPTER_ID, DEMO_ADAPTER, self.host, None, False, False, True)
        return LanIPv4Status(DEMO_ADAPTER_ID, DEMO_ADAPTER, "192.168.1.50", "192.168.1.1", True, True, True,
                             ("192.168.1.1",))

    def run_preflight(self, host, switch_ip, *, on_ipv4=None, on_firewall=None, **_options):
        if on_ipv4 is not None:
            on_ipv4(self.lan_status())
        if on_firewall is not None:
            on_firewall(frozenset({"Switch2OfflineDnsGui-53Udp", "Switch2OfflineDnsGui-80Tcp"})
                        if self.firewall else frozenset())
        ethernet = (("pass", f"{DEMO_ADAPTER} is up with {host} {SIMULATED}.") if self.applied
                    else ("fail", f"Assign {host} to {DEMO_ADAPTER}: apply the LAN profile {SIMULATED}."))
        firewall = (("pass", f"Both GUI rules are installed {SIMULATED}.") if self.firewall
                    else ("warn", f"Missing: UDP 53, TCP 80 {SIMULATED}."))
        return (
            ("Ethernet", *ethernet),
            ("Default routes", "pass", f"No active default routes {SIMULATED}."),
            ("Isolation", "pass", f"Forwarding, sharing and bridging are off {SIMULATED}."),
            ("Firewall", *firewall),
        )

    def run_lan(self, action, adapter_id, log, **_options):
        if action == "apply":
            log("Applying the CIVSWITCH LAN settings…")
            self.applied = True
            log(f"Applied CIVSWITCH LAN settings {SIMULATED}. Nothing on this PC changed.")
        elif action == "restore":
            log("Restoring the adapter's previous IPv4 settings…")
            self.applied = False
            log(f"Restored the adapter's previous IPv4 settings {SIMULATED}.")
        else:
            log(f"{action.capitalize()} {SIMULATED}.")
        return "ready"

    def run_firewall(self, action, log, **_options):
        self.firewall = action == "add"
        log(f"GUI firewall rules {'installed' if self.firewall else 'removed'} {SIMULATED}.")
        return True

    def list_lan_adapters(self):
        return (LanAdapter(DEMO_ADAPTER_ID, f"{DEMO_ADAPTER} {SIMULATED}", "Up", self.applied, False),)


def install(namespace, host):
    """Replace every Windows-touching call the window uses with a fake; returns the loader.

    `namespace` is the main window module's globals. The dialogs and link-watch
    modules are patched directly, since they call their own imports.
    """
    import switch2_dialogs
    import switch2_link

    world = DemoWorld(host)
    loader = LoopbackLoader().start()
    namespace.update(
        run_preflight=world.run_preflight,
        check_ethernet=lambda host, prefix=24: (
            ("pass", f"{DEMO_ADAPTER} is up {SIMULATED}.") if world.applied
            else ("fail", f"Apply the LAN profile first {SIMULATED}.")),
        check_isolation=lambda host=None: ("pass", f"Nothing links the two networks {SIMULATED}."),
        check_target_route=lambda host, prefix, target: (
            "pass", f"{target} is reached on the loopback test loader {SIMULATED}.", None),
        read_lan_ipv4=lambda adapter_id=None, profile_ip=None: world.lan_status(),
        list_lan_adapters=world.list_lan_adapters,
        run_lan=world.run_lan,
        run_firewall=world.run_firewall,
        any_backup_saved=lambda: world.applied,
    )
    switch2_dialogs.any_backup_saved = lambda: world.applied
    switch2_dialogs.list_other_adapters_with_default_route = lambda host: ()
    switch2_dialogs.run_adapter_action = lambda action, adapter_id, log, **_options: (
        log(f"{action.capitalize()} adapter {SIMULATED}.") or True)
    switch2_link.read_wired_links = lambda: {DEMO_ADAPTER: True}
    switch2_link.ping = lambda address: world.applied
    return loader
