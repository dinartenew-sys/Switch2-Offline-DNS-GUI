#!/usr/bin/env python3
"""Local-only experimental DNS + HTTP connection-test responder for Switch 2.

Designed for isolated direct Ethernet: PC 192.168.77.1 -> Switch 192.168.77.2.
No upstream DNS forwarding, no outgoing network calls, no internet access required.
This is NOT an official Nintendo or 90DNS application.
"""
import ipaddress
import socket
import socketserver
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from switch2_servers import describe

SWITCH2_HOST = 'ctest.p01.ctest.srv.nintendo.net'
SWITCH1_HOST = 'ctest.cdn.nintendo.net'

# Ports something on the cable might try beyond the DNS/HTTP connection test
# itself. These listeners never answer anything and never forward anything:
# they exist only to log, in the Activity log, that a packet reached one of
# them, so "nothing else leaves this PC" is something you've observed rather
# than assumed. A bind failure (the port already belongs to a Windows
# service) is logged once and skipped; it never stops the real DNS/HTTP
# responders from starting.
DIAGNOSTIC_PORTS = (
    ('udp', 123, 'NTP time sync'),
    ('tcp', 443, 'HTTPS'),
)


def parse_question(data):
    if len(data) < 17:
        raise ValueError('DNS packet too short')
    if struct.unpack_from('!H', data, 4)[0] != 1:
        raise ValueError('Expected one question')
    i = 12
    labels = []
    for _ in range(128):
        if i >= len(data):
            raise ValueError('Truncated DNS question')
        length = data[i]
        i += 1
        if length == 0:
            break
        if length & 0xc0:
            raise ValueError('DNS compression not supported in question')
        if i + length > len(data):
            raise ValueError('Truncated DNS label')
        labels.append(data[i:i + length].decode('ascii').lower())
        i += length
    else:
        raise ValueError('Too many DNS labels')
    if i + 4 > len(data):
        raise ValueError('Missing DNS question type')
    qtype, qclass = struct.unpack_from('!HH', data, i)
    return '.'.join(labels), qtype, qclass, data[12:i + 4]


def dns_reply(data, bind_ip_packed, test_hosts):
    hostname, qtype, qclass, question = parse_question(data)
    # Never look up or forward external DNS records. We answer only the
    # configured connectivity-check address(es); all other names fail locally.
    valid = hostname in test_hosts
    flags = 0x8180 if valid else 0x8183  # Response, recursion available, NXDOMAIN on others
    answer = b''
    if valid and qtype == 1 and qclass == 1:  # IPv4 A record
        answer = b'\xc0\x0c' + struct.pack('!HHIH', 1, 1, 0, 4) + bind_ip_packed
    header = data[:2] + struct.pack('!HHHHH', flags, 1, int(bool(answer)), 0, 0)
    return header + question + answer, hostname, qtype, valid


class DNSHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        try:
            response, name, qtype, recognized = dns_reply(data, self.server.bind_ip_packed, self.server.test_hosts)
        except (ValueError, UnicodeDecodeError, struct.error) as exc:
            self.server.log(f'DNS ignored malformed request: {exc}')
            return
        sock.sendto(response, self.client_address)
        has_answer = struct.unpack_from('!H', response, 6)[0] > 0
        if has_answer:
            self.server.log(f'DNS  {self.client_address[0]}: {name} (type {qtype}) -> {self.server.bind_ip}')
            if self.server.on_activity is not None:
                self.server.on_activity('dns', self.client_address[0])
            return
        outcome = 'no matching record' if recognized else 'BLOCKED'
        # Log the plain-text line only the first time this exact (hostname,
        # type) pair goes unanswered since the server started; every repeat
        # still reaches on_blocked so a caller can show a live count instead
        # of a wall of identical log lines for the same repeated query.
        key = (name, qtype)
        if key not in self.server.seen_unanswered:
            self.server.seen_unanswered.add(key)
            label = describe(name) if outcome == 'BLOCKED' else None
            suffix = f' ({label})' if label else ''
            self.server.log(f'DNS  {self.client_address[0]}: {name} (type {qtype}) -> {outcome}{suffix}')
        if self.server.on_blocked is not None:
            self.server.on_blocked(name, qtype, self.client_address[0], outcome)


