"""Local recorder transport tests. No robot or recorder is started."""
import json
import socket
from threading import Thread

import pytest

from rebot_tasks import skill_api


@pytest.mark.parametrize('chunked', [True, False])
def test_recorder_large_status_roundtrip(chunked):
    payload = json.dumps({'state': 'idle', 'data': 'A' * 159000}).encode()
    client, server = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with client, server:
        client.settimeout(2)
        worker = Thread(target=skill_api.send_reply, args=(server, payload), kwargs={'chunked': chunked})
        worker.start()
        assert skill_api._receive(client) == json.loads(payload)
        worker.join(2)
        assert not worker.is_alive()


@pytest.mark.parametrize('op', ['status', 'arm', 'stop', 'export'])
def test_only_retry_lost_status_reply(tmp_path, monkeypatch, op):
    attempts = []
    class Connection:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def settimeout(self, _): pass
        def connect(self, _): pass
        def sendall(self, raw): attempts.append(json.loads(raw)['command'])
        def recv(self, _): return b'' if len(attempts)==1 else b'{"state":"idle"}'
    monkeypatch.setattr(socket, 'socket', lambda *args: Connection())
    if op == 'status':
        assert skill_api.request(tmp_path, {'command': op})['state'] == 'idle'
        assert attempts == ['status', 'status']
    else:
        with pytest.raises(ValueError, match='unavailable'):
            skill_api.request(tmp_path, {'command': op})
        assert attempts == [op]
