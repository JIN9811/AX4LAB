"""Cooperative, loop-local agent scheduling. Handlers are trusted Python code."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TypeVar
from uuid import uuid4

from .journal import Journal, TERMINAL
from .metrics import TaskMetrics, error_kind


_ACTIVE = ContextVar("active_harness_task", default=None)
_CONTEXT = ContextVar("owned_harness_context", default=None)
_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:@-]{0,191}")
_INPUT_LIMIT = 1024 * 1024
_MESSAGE_LIMIT = 64 * 1024
_LIVE_LIMIT = 128
_HISTORY_LIMIT = 256
_UNCONFIRMED = "task completion could not be confirmed in journal"
_OwnerResult = TypeVar("_OwnerResult")


class OwnerEffectNotReplayable(RuntimeError):
    """An owner failed after dispatch. The outer stage must not start it again."""


def _identifier(value: str, *, optional: bool = False) -> None:
    if type(value) is not str or not (optional and not value or _ID.fullmatch(value)):
        raise ValueError("invalid harness identifier")


def _encode(value: dict, limit: int) -> str:
    """Strict plain JSON: no coercing non-string keys, tuples or user objects."""
    if type(value) is not dict:
        raise ValueError("task data must be a JSON object")
    # Bound validation even for a cyclic/deep tree or repeated references.
    remaining = limit
    def check(item, depth):
        nonlocal remaining
        remaining -= max(1, len(item)) if type(item) is str else 1
        if remaining < 0 or depth > 64:
            raise ValueError("JSON input exceeded size or nesting limit")
        if type(item) is dict:
            for key, child in item.items():
                if type(key) is not str:
                    raise ValueError("JSON object keys must be strings")
                check(key, depth + 1)
                check(child, depth + 1)
        elif type(item) is list:
            for child in item:
                check(child, depth + 1)
        elif item is not None and type(item) not in (int, bool, float, str):
            raise ValueError("unsupported JSON input")
    check(value, 0)
    raw = json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False,
                     ensure_ascii=False)
    if len(raw.encode("utf-8")) > limit:
        raise ValueError("JSON input exceeded size limit")
    return raw


@dataclass(frozen=True)
class TaskScope:
    run_id: str
    loop_index: int
    module_id: str
    invocation_id: str
    input_revision: str
    graph_revision: str = ""
    node_id: str = ""

    def __post_init__(self):
        for value in (self.run_id, self.module_id, self.invocation_id, self.input_revision):
            _identifier(value)
        for value in (self.graph_revision, self.node_id):
            _identifier(value, optional=True)
        if type(self.loop_index) is not int or self.loop_index < 0:
            raise ValueError("invalid loop index")


@dataclass(frozen=True)
class TaskSpec:
    name: str
    payload: dict
    handler: Callable[[TaskContext], Awaitable[dict]]

    def __post_init__(self):
        _identifier(self.name)
        if not callable(self.handler):
            raise ValueError("task requires a handler")


@dataclass
class _Live:
    scope: TaskScope
    name: str
    parent_task_id: str | None
    depth: int
    worker: asyncio.Task
    journal: Journal | None
    emit: Callable | None
    task_id: str = field(default_factory=lambda: uuid4().hex)
    status: str = "queued"
    held: bool = False
    cancel_requested: bool = False
    mailbox: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(32))
    message_ids: set[str] = field(default_factory=set)
    observers: set = field(default_factory=set)
    event: dict = field(default_factory=dict)
    owner: bool = False
    admitted: bool = False
    journal_unconfirmed: bool = False
    effect_state: str = "not_started"
    initial_cancels: int = 0
    native: dict = field(default_factory=dict)
    metrics: TaskMetrics = field(default_factory=TaskMetrics)


@dataclass
class _Replay:
    fingerprint: bytes
    task_id: str
    outcome: asyncio.Future | None


class TaskContext:
    def __init__(self, coordinator, live, payload):
        self._coordinator = coordinator
        self._live = live
        self.payload = payload
        self._scope_checkpoint = None
        self._effect_intent = None
        self._references = {}

    def execution_reference(self, service, principal, consumer, target, load):
        """Reuse only a public role excerpt during this invocation, never its delivery receipt."""
        from copy import deepcopy
        self._check_owner()
        key = (consumer, target)
        cached = self._references.get(key)
        if cached and cached[0] is service and cached[1] is principal:
            totals = self._live.native
            totals["context_reuses"] = totals.get("context_reuses", 0) + 1
            return deepcopy(cached[2])
        pack = load()
        if pack.get("status") == "ok" and pack.get("items"):
            self._references[key] = (service, principal, deepcopy(pack))
        return pack

    @property
    def scope(self) -> TaskScope:
        return self._live.scope

    @property
    def task_id(self) -> str:
        return self._live.task_id

    def _check_owner(self):
        holder = _CONTEXT.get()
        if (not holder or holder[0] is not self or self._live.worker is not asyncio.current_task()
                or not self._live.held):
            raise RuntimeError("only the running task may use its context")
        if self._live.cancel_requested or self._live.worker.cancelling() > self._live.initial_cancels:
            raise asyncio.CancelledError

    def bind_effect_intent(self, verify: Callable[[], None]) -> None:
        """Retain the owner's original intent guard until its result is handed back."""
        self._check_owner()
        if not self._live.owner or self._effect_intent is not None:
            raise RuntimeError("owner effect intent cannot be rebound")
        verify()
        self._effect_intent = verify

    def _verify_inputs(self):
        if self._scope_checkpoint is not None:
            self._scope_checkpoint()
        if self._effect_intent is not None:
            self._effect_intent()

    async def run_children(self, specs: list[TaskSpec]) -> list[dict]:
        return await self._run_children(specs, self.scope, self._live.emit)

    async def run_node_child(self, scope: TaskScope, spec: TaskSpec, emit) -> dict:
        """Only a decision of this graph invocation may inherit its owner journal."""
        fields = ("run_id", "module_id", "loop_index", "invocation_id", "graph_revision")
        if not self._live.owner or not scope.node_id or any(
                getattr(self.scope, key) != getattr(scope, key) for key in fields):
            raise ValueError("child scope differs from its graph invocation")
        result, = await self._run_children([spec], scope, emit)
        return result

    async def _run_children(self, specs, scope, emit):
        self._check_owner()
        if not specs:
            return []
        pool, owner = self._coordinator, self._live
        if owner.depth >= 4:
            raise ValueError("maximum child task depth reached")
        if len(specs) + len(pool._live) > _LIVE_LIMIT:
            raise RuntimeError("too many unfinished tasks")
        inputs = [(s, _encode(s.payload, _INPUT_LIMIT)) for s in specs]
        async with pool._suspend(owner, "waiting_for_children"):
            children = []
            group = None
            try:
                for spec, raw in inputs:
                    children.append(asyncio.create_task(pool._execute(
                        scope, spec, raw, owner, owner.journal, emit, None)))
                group = asyncio.gather(*children)
                return await asyncio.shield(group)
            finally:
                # A failed sibling, cancelled join, or owner exit cannot orphan work.
                for child in children:
                    if not child.done() and not child.cancelling():
                        child.cancel()
                settled = asyncio.gather(*children, return_exceptions=True)
                interrupted = False
                while not settled.done():
                    try:
                        await asyncio.shield(settled)
                    except asyncio.CancelledError:
                        # Do not inject a second cancellation into a child's finally.
                        interrupted = True
                if group is not None and not group.cancelled():
                    group.exception()  # Retrieve a failed join even on owner cancel.
                if interrupted:
                    raise asyncio.CancelledError

    async def wait_for_tool(self, awaitable, *, effectful=False):
        """Yield only at a code-owned boundary. A return is not physical completion."""
        started = False
        try:
            self._check_owner()
            self._verify_inputs()
            task = self._live
            if not task.owner:
                raise RuntimeError("only an owner invocation may declare a tool wait")
            if effectful:
                if task.effect_state == "unknown":
                    raise OwnerEffectNotReplayable("previous owner effect has no confirmed response")
                task.effect_state = "in_flight"
            async with self._coordinator._suspend(task, "waiting_for_tool"):
                started = True
                try:
                    result = await awaitable
                    if task.cancel_requested or task.worker.cancelling() > task.initial_cancels:
                        raise asyncio.CancelledError
                except BaseException:
                    if effectful:
                        task.effect_state = "unknown"
                    raise
                else:
                    if effectful:
                        task.effect_state = "returned"
            self._check_owner()
            self._verify_inputs()
            return result
        finally:
            if not started and inspect.iscoroutine(awaitable):
                awaitable.close()

    async def receive_message(self) -> dict:
        self._check_owner()
        pool, owner = self._coordinator, self._live
        if owner.mailbox.empty():
            async with pool._suspend(owner, "waiting_for_input"):
                message_id, raw = await owner.mailbox.get()
        else:
            message_id, raw = owner.mailbox.get_nowait()
        pool._event(owner, "message_received", message_ref=message_id)
        return json.loads(raw)


