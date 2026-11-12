"""Direct, PC-side checks of the local Switch 2 DNS and HTTP responder."""

from __future__ import annotations

import http.client
import secrets
import socket
import struct
from threading import Event

from switch2_offline_dns_http import SWITCH2_HOST


TIMEOUT_SECONDS = 3
BLOCKED_HOST = 'offline-check.invalid'


def _query_dns(host, port, name):
    transaction = secrets.token_bytes(2)
    labels = name.encode('ascii').split(b'.')
    question = b''.join(bytes([len(label)]) + label for label in labels)
    question += b'\x00' + struct.pack('!HH', 1, 1)  # A, IN
    request = transaction + struct.pack('!HHHHH', 0x0100, 1, 0, 0, 0) + question

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(TIMEOUT_SECONDS)
        sock.bind((host, 0))
        sock.connect((host, port))
        sock.send(request)
        response = sock.recv(512)

    reply_id, flags, question_count, answer_count, _, _ = struct.unpack_from(
        '!2sHHHHH', response
    )
    answer_offset = 12 + len(question)
    # Require the response bit, a standard query opcode, and no truncation.
    if (reply_id != transaction or (flags & 0xfa00) != 0x8000 or question_count != 1
            or response[12:answer_offset] != question):
        raise ValueError('Received an invalid DNS response')
    return flags & 0x000f, answer_count, response[answer_offset:]


def _check_address(host, port):
    rcode, answer_count, answer = _query_dns(host, port, SWITCH2_HOST)
    if rcode != 0 or answer_count != 1:
        raise ValueError(f'Expected one A record, got {answer_count} answers (rcode {rcode})')

    name, kind, record_class, _, length, address = struct.unpack_from('!HHHIH4s', answer)
    if (name, kind, record_class, length) != (0xc00c, 1, 1, 4):
        raise ValueError('Received an invalid IPv4 A record')
    actual_address = socket.inet_ntoa(address)
    if actual_address != host:
        raise ValueError(f'Expected {host}, got {actual_address}')
    return actual_address


def _check_blocked_name(host, port):
    rcode, answer_count, _ = _query_dns(host, port, BLOCKED_HOST)
    if rcode != 3 or answer_count != 0:
        raise ValueError(f'Expected NXDOMAIN, got rcode {rcode} with {answer_count} answers')
    return 'NXDOMAIN'


def _check_http(host, port):
    connection = http.client.HTTPConnection(
        host, port, timeout=TIMEOUT_SECONDS, source_address=(host, 0)
    )
    try:
        connection.request('GET', '/', headers={'Host': SWITCH2_HOST, 'Connection': 'close'})
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f'Expected status 200, got {response.status}')
            if response.getheader('X-Organization') != 'Nintendo':
                raise ValueError('Expected X-Organization header with value Nintendo')
            if response.read(3) != b'ok':
                raise ValueError('Expected the exact body "ok"')
    finally:
        connection.close()
    return '200 OK, X-Organization: Nintendo, body "ok"'


def run_checks(host, dns_port, http_port, log, *, cancelled: Event | None = None,
               on_result=None) -> bool:
    """Return True when all checks pass, or False on failure or cancellation.

    on_result, when given, is called for each check with (ok, label, detail): a
    structured feed for a caller that shows the checks as a list, not only a log.
    """
    if cancelled is not None and cancelled.is_set():
        return False
    try:
        socket.inet_pton(socket.AF_INET, host)
    except OSError:
        log(f'FAIL  Invalid local IPv4 address: {host}')
        if on_result is not None:
            on_result(False, 'Local IPv4 address', f'Invalid local IPv4 address: {host}')
        return False

    checks = (
        (f'DNS {SWITCH2_HOST}', _check_address, dns_port),
        (f'DNS {BLOCKED_HOST}', _check_blocked_name, dns_port),
        (f'HTTP {SWITCH2_HOST}', _check_http, http_port),
    )
    passed = True
    for label, check, port in checks:
        if cancelled is not None and cancelled.is_set():
            return False
        try:
            detail = check(host, port)
            ok = True
        except (OSError, ValueError, struct.error, http.client.HTTPException) as exc:
            detail = str(exc)
            ok = False
            passed = False
        if cancelled is not None and cancelled.is_set():
            return False
        log(f'PASS  {label}: {detail}' if ok else f'FAIL  {label}: {detail}')
        if on_result is not None:
            on_result(ok, label, detail)
    return passed
