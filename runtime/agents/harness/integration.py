"""Bind a module-owned task to its graph invocation and configured inference route."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import asdict
import hmac
import json
from pathlib import Path
import re
import secrets
from urllib.parse import urlsplit

from agents.execution_graph import current_execution_identity
from agents.harness.context import harness_request_budget, prepare_harness_request
from agents.harness.tasks import TaskContext, TaskScope, TaskSpec, current_task_context
from backends.endpoint_routes import resolve_endpoint


_REVISION_KEY = secrets.token_bytes(32)


class EndpointBindingChanged(ValueError):
    """Admitted destination is no longer current; never return its worker value."""
    receipt: dict | None = None


class InitialEndpointUnavailable(ValueError):
    """No initial registered route; no task has been submitted."""


class _EndpointPin:
    """Private comparison state; never publish rows, URLs, tokens or their hashes."""
    def __init__(self, resolve, verify_scope):
        self.resolve = resolve
        self.verify_scope = verify_scope
        self.provider, self.backend, self.reference = resolve()
        if (self.provider not in {"vllm", "openai"} or not isinstance(self.reference, str) or
                not re.fullmatch(r"endpoint:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", self.reference)):
            raise ValueError("Harness requires a registered text endpoint")
        self.revision = self._revision()
        row = self.revision[0]
        url = urlsplit(row["base_url"])
        if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment:
            raise ValueError("Invalid registered endpoint URL")
        manager = getattr(self.backend, "_nemoclaw_runtime", None) if row.get("management_id") else None
        target = getattr(manager, "_models", {}).get(row.get("management_id"))
        # Allowlist delivery coordinates only. The keyed stamp is stable in this process,
        # not a public dictionary oracle for private addresses or model/manager names.
        public_fields = [self.provider, self.reference, url.scheme, url.hostname, url.port, url.path.rstrip("/"),
                         row["model"], row.get("management_id"), getattr(target, "deployment", None),
                         getattr(target, "node_port", None), getattr(manager, "_node_host", None),
                         getattr(manager, "_cluster_container", None), getattr(manager, "_namespace", None)]
        self.public_revision = hmac.digest(_REVISION_KEY, json.dumps(public_fields).encode(), "sha256").hex()

    def _revision(self):
        row = resolve_endpoint(self.backend, self.reference)
        if (not isinstance(row, dict) or row.get("provider") != self.provider or
                not isinstance(row.get("base_url"), str) or not row["base_url"] or
                not isinstance(row.get("model"), str) or not row["model"]):
            raise ValueError("Missing or inconsistent registered endpoint")
        manager = getattr(self.backend, "_nemoclaw_runtime", None) if row.get("management_id") else None
        target = getattr(manager, "_models", {}).get(row.get("management_id"))
        return (deepcopy(row), getattr(self.backend, "_base_url", None),
                getattr(self.backend, "_api_key_base_url", None), getattr(self.backend, "_api_key", None),
                manager, deepcopy(target), getattr(manager, "_node_host", None),
                getattr(manager, "_cluster_container", None), getattr(manager, "_namespace", None),
                getattr(manager, "enabled", None), getattr(self.backend, "_organization", None),
                getattr(self.backend, "_project", None), getattr(self.backend, "_api_routing_enabled", None))

    def check(self):
        self.verify_scope()
        try:
            provider, backend, reference = self.resolve()
            unchanged = (provider == self.provider and backend is self.backend and reference == self.reference
                         and self._revision() == self.revision)
        except (ValueError, KeyError):
            unchanged = False
        if not unchanged:
            raise EndpointBindingChanged("Harness endpoint binding changed")


_PIN: ContextVar[_EndpointPin | None] = ContextVar("module_harness_endpoint", default=None)
_BEFORE_SEND: ContextVar[Callable | None] = ContextVar("module_harness_before_send", default=None)


@contextmanager
def before_harness_send(callback, *, verify_response_endpoint=False):
    token = _BEFORE_SEND.set(callback)
    try:
        yield
        # A response to an authorized send may arrive after its owner inputs changed.
        # Don't consume it as evidence or start another round in that case.
        pin = _PIN.get()
        if pin is not None:
            if verify_response_endpoint:
                pin.check()  # A native read batch must not dispatch against a stale binding.
            else:
                pin.verify_scope()
    finally:
        _BEFORE_SEND.reset(token)


def endpoint_pinned():
    return _PIN.get() is not None


class OwnerEndpointPin(_EndpointPin):
    """A bounded inference checkpoint; no graph task, journal, lease or effect dispatch."""

    @contextmanager
    def inference(self, budget):
        if endpoint_pinned():
            raise ValueError("Cannot nest owner inference inside another admitted task")
        self.check()
        token = _PIN.set(self)
        try:
            with harness_request_budget(budget):
                yield
            self.check()
        finally:
            _PIN.reset(token)


def prepare_backend_call(provider, backend, kwargs):
    """Called on final rendered kwargs. No active policy preserves transport defaults."""
    native = kwargs.get("tool_request")
    if native is not None and not getattr(backend, "supports_native_tools", False):
        raise ValueError("Selected backend does not support native tools")
    pin = _PIN.get()
    if isinstance(pin, OwnerEndpointPin):
        # A context reserve must never expand the provider's task-specific output cap.
        cap = getattr(backend, "_max_tokens_for_metadata", lambda _: None)(kwargs.get("metadata"))
        if cap is not None:
            kwargs["metadata"] = {**(kwargs.get("metadata") or {}), "max_tokens": cap}
    kwargs["metadata"] = prepare_harness_request(kwargs["system_prompt"], kwargs["user_prompt"],
        images=kwargs.get("images"), metadata=kwargs.get("metadata"), tool_request=native)
    if pin is None:
        return
    if provider != pin.provider or backend is not pin.backend or kwargs["model"] != pin.reference:
        raise ValueError("Harness destination differs from the admitted route")
    pin.check()
    deliver = _BEFORE_SEND.get()

    def check_before_http():
        pin.check()
        if deliver is not None:
            deliver()

    kwargs["harness_pre_send"] = check_before_http


def decision_endpoint(base, active_backend, llm, task_type):
    """Snapshot the first configured attempt; actual transport must independently match."""
    router = base.model_routers.get(active_backend, base.model_router)
    if (base.backend_fallbacks.get(active_backend) == "openai" and active_backend != "openai"
            and not any(llm.get(key) for key in ("backend", "model", "primary", "fallback"))):
        router = base.model_routers.get("openai", router)
        return "openai", base.fallback_backends.get(active_backend, base.fallback_backend), router.select(task_type).primary
    return (active_backend, base.primary_backends.get(active_backend, base.primary_backend),
            str(llm.get("model") or llm.get("primary") or router.select(task_type).primary))


def _verify_identity(scope, ctx):
    expected = asdict(scope)
    expected.pop("input_revision")
    if not scope.graph_revision or not scope.node_id or current_execution_identity() != expected:
        raise ValueError("Harness task is outside its original execution node")
    ctx.verify_harness_scope(scope)


async def run_module_decision(ctx, *, scope: TaskScope, payload: dict,
                              verify_inputs: Callable[[], None] | None = None,
                              worker: Callable[[TaskContext], Awaitable[dict]]) -> dict:
    def verify_scope():
        _verify_identity(scope, ctx)
        if verify_inputs is not None:
            verify_inputs()

    verify_scope()
    settings = ctx.harness_settings
    coordinator = ctx.harness_coordinator
    if not settings.enabled or coordinator is None or not ctx.artifact_run_root:
        raise ValueError("Enabled task requires a configured coordinator, budget and run storage")
    budget = settings.budget()
    root = Path(ctx.artifact_run_root).resolve()
    run_dir = root / scope.run_id
    directory = run_dir / "harness"
    if run_dir.is_symlink() or directory.is_symlink() or directory.resolve().parent.parent != root:
        raise ValueError("Unsafe harness journal location")
    try:
        pin = _EndpointPin(ctx.harness_decision_endpoint, verify_scope)
    except (ValueError, KeyError) as exc:
        raise InitialEndpointUnavailable("No valid registered decision endpoint") from exc
    last = {}

    def emit(event):
        last.clear()
        last.update(event)
        return ctx.emit_execution_event({"type": event["event_type"], "payload": event})

    async def execute(task):
        pin.check()
        token = _PIN.set(pin)
        try:
            with harness_request_budget(budget):
                result = await worker(task)
            pin.check()
            return result
        finally:
            _PIN.reset(token)

    def receipt():
        return {**last, "journal_ref": f"{scope.run_id}/harness", "provider": pin.provider,
                "endpoint_ref": pin.reference, "endpoint_revision": pin.public_revision}

    try:
        spec = TaskSpec("module.decision", payload, execute)
        parent = current_task_context()
        if parent is not None:
            result = await parent.run_node_child(scope, spec, emit)
        else:
            result = await coordinator.run(scope, spec, journal_dir=directory, emit=emit)
        pin.check()  # A terminal event observer can yield before run() returns.
    except EndpointBindingChanged as exc:
        exc.receipt = receipt()
        raise
    result["harness_task"] = receipt()
    return result
