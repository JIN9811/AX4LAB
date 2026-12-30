"""ROS-free readiness and bounded cleanup at the search lifecycle boundary."""
import json
import os
from pathlib import Path
import signal
import threading
import time


def read_json(path):
    try:
        value = Path(path).read_text()
        result = json.loads(value)
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def process_info(pid, proc_root=Path('/proc')):
    """A zombie is stopped; a PID alone never proves process ownership."""
    try:
        folder = proc_root/str(int(pid))
        fields = (folder/'stat').read_text().rsplit(') ', 1)[1].split()
        if fields[0] in {'Z', 'X'}:
            return None
        args = (folder/'cmdline').read_bytes().decode().split('\0')
        # /proc files are separate snapshots: exit can empty argv after stat
        # was read while the process was still runnable.
        if not args[0]:
            return None
        return dict(pid=int(pid), started=fields[19], ppid=int(fields[1]),
                    args=args)
    except (OSError, ValueError, IndexError, UnicodeError):
        return None


def freshness(stamp, now, limit=3.):
    return isinstance(stamp, (int, float)) and 0 <= now-stamp < limit


def search_owned(node):
    """Persist only auxiliary children belonging to this search process."""
    owned = {'complete': True, 'processes': []}
    processes = {}
    selected = set()
    for entry in Path('/proc').glob('[0-9]*'):
        info = process_info(entry.name)
        if not info:
            continue
        processes[info['pid']] = info
        names = {Path(arg).name for arg in info['args'] if arg}
        if info['ppid'] == os.getpid() and names.intersection({'grasp_model_worker.py', 'grasp_capture.py'}):
            selected.add(info['pid'])
    planner = getattr(node, 'pick_planner', None)
    for child in (getattr(node, 'child', None), getattr(planner, '_process', None),
                  getattr(getattr(planner, '_gpu', None), 'process', None),
                  getattr(getattr(node, 'face_dialog', None), 'child', None)):
        if child is not None and child.poll() is None and child.pid in processes:
            selected.add(child.pid)
    # Include descendants before their separate-session owner can exit/reparent.
    while True:
        descendants = {pid for pid, info in processes.items() if info['ppid'] in selected}
        if descendants.issubset(selected): break
        selected.update(descendants)
    owned['processes'] = [processes[pid] for pid in sorted(selected)]
    folder = getattr(planner, '_folder', None)
    if folder is not None:
        try: pid = int((Path(folder.name)/'worker.pid').read_text())
        except (OSError, ValueError): pid = None
        owned['native_planner'] = {'folder': '/data/'+Path(folder.name).name, 'pid': pid}
    elif planner is not None and planner.status().get('state') == 'closed':
        owned['native_planner'] = None
    return owned


def merge_owned(before, after):
    processes = {(row['pid'], row['started']): row
                 for row in before['processes']+after['processes']}
    return {**before, **after, 'processes': list(processes.values())}


def reap_owned(owned):
    """Retry failed auxiliary cleanup only after the search owner has exited."""
    if not owned.get('complete'):
        raise RuntimeError('No recorded child identities; cleanup cannot be verified')
    actions = []
    for info in owned.get('processes', []):
        def stop(info=info):
            def matches():
                current = process_info(info['pid'])
                return current and current['started'] == info['started'] and current['args'] == info['args']
            for sig in (signal.SIGTERM, signal.SIGKILL):
                if not matches(): return
                try: os.kill(info['pid'], sig)
                except ProcessLookupError: return
                deadline = time.monotonic()+2.
                while matches() and time.monotonic()<deadline:
                    time.sleep(.05)
            if matches(): raise RuntimeError('Owned auxiliary process did not stop')
        actions.append((f'child {info["pid"]}', stop))
    native = owned.get('native_planner')
    if native:
        from pick_planner_worker import stop_native_owner
        actions.append(('native planner', lambda: stop_native_owner(native['folder'],native.get('pid'))))
    errors = close_all(actions, timeout=10.)
    if errors: raise RuntimeError('; '.join(errors))


