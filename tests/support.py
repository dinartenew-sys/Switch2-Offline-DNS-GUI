"""Helpers shared by the test modules: a DNS query packet and a free loopback port."""
import socket
import struct


def query(name, qtype=1, txid=b"\x12\x34"):
    """A single-question DNS request for `name`, with the given record type."""
    question = b"".join(bytes([len(p)]) + p for p in name.encode("ascii").split(b"."))
    return txid + struct.pack("!HHHHH", 0x0100, 1, 0, 0, 0) + question + b"\x00" + struct.pack("!HH", qtype, 1)


def free_port(kind):
    """A port on 127.0.0.1 that is free right now, for the given socket kind."""
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
