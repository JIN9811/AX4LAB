"""GUI-independent connector contract and client, shared by AX4LAB and other UIs.

A runtime implements this protocol; no RViz object, Qt widget or Docker name is
part of the API. Transport adapters remain responsible for truthful availability.
"""
import json
import math
import threading
import time
from typing import Protocol
from .store import Conflict

API_VERSION = 1
CAMERA_MODES = {
    'd555': ('connected', 'disabled'),
    'd405_left': ('auto', 'connected', 'disabled'),
    'd405_right': ('auto', 'connected', 'disabled'),
}
GRASP_MODELS = ('graspnet', 'yolo', 'foundationpose')
GRASP_BACKENDS = ('graspnet', 'yolo_obb', 'yolo_foundationpose')
GRASP_LOAD_PATHS = (
    'load', 'unload',
    *(f'{name}/{op}' for name in GRASP_MODELS for op in ('load', 'unload')),
)
GRASP_MODEL_CHANGES = (
    *GRASP_LOAD_PATHS,
    *(f'backend/{backend}' for backend in GRASP_BACKENDS),
)

class ConnectorUnavailable(RuntimeError):
    pass

class GUIConnector(Protocol):
    def reset_specimen(self) -> dict: ...
    def recover_mtc(self) -> dict: ...
    def health(self) -> dict: ...
    def connector(self) -> dict: ...
    def states(self) -> dict: ...
    def trajectories(self) -> dict: ...
    def grasp_model_status(self) -> dict: ...
    def camera_status(self) -> dict: ...
    def configure_camera(self, camera: str, mode: str) -> dict: ...
    def change_grasp_model(self, operation: str) -> dict:
        """Apply one service suffix from GRASP_MODEL_CHANGES and return confirmed status."""
        ...
    def apply_grasp_stl(self, ident: str) -> dict: ...
    def mtc_transfer_status(self) -> dict: ...
    def teaching_status(self) -> dict: ...
    def save_pose(self, name: str, arm: str) -> dict: ...
    def record_trajectory(self, action: str, name: str = '', arm: str = '') -> dict: ...
    def recovery_status(self) -> dict: ...
    def configure_recovery(self, enabled: bool) -> dict: ...
    def start_recovery(self) -> dict: ...
    def cancel_recovery(self) -> dict: ...
    def start(self, run_id, task_id, xml, event, done, accepted): ...
    def set_paused(self, run_id: str, paused: bool) -> dict: ...
    def cancel(self, run_id: str): ...
    def can_cancel(self, run_id: str) -> bool: ...
    def can_reconcile(self, run_id: str) -> bool: ...
    def close(self): ...


def camera_args(camera, data):
    if camera not in CAMERA_MODES:
        raise FileNotFoundError(camera)
    if not isinstance(data, dict) or set(data) != {'mode'} or data['mode'] not in CAMERA_MODES[camera]:
        raise ValueError('Provide a supported camera connection mode.')
    return data['mode']


def capture_args(data, recording=False):
    """Validate the public operation, not robot-specific joint constraints."""
    if not isinstance(data, dict): raise ValueError('Expected an object.')
    if recording:
        action = data.get('action')
        if action not in ('start', 'stop', 'cancel'): raise ValueError('Invalid recording action.')
        expected = {'action', 'name', 'arm'} if action == 'start' else {'action'}
    else:
        action = 'save'; expected = {'name', 'arm'}
    if set(data) != expected: raise ValueError('Unexpected capture fields.')
    if action in ('save', 'start'):
        name = data['name']; arm = data['arm']
        if not isinstance(name, str) or not 1 <= len(name) <= 80 or name != name.strip() or not (name[0].isalnum() or name[0] == '_') or not all(c.isalnum() or c in '_. -' for c in name):
            raise ValueError('Name must be 1–80 letters, numbers, spaces, _, - or .')
        if arm not in ('left', 'right', 'both'): raise ValueError('Arm must be left, right or both.')
    return data


def recovery_args(data, config=False):
    if not isinstance(data, dict) or set(data) != ({'enabled'} if config else set()):
        raise ValueError('Expected only enabled for recovery config, or an empty operation object.')
    if config and type(data['enabled']) is not bool:
        raise ValueError('enabled must be a boolean.')
    return data


