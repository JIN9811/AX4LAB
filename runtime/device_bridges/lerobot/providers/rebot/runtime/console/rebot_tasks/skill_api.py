"""The physical skills channel only carries recording and offline artifact requests."""
import json
import socket
import time

from .vla import socket_path

SOCKET = 'skills.sock'
MAX = 160_000
_CHUNK = 8192


def send_reply(sock, payload, *, chunked=False):
    """Keep large catalogue replies out of high-order socket allocations."""
    if chunked and len(payload) > _CHUNK:
        sock.sendall(b'\0' + len(payload).to_bytes(4, 'big'))
        for start in range(0, len(payload), _CHUNK):
            sock.sendall(payload[start:start + _CHUNK])
    else:
        sock.sendall(payload)


def _receive(sock):
    # Old stations return a single unframed JSON packet.
    data = sock.recv(MAX)
    if len(data) == 5 and data.startswith(b'\0'):
        size = int.from_bytes(data[1:], 'big')
        if not 0 < size <= MAX:
            raise ValueError('Invalid recording reply size.')
        data = bytearray()
        while len(data) < size:
            block = sock.recv(_CHUNK)
            if not block or len(data)+len(block) > size:
                raise ConnectionError('Incomplete recording reply.')
            data.extend(block)
    if not data:
        raise ConnectionError('Empty recording reply.')
    return json.loads(data)


def request(folder, packet):
    command = packet.get('command')
    if command not in ('status','arm','stop','preview','detail','frame','label','export','archive','restore'):
        raise ValueError('Unknown recording operation')
    raw = json.dumps(dict(packet, _chunked_reply=True), ensure_ascii=False, allow_nan=False).encode()
    if len(raw)>MAX:
        raise ValueError('Recording request too large')
    # Reading station status is idempotent. A lost ACK for arm/export/stop
    # must never cause another dispatch.
    for attempt in range(3):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock, socket_path(folder, SOCKET) as path:
                sock.settimeout(3)
                sock.connect(path)
                sock.sendall(raw)
                reply = _receive(sock)
            break
        except (OSError, json.JSONDecodeError) as exc:
            if command != 'status':
                raise ValueError('Physical Skills recorder unavailable.') from exc
            if attempt == 2 or isinstance(exc, FileNotFoundError):
                return dict(state='offline', message='Start the Physical Skills recorder on the planning host.', takes=[])
            time.sleep(.05 * (attempt+1))
    if reply.get('error') and not reply.get('id'):
        raise ValueError(reply['error'])
    return reply
