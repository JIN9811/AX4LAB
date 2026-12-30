"""Local HTTP boundary. Robot operations delegate to existing ROS coordinators."""
import argparse
from contextlib import contextmanager
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import mimetypes
from pathlib import Path
import secrets
import signal
import threading
import time
from urllib.parse import urlsplit, parse_qs, unquote
from .model import CATALOG, GROUPS, ARMS, validate, to_xml, from_xml, InvalidTask
from . import vla, skill_api
from .auto_reset import AutoReset
from .store import TaskStore, Conflict
from .stl_library import StlLibrary, MAX_STL_BYTES
from .runs import RunController
from .task_calls import call_revisions
from .connector import ConnectorUnavailable, GRASP_BACKENDS, GRASP_LOAD_PATHS, camera_args, capture_args, recovery_args
from .mtc_graph import load_transfer_graph
from .target_gateway import BackendTransport, GatewayError, RawBody, TARGETS

MAX_BODY = 1048576


def make_server(address, store, runs, runtime, static_dir, *, restart_bt=None, target_transport=None):
    token = secrets.token_urlsafe(32)
    static_dir = Path(static_dir).resolve()
    stls = StlLibrary(store.path / 'stls')
    workflow_or_grasp_change = threading.Lock()

    def status():
        backend = runtime.health()
        active = runs.current()
        if active and 'execution_recovery' in backend:
            backend = {**backend, 'execution_recovery': {
                'state': 'busy', 'recoverable': False,
                'message': '작업 또는 정지 응답이 진행 중입니다. 완료 후 복구할 수 있습니다.'}}
        return {'backend': {**backend, 'research_binding': 1, 'reconnect_supported': restart_bt is not None,
                            'recovery_supported': callable(getattr(runtime, 'recover_mtc', None))},
                'active_run': active}

    @contextmanager
    def reserve_workflow_or_grasp_change():
        if not workflow_or_grasp_change.acquire(blocking=False):
            raise Conflict('A workflow, grasp setting change or MTC reconnect is in progress.')
        try:
            yield
        finally:
            workflow_or_grasp_change.release()

    def recorder(packet):
        return skill_api.request(store.path, packet)

    collection = AutoReset(store, runs, recorder, reserve_workflow_or_grasp_change)

    class Handler(BaseHTTPRequestHandler):
        server_version = 'RebotTasks/1'
        def log_message(self, format, *args): pass
        def respond(self, code, value, content_type='application/json'):
            body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode() if content_type == 'application/json' else value if isinstance(value, bytes) else value.encode()
            self.send_response(code)
            self.send_header('Content-Type', content_type); self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store' if self.path.startswith('/api/') else 'no-cache')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers(); self.wfile.write(body)
        def body(self):
            if self.headers.get('Transfer-Encoding'): raise ValueError('Transfer encoding is unsupported.')
            length = int(self.headers.get('Content-Length', '0'))
            if length < 0 or length > MAX_BODY: raise ValueError('Request is limited to 1 MiB.')
            if not length: return {}
            def invalid_constant(value): raise ValueError('Non-finite JSON number.')
            data = json.loads(self.rfile.read(length), parse_constant=invalid_constant)
            if not isinstance(data, dict): raise ValueError('Expected a JSON object.')
            return data
        def upload_stl(self, query):
            if self.headers.get_all('Transfer-Encoding'):
                raise ValueError('STL uploads require a fixed Content-Length.')
            lengths = self.headers.get_all('Content-Length', [])
            if not lengths:
                return self.respond(411, {'error': 'Content-Length is required for STL uploads.'})
            if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal():
                raise ValueError('Expected one nonnegative integer Content-Length.')
            digits = lengths[0].lstrip('0') or '0'
            if len(digits) > len(str(MAX_STL_BYTES)) or int(digits) > MAX_STL_BYTES:
                return self.respond(413, {'error': 'STL upload exceeds 64 MiB.'})
            if self.headers.get_content_type() not in ('model/stl', 'application/octet-stream'):
                return self.respond(415, {'error': 'Send raw STL bytes as model/stl or application/octet-stream.'})
            metadata = parse_qs(query, keep_blank_values=True, strict_parsing=True)
            if set(metadata) != {'name', 'scale_to_m'} or any(len(v) != 1 for v in metadata.values()):
                raise ValueError('Provide one STL filename (name) and one unit scale (scale_to_m).')
            try:
                scale = float(metadata['scale_to_m'][0])
            except ValueError as exc:
                raise ValueError('scale_to_m must be a positive finite number.') from exc
            length = int(digits)
            mesh = self.rfile.read(length)
            if len(mesh) != length:
                raise ValueError('STL upload is shorter than Content-Length.')
            return self.respond(201, stls.add(metadata['name'][0], mesh, scale))

        def security(self, mutate):
            host = self.headers.get('Host', '')
            parsed = urlsplit('http://' + host)
            if parsed.hostname not in ('localhost', '127.0.0.1', '::1') or parsed.port != self.server.server_address[1]:
                self.respond(403, {'error': 'Use the local console address.'}); return False
            origin = self.headers.get('Origin')
            if origin and origin != 'http://' + host:
                self.respond(403, {'error': 'Cross-origin requests are not allowed.'}); return False
            if mutate and not secrets.compare_digest(self.headers.get('X-Rebot-Token', ''), token):
                self.respond(403, {'error': 'Missing session token. Reload the console.'}); return False
            return True
        def route(self, method):
            try:
                if not self.security(method not in ('GET', 'HEAD')): return
                url = urlsplit(self.path)
                path = unquote(url.path)
                parts = path.strip('/').split('/')
                # The original standalone editor sends an explicit target. Internal
                # backend calls and existing physical clients omit it, so gateway
                # calls back to this API cannot recurse or silently change target.
                target = self.headers.get('X-AX4LAB-Target')
                if target_transport and target is not None and path.startswith('/api/') and path != '/api/session':
                    if target not in TARGETS: raise ValueError('Unknown execution target.')
                    if method == 'POST' and path == '/api/grasp/stls':
                        lengths = self.headers.get_all('Content-Length', [])
                        if self.headers.get('Transfer-Encoding') or len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal():
                            raise ValueError('STL uploads require one fixed Content-Length.')
                        length = int(lengths[0])
                        if length > MAX_STL_BYTES: return self.respond(413, {'error': 'STL upload exceeds 64 MiB.'})
                        kind = self.headers.get_content_type()
                        if kind not in ('model/stl', 'application/octet-stream'):
                            return self.respond(415, {'error': 'Send raw STL bytes.'})
                        raw = self.rfile.read(length)
                        if len(raw) != length: raise ValueError('Incomplete STL upload.')
                        data = RawBody(raw, kind)
                    else:
                        data = self.body() if method != 'GET' else None
                    result = target_transport(target, method, self.path, data)
                    return self.respond(200, result.data, result.content_type) if isinstance(result, RawBody) else self.respond(200, result)
                if method == 'POST' and path == '/api/grasp/stls':
                    return self.upload_stl(url.query)
                query = parse_qs(url.query)
                data = self.body() if method in ('POST', 'PUT', 'PATCH', 'DELETE') else {}
                if method == 'GET' and path == '/api/skills/handoff':
                    run_id = query.get('run_id', [''])[0]
                    if query.get('recovery') == ['table']:
                        return self.respond(200, {'enabled': collection.table_return_enabled(run_id)})
                    view = collection.handoff(run_id, ready=query.get('ready') == ['1'])
                    return self.respond(200, {'view': view})
                if path == '/api/skills' and method in ('GET','POST'):
                    packet = {'command':'status'} if method == 'GET' else data
                    command = packet.get('command')
                    if command == 'auto_start':
                        with collection.lock, reserve_workflow_or_grasp_change():
                            health = runtime.health()
                            if health.get('mode') != 'planning' or health.get('environment','physical') != 'physical':
                                raise Conflict('Choose the physical planning target to record episodes.')
                            collection.start(packet, recorder({'command':'status'}))
                    elif command == 'auto_stop':
                        collection.stop(packet.get('id'))
                    elif command == 'arm':
                        with collection.lock:
                            if collection.status()['active']:
                                raise Conflict('Automatic collection is active.')
                            saved = store.get(packet.get('task_id'))
                            if saved['revision'] != packet.get('revision'):
                                raise Conflict('Reload the saved task before arming.')
                            if runs.current():
                                raise Conflict('Arm recording before starting the next task.')
                            return self.respond(200, recorder(packet))
                    elif command != 'status':
                        if collection.status()['active'] and command not in ('detail','frame','preview','stop'):
                            raise Conflict('Finish the collection before editing its dataset.')
                        return self.respond(200, recorder(packet))
                    return self.respond(200, dict(recorder({'command':'status'}), collection=collection.status()))
                if method == 'GET':
                    if path == '/api/session': return self.respond(200, {'token': token})
                    if path == '/api/vla/options':
                        try:
                            options = vla.request(store.path, {'command': 'options'})
                        except (OSError, ValueError):
                            options = {'state': 'offline', 'models': [], 'targets': {}}
                        return self.respond(200, options)
                    if path == '/api/status': return self.respond(200, status())
                    if path == '/api/catalog': return self.respond(200, {'nodes': CATALOG, 'groups': GROUPS, 'arms': ARMS})
                    if path == '/api/states': return self.respond(200, runtime.states())
                    if path == '/api/trajectories': return self.respond(200, runtime.trajectories())
                    if path == '/api/connector': return self.respond(200, runtime.connector())
                    if path == '/api/grasp/stls': return self.respond(200, stls.list())
                    if path == '/api/grasp/models/status': return self.respond(200, runtime.grasp_model_status())
                    if path == '/api/grasp/alignment': return self.respond(200, runtime.alignment_status())
                    if path == '/api/grasp/cameras': return self.respond(200, runtime.camera_status())
                    if path == '/api/mtc/status': return self.respond(200, runtime.mtc_transfer_status())
                    if path == '/api/mtc/recovery':
                        backend = status()['backend']
                        value = backend.get('execution_recovery', {
                            'state': 'stale', 'recoverable': False,
                            'message': '이 실행 환경은 상세 복구 상태를 제공하지 않습니다.'})
                        return self.respond(200, {**value, 'recovery_api': {
                            'method': 'POST', 'path': '/api/mtc/recover', 'body': {}}})
                    if path == '/api/mtc/transfer-graph': return self.respond(200, load_transfer_graph())
                    if path == '/api/teaching/status': return self.respond(200, runtime.teaching_status())
                    if path == '/api/recovery': return self.respond(200, runtime.recovery_status())
                    if path == '/api/tasks':
                        archived = query.get('archived', ['false'])
                        if len(archived) != 1 or archived[0] not in ('false', 'true', 'all'):
                            raise ValueError('archived must be false, true, or all.')
                        with store.lock:
                            listing = {'tasks': store.list({'false': False, 'true': True, 'all': None}[archived[0]])}
                            if archived[0] == 'all':
                                listing['projects'] = store.projects()
                        return self.respond(200, listing)
                    if path == '/api/runs': return self.respond(200, {'runs': runs.list()})
                    if len(parts) == 3 and parts[:2] == ['api', 'tasks']:
                        if query.get('resolved') == ['1']:
                            saved, calls = store.execution_snapshot(parts[2])
                            return self.respond(200, {**saved, 'call_revisions': call_revisions(calls)})
                        return self.respond(200, store.get(parts[2]))
                    if len(parts) == 4 and parts[:2] == ['api', 'tasks'] and parts[3] == 'xml': return self.respond(200, to_xml(store.get(parts[2])['task']), 'application/xml')
                    if len(parts) == 3 and parts[:2] == ['api', 'runs']: return self.respond(200, runs.get(parts[2]))
                    if not path.startswith('/api/'):
                        file = (static_dir / path.lstrip('/')).resolve()
                        if not file.is_relative_to(static_dir): raise FileNotFoundError()
                        if path == '/': file = static_dir / 'index.html'
                        if file.is_file(): return self.respond(200, file.read_bytes(), mimetypes.guess_type(file)[0] or 'application/octet-stream')
                elif method == 'PATCH' and path == '/api/recovery/config':
                    recovery_args(data,config=True)
                    return self.respond(200,runtime.configure_recovery(data['enabled']))
                elif method == 'POST' and path == '/api/grasp/alignment':
                    with collection.lock, reserve_workflow_or_grasp_change():
                        if runs.current() or collection.state['active']:
                            raise Conflict('Finish the active task or recording before aligning')
                        result = runtime.align_printers(data)
                    return self.respond(202, result)
                elif method == 'PATCH' and len(parts) == 4 and parts[:3] == ['api', 'grasp', 'cameras']:
                    mode = camera_args(parts[3], data)
                    with reserve_workflow_or_grasp_change():
                        if runs.current():
                            raise Conflict('Finish the current workflow before changing cameras.')
                        result = runtime.configure_camera(parts[3], mode)
                    return self.respond(200, result)
                elif method == 'PUT' and len(parts) == 3 and parts[:2] == ['api', 'tasks']:
                    saved = store.save(parts[2], data['task'], data['revision'], project_id=data.get('project_id'))
                    if hasattr(store, 'refresh_hints'):
                        store.refresh_hints()
                    return self.respond(200, saved)
                elif method == 'DELETE' and len(parts) == 3 and parts[:2] == ['api', 'tasks']:
                    runs.mutate_task(parts[2], int(query['revision'][0]), 'delete'); return self.respond(200, {'deleted': True})
                elif method == 'DELETE' and len(parts) == 4 and parts[:3] == ['api', 'grasp', 'stls']:
                    if data:
                        raise ValueError('Deleting an STL requires an empty request body.')
                    stls.delete(parts[3])
                    return self.respond(200, {'deleted': parts[3]})
                elif method == 'POST':
                    if path == '/api/tasks/projects':
                        if not isinstance(data, dict):
                            raise ValueError('Expected a project operation.')
                        return self.respond(200, store.edit_projects(data))
                    if path == '/api/grasp/specimen/reset':
                        if data:
                            raise ValueError('Specimen reset requires an empty request body.')
                        with reserve_workflow_or_grasp_change():
                            if runs.current():
                                raise Conflict('Finish stopping the active task before resetting its specimen.')
                            return self.respond(200, runtime.reset_specimen())
                    if path == '/api/mtc/recover':
                        if data:
                            raise ValueError('MTC recovery requires an empty request body.')
                        if not callable(getattr(runtime, 'recover_mtc', None)):
                            raise ConnectorUnavailable('This runtime does not support MTC recovery.')
                        with reserve_workflow_or_grasp_change():
                            if runs.current():
                                raise Conflict('Finish stopping the active task before recovery.')
                            recovery = runtime.recover_mtc()
                            return self.respond(200, {**status(), 'recovery': recovery})
                    if path == '/api/mtc/reconnect':
                        if data:
                            raise ValueError('MTC reconnect requires an empty request body.')
                        if restart_bt is None:
                            raise ConnectorUnavailable('This console does not manage its BT.ROS2 runtime.')
                        with reserve_workflow_or_grasp_change():
                            if not runtime.health()['connected']:
                                if runs.current() or not runtime.can_restart_bt():
                                    raise Conflict('Finish or resolve the current task before reconnecting MTC.')
                                restart_bt()
                            return self.respond(200, status())
                    if len(parts) == 5 and parts[:3] == ['api', 'grasp', 'stls'] and parts[4] == 'apply':
                        if data:
                            raise ValueError('Applying an STL requires an empty request body.')
                        with reserve_workflow_or_grasp_change():
                            if runs.current():
                                raise Conflict('Finish the current workflow before applying an STL.')
                            try:
                                result = runtime.apply_grasp_stl(parts[3])
                            except FileNotFoundError as exc:
                                return self.respond(404, {'error': str(exc) or 'STL not found.'})
                        return self.respond(200, result)
                    if parts[:3] == ['api', 'grasp', 'models']:
                        operation = '/'.join(parts[3:])
                        if operation == 'backend':
                            if set(data) != {'backend'} or data['backend'] not in GRASP_BACKENDS:
                                raise ValueError('Provide one supported grasp backend.')
                            operation = 'backend/' + data['backend']
                        elif operation in GRASP_LOAD_PATHS:
                            if data: raise ValueError('Model changes require an empty request body.')
                        else:
                            raise FileNotFoundError()
                        with reserve_workflow_or_grasp_change():
                            if runs.current(): raise Conflict('Finish the current workflow before changing the grasp model.')
                            result = runtime.change_grasp_model(operation)
                        return self.respond(200, result)
                    if path in ('/api/recovery/start','/api/recovery/cancel'):
                        recovery_args(data)
                        result=runtime.start_recovery() if path.endswith('/start') else runtime.cancel_recovery()
                        return self.respond(200,result)
                    if len(parts) == 4 and parts[:2] == ['api', 'tasks'] and parts[3] in ('archive', 'restore'):
                        return self.respond(200, runs.mutate_task(parts[2], data['revision'], parts[3]))
                    if path in ('/api/teaching/pose', '/api/teaching/trajectory'):
                        capture_args(data, recording=path.endswith('/trajectory'))
                        with runs.lock:
                            if runs.current() and data.get('action') not in ('stop', 'cancel'):
                                raise Conflict('Finish or cancel the current workflow before capture.')
                            result = runtime.save_pose(data['name'], data['arm']) if path.endswith('/pose') else runtime.record_trajectory(data['action'], data.get('name', ''), data.get('arm', ''))
                        return self.respond(200, result)
                    if path == '/api/validate':
                        draft = data.get('draft', False)
                        if type(draft) is not bool: raise ValueError('draft must be a boolean.')
                        try:
                            task = data['task']
                            if not draft:
                                validate(task)
                                task, _ = store.resolve(task)
                            return self.respond(200, {'valid': True, 'errors': [], 'xml': to_xml(task, require_mtc_path=not draft)})
                        except InvalidTask as exc: return self.respond(200, {'valid': False, 'errors': exc.errors, 'xml': ''})
                    if path == '/api/import':
                        if data['format'] == 'xml': task = from_xml(data['content'])
                        elif data['format'] == 'json': task = json.loads(data['content']); validate(task)
                        else: raise ValueError('Unsupported import format.')
                        return self.respond(200, {'task': task})
                    if path == '/api/runs':
                        with reserve_workflow_or_grasp_change():
                            if collection.status()['active']:
                                raise Conflict('Automatic collection is active.')
                            context = {'research': data['research']} if 'research' in data else {}
                            if 'call_revisions' in data:
                                context['expected_calls'] = data['call_revisions']
                            if 'scene_retry' in data:
                                if not data['scene_retry'] or 'research' not in data:
                                    raise Conflict('Expected reviewed research run.')
                                context['scene_retry'] = data['scene_retry']
                            if 'empty_pick' in data:
                                if 'research' in data or not isinstance(data['empty_pick'],str):
                                    raise Conflict('Empty-hand start is for manual pickup runs only.')
                                context['empty_pick'] = data['empty_pick']
                            run = runs.start(data['task_id'], data['revision'], data['mode'], **context)
                        return self.respond(200, run)
                    if len(parts) == 4 and parts[:2] == ['api', 'runs']:
                        if parts[3] == 'instruction':
                            return self.respond(200, runs.change_instruction(parts[2], data))
                        if parts[3] in ('pause', 'resume'):
                            if data:
                                raise ValueError('Pause and resume require an empty request body.')
                            return self.respond(200, runs.set_paused(parts[2], parts[3] == 'pause'))
                        if parts[3] == 'cancel': return self.respond(200, runs.cancel(parts[2]))
                        if parts[3] == 'resolve': return self.respond(200, runs.resolve(parts[2]))
                self.respond(404, {'error': 'Not found.'})
            except GatewayError as exc: self.respond(exc.status, {'error': str(exc)})
            except Conflict as exc: self.respond(409, {'error': str(exc)})
            except ConnectorUnavailable as exc: self.respond(503, {'error': str(exc)})
            except FileNotFoundError: self.respond(404, {'error': 'Not found.'})
            except (ValueError, KeyError, TypeError, IndexError, RecursionError) as exc: self.respond(400, {'error': str(exc), 'details': getattr(exc, 'errors', [])})
            except (BrokenPipeError, ConnectionResetError): pass
            except Exception:
                import traceback; traceback.print_exc()
                self.respond(500, {'error': 'Internal error; inspect console service logs.'})
        def do_GET(self): self.route('GET')
        def do_POST(self): self.route('POST')
        def do_PUT(self): self.route('PUT')
        def do_PATCH(self): self.route('PATCH')
        def do_DELETE(self): self.route('DELETE')
        def do_OPTIONS(self): self.respond(403, {'error': 'Cross-origin requests are not allowed.'})
    class ConsoleServer(ThreadingHTTPServer):
        feedback_worker = None

        def service_actions(self):
            # Keep HTTP, ROS callbacks and recording responsive during service waits.
            pending = getattr(runtime, 'idle_feedback_due', None)
            if (not callable(pending) or not pending() or collection.status()['active']
                    or (self.feedback_worker and self.feedback_worker.is_alive()) or runs.current()):
                return
            self.feedback_worker = threading.Thread(target=self._recover_feedback,
                                                    name='mtc-can-recovery', daemon=True)
            self.feedback_worker.start()

        def _recover_feedback(self):
            try:
                with reserve_workflow_or_grasp_change():
                    if not runs.current() and not collection.status()['active']:
                        runtime.recover_idle_feedback()
            except Conflict:
                return  # A concurrent user or workflow operation owns the lease.
            except ConnectorUnavailable as error:
                logging.getLogger(__name__).info('CAN recovery waiting: %s', error)

    server = ConsoleServer(address, Handler); server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--host', default='127.0.0.1'); parser.add_argument('--port', type=int, default=8787); parser.add_argument('--data', type=Path, required=True); parser.add_argument('--static', type=Path, required=True); parser.add_argument('--mode', choices=['simulation','planning'], required=True)
    parser.add_argument('--bt-config', type=Path)
    args = parser.parse_args()
    args.data.mkdir(parents=True, exist_ok=True)
    owner = (args.data / '.lock').open('w')
    fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
    from .bt_process import BtProcess
    from .ros_runtime import RosRuntime
    runtime = RosRuntime(args.mode)
    store = TaskStore(args.data); runs = RunController(store, runtime)
    if args.mode == "planning" and args.bt_config:
        import os
        from .native_hints import refresh
        os.environ["REBOT_NATIVE_HINTS"] = str(args.data / ".native-hints.json")
        store.refresh_hints = lambda: refresh(store)
        store.refresh_hints()
    bt = BtProcess(args.bt_config) if args.bt_config else None
    def reconnect():
        try:
            bt.restart()
        except (OSError, RuntimeError) as exc:
            raise ConnectorUnavailable('Could not start the BT.ROS2 runtime. Check console logs.') from exc
        runtime.invalidate_bt_info()
        deadline = time.monotonic() + 12
        while bt.running() and time.monotonic() < deadline:
            if runtime.health()['connected']:
                return
            time.sleep(.1)
        raise ConnectorUnavailable('BT.ROS2 did not respond after a restart. Check console logs and retry.')
    server = make_server((args.host, args.port), store, runs, runtime, args.static,
                         restart_bt=reconnect if bt else None,
                         target_transport=BackendTransport(gateway=True) if args.mode == 'planning' and args.port == 8787 else None)
    stopped = threading.Event()
    def stop(*_):
        if stopped.is_set(): return
        stopped.set(); threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGINT, stop); signal.signal(signal.SIGTERM, stop)
    try:
        if bt:
            bt.restart()
        print(f'Rebot Tasks: http://localhost:{args.port}/ ({args.mode})', flush=True)
        server.serve_forever(poll_interval=.2)
    finally:
        current = runs.current()
        if current and current['status'] != 'UNKNOWN':
            runs.cancel(current['id'])
            deadline = time.monotonic() + 15
            while runs.current() and time.monotonic() < deadline: time.sleep(.1)
        if runs.current(): runs._done(runs.current()['id'], 'UNKNOWN', 'Console stopped before a terminal runtime result.')
        server.server_close()
        if bt:
            bt.close()
        runtime.close(); owner.close()

if __name__ == '__main__': main()
