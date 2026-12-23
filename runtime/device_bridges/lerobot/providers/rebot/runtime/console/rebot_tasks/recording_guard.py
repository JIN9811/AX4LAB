"""Recording observations and unresolved mutations, independent of ROS transport.

Topics cannot settle an uncertain command. Only a terminal acknowledgement or a
fresh status service read made after all pending commands can do that.
"""
import json
import math
import threading
import time
from .store import Conflict


def valid_status(value):
    if not isinstance(value, dict) or not isinstance(value.get('recording'), bool): return False
    if not isinstance(value.get('instance_id'), str) or not value['instance_id']: return False
    if type(value.get('revision')) is not int or value['revision'] < 0: return False
    if any(not isinstance(value.get(key), str) for key in ('id', 'name', 'arm', 'message')): return False
    for key in ('timestamp', 'duration_s', 'samples'):
        number = value.get(key)
        if type(number) not in (int, float) or not math.isfinite(number) or number < 0: return False
    return not value['recording'] or (bool(value['id']) and value['arm'] in ('left', 'right', 'both'))


class RecordingGuard:
    def __init__(self, wall_clock=time.time, monotonic=time.monotonic):
        self._wall = wall_clock; self._mono = monotonic; self._lock = threading.RLock()
        self._status = {}; self._received = 0.; self._retired = set()
        self._epoch = 0; self._pending = {}; self._unknown = set()

    @property
    def epoch(self):
        with self._lock: return self._epoch

    @property
    def needs_reconcile(self):
        with self._lock: return bool(self._unknown) and not self._pending

    def _fresh(self):
        age = self._wall() - self._status.get('timestamp', 0.)
        return bool(self._status) and 0 <= age < 3 and self._mono() - self._received < 3

    def observe(self, value):
        with self._lock:
            if not valid_status(value) or not 0 <= self._wall() - value['timestamp'] < 3: return False
            old = self._status
            if value['instance_id'] in self._retired: return False
            if old:
                if value['timestamp'] < old['timestamp']: return False
                if value['instance_id'] == old['instance_id']:
                    if value['revision'] < old['revision']: return False
                    if value['revision'] == old['revision'] and value['recording'] != old['recording']: return False
                else:
                    if value['timestamp'] <= old['timestamp']: return False
                    self._retired.add(old['instance_id'])
            self._status = dict(value); self._received = self._mono()
            return True

    def begin(self, action, name='', arm=''):
        with self._lock:
            if action == 'start' and (self._pending or self._unknown or self._status.get('recording')):
                raise Conflict('Recording is active or a previous recording command is unresolved.')
            if any(item['action'] == action for item in self._pending.values()):
                raise Conflict('This recording command is still pending; do not retry it.')
            self._epoch += 1
            self._pending[self._epoch] = {'action': action, 'name': name, 'arm': arm}
            return self._epoch

    def rejected(self, token):
        with self._lock: self._pending.pop(token, None)

    def uncertain(self, token):
        with self._lock:
            if token in self._pending:
                self._pending.pop(token); self._unknown.add(token)

    def bind(self, token, future):
        future.add_done_callback(lambda result: self.settle(token, result))

    def settle(self, token, future):
        with self._lock:
            if token not in self._pending: return
            try:
                response = future.result()
                if len(response.results) != 1 or not isinstance(response.results[0].successful, bool):
                    raise ValueError('Invalid recording acknowledgement')
                result = response.results[0]
                if not result.successful:
                    self.rejected(token); return
                value = json.loads(result.reason)
                if not valid_status(value): raise ValueError('Invalid recording status')
                if value['recording'] != (self._pending[token]['action'] == 'start'):
                    raise ValueError('Recording acknowledgement does not match the command')
                observed = self.observe(value)
                # A newer stop/cancel acknowledgement may already have arrived.
                newer = (self._fresh() and self._status.get('instance_id') == value['instance_id']
                         and self._status['revision'] >= value['revision']
                         and self._status['timestamp'] >= value['timestamp'])
                if not observed and not newer: raise ValueError('Unconfirmed recording state')
                self._pending.pop(token)
            except Exception:
                self.uncertain(token)

    def reconcile(self, value, epoch):
        with self._lock:
            if self._pending or epoch != self._epoch: return False
            if not self.observe(value): return False
            self._unknown.clear()
            return True

    def snapshot(self, service_available):
        with self._lock:
            pending = bool(self._pending)
            unknown = bool(self._unknown) or bool(service_available and not self._fresh())
            available = bool(service_available and self._fresh())
            value = {'id': '', 'name': '', 'arm': '', 'samples': 0, 'duration_s': 0., **self._status}
            value.update(available=available, observed_recording=bool(value.get('recording')),
                         recording=bool(value.get('recording')) or pending or unknown,
                         pending=pending, unknown=unknown)
            if pending: value['message'] = 'Recording command pending; workflow execution blocked.'
            elif unknown: value['message'] = 'Recording command outcome unknown; workflow execution blocked.'
            elif not available: value['message'] = 'Recording status unavailable or stale.'
            return value
