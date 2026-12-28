"""Process-local, single-use calculations. Never accepted from a run or tool payload."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps

from utils.printing_requirements import digest, file_digest


_active = ContextVar("workcell_prediction", default=None)


def identity(state, stage):
    return (stage, state.run_id, state.experiment_id, state.mode, state.loop_count,
            state.current_experiment_spec["specimen_id"])


def store(ctx, state, stage, data):
    entries = ctx.workcell_preparation
    entries[identity(state, stage)] = data
    # Abandoned releases and stopped runs need no persistent invalidation.
    while len(entries) > 8:
        entries.pop(next(iter(entries)))


@contextmanager
def consume(ctx, state, stage):
    entries = getattr(ctx, "workcell_preparation", None)
    data = None
    if entries:
        try:
            data = entries.pop(identity(state, stage), None)
            if stage == "specimen" and data and data["spec"] != digest(state.current_experiment_spec):
                data = None
        except (KeyError, ValueError, TypeError):
            data = None
    token = _active.set(data)
    try:
        yield
    finally:
        _active.reset(token)


def current():
    return _active.get() or {}


@contextmanager
def recording(data):
    token = _active.set(data)
    try:
        yield
    finally:
        _active.reset(token)


def geometry_step(handler):
    """Cache inside the handler, preserving module admission, tool receipts and handoff."""
    @wraps(handler)
    def call(payload):
        data = current()
        if "geometry" not in data:
            return handler(payload)
        from workspaces.design.campaign import CANDIDATE, TOKEN
        # A campaign publication must still be verified and adopted at handoff.
        # Catalog generation must still validate its current provider receipt.
        if "output_dir" in payload and any(k in payload for k in (TOKEN, CANDIDATE, "geometry_request")):
            return handler(payload)
        try:
            key = (handler, digest(payload))
            cached = data["geometry"].get(key)
            stl = payload.get("stl_path")
            before = file_digest(stl) if stl and data.get("recording") else None
            if cached and file_digest(cached[0]) == cached[1]:
                data["report"]["geometry_reused"] += 1
                return deepcopy(cached[2])
        except (OSError, ValueError, TypeError):
            return handler(payload)
        result = handler(payload)
        if data.get("recording") and result.get("ok"):
            stl = stl or result.get("stl_path")
            after = file_digest(stl)
            if before and after != before:
                raise ValueError("Geometry changed during preparation")
            data["geometry"][key] = (stl, after, deepcopy(result))
        return result
    return call
