"""Offline tests for the DNS/HTTP responder. They bind only to 127.0.0.1 on
free high ports, so they need no Switch, no admin rights, and no network changes.

Run from the app folder:  python -m unittest discover -s tests
"""
import ipaddress
import socket
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from switch2_offline_dns_http import SWITCH1_HOST, SWITCH2_HOST, Responders, dns_reply, parse_question  # noqa: E402
from switch2_self_test import run_checks  # noqa: E402
from support import free_port, query  # noqa: E402

HOSTS = frozenset({SWITCH2_HOST})
TEST_IP_PACKED = ipaddress.IPv4Address('192.168.77.1').packed


class DnsReplyTests(unittest.TestCase):
    def test_parse_question_lowercases(self):
        name, qtype, qclass, _ = parse_question(query('CTEST.P01.Ctest.SRV.nintendo.NET'))
        self.assertEqual((name, qtype, qclass), (SWITCH2_HOST, 1, 1))

    def test_switch2_a_record(self):
        reply, name, qtype, valid = dns_reply(query(SWITCH2_HOST), TEST_IP_PACKED, HOSTS)
        self.assertTrue(valid)
        self.assertEqual(reply[:2], b'\x12\x34')
        flags, _qd, an = struct.unpack_from('!HHH', reply, 2)
        self.assertEqual((flags & 0xf, an), (0, 1))
        self.assertEqual(reply[-4:], socket.inet_aton('192.168.77.1'))

    def test_aaaa_for_test_host_is_nodata(self):
        reply, *_ = dns_reply(query(SWITCH2_HOST, qtype=28), TEST_IP_PACKED, HOSTS)
        flags, _qd, an = struct.unpack_from('!HHH', reply, 2)
        self.assertEqual((flags & 0xf, an), (0, 0))

    def test_other_names_are_nxdomain(self):
        reply, _name, _qtype, valid = dns_reply(query('example.com'), TEST_IP_PACKED, HOSTS)
        flags, _qd, an = struct.unpack_from('!HHH', reply, 2)
        self.assertFalse(valid)
        self.assertEqual((flags & 0xf, an), (3, 0))

    def test_switch1_host_only_when_enabled(self):
        self.assertFalse(dns_reply(query(SWITCH1_HOST), TEST_IP_PACKED, HOSTS)[3])
        self.assertTrue(dns_reply(query(SWITCH1_HOST), TEST_IP_PACKED, HOSTS | {SWITCH1_HOST})[3])

    def test_malformed_packets_rejected(self):
        bad = [
            b'',
            b'\x00' * 16,
            query(SWITCH2_HOST)[:20],                       # truncated label
            query(SWITCH2_HOST)[:-2],                       # missing qclass
            query(SWITCH2_HOST)[:4] + b'\x00\x02' + query(SWITCH2_HOST)[6:],  # two questions
            query(SWITCH2_HOST)[:12] + b'\xc0\x0c' + b'\x00' * 4,             # compression pointer
        ]
        for packet in bad:
            with self.subTest(packet=packet):
                with self.assertRaises((ValueError, struct.error)):
                    dns_reply(packet, TEST_IP_PACKED, HOSTS)


class LiveLoopbackTests(unittest.TestCase):
    def test_self_test_passes_against_running_responder(self):
        dns_port, http_port = free_port(socket.SOCK_DGRAM), free_port(socket.SOCK_STREAM)
        lines = []
        responders = Responders('127.0.0.1', dns_port, http_port, lines.append, diagnostic_ports=())
        responders.start()
        try:
            self.assertTrue(run_checks('127.0.0.1', dns_port, http_port, lines.append), '\n'.join(lines))
        finally:
            responders.close()

    def test_self_test_reports_each_check_to_on_result(self):
        dns_port, http_port = free_port(socket.SOCK_DGRAM), free_port(socket.SOCK_STREAM)
        responders = Responders('127.0.0.1', dns_port, http_port, lambda line: None, diagnostic_ports=())
        responders.start()
        results = []
        try:
            passed = run_checks('127.0.0.1', dns_port, http_port, lambda line: None,
                                on_result=lambda ok, label, detail: results.append((ok, label, detail)))
        finally:
            responders.close()
        self.assertTrue(passed)
        self.assertEqual(len(results), 3)
        self.assertTrue(all(ok for ok, _label, _detail in results))

    def test_listeners_own_their_ports(self):
        from switch2_offline_dns_http import (
            DiagnosticTCPHandler, DiagnosticTCPServer, DNSHandler, DNSServer, WebHandler, WebServer,
        )
        for server_class, handler in ((DNSServer, DNSHandler), (WebServer, WebHandler),
                                      (DiagnosticTCPServer, DiagnosticTCPHandler)):
            with self.subTest(server=server_class.__name__):
                first = server_class(('127.0.0.1', 0), handler)
                try:
                    with self.assertRaises(OSError):
                        server_class(('127.0.0.1', first.server_address[1]), handler).server_close()
                finally:
                    first.server_close()

    def test_client_restriction_ignores_other_ips(self):
        dns_port, http_port = free_port(socket.SOCK_DGRAM), free_port(socket.SOCK_STREAM)
        responders = Responders('127.0.0.1', dns_port, http_port, lambda line: None,
                                allowed_client_ips={'192.168.77.2'}, diagnostic_ports=())
        responders.start()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(0.5)
                s.sendto(query(SWITCH2_HOST), ('127.0.0.1', dns_port))
                with self.assertRaises(socket.timeout):
                    s.recv(512)
        finally:
            responders.close()



class CommandLineBindTests(unittest.TestCase):
    def parse(self, host):
        import contextlib
        import io
        from unittest import mock

        import switch2_offline_dns_http

        with mock.patch.object(sys, "argv", ["responder", "--host", host]), \
                mock.patch.object(switch2_offline_dns_http, "Responders", side_effect=OSError("stop here")), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            try:
                return switch2_offline_dns_http.main()
            except SystemExit as exit:
                return exit.code

    def test_wildcard_and_public_addresses_are_refused(self):
        # Finding 9: 0.0.0.0 counts as "private" to ipaddress but binds every adapter.
        for host in ("0.0.0.0", "8.8.8.8", "169.254.1.1", "::1", "not-an-ip"):
            with self.subTest(host=host):
                self.assertEqual(self.parse(host), 2)

    def test_concrete_private_and_loopback_addresses_are_accepted(self):
        for host in ("192.168.77.1", "10.0.0.1", "172.16.0.1", "127.0.0.1"):
            with self.subTest(host=host):
                self.assertEqual(self.parse(host), 1)  # reached the (faked) bind


if __name__ == "__main__":
    unittest.main()