class ClientRestriction:
    allowed_client_ips = None
    on_activity = None

    def verify_request(self, request, client_address):
        return self.allowed_client_ips is None or client_address[0] in self.allowed_client_ips


class ExclusiveAddressServer:
    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class DNSServer(ExclusiveAddressServer, ClientRestriction, socketserver.ThreadingUDPServer):
    daemon_threads = True
    test_hosts = frozenset({SWITCH2_HOST})
    on_blocked = None


class WebHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    timeout = 3

    def do_GET(self):
        host = self.headers.get('Host', '').split(':', 1)[0].lower()
        recognized = host in self.server.test_hosts and self.path == '/'
        if recognized:
            body = b'ok'
            outcome = '200 ok'
            self.send_response(200)
            # Nintendo connection-test responses include this marker.
            # Without it, the console can classify the local endpoint as a captive portal.
            self.send_header('X-Organization', 'Nintendo')
            self.send_header('Cache-Control', 'no-cache, no-store')
        else:
            body = b'not found'
            outcome = '404 blocked'
            self.send_response(404)
        self.send_header('Content-Type', 'text/plain')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)
        self.server.log(f'HTTP {self.client_address[0]}: Host={host} {self.path} -> {outcome}')
        if recognized and self.server.on_activity is not None:
            self.server.on_activity('http', self.client_address[0])

    def log_message(self, fmt, *args):
        return


class WebServer(ClientRestriction, ThreadingHTTPServer):
    test_hosts = frozenset({SWITCH2_HOST})
    # HTTPServer turns address reuse on; Windows rejects that together with exclusive use.
    allow_reuse_address = False

    def server_bind(self):
        # Own the port outright, so a second copy of the app (or anything else) cannot
        # bind over it and silently take the console's requests.
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # HTTPServer.server_bind resolves a hostname that the responder never uses.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class DiagnosticUDPHandler(socketserver.BaseRequestHandler):
    """Logs a UDP datagram and never replies to it."""

    def handle(self):
        _data, _sock = self.request
        port = self.server.server_address[1]
        self.server.log(f'DIAG {self.client_address[0]}: UDP {port} ({self.server.label}) -> seen, no reply sent')
        if self.server.on_activity is not None:
            self.server.on_activity(f'diag:udp:{port}', self.client_address[0], self.server.label)


class DiagnosticTCPHandler(socketserver.BaseRequestHandler):
    """Logs a TCP connection attempt without reading or sending any data."""

    def handle(self):
        port = self.server.server_address[1]
        self.server.log(f'DIAG {self.client_address[0]}: TCP {port} ({self.server.label}) -> '
                         'connection seen, closed without a reply')
        if self.server.on_activity is not None:
            self.server.on_activity(f'diag:tcp:{port}', self.client_address[0], self.server.label)
        # No data is read or written; the base server closes the socket once handle() returns.


class DiagnosticUDPServer(ExclusiveAddressServer, ClientRestriction, socketserver.ThreadingUDPServer):
    daemon_threads = True


class DiagnosticTCPServer(ExclusiveAddressServer, ClientRestriction, socketserver.ThreadingTCPServer):
    # Exclusive on purpose: a port a Windows service already owns must be skipped,
    # never bound over.
    daemon_threads = True
    request_queue_size = 32


CLI_BIND_NETWORKS = tuple(ipaddress.IPv4Network(cidr) for cidr in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8',
))


