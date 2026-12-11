"""Persistent recovery policy and exclusive Home gate. No ROS or hardware I/O."""
import json
import os
from pathlib import Path
import tempfile
import uuid


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


class RecoverySettings:
    def __init__(self, path):
        self.path = Path(path)
        value = json.loads(self.path.read_text()) if self.path.exists() else {'enabled':False}
        if set(value) != {'enabled'} or type(value['enabled']) is not bool:
            raise ValueError('Recovery config requires exactly enabled: true or false')
        self.enabled = value['enabled']

    def set_enabled(self, enabled):
        if type(enabled) is not bool: raise ValueError('enabled must be a boolean')
        atomic_json(self.path, {'enabled':enabled})
        self.enabled = enabled


class IncidentLedger:
    def __init__(self, path):
        self.path = Path(path)
        self.records = json.loads(self.path.read_text()) if self.path.exists() else {}
        if not isinstance(self.records, dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in self.records.items()):
            raise ValueError('Invalid recovery attempt ledger')
        self.previous = None
        self.initialized = False

    def rebase(self, incident):
        self.previous = incident
        self.initialized = True

    def observe(self, incident, enabled):
        changed = self.initialized and bool(incident) and incident != self.previous
        self.rebase(incident)
        return changed and enabled and not self.attempted(incident)

    def attempted(self, incident):
        return incident in self.records

    def begin(self, incident):
        if not incident or self.attempted(incident): raise ValueError('No new unattempted motor fault')
        attempt = uuid.uuid5(uuid.NAMESPACE_URL, 'motor-recovery:' + incident).hex
        updated = {**self.records, incident:attempt}
        atomic_json(self.path, updated)
        self.records = updated
        return attempt


class RecoveryGate:
    def __init__(self):
        self.token = None
        self.alive = float('-inf')
        self.homing = False

    def claim(self, token):
        if not isinstance(token,str) or not token or len(token)>128: raise ValueError('Invalid recovery attempt')
        if self.token is not None and self.token != token: raise ValueError('Another recovery is reserved')
        self.token = token

    def heartbeat(self, token, homing, now):
        if token == self.token:
            self.alive = now
            self.homing = bool(homing)

    def release(self, token, busy):
        if token != self.token or busy: raise ValueError('Recovery gate release requires matching attempt and idle controllers')
        self.token = None
        self.homing = False

    def allows(self, frame, owner, now):
        if self.token is None:
            return not owner.get('busy') and not frame.startswith('motor-recovery:')
        return (frame == 'motor-recovery:' + self.token and owner.get('busy')
                and owner.get('attempt_id') == self.token and owner.get('homing_allowed')
                and self.homing and 0 <= now-self.alive < 2.)
