"""Share immutable STL snapshots inside one run without linking a producer."""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import os
from pathlib import Path
import stat
import threading

# A miss, process restart or unavailable hardlink only costs another copy.
# Never discover candidates by following a path supplied by an agent.
_cache: OrderedDict[tuple[Path, int, str], Path] = OrderedDict()
_lock = threading.Lock()
_CACHE_LIMIT = 128


def fingerprint(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _digest(path: Path, size: int) -> str | None:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while size:
            block = stream.read(min(size, 1024 * 1024))
            if not block:
                return None
            size -= len(block)
            digest.update(block)
        if stream.read(1):
            return None
    return digest.hexdigest()


def reuse_snapshot(run: Path, source: Path, before: os.stat_result, temp: Path) -> str | None:
    """Use a previous frozen copy only if *both* byte streams verify."""
    size = before.st_size
    with _lock:
        candidates = {key[2]: path for key, path in _cache.items() if key[:2] == (run, size)}
    if not candidates:
        return None
    linked = False
    try:
        digest = _digest(source, size)
        path = candidates.get(digest)
        if not path or path.resolve() != path or not path.is_relative_to(run):
            return None
        previous = path.lstat()
        if (not stat.S_ISREG(previous.st_mode) or previous.st_mode & 0o222
                or previous.st_size != size or os.path.samestat(previous, before)):
            return None
        os.link(path, temp, follow_symlinks=False)
        linked = True
        found = temp.lstat()
        if (os.path.samestat(found, previous) and stat.S_ISREG(found.st_mode)
                and not found.st_mode & 0o222 and _digest(temp, size) == digest
                and fingerprint(temp.lstat()) == fingerprint(found)
                and fingerprint(source.stat()) == fingerprint(before)):
            linked = False  # caller owns the verified temporary link
            return digest
    except (OSError, NotImplementedError, RuntimeError):
        pass
    finally:
        if linked:
            temp.unlink(missing_ok=True)
    return None


def remember_snapshot(run: Path, target: Path, size: int, digest: str) -> None:
    try:
        info = target.lstat()
        if not stat.S_ISREG(info.st_mode):
            return
        if info.st_mode & 0o222:
            target.chmod(stat.S_IMODE(info.st_mode) & ~0o222)
    except OSError:
        return
    key = (run, size, digest)
    with _lock:
        _cache[key] = target
        _cache.move_to_end(key)
        if len(_cache) > _CACHE_LIMIT:
            _cache.popitem(last=False)