class Responders:
    def __init__(self, host, dns_port, http_port, log, *, allowed_client_ips=None, on_activity=None,
                 recognize_switch1=True, diagnostic_ports=DIAGNOSTIC_PORTS, on_blocked=None):
        if allowed_client_ips is not None:
            allowed_client_ips = frozenset(allowed_client_ips)
        test_hosts = frozenset({SWITCH2_HOST} | ({SWITCH1_HOST} if recognize_switch1 else set()))
        self.dns = DNSServer((host, dns_port), DNSHandler)
        try:
            self.http = WebServer((host, http_port), WebHandler)
        except OSError:
            self.dns.server_close()
            raise
        self.dns.bind_ip = host
        self.dns.bind_ip_packed = ipaddress.IPv4Address(host).packed
        self.dns.seen_unanswered = set()
        self.dns.on_blocked = on_blocked
        for server in (self.dns, self.http):
            server.log = log
            server.allowed_client_ips = allowed_client_ips
            server.on_activity = on_activity
            server.test_hosts = test_hosts
        self.threads = []

        self.diagnostics = []
        for transport, port, diag_label in diagnostic_ports or ():
            if port in (dns_port, http_port):
                continue  # never shadow the real DNS/HTTP listeners
            try:
                if transport == 'udp':
                    diag_server = DiagnosticUDPServer((host, port), DiagnosticUDPHandler)
                elif transport == 'tcp':
                    diag_server = DiagnosticTCPServer((host, port), DiagnosticTCPHandler)
                else:
                    continue
            except OSError as exc:
                log(f'Diagnostic listener for {diag_label} ({transport.upper()} {port}) skipped: {exc}')
                continue
            diag_server.log = log
            diag_server.allowed_client_ips = allowed_client_ips
            diag_server.on_activity = on_activity
            diag_server.label = diag_label
            self.diagnostics.append(diag_server)

    def start(self):
        for server in (self.dns, self.http, *self.diagnostics):
            thread = threading.Thread(
                target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True
            )
            thread.start()
            self.threads.append((server, thread))

    def close(self):
        for server, thread in self.threads:
            server.shutdown()
            thread.join()
        self.dns.server_close()
        self.http.server_close()
        for server in self.diagnostics:
            server.server_close()


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Switch 2 local-only DNS + HTTP test responder')
    parser.add_argument('--host', default='192.168.77.1', help='Local Windows Ethernet IPv4')
    parser.add_argument('--dns-port', type=int, default=53)
    parser.add_argument('--http-port', type=int, default=80)
    parser.add_argument('--no-switch1', action='store_true',
                         help='Only answer the Switch 2 test hostname, not the original Switch one')
    parser.add_argument('--no-diagnostics', action='store_true',
                         help='Skip the extra listen-only ports used to confirm nothing else is reached')
    args = parser.parse_args()
    try:
        bind_address = ipaddress.IPv4Address(args.host)
    except ValueError:
        parser.error('Give a concrete IPv4 address for --host')
    # is_private alone also accepts 0.0.0.0, which binds every adapter, so require a
    # concrete address in an ordinary private LAN range or loopback.
    if bind_address.is_unspecified or not any(bind_address in network for network in CLI_BIND_NETWORKS):
        parser.error('Bind to one concrete private LAN or loopback IPv4 address (not 0.0.0.0)')
    try:
        responders = Responders(
            args.host, args.dns_port, args.http_port, lambda line: print(line, flush=True),
            recognize_switch1=not args.no_switch1,
            diagnostic_ports=() if args.no_diagnostics else DIAGNOSTIC_PORTS,
        )
    except OSError as exc:
        print(f'Cannot bind local server: {exc}')
        print('Confirm the Ethernet address is correct and ports 53/UDP and 80/TCP are unused.')
        return 1
    try:
        responders.start()
        print('Local-only Switch 2 connection-test responders running.')
        print(f'DNS  UDP {args.host}:{args.dns_port} (no internet forwarding)')
        print(f'HTTP TCP {args.host}:{args.http_port}')
        print('Expected Nintendo Switch 2 DNS name: ' + SWITCH2_HOST)
        if responders.diagnostics:
            ports = ', '.join(f"{s.label} {s.server_address[1]}" for s in responders.diagnostics)
            print('Listen-only diagnostic ports (never answer, log only): ' + ports)
        print('Press Ctrl+C to stop. The server does not change Windows network settings.')
        while True:
            threading.Event().wait(3600)
    except KeyboardInterrupt:
        print('\nStopping local servers...')
    finally:
        responders.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
