"""Atomic, revisioned JSON storage. One API process owns a data directory."""
import json
import os
from pathlib import Path
import tempfile
import threading
from datetime import datetime, timezone
from .model import first_specimen_use, valid_id, validate

class Conflict(ValueError): pass

def now(): return datetime.now(timezone.utc).isoformat()

def atomic_json(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
        os.replace(name, path)
        dfd = os.open(path.parent, os.O_DIRECTORY)
        try: os.fsync(dfd)
        finally: os.close(dfd)
    finally:
        if os.path.exists(name): os.unlink(name)

class TaskStore:
    def __init__(self, path):
        self.path = Path(path); self.tasks = self.path / 'tasks'; self.tasks.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
    def _path(self, ident): return self.tasks / (valid_id(ident) + '.json')
    def get(self, ident):
        with self.lock:
            result = json.loads(self._path(ident).read_text())
            result.setdefault('archived_at', None)
            return result
    def list(self, archived=False):
        """List active, archived, or all tasks (False, True, or None)."""
        with self.lock:
            result = []
            for path in sorted(self.tasks.glob('*.json')):
                doc = json.loads(path.read_text()); t = doc['task']
                archived_at = doc.get('archived_at')
                if archived is not None and bool(archived_at) != archived: continue
                result.append({**{key: t.get(key, '') for key in ('id', 'name', 'description')}, 'revision': doc['revision'], 'updated_at': doc['updated_at'], 'archived_at': archived_at})
                arm = first_specimen_use(t['root'])
                if arm and arm != 'mixed':
                    result[-1]['pick_arm'] = arm
            return result
    def save(self, ident, task, revision):
        validate(task)
        if task['id'] != ident: raise ValueError('Task ID does not match URL.')
        with self.lock:
            path = self._path(ident)
            current = json.loads(path.read_text()) if path.exists() else None
            if (current is None and revision is not None) or (current is not None and (type(revision) is not int or revision != current['revision'])):
                raise Conflict('Task changed. Reload before saving.')
            if current and current.get('archived_at'): raise Conflict('Restore the archived task before saving.')
            result = {'task': task, 'revision': 1 if current is None else current['revision'] + 1, 'updated_at': now(), 'archived_at': None}
            atomic_json(path, result)
            return result
    def _set_archived(self, ident, revision, archived):
        with self.lock:
            current = self.get(ident)
            if type(revision) is not int or revision != current['revision']:
                raise Conflict('Task changed. Reload before changing its archive status.')
            if bool(current['archived_at']) == archived:
                raise Conflict('Task is already archived.' if archived else 'Task is already active.')
            timestamp = now()
            result = {**current, 'revision': current['revision'] + 1, 'updated_at': timestamp, 'archived_at': timestamp if archived else None}
            atomic_json(self._path(ident), result)
            return result
    def archive(self, ident, revision): return self._set_archived(ident, revision, True)
    def restore(self, ident, revision): return self._set_archived(ident, revision, False)
    def delete(self, ident, revision):
        with self.lock:
            current = self.get(ident)
            if type(revision) is not int or revision != current['revision']: raise Conflict('Task changed. Reload before deleting.')
            self._path(ident).unlink()