class RecoveryState:
    """Confirmed coordinator state plus unresolved service requests; no actuation."""
    def __init__(self, wall_clock=time.time, monotonic=time.monotonic):
        self._wall=wall_clock; self._mono=monotonic; self._lock=threading.RLock()
        self._status={}; self._received=0.; self._epoch=0; self._pending={}; self._unknown=set()
    @property
    def epoch(self):
        with self._lock: return self._epoch
    @staticmethod
    def valid(value):
        return (isinstance(value,dict) and all(type(value.get(k)) is bool for k in ('enabled','available','busy'))
                and all(isinstance(value.get(k),str) for k in ('phase','message','incident_id','attempt_id'))
                and type(value.get('timestamp')) in (int,float) and math.isfinite(value['timestamp']) and value['timestamp']>=0)
    def _fresh(self, value):
        return bool(value) and 0<=self._wall()-value['timestamp']<3
    def observe(self,value):
        with self._lock:
            if not self.valid(value) or not self._fresh(value): return False
            if self._status and (value['timestamp']<self._status['timestamp'] or
                    value['timestamp']==self._status['timestamp'] and value!=self._status): return False
            self._status=dict(value);self._received=self._mono();return True
    def snapshot(self,connected):
        with self._lock:
            value={'enabled':False,'available':False,'busy':False,'phase':'unavailable','message':'Recovery coordinator not connected.',
                   'incident_id':'','attempt_id':'','timestamp':0.,**self._status}
            pending=bool(self._pending);unknown=bool(self._unknown)
            value['available']=bool(connected and self._fresh(self._status) and self._mono()-self._received<3 and value['available'] and not pending and not unknown)
            value.update(pending=pending,unknown=unknown)
            value['busy']=bool(value['busy'] or any(c['operation'] in ('start','cancel') for c in self._pending.values()) or self._unknown.intersection(('start','cancel')))
            if pending or unknown:
                value['phase']='pending' if pending else 'unknown'
                value['message']='Recovery command pending; do not retry.' if pending else 'Recovery command outcome unknown; inspect coordinator status before retrying.'
            elif not value['available']:value['message']='Recovery coordinator unavailable or status stale.'
            return value
    def begin(self,operation,enabled=None):
        with self._lock:
            if operation=='config': recovery_args({'enabled':enabled},config=True)
            if operation in self._unknown or any(c['operation']==operation for c in self._pending.values()):
                raise Conflict('Recovery command is pending or unresolved; do not retry.')
            if operation=='start':
                if self._pending or self._unknown or self._status.get('busy'):raise Conflict('Recovery is busy or a previous command is unresolved.')
                if not self._fresh(self._status) or not self._status.get('available'):raise ConnectorUnavailable('Recovery status is unavailable or stale.')
            self._epoch+=1
            command={'id':self._epoch,'operation':operation,'enabled':enabled,'ready':threading.Event(),'response':None,'error':None}
            self._pending[command['id']]=command;return command
    def unknown(self,command):
        with self._lock:
            self._pending.pop(command['id'],None);self._unknown.add(command['operation'])
            command['error']=ConnectorUnavailable('Recovery acknowledgement unavailable; inspect status before retrying.')
            command['ready'].set()
    def bind(self,command,future):
        future.add_done_callback(lambda done:self.settle(command,done))
    def settle(self,command,future):
        with self._lock:
            if command['id'] not in self._pending:return
            try:
                response=future.result()
                if type(response.success) is not bool:raise ValueError('Invalid acknowledgement')
                if not response.success:
                    command['error']=ValueError(response.message)
                else:
                    value=json.loads(response.message)
                    if not self.valid(value) or not self._fresh(value):raise ValueError('Invalid or stale recovery acknowledgement')
                    if command['operation']=='config' and value['enabled']!=command['enabled']:raise ValueError('Config acknowledgement mismatch')
                    self.observe(value);command['response']={'success':True,**value}
                self._pending.pop(command['id']);command['ready'].set()
            except Exception:self.unknown(command)
    def reconcile(self,value,epoch):
        with self._lock:
            if self._pending or epoch!=self._epoch or not self.observe(value):return False
            self._unknown.clear();return True
