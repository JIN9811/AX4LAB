"""Loopback reasoning API with one inference at a time and idle GPU release."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import signal
import threading
import time
from urllib.parse import urlsplit
import uuid

from .config import MODEL, PORT, PROFILES, REVISION, STATE, TARGETS, settings, weights_ready
from .engine import Engine, VllmEngine
from .observations import observe, validate_request


class Busy(RuntimeError):
    pass


class Service:
    def __init__(self, state=STATE, engine=None, ready=weights_ready):
        self.state = Path(state)
        self.state.mkdir(parents=True, exist_ok=True)
        config = settings()
        self.engine = engine or (VllmEngine() if config['backend'] == 'vllm' else Engine())
        self.ready = ready
        self.lock = threading.Lock()
        self.active = None
        self.last_used = time.monotonic()
        self.last_error = None
        self.idle_timeout = config['idle_unload_s']
        self.warming = False

    def status(self):
        loaded = self.engine.model is not None
        return {'service': 'ax4lab-cosmos-reason2', 'model': MODEL, 'revision': REVISION,
                'pid': os.getpid(),
                'backend': getattr(self.engine, 'backend', 'transformers'), 'warming': self.warming,
                'weights_ready': self.ready('reason2'), 'loaded': loaded,
                'loaded_model': getattr(self.engine, 'profile', None) if loaded else None,
                'models': {key: {'model': value[0], 'revision': value[1], 'weights_ready': self.ready(key)}
                           for key, value in PROFILES.items()},
                'active_job': self.active, 'last_error': self.last_error,
                'idle_unload_s': self.idle_timeout, 'advisory_only': True,
                'motion_authorized': False,
                'sources': ['isaac_camera', 'capture']}

    def warm(self):
        if not self.lock.acquire(blocking=False):
            raise Busy('An assessment or warmup is in progress.')
        self.warming = True
        self.last_error = None
        def work():
            try:
                self.engine.load('reason2')
            except Exception as exc:
                self.last_error = str(exc)
                try:
                    self.engine.unload()
                except Exception:
                    pass
            finally:
                self.last_used = time.monotonic()
                self.warming = False
                self.lock.release()
        threading.Thread(target=work, daemon=True).start()

    def save(self, job):
        folder = self.state / job['id']
        folder.mkdir(exist_ok=True)
        temporary = folder / 'job.tmp'
        temporary.write_text(json.dumps(job, ensure_ascii=False, indent=2, allow_nan=False))
        temporary.replace(folder / 'job.json')

    def get(self, ident, target):
        if not isinstance(ident, str) or len(ident) != 32 or any(c not in '0123456789abcdef' for c in ident):
            raise ValueError('Invalid job ID.')
        job = json.loads((self.state / ident / 'job.json').read_text())
        if target != job['target']:
            raise ValueError('Job belongs to a different observation target.')
        return job

    def submit(self, request):
        validate_request(request)
        if not self.ready(request.get('model', 'reason2')):
            raise RuntimeError(request.get('model', 'reason2') + ' model download is incomplete.')
        if not self.lock.acquire(blocking=False):
            raise Busy('Reason 2 is busy. Wait for the active job; requests are not queued.')
        ident = uuid.uuid4().hex
        job = {'id': ident, 'target': request['target'], 'status': 'RUNNING',
               'model_profile': request.get('model', 'reason2'),
               'created_at': time.time(), 'context': request.get('context', {}),
               'advisory_only': True, 'motion_authorized': False}
        self.active = ident
        self.last_error = None
        try:
            self.save(job)
            threading.Thread(target=self.work, args=(request, job.copy()), daemon=True).start()
        except Exception:
            self.active = None
            self.lock.release()
            raise
        return job

    def work(self, request, job):
        try:
            # Snapshot before loading the model: keep the evidence at request time.
            path, evidence = observe(request, self.state / job['id'])
            job['observation'] = evidence
            self.save(job)
            result = self.engine.assess(path, request.get('question', ''), request.get('model', 'reason2'), request.get('reasoning', False))
            job.update(status='SUCCEEDED', result=result)
        except Exception as exc:
            self.last_error = str(exc)
            job.update(status='FAILED', error=str(exc))
            raw = self.state / job['id'] / 'raw-response.json'
            if raw.exists():
                job['raw_response'] = json.loads(raw.read_text())
            # Release any partial model/CUDA allocation on failure too.
            if not isinstance(exc, ValueError):
                self.engine.unload()
        finally:
            job['finished_at'] = time.time()
            job['elapsed_s'] = round(job['finished_at'] - job['created_at'], 3)
            try:
                self.save(job)
            except (OSError, ValueError) as exc:
                self.last_error = 'Cannot save observation: ' + str(exc)
            finally:
                self.last_used = time.monotonic()
                self.active = None
                self.lock.release()

    def unload(self):
        if not self.lock.acquire(blocking=False):
            raise Busy('An assessment is in progress.')
        try:
            self.engine.unload()
        finally:
            self.lock.release()

    def maintain(self):
        while True:
            time.sleep(15)
            if self.idle_timeout and self.engine.model is not None and time.monotonic() - self.last_used > self.idle_timeout:
                try:
                    self.unload()
                except Busy:
                    pass


def make_server(address, service):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, value):
            data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(data)

        def route(self, method):
            try:
                host = self.headers.get('Host', '')
                url = urlsplit('http://' + host)
                if (url.hostname not in ('localhost', '127.0.0.1', '::1')
                        or url.port != self.server.server_port
                        or self.headers.get('Origin') not in (None, 'http://' + host)):
                    return self.respond(403, {'error': 'Use the same-origin local Reason 2 API.'})
                if method != 'GET' and not secrets.compare_digest(self.headers.get('X-Rebot-Token', ''), token):
                    return self.respond(403, {'error': 'Reload the Reason 2 session.'})
                path = urlsplit(self.path).path
                target = self.headers.get('X-AX4LAB-Target')
                if method == 'GET':
                    if path == '/api/session':
                        return self.respond(200, {'token': token})
                    if path == '/api/reason/status':
                        return self.respond(200, service.status())
                    if path.startswith('/api/reason/jobs/'):
                        return self.respond(200, service.get(path.rsplit('/', 1)[1], target))
                if method == 'POST':
                    lengths = self.headers.get_all('Content-Length', [])
                    if self.headers.get('Transfer-Encoding') or len(lengths) != 1:
                        raise ValueError('Expected one Content-Length.')
                    length = int(lengths[0])
                    if not 0 <= length <= 16384:
                        raise ValueError('Request exceeds 16 KiB.')
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ValueError('Incomplete request.')
                    body = json.loads(raw) if raw else {}
                    if not isinstance(body, dict):
                        raise ValueError('Expected a JSON object.')
                    if path == '/api/reason/assess':
                        if target not in TARGETS or body.get('target', target) != target:
                            raise ValueError('Explicit, consistent X-AX4LAB-Target is required.')
                        return self.respond(202, service.submit({**body, 'target': target}))
                    if path == '/api/reason/unload':
                        if body:
                            raise ValueError('Unload requires an empty body.')
                        service.unload()
                        return self.respond(200, service.status())
                    if path == '/api/reason/warm':
                        if body:
                            raise ValueError('Warm requires an empty body.')
                        service.warm()
                        return self.respond(202, service.status())
                self.respond(404, {'error': 'Unknown reasoning endpoint.'})
            except Busy as exc:
                self.respond(409, {'error': str(exc)})
            except FileNotFoundError:
                self.respond(404, {'error': 'Observation or job not found.'})
            except (ValueError, TypeError, KeyError) as exc:
                self.respond(400, {'error': str(exc)})
            except RuntimeError as exc:
                self.respond(503, {'error': str(exc)})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except OSError as exc:
                self.respond(503, {'error': str(exc)})

        def do_GET(self):
            self.route('GET')

        def do_POST(self):
            self.route('POST')

    server = ThreadingHTTPServer(address, Handler)
    server.daemon_threads = True
    return server


def main():
    service = Service()
    # Acquire the port before touching another instance's RUNNING job records.
    server = make_server(('127.0.0.1', PORT), service)
    # Interrupted jobs must not stay RUNNING after a service restart.
    for file in service.state.glob('*/job.json'):
        job = json.loads(file.read_text())
        if job.get('status') == 'RUNNING':
            job.update(status='FAILED', error='Reason 2 service restarted before completion.', finished_at=time.time())
            service.save(job)
    threading.Thread(target=service.maintain, daemon=True).start()
    if getattr(service.engine, 'backend', None) == 'vllm':
        service.warm()
    def terminate(*args):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    print(f'AX4LAB Cosmos Reason 2 listening on http://127.0.0.1:{PORT}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        shutdown = getattr(service.engine, 'shutdown', service.engine.unload)
        shutdown()


if __name__ == '__main__':
    main()
