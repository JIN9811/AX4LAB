"""Single-flight run state; ROS acceptance and terminal results remain authoritative."""
import copy
import hashlib
import json
import threading
import uuid
from .model import first_specimen_use, mtc_plan_types, to_xml, valid_id
from .store import Conflict, atomic_json, now
from .task_calls import call_revisions, has_calls, nodes
from . import scene_review, return_review, platen_review, observation_review
from . import vla
from .run_evidence import measurements, research_context

TERMINAL = {'SUCCEEDED', 'FAILED', 'CANCELED'}
PAUSE_STATES = {'RUNNING', 'PAUSING', 'PAUSED'}


def _has_native_run(node):
    return ((node['type'] == 'MtcTask' and node['params'].get('operation', 'plan') == 'run')
            or any(_has_native_run(child) for child in node['children']))


class RunController:
    def __init__(self, store, runtime):
        self.store, self.runtime = store, runtime
        self.path = store.path / 'runs'; self.path.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock(); self.pause_lock = threading.Lock(); self.runs = {}; self.active = None
        for path in sorted(self.path.glob('*.json')):
            run = json.loads(path.read_text())
            if run['status'] not in TERMINAL:
                run['status'] = 'UNKNOWN'; run['error'] = 'Console restarted without a terminal action result. Check the runtime before resolving.'
                atomic_json(path, run); self.active = run['id']
            self.runs[run['id']] = run
    def _save(self, run): atomic_json(self.path / (run['id'] + '.json'), run)
    def get(self, ident):
        valid_id(ident)
        with self.lock:
            if ident not in self.runs: raise FileNotFoundError(ident)
            run = self.runs[ident]
            result = self._public(run)
            if scene_review.eligible(run):
                result['scene_retry_eligible'] = True
            elif proof := return_review.evidence(self.store.path,self.runs,run):
                result['empty_return_review'] = proof
            elif proof := platen_review.evidence(self.store.path,run):
                result['platen_return_review'] = proof
            elif proof := observation_review.evidence(self.store.path,run):
                result[observation_review.PROOF] = proof
            elif proof := observation_review.next_proof(self.store.path, self.runs, run):
                result[observation_review.NEXT_PROOF] = proof
            return result
    def _public(self, run): return copy.deepcopy({k: v for k, v in run.items() if k not in ('snapshot', 'call_owners', observation_review.NEXT_PROOF)})
    def list(self):
        with self.lock: return [self._public(r) for r in sorted(self.runs.values(), key=lambda r: r['started_at'], reverse=True)[:100]]
    def current(self):
        with self.lock: return self.get(self.active) if self.active else None
    def mutate_task(self, task_id, revision, action):
        """Serialize task lifecycle changes with start, retaining every run record."""
        if action not in ('archive', 'restore', 'delete'): raise ValueError('Unsupported task lifecycle action.')
        with self.lock:
            if any(run['task_id'] == task_id and run['status'] not in TERMINAL for run in self.runs.values()):
                raise Conflict('Finish or resolve this task\'s current run before changing its archive status or deleting it.')
            return getattr(self.store, action)(task_id, revision)
    def start(self, task_id, revision, mode, research=None, *, empty_pick=None, scene_retry=None, expected_calls=None):
        context = research_context(research)
        if empty_pick is not None and research is not None:
            raise Conflict('Research runs cannot clear an attached payload.')
        with self.lock:
            source = None
            if scene_retry is not None:
                args = (self.runs, scene_retry, context, task_id, revision, mode)
                if isinstance(scene_retry,dict) and 'platen_return_review' in scene_retry:
                    source, already = platen_review.review(self.store.path,*args)
                elif isinstance(scene_retry,dict) and observation_review.PROOF in scene_retry:
                    source, already = observation_review.review(self.store.path,*args)
                elif isinstance(scene_retry,dict) and 'empty_return_review' in scene_retry:
                    source, already = return_review.review_return(self.store.path,*args)
                else:
                    source, already = scene_review.review(*args)
                if already:
                    return self._public(already)
            elif context:
                for saved_run in sorted(self.runs.values(), key=lambda r: r['started_at'], reverse=True):
                    if (saved_run.get('research') == context and saved_run['task_id'] == task_id):
                        if saved_run['revision'] != revision or saved_run['mode'] != mode:
                            raise Conflict('Research execution already bound to another revision or mode.')
                        return self._public(saved_run)
            if self.active: raise Conflict('Another run is active or its outcome is unknown.')
            if self.runtime.teaching_status().get('recording'):
                raise Conflict('Stop or cancel trajectory recording before execution.')
            health = self.runtime.health()
            if mode not in ('simulation', 'planning') or mode != health.get('mode'): raise Conflict('Execution mode changed. Reload runtime status.')
            saved, calls = self.store.get(task_id), []
            if has_calls(saved['task']):
                saved, calls = self.store.execution_snapshot(task_id)
            if type(revision) is not int or saved['revision'] != revision: raise Conflict('Task changed. Save or reload it before running.')
            if saved.get('archived_at'): raise Conflict('Restore the archived task before running.')
            if expected_calls is not None and expected_calls != call_revisions(calls):
                raise Conflict('A called task changed. Review its new revision before running.')
            if source and (saved['task'] != source['snapshot'] or health.get('attachment')
                    or health.get('busy') is not False or health.get('recovery_required') is not False
                    or (health.get('execution_recovery') or {}).get('state') != 'ready'):
                raise Conflict('Changed task or unresolved robot status.')
            returned = source and ('platen_return_review' in scene_retry or observation_review.PROOF in scene_retry)
            if returned:
                if (context['target'] != 'physical' or health.get('environment', 'physical') != 'physical'
                        or health.get('unresolved') is not False
                        or health.get('execution_recovery',{}).get('home_hold') is not True):
                    raise Conflict('Fresh, supported HOME required after observation return.')
            xml = to_xml(saved['task'], execution_revision=revision)
            if returned and hashlib.sha256(xml.encode()).hexdigest()!=source['xml_sha256']:
                raise Conflict('Changed observation tree.')
            if mode == 'simulation' and _has_native_run(saved['task']['root']):
                raise Conflict('Native MTC run is unavailable in simulation; connect the real planning runtime.')
            plan_types = mtc_plan_types(saved['task'])
            plan_only = bool(plan_types and (mode == 'planning' or plan_types == {'MtcTask'}))
            capability = {'ready': 'message'}
            if plan_only:
                capability = {}
                if 'MtcTask' in plan_types:
                    capability['native_plan_ready'] = 'native_plan_message'
                if plan_types.intersection(('MtcTransfer', 'MtcPrinterPick')):
                    capability['plan_ready'] = 'plan_message'
            blocked = [health.get(message) for flag, message in capability.items() if not health.get(flag)]
            ready = not blocked
            if not health.get('connected') or not ready:
                message = next((msg for msg in blocked if msg), None) or health.get('message')
                raise Conflict(message or 'Runtime is not ready.')
            arm = first_specimen_use(saved['task']['root']) if mode == 'planning' and not plan_only else None
            prepared = False
            if empty_pick is not None:
                if (arm not in ('left','right','auto') or not isinstance(empty_pick,str)
                        or not empty_pick or empty_pick != health.get('attachment')
                        or (arm != 'auto' and not empty_pick.startswith(arm+'_tcp:'))
                        or health.get('environment') == 'isaac_sim'
                        or health.get('execution_recovery',{}).get('state','ready') != 'ready'):
                    raise Conflict('Empty-hand run requires the current attachment on the pickup arm.')
                self.runtime.prepare_pick(empty_pick)
                prepared = True
            elif arm:
                prepare = getattr(self.runtime, 'prepare_pick', None)
                if prepare is not None:
                    prepare()
                    prepared = True
            ident = uuid.uuid4().hex
            run = {'id': ident, 'task_id': task_id, 'task_name': saved['task']['name'], 'revision': revision, 'mode': mode, 'status': 'STARTING', 'started_at': now(), 'finished_at': None, 'error': '', 'node_states': {}, 'events': [], 'xml_sha256': hashlib.sha256(xml.encode()).hexdigest(), 'snapshot': copy.deepcopy(saved['task'])}
            if prepared:
                # The existing preparation service returned successfully, before dispatch.
                run['events'].append({'seq': 1, 'time': run['started_at'], 'node_id': '',
                                      'status': 'SUCCESS', 'message': 'Task specimen reset before pickup.'})
            if calls:
                run['calls'] = calls
                # Keep the real execution ID for evidence and link child events to a visible block.
                by_id = {node['id']: node for node in nodes(saved['task']['root'])}
                run['call_owners'] = {child['id']: c['owner_id'] for c in calls
                                      if c['node_id'] == c['owner_id']
                                      for child in nodes(by_id[c['node_id']])}
            if context:
                run['research'] = context
            if source:
                run.update(retry_of=source['id'], retry_approval=scene_retry['approval'])
                if 'empty_return_review' in scene_retry:
                    run['empty_return_review'] = scene_retry['empty_return_review']
                if 'platen_return_review' in scene_retry:
                    run['platen_return_review'] = scene_retry['platen_return_review']
                if observation_review.PROOF in scene_retry:
                    run[observation_review.PROOF] = scene_retry[observation_review.PROOF]
            run.update(plan_only=plan_only, pause_state='RUNNING', pause_revision=0)
            self.runs[ident] = run; self.active = ident; self._save(run)
            try:
                self.runtime.start(ident, task_id, xml, lambda e: self._event(ident, e), lambda s, m: self._done(ident, s, m), lambda ok, m: self._accepted(ident, ok, m))
            except Exception as exc:
                # An exception may happen after dispatch. Never assume the robot stopped.
                self._done(ident, 'UNKNOWN', str(exc))
            return self.get(ident)
    def _accepted(self, ident, accepted, message):
        with self.lock:
            run = self.runs[ident]
            if run['status'] in TERMINAL: return
            if not accepted: self._done(ident, 'FAILED', message or 'Runtime rejected the goal.'); return
            if run['status'] == 'CANCELING': self.runtime.cancel(ident)
            elif run['status'] == 'STARTING': run['status'] = 'RUNNING'
            self._save(run)
    def _capture_measurement(self, run):
        status = getattr(self.runtime, 'mtc_transfer_status', None)
        if status and run['mode'] == 'planning' and not run.get('plan_only'):
            try:
                measurements(run, status())
            except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
                run['measurement_error'] = str(exc)[:200]

    def _event(self, ident, event):
        with self.lock:
            run = self.runs[ident]
            if event.get('event') == 'pause':
                self._observe_pause(run, event.get('status'), event.get('pause_revision'))
                return
            status, nid = str(event.get('status', '')), str(event.get('node_id', ''))
            if event.get('event') == 'vla' and status == 'RUNNING':
                playback = json.loads(event['message'])
                if (playback.get('run_id') != ident or playback.get('node_id') != nid
                        or self.active != ident or run['status'] not in ('STARTING', 'RUNNING')):
                    return
                run['vla'] = {k: playback[k] for k in ('node_id', 'play_id', 'task_instruction')}
                event = {**event, 'message': 'VLA playing: ' + playback['task_instruction']}
            if status in ('IDLE', 'SUCCESS', 'FAILURE') and run.get('vla', {}).get('node_id') == nid:
                run.pop('vla', None)
            if nid and status in ('IDLE', 'RUNNING', 'SUCCESS', 'FAILURE', 'SKIPPED'):
                # Keep the last outcome visible when BT.CPP resets a finished node.
                if status != 'IDLE' or run['node_states'].get(nid) not in ('SUCCESS', 'FAILURE', 'SKIPPED'):
                    run['node_states'][nid] = status
            if status in ('SUCCESS', 'FAILURE') and event.get('message'):
                self._capture_measurement(run)
            run['events'].append({'seq': (run['events'][-1]['seq'] + 1) if run['events'] else 1, 'time': now(), 'node_id': nid, 'status': status, 'message': str(event.get('message', ''))[:2000]})
            owner = run.get('call_owners', {}).get(nid)
            if owner:
                run['events'][-1]['call_node_id'] = owner
            evidence = event.get('motion_outcome')
            if (status == 'FAILURE' and nid and isinstance(evidence, dict)
                    and evidence.get('phase') in ('view_not_sent', 'pickup_not_accepted', 'empty_home',
                         'return_unverified', 'motion_interrupted', 'motion_unknown', 'recovery_required')
                    and (set(evidence) == {'phase'} or (set(evidence) == {'phase', 'job_id'}
                         and isinstance(evidence['job_id'], str) and 0 < len(evidence['job_id']) <= 64))
                    and (evidence['phase'] != 'empty_home' or evidence.get('job_id'))):
                run['events'][-1]['motion_outcome'] = dict(evidence)
            run['events'] = run['events'][-5000:]
            # Topic delivery may trail the action result; retain that final evidence.
            if run['status'] in TERMINAL: self._save(run)
            # Otherwise persist at state transitions, not every ROS tick.
    def change_instruction(self, ident, data):
        valid_id(ident)
        if set(data) != {'node_id', 'play_id', 'task_instruction'}:
            raise ValueError('Expected node_id, play_id and task_instruction.')
        with self.lock:
            run = self.runs.get(ident)
            active = run.get('vla') if run else None
            if (not active or self.active != ident or run['status'] != 'RUNNING'
                    or any(active[k] != data[k] for k in ('node_id','play_id'))):
                raise Conflict('This VLA playback is no longer active.')
        # Do not hold the run lock during I/O: cancel must remain responsive.
        try:
            ack = vla.request(self.store.path, dict(data, command='instruction', run_id=ident))
        except (OSError, ValueError) as exc:
            raise Conflict(str(exc)) from exc
        with self.lock:
            if run.get('vla') is not active or ack.get('state') != 'applied':
                raise Conflict('Playback changed while sending the instruction.')
            active['task_instruction'] = ack['task_instruction']
            self._event(ident, dict(status='RUNNING', node_id=data['node_id'],
                                    message='Task Instruction: ' + ack['task_instruction']))
            self._save(run)
            return dict(active)

    def _observe_pause(self, run, state, revision):
        if (run['status'] not in ('STARTING', 'RUNNING') or state not in PAUSE_STATES
                or type(revision) is not int or revision <= run.get('pause_revision', 0)):
            return
        run.update(pause_state=state, pause_revision=revision)
        self._save(run)
    def set_paused(self, ident, paused):
        valid_id(ident)
        with self.pause_lock:
            with self.lock:
                if ident not in self.runs: raise FileNotFoundError(ident)
                if self.active != ident or self.runs[ident]['status'] != 'RUNNING':
                    raise Conflict('Pause and resume require the current running task.')
            response = self.runtime.set_paused(ident, paused)
            with self.lock:
                self._observe_pause(self.runs[ident], response['pause_state'], response['pause_revision'])
                return self.get(ident)
    def _done(self, ident, status, message):
        with self.lock:
            run = self.runs[ident]
            if run['status'] in TERMINAL: return
            run['status'] = status if status in TERMINAL else 'UNKNOWN'; run['error'] = str(message)[:4000] if run['status'] in ('FAILED', 'UNKNOWN') else ''
            self._capture_measurement(run)
            run['message'] = str(message)[:4000]
            if run['status'] in TERMINAL:
                run.pop('vla', None)
                run['finished_at'] = now()
                if self.active == ident: self.active = None
            self._save(run)
    def cancel(self, ident):
        with self.lock:
            run = self.runs.get(ident)
            if not run: raise FileNotFoundError(ident)
            if run['status'] in TERMINAL: return self.get(ident)
            if run['status'] == 'UNKNOWN':
                if not self.runtime.can_cancel(ident): raise Conflict('Outcome unknown and no local goal handle remains. Inspect runtime before reconciliation.')
            else: run['status'] = 'CANCELING'
            self._save(run)
            try: self.runtime.cancel(ident)
            except Exception as exc: self._done(ident, 'UNKNOWN', str(exc))
            return self.get(ident)
    def resolve(self, ident):
        """Explicitly archive an unknown outcome only after a live idle runtime confirms."""
        with self.lock:
            run = self.runs.get(ident)
            if not run: raise FileNotFoundError(ident)
            h = self.runtime.health()
            if run['status'] != 'UNKNOWN' or not h.get('connected') or h.get('busy', True) or h.get('mode') != run['mode'] or not self.runtime.can_reconcile(ident):
                raise Conflict('Only an UNKNOWN run with a connected, idle runtime of the same mode can be archived.')
            self._done(ident, 'FAILED', 'Outcome unknown; manually archived after runtime confirmed idle. Not a confirmed execution failure.')
            return self.get(ident)
