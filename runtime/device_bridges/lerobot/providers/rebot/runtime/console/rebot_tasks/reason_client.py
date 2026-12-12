"""Shared advisory vision service. Does not dispatch robot operations."""
import json
import urllib.error
import urllib.request


def reason_request(target, method, path, body=None):
    from .target_gateway import GatewayError
    base = 'http://127.0.0.1:8791'
    if target not in ('physical', 'isaac') or not path.startswith('/api/reason/'):
        raise GatewayError(400, 'Invalid Reason 2 target/path.')
    if body and ('target' in body and body['target'] != target):
        raise GatewayError(400, 'Reason 2 request target differs from selected target.')
    headers = {'X-AX4LAB-Target': target, 'Content-Type': 'application/json'}
    try:
        if method != 'GET':
            with urllib.request.urlopen(base + '/api/session', timeout=3) as response:
                headers['X-Rebot-Token'] = json.load(response)['token']
        request = urllib.request.Request(base + path, method=method, headers=headers,
            data=None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read()).get('error', str(exc))
        except ValueError:
            message = str(exc)
        raise GatewayError(exc.code, message) from exc
    except (OSError, ValueError) as exc:
        raise GatewayError(503, 'Reason 2 is unavailable. Run ax4lab-reason2 start. ' + str(exc)) from exc