@contextmanager
def without_task_context():
    """Projection callbacks, even inline ones, must not exercise owner authority."""
    token = _CONTEXT.set(None)
    try:
        yield
    finally:
        _CONTEXT.reset(token)


def task_metrics() -> TaskMetrics | None:
    """Child provider coroutines share observations but never acquire task authority."""
    holder = _CONTEXT.get()
    return holder[0]._live.metrics if holder and holder[0]._live.status == "running" else None


@asynccontextmanager
async def measured_lease(lease, **options):
    """Record admission wait separately from provider time for both context types."""
    start = asyncio.get_running_loop().time()
    async with lease.acquire(**options):
        if (metrics := task_metrics()) is not None:
            metrics.counters["lease_wait_ms"] += round(1000 * (asyncio.get_running_loop().time() - start))
        yield


def provider_call(backend, kwargs):
    # Native providers are timed inside the session, including transport retries.
    if getattr(backend, "native_session", None):
        return backend.complete(**kwargs)
    return measure_provider(backend.complete, kwargs)


async def measure_provider(invoke, kwargs):
    metrics = task_metrics()
    if metrics is None:
        return await invoke(**kwargs)
    return await metrics.infer(invoke, kwargs)


def track_native(owner, status, elapsed_ms, proposals, *, recovery=None, worker_reused=False):
    """Include child inference on the next existing owner event, without a new transition."""
    holder = _CONTEXT.get()
    if holder:
        totals = holder[0]._live.native
        if worker_reused:
            totals["native_worker_reuses"] = totals.get("native_worker_reuses", 0) + 1
        if recovery:
            totals["native_recovery_attempts"] = totals.get("native_recovery_attempts", 0) + 1
            if status == "completed":
                totals["native_recoveries"] = totals.get("native_recoveries", 0) + 1
            totals["guardian_recovery"] = {**recovery, "outcome": status}
        # The enclosing task and inference owner may differ, for example
        # Manipulation reviews a transfer inside the Vision handoff.
        if isinstance(owner, str) and _ID.fullmatch(owner):
            owners = totals.get("native_owners", {})
            totals["native_owners"] = {**owners, owner: owners.get(owner, 0) + 1}
        for key, value in (("native_sessions", 1), ("native_proposals", proposals),
                           ("native_ms", elapsed_ms), ("native_errors", int(status != "completed"))):
            totals[key] = totals.get(key, 0) + value


