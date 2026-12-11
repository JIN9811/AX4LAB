"""Process ownership only; this module never sends motor commands."""
from contextlib import contextmanager
import fcntl
from pathlib import Path


@contextmanager
def can_ownership(path):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('CAN is owned by another control command/session') from exc
        yield


def session_running(path):
    """A file left by reboot is not a session; only its live lock counts."""
    try:
        with Path(path).open('r') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return True
    except FileNotFoundError:pass
    return False