def search_pending(state, pid, *, now, require_models=True):
    """Return pending components; terminal model/planner failures raise promptly."""
    if state.get('worker_pid') != pid:
        return ['worker status belongs to a different process']
    if not freshness(state.get('timestamp'), now):
        return ['worker status is stale']
    pending = []
    if require_models:
        models = state.get('models', {})
        backend = state.get('grasp_backend')
        required = {'graspnet': ('graspnet',), 'yolo_obb': ('yolo',),
                    'yolo_foundationpose': ('yolo', 'foundationpose')}.get(backend)
        if not required or models.get('backend') != backend:
            pending.append('selected model backend unavailable')
        for name in required or ():
            model = models.get('models', {}).get(name, {})
            if model.get('state') == 'error':
                raise RuntimeError(f'{name}: {model.get("error") or "model failed"}')
            if model.get('loaded') is not True or model.get('state') != 'ready':
                pending.append(f'{name} model {model.get("state", "unavailable")}')
        planner = state.get('pick_planner', {})
        if planner.get('state') == 'failed':
            raise RuntimeError(f'Native pick planner: {planner.get("error") or "failed"}')
        if planner.get('ready') is not True or planner.get('state') != 'ready':
            pending.append(f'Native pick planner {planner.get("stage") or planner.get("state", "unavailable")}')
    cameras = state.get('camera_status', {}).get('cameras', {})
    for ident in ('d405_left', 'd405_right'):
        camera = cameras.get(ident, {})
        mode = camera.get('mode')
        if mode in ('auto', 'disabled'):
            continue
        if (mode != 'connected' or camera.get('state') != 'streaming'
                or not freshness(camera.get('last_frame_at'), now, 2.)):
            pending.append(f'{ident}: {camera.get("error") or camera.get("state", "unavailable")}')
    return pending


def close_all(actions, *, timeout=8.):
    """Attempt every independent owner, even when another close raises or hangs."""
    outcomes = {}
    jobs = []
    def run(index, close):
        try:
            close()
        except BaseException as exc:
            outcomes[index] = str(exc) or type(exc).__name__
    for index, (name, close) in enumerate(actions):
        job = threading.Thread(target=run, args=(index, close), name='close-'+name, daemon=True)
        jobs.append((name, job)); job.start()
    deadline = time.monotonic()+timeout
    errors = []
    for index, (name, job) in enumerate(jobs):
        job.join(timeout=max(0., deadline-time.monotonic()))
        if job.is_alive():
            errors.append(f'{name}: cleanup timed out after {timeout:g}s')
        elif index in outcomes:
            errors.append(f'{name}: {outcomes[index]}')
    return errors


def wait_rviz(probe, *, timeout=25., interval=.2):
    deadline = time.monotonic()+timeout
    while True:
        state = probe()
        if state.get('error'):
            raise RuntimeError('RViz failed: '+state['error'])
        if state.get('pid') and state.get('ready') is True:
            return state
        if time.monotonic() >= deadline:
            raise RuntimeError('RViz process/node readiness timed out')
        time.sleep(interval)


def shutdown_search(node, executor, ros, loaders=(), *, timeout=12.):
    """Cancel via the existing control path, then close each owned resource."""
    errors = []
    stop_event = getattr(node, 'stop_event', None)
    if stop_event is not None:
        stop_event.set()
    node.models.closing.set()
    planner = getattr(node, 'pick_planner', None)
    if planner is not None:
        planner.closing.set()
    errors += close_all([('search stop', lambda: node.command('stop'))], timeout=2.)
    # ModelPool removes workers from its map before closing them. Retain the
    # owned handles so a first close failure cannot orphan the other workers.
    model_workers = dict(getattr(node.models, 'workers', {}))
    actions = [('models', node.models.close)]
    if planner is not None:
        actions.append(('native planner', planner.close))
    for index, loader in enumerate((*loaders, getattr(node, 'worker', None))):
        if loader is not None:
            # The outer deadline bounds joins, including an uncooperative loader.
            actions.append((f'worker thread {index}', loader.join))
    errors += close_all(actions, timeout=timeout)
    remaining = [(f'model {name}', worker.close) for name, worker in model_workers.items()
                 if worker.process.poll() is None]
    errors += close_all(remaining, timeout=4.)
    # Closing one camera must not prevent the other camera from releasing USB.
    cameras = dict(getattr(node.camera_controls, 'resident', {}))
    session = getattr(node, 'wrist_capture', None)
    if session is not None:
        cameras.update(getattr(session, 'cameras', {}))
    unique = {id(camera): (name, camera) for name, camera in cameras.items()}
    actions = [(f'D405 {name}', camera.close) for name, camera in unique.values()]
    if getattr(node, 'face_dialog', None) is not None:
        actions.append(('face dialog', node.face_dialog.close))
    receiver = getattr(node, 'target_receiver', None)
    if receiver is not None:
        actions.append(('joint feedback', receiver.close))
    errors += close_all(actions, timeout=8.)
    errors += close_all([('ROS executor', lambda: executor.shutdown(timeout_sec=2.))], timeout=3.)
    errors += close_all([('ROS node', node.destroy_node)], timeout=3.)
    if ros.ok():
        errors += close_all([('ROS context', ros.shutdown)], timeout=3.)
    return errors