def current_task_context() -> TaskContext | None:
    """An inherited ContextVar does not make a callback the owner."""
    holder = _CONTEXT.get()
    if holder:
        ctx = holder[0]
        try:
            ctx._check_owner()
        except RuntimeError:
            return None
        return ctx
    return None


class HarnessCoordinator:
    """Share one instance across module contexts; never holds an inference lease."""

    def __init__(self, max_tasks: int = 2):
        if type(max_tasks) is not int or not 1 <= max_tasks <= 2:
            raise ValueError("max_tasks must be 1 or 2")
        self._capacity = max_tasks
        self._loop = None
        self._slots = None
        self._live: dict[str, _Live] = {}
        self._history: OrderedDict[str, tuple[dict, bytes | None]] = OrderedDict()
        self._replays: dict[bytes, _Replay] = {}
        self._journals: dict[Path, Journal] = {}
        self._seq = 0
        self._state_writers = set()

    @contextmanager
    def claim_owner_state(self, state):
        """Never turn concurrent API/stage invocations into two state writers."""
        key = id(state)
        if key in self._state_writers:
            raise ValueError("experiment state already has an owner invocation")
        self._state_writers.add(key)
        try:
            yield
        finally:
            self._state_writers.remove(key)

    def _bind(self):
        loop = asyncio.get_running_loop()
        if loop is not self._loop:
            if self._live:
                raise RuntimeError("cannot use a live coordinator on another event loop")
            self._loop = loop
            self._slots = asyncio.BoundedSemaphore(self._capacity)

    def status(self) -> dict:
        return {"active_count": sum(t.held for t in self._live.values()),
                "max_tasks": self._capacity,
                "queued_count": sum(t.status == "queued" for t in self._live.values())}

    def snapshot(self, task_id: str) -> dict:
        if task_id in self._live:
            return dict(self._live[task_id].event)
        return dict(self._history[task_id][0])

    def task_snapshots_for_run(self, run_id: str) -> list[dict]:
        _identifier(run_id)
        return [dict(event) for event in (
            *(value[0] for value in self._history.values()), *(task.event for task in self._live.values())
        ) if event.get("run_id") == run_id]

    def _event(self, task, kind, *, persist=True, **fields):
        self._seq += 1
        event = {**asdict(task.scope), "schema_version": 1, "task_id": task.task_id,
                 "parent_task_id": task.parent_task_id, "name": task.name, "depth": task.depth,
                 "status": task.status, "event_type": f"execution.task.{kind}",
                 "sequence": self._seq if persist else None, **task.native, **task.metrics.fields(), **fields}
        if task.owner:
            event["effect_state"] = task.effect_state
        if task.journal is not None and persist and not task.journal_unconfirmed:
            try:
                event = task.journal.append(event)
            except Exception:
                if not task.owner or not task.admitted:
                    raise
                # From admission on the handler may already have dispatched a
                # device command. A projection fault cannot replace its outcome.
                task.journal_unconfirmed = True
        if task.journal_unconfirmed:
            event.update(journal_status="unconfirmed", sequence=None)
        task.event = event
        if task.emit is None:
            return
        token = _CONTEXT.set(None)
        try:
            observer = task.emit(dict(event))
            if inspect.isawaitable(observer):
                f = asyncio.ensure_future(observer)
                task.observers.add(f)
                def done(f):
                    task.observers.discard(f)
                    if not f.cancelled():
                        f.exception()  # Observer failure is not worker failure.
                f.add_done_callback(done)
        except (Exception, asyncio.CancelledError):
            pass
        finally:
            _CONTEXT.reset(token)

    def _transition(self, task, state):
        task.status = state
        task.metrics.transition(state)
        self._event(task, state)

    async def _acquire(self, task):
        await self._slots.acquire()
        task.held = True
        self._transition(task, "running")

    def _release(self, task):
        if task.held:
            task.held = False
            self._slots.release()

    @asynccontextmanager
    async def _suspend(self, task, state):
        # A failed write before yield still belongs to the running handler.
        self._transition(task, state)
        self._release(task)
        try:
            yield
        finally:
            try:
                self._transition(task, "queued")
            finally:
                # Also reacquire on accounting/journal failure before exposing
                # the exception to user code.
                await self._reenter(task)

    async def _reenter(self, task):
        cancelled = False
        while not task.held:
            try:
                await self._acquire(task)
            except asyncio.CancelledError:
                # Do not deliver user cleanup code back out of this boundary
                # while other handlers occupy all runnable slots.
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError

    def cancel(self, scope: TaskScope, task_id: str) -> bool:
        task = self._live.get(task_id)
        if not task or task.scope != scope or task.cancel_requested or task.status in TERMINAL:
            return False
        self._bind()
        task.cancel_requested = True
        try:
            self._transition(task, "cancel_requested")
        finally:
            task.worker.cancel()
        return True

    def send_message(self, scope: TaskScope, task_id: str, message_id: str, payload: dict) -> bool:
        task = self._live.get(task_id)
        if not task or task.scope != scope or task.cancel_requested or task.status in TERMINAL:
            return False
        self._bind()
        _identifier(message_id)
        ref = hashlib.sha256(message_id.encode()).hexdigest()
        if ref in task.message_ids or task.mailbox.full() or len(task.message_ids) >= 4096:
            return False
        raw = _encode(payload, _MESSAGE_LIMIT)
        task.message_ids.add(ref)
        task.mailbox.put_nowait((ref, raw))
        self._event(task, "message_queued", message_ref=ref)
        return True

    async def run(self, scope: TaskScope, spec: TaskSpec, *, journal_dir: Path | None = None,
                  emit: Callable | None = None, idempotency_key: str | None = None) -> dict:
        if _ACTIVE.get() is not None:
            raise RuntimeError("nested harness run: use run_children")
        self._bind()
        raw = _encode(spec.payload, _INPUT_LIMIT)
        key = None
        if idempotency_key is not None:
            _identifier(idempotency_key)
            key = hashlib.sha256(json.dumps([asdict(scope), idempotency_key]).encode()).digest()
            fingerprint = hashlib.sha256((spec.name + "\0" + raw).encode()).digest()
            if key in self._replays:
                replay = self._replays[key]
                if fingerprint != replay.fingerprint:
                    raise ValueError("idempotency key conflict")
                if replay.outcome is None:
                    raise ValueError("idempotency result expired")
                state, data = await asyncio.shield(replay.outcome)
                if state == "cancelled":
                    raise asyncio.CancelledError
                if state == "failed":
                    raise RuntimeError("original task failed")
                if state == "unconfirmed":
                    raise RuntimeError(_UNCONFIRMED)
                return json.loads(data)
            # Retain digest-only tombstones. Exhaustion is a rejection, not
            # silent re-execution of an evicted command.
            if len(self._replays) >= 16384:
                raise RuntimeError("idempotency registry full")
        if len(self._live) >= _LIVE_LIMIT:
            raise RuntimeError("too many unfinished tasks")
        journal = self._open_journal(journal_dir)
        replay_info = (key, fingerprint) if key is not None else None
        return await self._execute(scope, spec, raw, None, journal, emit, replay_info)

    def _open_journal(self, directory):
        if directory is None:
            return None
        directory = Path(directory).absolute()
        if directory not in self._journals:
            self._journals[directory] = Journal(directory)
        return self._journals[directory]

    async def run_owner(self, scope: TaskScope, handler: Callable[[TaskContext], Awaitable[_OwnerResult]],
                        *, journal: Path | None = None, emit=None) -> _OwnerResult:
        """Await a trusted owner in the caller's task. No serialization, replay or pin."""
        if _ACTIVE.get() is not None:
            raise RuntimeError("nested harness run: use run_children")
        self._bind()
        if len(self._live) >= _LIVE_LIMIT:
            raise RuntimeError("too many unfinished tasks")
        return await self._execute(scope, None, None, None, self._open_journal(journal),
                                   emit, None, owner_handler=handler)

    async def _execute(self, scope, spec, raw, parent, journal, emit, replay_info, *, owner_handler=None):
        if len(self._live) >= _LIVE_LIMIT:
            raise RuntimeError("too many unfinished tasks")
        task = _Live(scope, "module.invocation" if owner_handler is not None else spec.name,
                     parent.task_id if parent else None, parent.depth + 1 if parent else 0,
                     asyncio.current_task(), journal, emit, owner=owner_handler is not None)
        self._live[task.task_id] = task
        key = None
        if replay_info is not None:
            key, fingerprint = replay_info
            self._replays[key] = _Replay(fingerprint, task.task_id, self._loop.create_future())
        token = _ACTIVE.set(task.task_id)
        task.initial_cancels = task.worker.cancelling()
        holder = []
        context_token = _CONTEXT.set(holder)
        state, data = "failed", None
        try:
            self._transition(task, "queued")
            await self._acquire(task)
            if task.cancel_requested:
                raise asyncio.CancelledError
            ctx = TaskContext(self, task, {} if task.owner else json.loads(raw))
            holder.append(ctx)
            task.admitted = True
            result = await (owner_handler if task.owner else spec.handler)(ctx)
            ctx._check_owner()
            if task.owner:
                state = "completed"
                return result
            data = _encode(result, _INPUT_LIMIT)
            state = "completed"
            return json.loads(data)
        except asyncio.CancelledError:
            state = "cancelled"
            raise
        except Exception as exc:
            task.metrics.failure = error_kind(exc, task.metrics.failure or ("owner" if task.owner else "task"))
            if task.owner and task.effect_state in {"unknown", "returned"}:
                raise OwnerEffectNotReplayable("Owner failed after tool dispatch; require reconciliation") from exc
            raise
        finally:
            self._release(task)
            try:
                self._transition(task, state)
            except Exception as exc:
                # A completed handler is not a confirmed success if its
                # required terminal record failed. Never retry the action or
                # write a speculative replacement to the same broken journal.
                # Existing handler exceptions and cancellation keep precedence.
                if state == "completed":
                    state, data = "unconfirmed", None
                task.status = "cancelled" if state == "cancelled" else "failed"
                self._event(task, task.status, persist=False, journal_status="unconfirmed")
                if state == "unconfirmed":
                    raise RuntimeError(_UNCONFIRMED) from exc
            finally:
                holder.clear()
                _CONTEXT.reset(context_token)
                _ACTIVE.reset(token)
                del self._live[task.task_id]
                self._history[task.task_id] = (task.event, key)
                if key is not None:
                    self._replays[key].outcome.set_result((state, data))
                if len(self._history) > _HISTORY_LIMIT:
                    _, (_, expired_key) = self._history.popitem(last=False)
                    if expired_key is not None:
                        self._replays[expired_key].outcome = None
                if journal and not any(t.journal is journal for t in self._live.values()):
                    self._journals.pop(journal.directory, None)
                    journal.close()
                if task.observers:
                    await asyncio.gather(*task.observers, return_exceptions=True)
                if task.owner and state == "completed":
                    # Terminal observers can yield. Recheck before handing the
                    # typed result back, while its effect settlement is known.
                    try:
                        ctx._verify_inputs()
                    except Exception as exc:
                        if task.effect_state in {"returned", "unknown"}:
                            raise OwnerEffectNotReplayable(
                                "Owner changed after tool dispatch; require reconciliation") from exc
                        raise
