"""Alternate saved MTC runs with unrecorded resets on the physical console."""
import math
import threading
import time
from datetime import datetime
from uuid import uuid4

from .model import mtc_plan_only
from .task_calls import call_revisions


def table_return_message(run_id):
    return f'Table regrasp missed. Empty gripper returned HOME [{run_id}]'


class TableMiss(RuntimeError):
    """Only the failed recording owning this verified empty return is retryable."""


class PlanningGap(RuntimeError):
    """An unexecuted solve was canceled by a feedback interruption."""


class PlatenScanMiss(RuntimeError):
    """A reset planner returned empty from the camera view before pickup."""


def platen_scan(root):
    """Identify a replayable camera-only prefix, independent of task and node names."""
    children = root.get('children', [])
    if root['type'] != 'Sequence' or [n['type'] for n in children] != ['MtcTask', 'MtcTransfer', 'MtcTransfer']:
        return None
    view, pickup, place = (n['params'] for n in children)
    side = pickup.get('arm')
    if (side not in ('left', 'right') or pickup.get('source') != 'utm_platen'
            or pickup.get('destination') != 'held_home' or place.get('source') != 'held'
            or place.get('destination') != 'printer_' + side or place.get('arm') != side
            or view.get('operation') != 'run'):
        return None
    graph = view.get('mtc_task', {})
    nodes = graph.get('nodes', [])
    if (graph.get('group') != side + '_arm'
            or [n['type'] for n in nodes] != ['CurrentState', 'Connect', 'ComputeIK']
            or nodes[2]['params'].get('ik_frame') != side + '_camera_color_optical_frame'
            or [n['type'] for n in nodes[2].get('children', {}).get('nodes', [])] != ['GeneratePose']):
        return None
    return side, children[0]['id'], children[1]['id']


def transfers(node):
    if node['type'] == 'Sequence':
        for child in node['children']:
            yield from transfers(child)
    elif node['type'] == 'MtcTransfer':
        yield node


def transfer_ends(root):
    """Expose the actual entry and exit surfaces of a sequential workflow."""
    route = [n['params'] for n in transfers(root)]
    if not route or any(step.get('operation') != 'run' for step in route):
        return None
    return dict(source=route[0]['source'], destination=route[-1]['destination'])


def printer_entry(root):
    """Only a plain camera Connect may be shared with the preceding reset."""
    if root['type'] != 'Sequence' or len(root['children']) < 2:
        return None
    entry, pickup = root['children'][:2]
    params = entry.get('params', {})
    if entry['type'] != 'MtcTask' or params.get('operation') != 'run' or pickup['type'] != 'MtcTransfer':
        return None
    pick = pickup['params']
    side = pick.get('arm')
    graph = params['mtc_task']
    nodes = graph['nodes']
    if (side not in ('left', 'right') or pick.get('source') != 'printer_'+side
            or not pick.get('mtc', {}).get('start_from_home') or graph['group'] != side+'_arm'
            or len(nodes) != 3):
        return None
    order = {edge['from']: edge['to'] for edge in graph['edges']}
    stages = {n['id']: n for n in nodes}
    start = next((n for n in nodes if n['type'] == 'CurrentState'), None)
    link = stages.get(order.get(start['id'])) if start else None
    ik = stages.get(order.get(link['id'])) if link and link['type'] == 'Connect' else None
    if not ik or ik['type'] != 'ComputeIK' or ik['params'].get('ik_frame') != side+'_camera_color_optical_frame':
        return None
    children = ik['children']['nodes']
    if len(children) != 1 or children[0]['type'] != 'GeneratePose':
        return None
    target = children[0]['params']
    if target['frame'] == 'ax4lab_printer_'+side+'_fixed' and target['monitor'] == start['id']:
        return dict(side=side, frame=target['frame'], xyz=target['xyz_m'], quat=target['quaternion_xyzw'],
                    velocity=params['velocity'], acceleration=params['acceleration'])
    return None


