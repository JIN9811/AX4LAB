"""The original console is the only editor; target routing never changes tasks."""
import http.client
import json
import threading
from contextlib import contextmanager

from rebot_tasks.server import make_server
from rebot_tasks.target_gateway import GatewayError, RawBody, make_gateway
from rebot_tasks.store import TaskStore
from rebot_tasks.runs import RunController
from test_runs import Runtime


@contextmanager
def serving(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown(); server.server_close(); thread.join()


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection('127.0.0.1', port)
    conn.request(method, path, body, headers or {})
    response = conn.getresponse()
    result = response.status, dict(response.getheaders()), response.read()
    conn.close()
    return result


def test_original_console_targets_keep_local_auth_and_backend_api(tmp_path):
    calls = []
    def forward(target, method, path, body=None):
        calls.append((target, method, path, body))
        return {'targets': {'physical': {}, 'isaac': {}}, 'execution_target': target}
    store = TaskStore(tmp_path); runtime = Runtime()
    server = make_server(('127.0.0.1', 0), store, RunController(store, runtime),
                         runtime, tmp_path, target_transport=forward)
    with serving(server) as port:
        headers = {'X-AX4LAB-Target': 'isaac'}
        result = request(port, 'GET', '/api/status', headers=headers)
        assert json.loads(result[2])['execution_target'] == 'isaac'
        assert 'targets' not in json.loads(request(port, 'GET', '/api/status')[2])
        assert request(port, 'POST', '/api/runs', '{}', headers)[0] == 403
        token = json.loads(request(port, 'GET', '/api/session', headers=headers)[2])['token']
        headers['X-Rebot-Token'] = token
        assert request(port, 'POST', '/api/runs', '{}', headers)[0] == 200
        assert calls == [('isaac', 'GET', '/api/status', None), ('isaac', 'POST', '/api/runs', {})]
        assert request(port, 'POST', '/api/runs', '{}', headers | {'Origin': 'https://example.org'})[0] == 403
        assert request(port, 'GET', '/api/status', headers={'X-AX4LAB-Target': 'unknown'})[0] == 400


def test_disconnected_target_does_not_fall_back_and_binary_upload_is_preserved(tmp_path):
    received = []
    def forward(target, method, path, body=None):
        if method == 'GET': raise GatewayError(503, 'Gateway offline')
        received.append(body)
        return {'uploaded': True}
    store = TaskStore(tmp_path); runtime = Runtime()
    server = make_server(('127.0.0.1', 0), store, RunController(store, runtime),
                         runtime, tmp_path, target_transport=forward)
    with serving(server) as port:
        headers = {'X-AX4LAB-Target': 'isaac'}
        assert request(port, 'GET', '/api/status', headers=headers)[0] == 503
        token = json.loads(request(port, 'GET', '/api/session')[2])['token']
        data = b'raw STL\0\xff'
        assert request(port, 'POST', '/api/grasp/stls?name=x.stl&scale_to_m=1', data,
                       headers | {'X-Rebot-Token': token, 'Content-Type': 'model/stl'})[0] == 200
        assert isinstance(received[0], RawBody) and received[0].data == data


def test_old_gateway_editor_redirects_to_original_console_preserving_deep_link(tmp_path):
    with serving(make_gateway(('127.0.0.1', 0), None, tmp_path,
                              editor_url='http://127.0.0.1:8787')) as port:
        code, headers, _ = request(port, 'GET', '/?new=mtc&target=isaac')
        assert code == 302
        assert headers['Location'] == 'http://127.0.0.1:8787/?new=mtc&target=isaac'
