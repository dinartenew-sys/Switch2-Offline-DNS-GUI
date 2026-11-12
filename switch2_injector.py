"""Local-only TCP payload client for the CivSwitch Remote JS Loader.

The protocol is deliberately identical to Gezine/CivSwitch's send_js.py:
connect -> send UTF-8 JavaScript -> shutdown(SHUT_WR) -> receive text until
EOF/timeout. This module never changes network, firewall or console settings.
"""

from dataclasses import dataclass
import ipaddress
from pathlib import Path
import socket
import struct
from time import monotonic


DEFAULT_PORT = 9026
MAX_PAYLOAD_BYTES = 4 * 1024 * 1024
MAX_REPLY_BYTES = 128 * 1024
# Windows IP_UNICAST_IF: send through one interface whatever the routing table says.
IP_UNICAST_IF = 31
LOCAL_NETWORKS = tuple(ipaddress.ip_network(cidr) for cidr in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
))


class InjectionCancelled(Exception):
    """The user cancelled, or closed the application, before anything was sent."""


class TransferInterrupted(Exception):
    """The transfer stopped after bytes may already have reached the loader.

    `stage` is "sending" (part or all of the payload may have been delivered) or
    "waiting" (the payload was sent; only the reply was cut short). Either way the
    payload is never sent again automatically.
    """

    def __init__(self, stage, cause):
        super().__init__(str(cause))
        self.stage = stage
        self.cause = cause


# What can honestly be said about a send; none of these confirms execution on the console.
OUTCOMES = {
    "not_sent": "Nothing was sent.",
    "transmission_started": "Sending started, so some or all of the payload may have been delivered.",
    "send_completed": "The payload was sent; no reply came back.",
    "reply_received": "The payload was sent and the loader replied.",
}


@dataclass(frozen=True)
class PayloadReply:
    bytes_sent: int
    text: str
    timed_out: bool
    truncated: bool

    @property
    def outcome(self):
        return "reply_received" if self.text else "send_completed"


def validate_target(host, port):
    """Accept local IPv4 targets only, never arbitrary public addresses."""
    try:
        address = ipaddress.IPv4Address(host.strip())
    except (ValueError, AttributeError) as exc:
        raise ValueError("Enter a valid IPv4 address for the console.") from exc
    if not any(address in subnet for subnet in LOCAL_NETWORKS):
        raise ValueError("Only private LAN or loopback IPv4 addresses are allowed.")
    try:
        number = int(str(port).strip())
    except ValueError as exc:
        raise ValueError("Port must be a number between 1 and 65535.") from exc
    if not 1 <= number <= 65535:
        raise ValueError("Port must be between 1 and 65535.")
    return str(address), number


# The loader itself runs JavaScript; a .py file is sent as-is (its exact bytes), so it
# is useful only when its contents are what the loader expects. The transfer is
# content-agnostic and never runs the file on the PC.
PAYLOAD_SUFFIXES = (".js", ".py")


def load_js(path, max_bytes=MAX_PAYLOAD_BYTES):
    """Read a local UTF-8 payload script; do not evaluate or execute it on the PC."""
    return read_js(path, max_bytes)[1]


def read_js(path, max_bytes=MAX_PAYLOAD_BYTES):
    """(file bytes, bytes to send) from one bounded read of a local UTF-8 payload file."""
    source = Path(path)
    if source.suffix.lower() not in PAYLOAD_SUFFIXES:
        raise ValueError("Choose a .js or .py payload.")
    if not source.is_file():
        raise ValueError("Payload file does not exist.")
    if source.stat().st_size > max_bytes:
        raise ValueError(f"Payload exceeds the {max_bytes // (1024 * 1024)} MiB limit.")
    # Bound the file read too, in case it grows between stat() and opening.
    with source.open("rb") as file:
        raw = file.read(max_bytes + 4)
    if len(raw) > max_bytes + 3:  # Allow at most a UTF-8 BOM before validation.
        raise ValueError(f"Payload exceeds the {max_bytes // (1024 * 1024)} MiB limit.")
    # The BOM, if present, should not become an unexpected first JS character.
    try:
        code = raw.decode("utf-8-sig")
    except UnicodeError as exc:
        raise ValueError("Payload must be UTF-8 encoded text.") from exc
    if not code.strip():
        raise ValueError("Payload file is empty.")
    data = code.encode("utf-8")
    if len(data) > max_bytes:
        raise ValueError(f"Payload exceeds the {max_bytes // (1024 * 1024)} MiB limit.")
    return raw, data


