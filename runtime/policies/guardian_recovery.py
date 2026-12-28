"""Guardian recovery selection for read-only operations inside an active invocation."""

from __future__ import annotations

import anyio
import httpx


RECOVERY_TOOLS = {
    "delivery_interrupted": "redeliver_response",
    "session_unavailable": "replace_worker",
    "connection_unavailable": "reconnect_provider",
    "observation_unavailable": "device.health",
}


def _plan(cause):
    return {"cause": cause, "tool": RECOVERY_TOOLS[cause]}


class NativeTransportError(RuntimeError):
    """An isolated local session lost its transport or did not close cleanly."""


def recovery_plan(operation, error, *, has_response=False):
    """Identify a concrete retry boundary. Never interpret error prose as a capability."""
    if operation == "native_session" and isinstance(error, ExceptionGroup):
        # AnyIO's MCP lifespan wraps even a single failed ACP operation.
        # Recover only if every nested failure describes the same transport boundary.
        plans = [recovery_plan(operation, sub, has_response=has_response) for sub in error.exceptions]
        return plans[0] if all(plans) else None
    if operation == "native_session" and isinstance(
        error, (NativeTransportError, ConnectionError, TimeoutError,
                anyio.BrokenResourceError, anyio.ClosedResourceError, anyio.EndOfStream)
    ):
        if has_response:
            return _plan("delivery_interrupted")
        return _plan("session_unavailable")
    if operation == "inference" and isinstance(
        error, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
    ):
        # The provider has not received this request. A read timeout, partial
        # response, invalid proposal or refusal must stay with its owner.
        return _plan("connection_unavailable")
    if operation == "device.health" and isinstance(
        error, (ConnectionError, TimeoutError, httpx.NetworkError, httpx.TimeoutException)
    ):
        return _plan("observation_unavailable")
    return None
