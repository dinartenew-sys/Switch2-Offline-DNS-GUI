"""Cross-platform, fully local checks for the integrated CivSwitch TCP client.

No actual Switch, Nintendo endpoints or system network settings are involved.
"""

from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from switch2_injector import (
    InjectionCancelled, check_loader, load_js, send_js, validate_target,
)


class LocalLoader:
    """An in-memory loopback TCP peer implementing send_js.py's wire protocol."""

    def __init__(self, reply=b"Executing payload...\nExecuted successfully\n"):
        self.reply = reply
        self.received = bytearray()
        self.saw_half_close = False
        self.error = None
        self.ready = threading.Event()
        self.thread = None
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(1)
        self.server.settimeout(3)
        self.port = self.server.getsockname()[1]

    def __enter__(self):
        def serve():
            self.ready.set()
            try:
                with self.server:
                    conn, _address = self.server.accept()
                    with conn:
                        conn.settimeout(2)
                        while True:
                            data = conn.recv(32768)
                            if not data:
                                self.saw_half_close = True
                                break
                            self.received.extend(data)
                        conn.sendall(self.reply)
            except Exception as exc:
                self.error = exc

        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()
        self.ready.wait(1)
        return self

    def __exit__(self, *exc):
        self.thread.join(timeout=3)
        self.server.close()
        if self.error:
            raise self.error


class InjectorTests(unittest.TestCase):
    def test_accepts_private_lan_and_loopback(self):
        self.assertEqual(validate_target("192.168.77.2", "9026"), ("192.168.77.2", 9026))
        self.assertEqual(validate_target("127.0.0.1", 42), ("127.0.0.1", 42))
        self.assertEqual(validate_target("172.16.0.2", 3000), ("172.16.0.2", 3000))

    def test_rejects_public_or_invalid_addresses_and_ports(self):
        for host, port in (("8.8.8.8", 9026), ("example.com", 9026),
                           ("0.0.0.0", 9026), ("192.168.77.2", 65536),
                           ("192.168.77.2", 0), ("192.168.77.2", "abc")):
            with self.subTest(host=host, port=port), self.assertRaises(ValueError):
                validate_target(host, port)

    def test_reads_utf8_payload_and_strips_bom(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder, "test.js")
            p.write_bytes(b"\xef\xbb\xbf" + 'log("hey €");'.encode("utf-8"))
            self.assertEqual(load_js(p), 'log("hey €");'.encode("utf-8"))

    def test_read_js_returns_the_file_bytes_with_the_bytes_to_send(self):
        from switch2_injector import read_js

        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder, "test.js")
            p.write_bytes(b"\xef\xbb\xbflog(1)")
            self.assertEqual(read_js(p), (b"\xef\xbb\xbflog(1)", b"log(1)"))

    def test_accepts_a_py_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder, "payload.py")
            p.write_text("print('hi')")
            self.assertEqual(load_js(p), b"print('hi')")

    def test_rejects_empty_wrong_extension_and_invalid_encoding(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder, "test.txt")
            p.write_text("console.log('hi')")
            with self.assertRaisesRegex(ValueError, r"\.js or \.py"):
                load_js(p)
            p = Path(folder, "empty.js")
            p.write_text("   ")
            with self.assertRaisesRegex(ValueError, "empty"):
                load_js(p)
            p.write_bytes(b"\xff")
            with self.assertRaisesRegex(ValueError, "UTF-8"):
                load_js(p)

    def test_rejects_oversized_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder, "huge.js")
            p.write_bytes(b"x" * 11)
            with self.assertRaises(ValueError):
                load_js(p, max_bytes=10)

    def test_send_matches_official_half_close_protocol(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "test.js")
            code = 'log("Hello from offline GUI 🕹️");'
            source.write_text(code, encoding="utf-8")
            with LocalLoader() as peer:
                result = send_js("127.0.0.1", peer.port, source)
            self.assertEqual(bytes(peer.received), code.encode("utf-8"))
            self.assertTrue(peer.saw_half_close)
            self.assertTrue(result.text.endswith("Executed successfully\n"))
            self.assertEqual(result.bytes_sent, len(code.encode("utf-8")))
            self.assertFalse(result.timed_out)
            self.assertFalse(result.truncated)

    def test_prepared_payload_is_the_exact_confirmed_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "selected.js")
            approved = 'log("approved file");'.encode("utf-8")
            source.write_bytes(approved)
            # A changed file on disk cannot change the bytes shown in confirmation.
            source.write_text('log("changed after confirmation");', encoding="utf-8")
            with LocalLoader() as peer:
                result = send_js("127.0.0.1", peer.port, source, payload_bytes=approved)
            self.assertEqual(bytes(peer.received), approved)
            self.assertEqual(result.bytes_sent, len(approved))

    def test_detects_open_loopback_port_and_refused_port(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            self.assertTrue(check_loader("127.0.0.1", port))
        self.assertFalse(check_loader("127.0.0.1", port, timeout=0.25))

    def test_send_can_be_cancelled_before_connecting(self):
        cancel = threading.Event()
        cancel.set()
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "test.js")
            source.write_text("log('hi')")
            with self.assertRaises(InjectionCancelled):
                send_js("127.0.0.1", 9026, source, cancelled=cancel)

    def test_reply_is_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "test.js")
            source.write_text("log('hi')")
            with LocalLoader(reply=b"A" * 65536) as peer:
                result = send_js("127.0.0.1", peer.port, source, max_reply_bytes=100)
            self.assertEqual(len(result.text), 100)
            self.assertTrue(result.truncated)



class InterfaceBindingTests(unittest.TestCase):
    def test_connection_is_made_from_the_requested_source_address(self):
        import socket
        import threading

        from switch2_injector import connect

        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        peers = []

        def accept():
            connection, peer = server.accept()
            peers.append(peer[0])
            connection.close()

        worker = threading.Thread(target=accept)
        worker.start()
        with connect("127.0.0.1", server.getsockname()[1], timeout=3, source="127.0.0.1") as connection:
            self.assertEqual(connection.getsockname()[0], "127.0.0.1")
        worker.join(5)
        self.assertEqual(peers, ["127.0.0.1"])

    def test_interface_index_pins_the_socket_in_network_byte_order(self):
        import socket
        import struct
        from unittest import mock

        import switch2_injector

        fake = mock.MagicMock()
        with mock.patch.object(switch2_injector.socket, "socket", return_value=fake):
            switch2_injector.connect("192.168.77.2", 9026, timeout=1, source="192.168.77.1", interface_index=7)
        fake.setsockopt.assert_called_once_with(socket.IPPROTO_IP, 31, struct.pack("!I", 7))
        fake.bind.assert_called_once_with(("192.168.77.1", 0))
        fake.connect.assert_called_once_with(("192.168.77.2", 9026))

    def test_failed_connect_closes_the_socket(self):
        from unittest import mock

        import switch2_injector

        fake = mock.MagicMock()
        fake.connect.side_effect = OSError("unreachable")
        with mock.patch.object(switch2_injector.socket, "socket", return_value=fake), \
                self.assertRaises(OSError):
            switch2_injector.connect("192.168.77.2", 9026, timeout=1)
        fake.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
