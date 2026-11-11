"""Offline tests for the Switch 2 server labels. The responder test binds only to
127.0.0.1 on free high ports.

Run from the app folder:  python -m unittest discover -s tests
"""
import socket
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from switch2_offline_dns_http import Responders  # noqa: E402
from switch2_servers import describe  # noqa: E402


def query(name, qtype=1, txid=b"\x12\x34"):
    question = b"".join(bytes([len(p)]) + p for p in name.encode("ascii").split(b"."))
    return txid + struct.pack("!HHHHH", 0x0100, 1, 0, 0, 0) + question + b"\x00" + struct.pack("!HH", qtype, 1)


def free_port(kind):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class DescribeTests(unittest.TestCase):
    def test_exact_names_get_their_label(self):
        self.assertEqual(describe("sun.p01.lp1.d4c.srv.nintendo.net"), "System update")
        self.assertEqual(describe("receive.p01.lp1.er.srv.nintendo.net"), "Telemetry: error report")

    def test_matching_ignores_case_and_a_trailing_dot(self):
        self.assertEqual(describe("SUN.P01.LP1.D4C.SRV.NINTENDO.NET."), "System update")

    def test_latency_names_are_not_mistaken_for_game_servers(self):
        self.assertEqual(describe("npln-lp1-latency-eu-01-green-agones.lp1.t.npln.srv.nintendo.net"),
                         "Online play latency measurement")
        self.assertEqual(describe("t-e96531c6-lp1.lp1.t.npln.srv.nintendo.net"), "Online game server")

    def test_per_device_push_names_match_their_pattern(self):
        self.assertEqual(describe("fro-1234.p01.lp1.penne.srv.nintendo.net"),
                         "Push notifications (per device)")

    def test_documented_unknowns_are_labelled_as_not_documented(self):
        self.assertEqual(describe("abc.p01.lp1.sprofile.srv.nintendo.net"),
                         "Not documented on the community list")

    def test_names_not_on_the_list_get_no_label(self):
        self.assertIsNone(describe("example.com"))
        self.assertIsNone(describe("sun.p01.lp1.d4c.srv.nintendo.org"))


class ResponderLogTests(unittest.TestCase):
    def test_blocked_system_update_lookup_is_labelled_in_the_log(self):
        dns_port, http_port = free_port(socket.SOCK_DGRAM), free_port(socket.SOCK_STREAM)
        lines = []
        responders = Responders("127.0.0.1", dns_port, http_port, lines.append, diagnostic_ports=())
        responders.start()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(2)
                s.sendto(query("sun.p01.lp1.d4c.srv.nintendo.net"), ("127.0.0.1", dns_port))
                s.recv(512)
        finally:
            responders.close()
        self.assertTrue(any("sun.p01.lp1.d4c.srv.nintendo.net (type 1) -> BLOCKED (System update)" in line
                            for line in lines), lines)


if __name__ == "__main__":
    unittest.main()