class AutoReset:
    """One explicit start per series. Polls and server restarts never dispatch motion."""
    def __init__(self, store, runs, recorder, reserve):
        self.store, self.runs, self.recorder, self.reserve = store, runs, recorder, reserve
        self.lock = threading.RLock()
        self.state = {'active': False}
        self.stopping = threading.Event()
        self.next_view = self.next_arm = None

    def status(self, **changes):
        with self.lock:
            self.state.update(changes)
            return dict(self.state)

    def handoff(self, run_id, *, ready=False):
        """The motion worker may plan ahead, but only use a prepared camera."""
        with self.lock:
            state = self.state
            if not (run_id and state['active'] and not self.stopping.is_set()
                    and state['phase'] == 'resetting' and state.get('run_id') == run_id
                    and self.next_view):
                return None
            if ready:
                live = self._station()
                if (not state.get('preparing') or live.get('arm_id') != self.next_arm
                        or live['state'] != 'armed' or live.get('id')
                        or live['task_id'] != state['task_id'] or live['revision'] != state['revision']
                        or self.store.get(state['task_id'])['revision'] != state['revision']):
                    return None
            return self.next_view

    def stop(self, ident):
        with self.lock:
            if self.state.get('id') != ident:
                raise ValueError('The collection changed. Refresh its status.')
            if self.state['active']:
                self.stopping.set()
                self.state['stopping'] = True

    def table_return_enabled(self, run_id):
        with self.lock:
            return bool(run_id and self.state['active'] and not self.stopping.is_set()
                        and self.state.get('phase') == 'recording'
                        and self.state.get('run_id') == run_id and self.state.get('table_recovery'))

    def _resolve(self, ref):
        saved, calls = self.store.execution_snapshot(ref['task_id'])
        if saved.get('archived_at') or saved['revision'] != ref['revision']:
            raise ValueError('A linked MTC task changed. Refresh the selection.')
        task = saved['task']
        ends = transfer_ends(task['root'])
        if not ends or mtc_plan_only(task):
            raise ValueError('Choose a saved execution workflow with a transfer.')
        route = list(transfers(task['root']))
        return dict(task_id=task['id'], revision=saved['revision'], name=task['name'],
                    last_transfer=route[-1]['id'], view=printer_entry(task['root']), scan=platen_scan(task['root']),
                    from_home=route[0]['params'].get('mtc', {}).get('start_from_home', False),
                    expected_calls=call_revisions(calls), **ends)

    def _schedule(self, packet):
        items = packet.get('sequence')
        if not isinstance(items, list) or not items:
            raise ValueError('Choose the recording order and link a reset task.')
        assignments = self.store.projects()['assignments']
        project = assignments.get(packet['task_id'], 'unfiled')
        schedule = []
        for item in items:
            task = self._resolve(item)
            reset = self._resolve(item['reset'])
            if assignments.get(task['task_id'], 'unfiled') != project:
                raise ValueError('Choose recording tasks from one project.')
            if reset['destination'] != task['source']:
                raise ValueError('Each reset must deliver to the next task’s source.')
            schedule.append((task, reset))
        if any(schedule[i-1][0]['destination'] != pair[1]['source'] for i, pair in enumerate(schedule)):
            raise ValueError('Connect each reset to the preceding task’s destination.')
        first = schedule[0][0]
        if any(first[k] != packet[k] for k in ('task_id', 'revision')):
            raise ValueError('Start the sequence with the selected recording task.')
        return project, schedule

    def start(self, packet, station):
        with self.lock:
            if self.state['active'] or self.runs.current() or station['state'] != 'idle':
                raise ValueError('Finish the current run or recording first.')
            project, schedule = self._schedule(packet)
            recovery = None
            if packet.get('table_recovery'):
                recovery = self._resolve(packet['table_recovery'])
                if (recovery['source'] != 'table' or
                        any(reset['source'] != recovery['destination'] for _, reset in schedule)):
                    raise ValueError('Choose a saved transfer from the table to the reset source.')
            saved = station['projects'].get(project, {}).get('saved', 0)
            goal = packet['num_episodes']
            if type(goal) is not int or goal <= saved:
                raise ValueError('Increase the project episode count to continue.')
            self.stopping.clear()
            self.state = dict(active=True, id=uuid4().hex, phase='starting', stopping=False,
                              project_id=project, saved=saved, goal=goal, task_id=packet['task_id'],
                              revision=packet['revision'], task_name=schedule[0][0]['name'],
                              table_recovery=recovery and recovery['task_id'], recoveries=0)
            threading.Thread(target=self._run, args=(packet, schedule, saved, goal, project, recovery),
                             name='mtc-collection', daemon=True).start()

    def _station(self):
        status = self.recorder({'command':'status', 'collection_poll':True})
        if status['state'] == 'offline':
            raise RuntimeError(status['message'])
        return status

    def _await_handoff(self):
        # A terminal action result can arrive before the next (2 Hz) BT
        # status. Wait only on a stale busy indication, outside both locks.
        # Never resubmit an action or treat a fault as success.
        deadline = time.monotonic() + 2.
        while not self.stopping.is_set():
            status = self.runs.runtime.health()
            if (status.get('ready') or not status.get('connected') or not status.get('busy')
                    or status.get('recovery_required') or status.get('unresolved')
                    or (status.get('execution_recovery') or {}).get('state') in ('fault', 'hold', 'torque_off')
                    or time.monotonic() >= deadline):
                return
            self.stopping.wait(.05)

    def _dispatch(self, task, phase, *, handoff=False):
        from .store import PickupPreparationBusy
        if handoff:
            self._await_handoff()
        deadline = time.monotonic() + 2.
        while not self.stopping.is_set():
            try:
                return self._start_idle(task, phase)
            except PickupPreparationBusy:
                # The previous BT can finish while its scene cleanup is
                # still pending. No task has been submitted at this point.
                if not handoff or time.monotonic() >= deadline:
                    raise
                self.stopping.wait(.1)

    def _start_idle(self, task, phase):
        with self.reserve():
            settle = getattr(self.runs.runtime, 'settle_idle_feedback', None)
            if callable(settle) and not self.stopping.is_set():
                settle(self.stopping)
            with self.lock:
                if self.stopping.is_set():
                    return None
                run = self.runs.start(task['task_id'], task['revision'], 'planning',
                                      expected_calls=task['expected_calls'])
                self.status(phase=phase, run_id=run['id'])
                return run

    def _empty_platen_miss(self, run, task):
        """Accept only this scan's checked, empty HOME receipt, before the first grasp."""
        if (not task.get('scan') or self.stopping.is_set() or run['status'] != 'FAILED'
                or 'UTM platen pickup unavailable:' not in (run.get('error') or '')
                or 'MTC planning failed' not in run['error']):
            return False
        side, view, pickup = task['scan']
        state = self.status()
        nodes = run.get('node_states', {})
        if (state.get('phase') != 'resetting' or state.get('run_id') != run['id']
                or nodes.get(view) != 'SUCCESS' or nodes.get(pickup) != 'FAILURE'
                or task['last_transfer'] in nodes):
            return False
        job = self.runs.runtime.mtc_transfer_status()
        return (job.get('available') and job.get('operation') == 'run'
                and job.get('run_id') == run['id'] and job.get('phase') == 'FAILED'
                and job.get('source') == 'utm_platen' and job.get('destination') == 'held_home'
                and job.get('plan_complete') is False and job.get('held') is False
                and job.get('assigned_side') == side and job.get('job_id')
                and job.get('empty_home') == dict(job_id=job['job_id'], side=side))

    def _wait(self, run, task, on_placement=None):
        warm_error = None
        while run['status'] in ('STARTING', 'RUNNING', 'CANCELING'):
            if (on_placement and not self.stopping.is_set() and run['status']=='RUNNING'
                    and run.get('node_states', {}).get(task['last_transfer']) == 'RUNNING'):
                try:
                    on_placement()
                except Exception as exc:
                    warm_error = exc
                on_placement = None
            time.sleep(.2)
            run = self.runs.get(run['id'])
        if run['status'] != 'SUCCEEDED':
            if self._empty_platen_miss(run, task):
                raise PlatenScanMiss(run['error'])
            if (run['status'] == 'FAILED' and task['from_home']
                    and 'MTC transfer interrupted by planning owner health:' in (run.get('error') or '')
                    and self.status().get('phase') == 'recording' and not self.stopping.is_set()):
                job = self.runs.runtime.mtc_transfer_status()
                if (job.get('run_id') == run['id'] and job.get('phase') == 'CANCELED'
                        and job.get('plan_complete') is False and job.get('held') is False
                        and job.get('source') == task['source'] and job.get('start_from_home')):
                    raise PlanningGap(run['error'])
            if (run['status'] == 'FAILED' and self.table_return_enabled(run['id'])
                    and (run.get('error') or '').strip().endswith(table_return_message(run['id']))):
                raise TableMiss(run['error'])
            raise RuntimeError(run.get('error') or task['name'] + ' · ' + run['status'])
        if warm_error:
            raise warm_error
        return run['id']

    def _arm(self, task, packet):
        options = {k:packet[k] for k in ('split','num_episodes','cameras','specimen_id','print_id',
                                        'pre_seconds','instruction_source') if k in packet}
        # Task-local prompts and node IDs must not leak from X PICK to Y PICK.
        if task['task_id'] == packet['task_id']:
            for key in ('group_instructions','instruction','node_instructions','seed_id'):
                if key in packet:
                    options[key] = packet[key]
        elif 'group_instructions' in packet:
            options['group_instructions'] = {k:v for k,v in packet['group_instructions'].items() if k != 'axis_pick'}
        state = self.recorder(dict(options, command='arm', task_id=task['task_id'],
                                   revision=task['revision'], auto_export=True))
        return state['arm_id']

    def _reconnect_cameras(self, names):
        """Reconnect selected pinned sources between motions, never claim disabled ones."""
        runtime = self.runs.runtime
        get_status = getattr(runtime, 'camera_status', None)
        if not names or not callable(get_status):
            return
        cameras = {'front': 'd555', 'left_wrist': 'd405_left', 'right_wrist': 'd405_right'}
        selected = {cameras[k] for k in names if k in cameras}
        deadline = time.monotonic() + 90.
        retry_at = {}
        while not self.stopping.is_set():
            status = get_status()
            streams = status.get('cameras', {})
            pending = {c for c in selected if streams.get(c, {}).get('mode') == 'connected'
                       and streams[c].get('state') in ('error', 'connecting')}
            if not pending:
                if retry_at:
                    self.status(reconnecting=[], camera_error='')
                return
            now = time.monotonic()
            if now >= deadline:
                raise RuntimeError('Camera did not recover: ' + ', '.join(sorted(pending)))
            for camera in sorted(pending):
                if (status.get('busy') or streams[camera].get('in_use')
                        or streams[camera]['state']!='error' or now < retry_at.get(camera,0.)):
                    continue
                self.status(reconnecting=sorted(pending))
                retry_at[camera] = now + 5.
                try:
                    runtime.configure_camera(camera, 'connected')
                except (RuntimeError, ValueError) as exc:
                    self.status(camera_error=str(exc))
            self.stopping.wait(.4)

    def _ready(self, nonce, project):
        check = time.monotonic() + 1.
        while not self.stopping.is_set():
            state = self._station()
            if (state.get('arm_id') != nonce or state.get('id') or state.get('project_id') != project
                    or state['state'] not in ('warming', 'armed')):
                raise RuntimeError(state.get('message') or 'Recording selection changed.')
            if state['state']=='armed':
                return True
            if time.monotonic() >= check:
                self._reconnect_cameras(state.get('cameras'))
                check = time.monotonic() + 2.
            self.stopping.wait(.2)
        return False

    def _closed(self, ident, nonce):
        # The station drops the camera/marker subscriptions before reporting
        # finalizing. It is now safe to start the return during encoder flush.
        while True:
            state = self._station()
            if state['state']=='idle':
                take = next((t for t in state.get('takes', ()) if t['id']==ident), {})
                return (take.get('metadata') or {}).get('interrupted_cameras')
            if state.get('arm_id') != nonce or state.get('id') not in (None, '', ident):
                raise RuntimeError('Unexpected recording during collection.')
            if state.get('id') == ident and state['state'] in ('finalizing', 'exporting'):
                return state.get('interrupted_cameras')
            time.sleep(.1)

    def _retry_interrupted_take(self, ident, project, saved, names):
        # The transfer succeeded. The part is at the destination, so use
        # the existing reset first and capture a new observation for this slot.
        while not self.stopping.is_set():
            state = self._station()
            if state['state'] != 'finalizing':
                break
            self.stopping.wait(.2)
        if self.stopping.is_set():
            return
        take = next((t for t in state.get('takes', ()) if t['id']==ident), {})
        health = self.runs.runtime.health()
        if not (state['state']=='idle' and take.get('state')=='incomplete'
                and take.get('run_status')=='SUCCEEDED' and take.get('project_id')==project
                and (take.get('metadata') or {}).get('interrupted_cameras')==names
                and state['projects'].get(project, {}).get('saved', 0)==saved
                and health.get('ready') and not health.get('attachment')
                and health.get('execution_recovery',{}).get('home_hold')):
            raise RuntimeError('Interrupted camera take retained. Automatic reset unavailable.')
        self.status(phase='recovering', run_id=None, interrupted_take=ident,
                    retakes=self.status().get('retakes',0)+1)
        self._reconnect_cameras(names)

    def _saved(self, ident, project, number):
        state = self._station()
        while state['state'] in ('finalizing', 'exporting'):
            time.sleep(.3)
            state = self._station()
        take = next((t for t in state['takes'] if t['id'] == ident), None)
        if not (take and take.get('package') and take['state'] == 'review'
                and state['projects'].get(project,{}).get('saved') == number
                and any(d['repo_id'] == take.get('dataset_id') and d['ready'] for d in state['datasets'])):
            raise RuntimeError(state.get('message') or 'The recorded episode has not been published.')
        self.status(saved=number, last_take=ident, saving=False)

    def _feedback_restored(self, run, nonce, project, saved):
        # No motion replay. Only the camera/solve of a HOME-gated workflow
        # may restart when the owner confirmed stationary HOLD, with no take.
        self.status(phase='recovering', run_id=None, interrupted_plan=run['id'])
        self._closed(run['id'], nonce)
        runtime = self.runs.runtime
        runtime.settle_idle_feedback(self.stopping)
        started = datetime.fromisoformat(run['started_at']).timestamp()
        deadline = time.monotonic() + 3.
        while not self.stopping.is_set():
            status = runtime.health()
            if (status.get('ready') and not status.get('attachment')
                    and status.get('execution_recovery', {}).get('home_hold')
                    and runtime.feedback_restored_since(started)):
                station = self._station()
                return (station['state'] == 'idle' and not station.get('id')
                        and station['projects'].get(project, {}).get('saved', 0) == saved)
            if time.monotonic() >= deadline:
                break
            self.stopping.wait(.1)
        return False

    def _table_observed(self, ident):
        # The shared D555 tracker suspends detections while motion owns the
        # scene. Use the first fresh idle observation, never the pre-pick frame.
        since = time.time()
        deadline = time.monotonic() + 5.
        while not self.stopping.is_set():
            job = self.runs.runtime.mtc_transfer_status()
            tracking = job.get('specimen_tracking') or {}
            targets = tracking.get('targets', {})
            target, point = targets.get('table'), job.get('table_point_m')
            if (job.get('run_id') == ident and job.get('home_reached')
                    and tracking.get('observed_at', 0) >= since
                    and not targets.get('utm_platen') and target and point
                    and math.dist(target[:2], point[:2]) < .10):
                return True
            if time.monotonic() >= deadline:
                raise RuntimeError('Empty HOME reached. D555 could not locate the missed specimen on the table.')
            self.stopping.wait(.1)
        return False

    def _recover_table(self, recovery, ident, nonce, project, saved):
        """Keep the failed take out of the dataset. Run the saved transfer unarmed."""
        self.status(phase='recovering', run_id=None, failed_take=ident,
                    recovery_name=recovery['name'], preparing=False)
        self._closed(ident, nonce)
        while not self.stopping.is_set():
            station = self._station()
            if station['state'] not in ('finalizing', 'exporting'):
                break
            self.stopping.wait(.2)
        if self.stopping.is_set():
            return False
        if station['state'] != 'idle' or station['projects'].get(project, {}).get('saved', 0) != saved:
            raise RuntimeError('The recording changed during the missed pickup.')
        if self._resolve(recovery) != recovery:
            raise ValueError('The linked table recovery task changed.')
        if not self._table_observed(ident):
            return False
        self._await_handoff()
        status = self.runs.runtime.health()
        if not (status.get('ready') and not status.get('attachment')
                and status.get('execution_recovery', {}).get('home_hold')):
            raise RuntimeError('Table recovery is waiting for empty HOME.')
        run = self._dispatch(recovery, 'recovering')
        if not run:
            return False
        self._wait(run, recovery)
        self.status(recoveries=self.status()['recoveries']+1, recovery_run=run['id'])
        return True

    def _run(self, packet, schedule, saved, goal, project, recovery=None):
        nonce = pending = None
        def warm():
            nonlocal nonce
            nonce = self._arm(task, packet)
            self.next_arm = nonce
            self.status(preparing=True)

        error = None
        try:
            index, retry, reobserve = 0, False, False
            while index < goal - saved:
                if self.stopping.is_set():
                    break
                task, reset = schedule[index % len(schedule)]
                self.status(task_name=task['name'], task_id=task['task_id'], revision=task['revision'],
                            episode=saved+index+1, reset_task_id=reset['task_id'],
                            reset_name=reset['name'], destination=task['source'])
                reset_needed = not reobserve and (retry or index > 0 or packet.get('reset_first') is True)
                reobserve = False
                if reset_needed:
                    # Choose by the incoming workflow, even on a change of arm.
                    if self.store.projects()['assignments'].get(task['task_id'], 'unfiled') != project or self._resolve(task) != task:
                        raise ValueError('The next recording task changed.')
                    self.next_view = task['view']
                    run = self._dispatch(reset, 'resetting', handoff=retry or index > 0)
                    if not run:
                        break
                    # Do not start another robot task until the current run has
                    # returned. A recorder error cannot interrupt its return.
                    try:
                        if pending:
                            self._saved(pending, project, saved+index)
                            pending = None
                    except Exception:
                        self._wait(run, reset)
                        pending = None
                        raise
                    on_placement = warm if task['from_home'] else None
                    try:
                        self._wait(run, reset, on_placement)
                    except PlatenScanMiss:
                        # New camera view and solve once. Never replay a dispatched grasp.
                        self._await_handoff()
                        health = self.runs.runtime.health()
                        if (nonce or not health.get('ready') or health.get('attachment')
                                or not health.get('execution_recovery', {}).get('home_hold')
                                or self._resolve(reset) != reset):
                            raise
                        self.status(rescans=self.status().get('rescans', 0)+1)
                        run = self._dispatch(reset, 'resetting')
                        if not run:
                            break
                        self._wait(run, reset, on_placement)
                    if self.stopping.is_set():
                        break
                self.status(phase='warming', run_id=None)
                if not nonce:
                    warm()
                if not self._ready(nonce, project):
                    break
                self.status(preparing=False)
                run = self._dispatch(task, 'recording', handoff=reset_needed)
                if not run:
                    break
                try:
                    ident = self._wait(run, task)
                except PlanningGap:
                    if not self._feedback_restored(run, nonce, project, saved + index):
                        raise
                    self.status(replans=self.status().get('replans', 0)+1)
                    nonce, reobserve = None, True
                    continue
                except TableMiss:
                    if not recovery or not self._recover_table(recovery, run['id'], nonce, project, saved + index):
                        break
                    nonce, retry = None, True
                    continue
                interrupted = self._closed(ident, nonce)
                nonce = None
                if interrupted:
                    self._retry_interrupted_take(ident, project, saved + index, interrupted)
                    retry = True
                    continue
                pending = ident
                self.status(saving=True, phase='saving', run_id=None)
                index, retry = index + 1, False
        except Exception as exc:
            error = str(exc)
        finally:
            # A failed next dispatch must not hide an already published take.
            if pending:
                try:
                    self._saved(pending, project, saved + index)
                except Exception as exc:
                    error = error or str(exc)
            if nonce:
                try:
                    current = self._station()
                    if current.get('arm_id') == nonce and not current.get('id'):
                        self.recorder({'command':'stop'})
                except Exception as exc:
                    error = error or str(exc)
            phase = 'complete' if self.status()['saved']==goal else 'stopped'
            self.status(active=False, phase='failed' if error else phase, error=error,
                        run_id=None, saving=False, preparing=False)