def connect(host, port, *, timeout, source=None, interface_index=None):
    """Open a TCP connection, optionally from `source` and pinned to one interface.

    Binding the source address alone does not stop Windows choosing another adapter
    (weak host model), so the interface index is set too when it is known.
    """
    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if interface_index is not None:
            # The IPv4 form of IP_UNICAST_IF takes the index in network byte order.
            connection.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF, struct.pack("!I", interface_index))
        if source is not None:
            connection.bind((source, 0))
        connection.settimeout(timeout)
        connection.connect((host, port))
        return connection
    except BaseException:
        connection.close()
        raise


def check_loader(host, port=DEFAULT_PORT, *, timeout=3, source=None, interface_index=None):
    """Return whether TCP accepts a connection; this does not identify the service."""
    host, port = validate_target(host, port)
    try:
        with connect(host, port, timeout=timeout, source=source, interface_index=interface_index):
            return True
    except (OSError, TimeoutError):
        return False


def send_js(host, port, path, *, payload_bytes=None, cancelled=None, connect_timeout=5,
            reply_timeout=120, max_reply_bytes=MAX_REPLY_BYTES, source=None, interface_index=None,
            progress=None):
    """Send one JS file, half-close, and collect bounded response text.

    progress(stage) is called with "connecting", "sending" and "waiting". A failure
    before "sending" raises the original error (nothing was sent); from then on it
    raises TransferInterrupted with the stage. After sending, a reply timeout does
    not prove that JS failed to execute. Cancellation is checked while reading the
    response, at <= 1 second intervals; it cannot recall bytes already delivered.
    """
    progress = progress or (lambda stage: None)
    host, port = validate_target(host, port)
    payload = load_js(path) if payload_bytes is None else payload_bytes
    if not isinstance(payload, bytes) or not payload or len(payload) > MAX_PAYLOAD_BYTES:
        raise ValueError("Invalid or oversized JavaScript payload.")
    if cancelled is not None and cancelled.is_set():
        raise InjectionCancelled("Payload operation cancelled.")

    progress("connecting")
    with connect(host, port, timeout=connect_timeout, source=source,
                 interface_index=interface_index) as connection:
        connection.settimeout(connect_timeout)
        if cancelled is not None and cancelled.is_set():
            raise InjectionCancelled("Payload operation cancelled.")
        progress("sending")
        try:
            connection.sendall(payload)
            connection.shutdown(socket.SHUT_WR)
        except OSError as exc:
            raise TransferInterrupted("sending", exc) from exc
        progress("waiting")
        connection.settimeout(1.0)

        reply = bytearray()
        truncated = False
        deadline = monotonic() + reply_timeout
        timed_out = False
        while True:
            if cancelled is not None and cancelled.is_set():
                raise TransferInterrupted("waiting", InjectionCancelled("Stopped waiting for a reply."))
            if monotonic() >= deadline:
                timed_out = True
                break
            try:
                piece = connection.recv(65536)
            except socket.timeout:
                continue
            except OSError as exc:
                raise TransferInterrupted("waiting", exc) from exc
            if not piece:
                break
            remaining = max_reply_bytes - len(reply)
            reply.extend(piece[:remaining])
            if len(piece) > remaining or not remaining:
                truncated = True
                # Do not buffer unbounded logs from an unexpected TCP service.
                break

    return PayloadReply(
        bytes_sent=len(payload),
        text=reply.decode("utf-8", errors="replace"),
        timed_out=timed_out,
        truncated=truncated,
    )
