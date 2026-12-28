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
from backends.endpoint_routes import inference_routes, resolve_endpoint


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
        row = self.revision["registration"]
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
        return {
            "registration": deepcopy(row),
            "backend_address": getattr(self.backend, "_base_url", None),
            "backend_credentials": (getattr(self.backend, "_api_key_base_url", None),
                                    getattr(self.backend, "_api_key", None)),
            "manager": manager,
            "manager_target": deepcopy(target),
            "manager_routing": (getattr(manager, "_node_host", None), getattr(manager, "_cluster_container", None),
                                getattr(manager, "_namespace", None), getattr(manager, "enabled", None)),
            "account_scope": (getattr(self.backend, "_organization", None), getattr(self.backend, "_project", None)),
            "routing_policy": getattr(self.backend, "_api_routing_enabled", None),
        }

    def _binding_change(self):
        """Report only the first differing category, never values or untrusted field names."""
        try:
            provider, backend, reference = self.resolve()
        except (ValueError, KeyError):
            return "route_unavailable"
        if provider != self.provider:
            return "provider"
        if backend is not self.backend:
            return "backend_instance"
        if reference != self.reference:
            return "endpoint_reference"
        try:
            current = self._revision()
        except (ValueError, KeyError):
            return "registration_unavailable"
        if current == self.revision:
            return None
        before, after = self.revision["registration"], current["registration"]
        for field, category in (("access_token", "endpoint_credentials"), ("base_url", "endpoint_address"),
                                ("model", "endpoint_model"), ("management_id", "endpoint_manager"),
                                ("capabilities", "endpoint_capabilities")):
            if before.get(field) != after.get(field):
                return category
        return next(key for key in current if current[key] != self.revision[key])

    def check(self, phase="validation"):
        self.verify_scope()
        if category := self._binding_change():
            raise EndpointBindingChanged(f"Harness endpoint binding changed (category={category}, phase={phase})")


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
                pin.check("after_response")  # A native read batch must not dispatch against a stale binding.
            else:
                pin.verify_scope()
    finally:
        _BEFORE_SEND.reset(token)


def endpoint_pinned():
    return _PIN.get() is not None


def check_recovery_scope():
    """Validate the original route and owner inputs without delivering a second receipt."""
    if pin := _PIN.get():
        pin.check("recovery")


class OwnerEndpointPin(_EndpointPin):
    """A bounded inference checkpoint; no graph task, journal, lease or effect dispatch."""

    async def recheck_local_provider(self, ctx, task):
        """Revalidate only a timed-out local route after a completed inference."""
        recheck = getattr(self.backend, "recheck_expired_serving", None)
        if self.provider != "vllm" or not callable(recheck) or self.backend.is_serving(self.reference):
            return
        base = getattr(ctx, "_base", ctx)

        def same_route():
            self.verify_scope()
            try:
                llm = getattr(ctx, "_llm", {}) or {}
                if (base.active_backend != self.provider or ctx.active_backend != self.provider
                        or any(llm.get(k) for k in ("backend", "primary", "model", "fallback"))):
                    return False
                # Select the configured primary independently of the serving cache.
                router = base.model_routers.get(self.provider) or base.model_router
                backend = base.primary_backends.get(self.provider) or base.primary_backend
                return (backend is self.backend
                        and router.select(getattr(ctx, "_task_type", "") or task).primary == self.reference
                        and self._revision() == self.revision and self._binding_change() == "provider")
            except (AttributeError, ValueError, KeyError):
                return False

        if same_route():
            await recheck(self.reference, same_route)

    @contextmanager
    def inference(self, budget):
        if endpoint_pinned():
            raise ValueError("Cannot nest owner inference inside another admitted task")
        self.check("before_inference")
        token = _PIN.set(self)
        try:
            with harness_request_budget(budget):
                yield
            self.check("after_inference")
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
    pin.check("before_dispatch")
    deliver = _BEFORE_SEND.get()

    delivered = False

    def check_before_http():
        nonlocal delivered
        pin.check("before_http")
        # A connection failure may be retried on this same binding. Every
        # attempt verifies the pin, but delivery belongs to the logical request.
        if deliver is not None and not delivered:
            deliver()
            delivered = True

    kwargs["harness_pre_send"] = check_before_http


def decision_endpoint(base, active_backend, llm, task_type):
    """Snapshot the first configured attempt; actual transport must independently match."""
    route = inference_routes(base, task_type, active=active_backend, llm=llm)[0]
    return route.provider, route.backend, route.reference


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
        pin.check("before_worker")
        token = _PIN.set(pin)
        try:
            with harness_request_budget(budget):
                result = await worker(task)
            pin.check("after_worker")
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
        pin.check("after_task")  # A terminal event observer can yield before run() returns.
    except EndpointBindingChanged as exc:
        exc.receipt = receipt()
        raise
    result["harness_task"] = receipt()
    return result
