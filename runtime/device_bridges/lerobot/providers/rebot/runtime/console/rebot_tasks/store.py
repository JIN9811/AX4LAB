"""Atomic, revisioned JSON storage. One API process owns a data directory."""
import json
import os
from pathlib import Path
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from .contact import CONTACT_TYPES
from .auto_reset import transfer_ends
from .model import InvalidTask, first_specimen_use, valid_id, validate
from .task_calls import expand_calls, call_profile, call_revisions

class Conflict(ValueError): pass

class PickupPreparationBusy(Conflict):
    """The worker rejected preparation before a run ID or goal was created."""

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
        self.projects_file = self.path / 'task-projects.json'
        self.lock = threading.RLock()
    def _path(self, ident): return self.tasks / (valid_id(ident) + '.json')
    def get(self, ident):
        with self.lock:
            result = json.loads(self._path(ident).read_text())
            result.setdefault('archived_at', None)
            return result
    def resolve(self, task):
        with self.lock:
            return expand_calls(task, self.get)
    def execution_snapshot(self, ident):
        with self.lock:
            saved = self.get(ident)
            task, calls = self.resolve(saved['task'])
            return {**saved, 'task': task}, calls
    def list(self, archived=False):
        """List active, archived, or all tasks (False, True, or None)."""
        with self.lock:
            result = []
            for path in sorted(self.tasks.glob('*.json')):
                doc = json.loads(path.read_text()); t = doc['task']
                archived_at = doc.get('archived_at')
                if archived is not None and bool(archived_at) != archived: continue
                result.append({**{key: t.get(key, '') for key in ('id', 'name', 'description')}, 'revision': doc['revision'], 'updated_at': doc['updated_at'], 'archived_at': archived_at})
                try:
                    resolved, calls = self.resolve(t)
                except InvalidTask as exc:
                    result[-1]['call_error'] = str(exc)
                    continue
                result[-1]['call_profile'] = call_profile(resolved['root'])
                single = resolved['root']
                while single['type']=='Sequence' and len(single['children'])==1:
                    single = single['children'][0]
                if single['type'] in CONTACT_TYPES:
                    result[-1]['contact'] = {k:single['params'][k] for k in ('arm','frame','operation')}
                if ends := transfer_ends(resolved['root']):
                    result[-1]['transfer'] = ends
                if calls:
                    result[-1]['calls'] = call_revisions(calls)
                arm = first_specimen_use(resolved['root'])
                if arm:
                    result[-1]['resets_specimen'] = True
                if arm and arm != 'mixed':
                    result[-1]['pick_arm'] = arm
            return result
    def projects(self):
        """Project membership is workspace metadata, independent of task revisions."""
        with self.lock:
            if not self.projects_file.exists():
                return {'revision': 0, 'folders': [], 'assignments': {}}
            return json.loads(self.projects_file.read_text())

    def _save_projects(self, index):
        index['revision'] += 1
        atomic_json(self.projects_file, index)
        return index

    def edit_projects(self, data):
        with self.lock:
            index = self.projects()
            if type(data.get('revision')) is not int or data['revision'] != index['revision']:
                raise Conflict('Projects changed. Refresh the list and try again.')
            action = data.get('action')
            folders, members = index['folders'], index['assignments']
            project = data.get('project_id')
            if action == 'create':
                project = uuid.uuid4().hex
            elif action not in ('move', 'rename', 'delete'):
                raise ValueError('Unknown project action.')
            elif action != 'move' or project is not None:
                if not any(p['id'] == project for p in folders):
                    raise ValueError('Project not found.')
            if action in ('create', 'rename'):
                name = data.get('name')
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not name.isprintable():
                    raise ValueError('Enter a project name of 1 to 80 characters.')
                name = name.strip()
                if any(p['id'] != project and p['name'].casefold() == name.casefold() for p in folders):
                    raise ValueError('A project with this name already exists.')
                if action == 'create':
                    folders.append({'id': project, 'name': name})
                else:
                    next(p for p in folders if p['id'] == project)['name'] = name
            if action == 'delete':
                index['folders'] = [p for p in folders if p['id'] != project]
                index['assignments'] = {k: v for k, v in members.items() if v != project}
            if action in ('move', 'create'):
                ids = data.get('task_ids', [])
                if not isinstance(ids, list) or (action == 'move' and (not ids or 'project_id' not in data)):
                    raise ValueError('Select tasks and a destination project.')
                for ident in ids:
                    if not self._path(ident).is_file():
                        raise FileNotFoundError(ident)
                    if project is None:
                        members.pop(ident, None)
                    else:
                        members[ident] = project
            return self._save_projects(index)

    def save(self, ident, task, revision, *, project_id=None):
        validate(task)
        if task['id'] != ident: raise ValueError('Task ID does not match URL.')
        with self.lock:
            path = self._path(ident)
            current = json.loads(path.read_text()) if path.exists() else None
            if (current is None and revision is not None) or (current is not None and (type(revision) is not int or revision != current['revision'])):
                raise Conflict('Task changed. Reload before saving.')
            if current and current.get('archived_at'): raise Conflict('Restore the archived task before saving.')
            resolved, calls = self.resolve(task)
            if calls:
                validate(resolved)
            result = {'task': task, 'revision': 1 if current is None else current['revision'] + 1, 'updated_at': now(), 'archived_at': None}
            if project_id is not None:
                index = self.projects()
                if current or not any(p['id'] == project_id for p in index['folders']):
                    raise ValueError('Choose an existing project for the new task.')
                index['assignments'][ident] = project_id
            atomic_json(path, result)
            if project_id is not None:
                try:
                    result['projects'] = self._save_projects(index)
                except OSError:
                    path.unlink()
                    raise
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
            index = self.projects()
            if index['assignments'].pop(ident, None) is not None:
                self._save_projects(index)
            self._path(ident).unlink()
