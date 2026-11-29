"""Single-host private JSON storage, published by atomic replacement."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile


class DesignError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def review_pending(profile):
    return "sea_proposal" in profile and profile["revision"] == 1


class Store:
    def __init__(self, root):
        self.path = Path(root) / 'state.json'
        try:
            self.generation = None
            if self.path.exists():
                with self.path.open(encoding='utf-8') as stream:
                    self.data = json.load(stream)
                    self.generation = self._generation(os.fstat(stream.fileno()))
            else:
                self.data = {'schema':'ax4lab.design_workspace.v1', 'profiles':{}, 'modules':{}, 'jobs':{}}
            if self.data.get('schema') != 'ax4lab.design_workspace.v1' or any(
                    not isinstance(self.data.get(key), dict) for key in ('profiles', 'modules', 'jobs')):
                raise ValueError('Invalid workspace store')
        except (OSError, ValueError) as exc:
            raise DesignError('store_invalid', 'Cannot read Design workspace store') from exc

    @staticmethod
    def _generation(stat):
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns

    def require_current(self):
        # Atomic replacement creates a new inode. An older owner cannot claim against its cached state.
        try:
            generation = self._generation(self.path.stat())
        except FileNotFoundError:
            generation = None
        if generation != self.generation:
            raise DesignError('revision_conflict', 'Design store changed; reopen it before continuing')

    def save(self, data):
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', dir=self.path.parent, delete=False,
                                             encoding='utf-8', prefix='.state-') as stream:
                temporary = Path(stream.name)
                json.dump(data, stream, allow_nan=False, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
                generation = self._generation(os.fstat(stream.fileno()))
            os.replace(temporary, self.path)
            self.generation = generation
            self.data = deepcopy(data)
        except (OSError, ValueError) as exc:
            raise DesignError('store_write_failed', 'Cannot persist Design workspace state') from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
