"""Small standard-library client for the AX4LAB GUI connector API v1."""
import json
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from .model import valid_id
from .connector import recovery_args

class ConnectorClient:
    def __init__(self, base_url='http://127.0.0.1:8787', timeout=15):
        parsed = urlsplit(base_url)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('Use an HTTP(S) connector address without credentials or query.')
        self.base_url = base_url.rstrip('/'); self.timeout = timeout

    def request(self, path, method='GET', data=None):
        if not path.startswith('/') or path.startswith('//'): raise ValueError('Expected an API-relative path.')
        headers = {}
        if method != 'GET': headers['X-Rebot-Token'] = self.request('/session')['token']
        payload = None
        if data is not None:
            payload = json.dumps(data, allow_nan=False).encode(); headers['Content-Type'] = 'application/json'
        try:
            with urlopen(Request(self.base_url + '/api' + path, data=payload, headers=headers, method=method), timeout=self.timeout) as response:
                raw = response.read().decode()
                return json.loads(raw) if 'application/json' in response.headers.get('Content-Type', '') else raw
        except HTTPError as exc:
            try: message = json.loads(exc.read())['error']
            except Exception: message = str(exc)
            raise RuntimeError(message) from exc

    def info(self): return self.request('/connector')
    def status(self): return self.request('/teaching/status')
    def poses(self): return self.request('/states')
    def recordings(self): return self.request('/trajectories')
    def save_pose(self, name, arm='both'): return self.request('/teaching/pose', 'POST', {'name': name, 'arm': arm})
    def start_recording(self, name, arm='both'): return self.request('/teaching/trajectory', 'POST', {'action': 'start', 'name': name, 'arm': arm})
    def stop_recording(self): return self.request('/teaching/trajectory', 'POST', {'action': 'stop'})
    def cancel_recording(self): return self.request('/teaching/trajectory', 'POST', {'action': 'cancel'})
    def recovery_status(self): return self.request('/recovery')
    def mtc_recovery_status(self): return self.request('/mtc/recovery')
    def recover_mtc(self): return self.request('/mtc/recover', 'POST', {})
    def configure_recovery(self, enabled):
        data=recovery_args({'enabled':enabled},config=True)
        return self.request('/recovery/config','PATCH',data)
    def start_recovery(self): return self.request('/recovery/start','POST',{})
    def cancel_recovery(self): return self.request('/recovery/cancel','POST',{})
    def tasks(self, archived=False):
        if archived is False: path = '/tasks'
        elif archived is True: path = '/tasks?archived=true'
        elif archived == 'all': path = '/tasks?archived=all'
        else: raise ValueError('archived must be False, True, or all.')
        return self.request(path)
    def archive_task(self, task_id, revision):
        valid_id(task_id)
        return self.request('/tasks/' + task_id + '/archive', 'POST', {'revision': revision})
    def restore_task(self, task_id, revision):
        valid_id(task_id)
        return self.request('/tasks/' + task_id + '/restore', 'POST', {'revision': revision})
    def history(self): return self.request('/runs')
    def run(self, task_id, revision, mode):
        valid_id(task_id)
        return self.request('/runs', 'POST', {'task_id': task_id, 'revision': revision, 'mode': mode})
    def cancel_run(self, run_id):
        valid_id(run_id)
        return self.request('/runs/' + run_id + '/cancel', 'POST', {})
    def result(self, run_id):
        valid_id(run_id)
        return self.request('/runs/' + run_id)
