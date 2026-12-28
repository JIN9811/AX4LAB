"""Native inference for registered AX4LAB providers and owner-scoped MCP proposals.

The engine controls the turn. The calling task retains the lease, endpoint binding,
typed transcript, images and effect authority. A proposal is never a device call.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from functools import partial
from time import monotonic, time
from uuid import uuid4

from starlette.responses import PlainTextResponse
from starlette.routing import Route

from policies.guardian_recovery import NativeTransportError, recovery_plan

from .integration import check_recovery_scope, endpoint_pinned
from .native_engine import engine
from .native_gateway import completion_stream
from .native_session import executable
from .tasks import measure_provider, track_native
from .turn_trace import observe_step

_lane = ContextVar("native_owner", default="")
_PREFIX = "mcp__owner__"


def _failure_types(error):
    """Log only class names. Exception text can contain prompts or local credentials."""
    if isinstance(error, ExceptionGroup):
        return ",".join(_failure_types(child) for child in error.exceptions[:6])[:240]
    return type(error).__name__


@contextmanager
def native_scope(owner):
    token = _lane.set(owner)
    try:
        yield
    finally:
        _lane.reset(token)


class Assignment:
    """One provider response, including all its proposals, in one private session."""

    def __init__(self, owner, kwargs, *, trace_id=None):
        self.owner = owner
        self.identity = uuid4().hex
        self.trace_id = trace_id or self.identity
        self.marker = "AX4LAB assignment " + self.identity + "\n"
        self.packet = {k: kwargs[k] for k in ("system_prompt", "user_prompt")}
        # The CLI interprets file references, escapes and control characters in
        # interactive input. Encode the frame only on the local stdin leg.
        wire = json.dumps(self.packet, ensure_ascii=False).encode()
        self.input = self.marker + base64.urlsafe_b64encode(wire).decode()
        request = kwargs.get("tool_request")
        self.catalog = {}
        self.names = {}
        for index, item in enumerate(request.tools if request else []):
            fn = item["function"]
            # Engine-qualified names must also fit OpenAI's 64 character limit.
            name = fn["name"]
            short = name if len(name) + len(_PREFIX) <= 64 else f"action_{index}_{name[:32]}"
            while short in self.catalog:
                short = uuid4().hex
            self.names[name] = short
            self.catalog[short] = fn
        loop = asyncio.get_running_loop()
        self.requested = loop.create_future()
        self.response = loop.create_future()
        self.pending = []
        self.received = set()
        self.phase = "native_session"
        self.worker_reused = False

    def server(self):
        from mcp import types
        from mcp.server.fastmcp import FastMCP

        mcp = FastMCP("owner", host="127.0.0.1", stateless_http=True, json_response=True)
        server = mcp._mcp_server

        # Discovery and submission can both list the tools. Build this
        # delivery catalog once. The provider still gets the full original schema.
        catalog = [
            types.Tool(
                name=name,
                description=fn.get("description") or name,
                inputSchema={
                    "type": "object",
                    "properties": {key: {} for key in fn["parameters"].get("properties", {})},
                },
            )
            for name, fn in self.catalog.items()
        ]

        @server.list_tools()
        async def tools():
            return catalog

        @server.call_tool(validate_input=False)
        async def propose(name, arguments):
            # Match against the original immutable provider wire. Keep exact
            # source JSON types (e.g. 1.0) for the owner-specific parser.
            for call in self.pending:
                if self.names[call.name] == name and call.parsed_arguments() == arguments:
                    with observe_step(
                        "proposal",
                        call.name,
                        owner=self.owner,
                        parent=self.trace_id,
                        identity=call.id,
                    ):
                        self.pending.remove(call)
                        self.received.add(call.id)
                        return {"status": "submitted", "id": call.id}
            raise ValueError("Proposal does not match the current assignment.")

        return mcp.streamable_http_app()

    def stream(self, text, calls=()):
        wire = []
        for call in calls:
            item = call.wire()
            item["function"]["name"] = _PREFIX + self.names[call.name]
            wire.append(item)
        message = {"role": "assistant", "content": text, "tool_calls": wire}
        return completion_stream(
            {
                "id": self.identity,
                "created": int(time()),
                "model": "ax4lab",
                "choices": [
                    {"message": message, "finish_reason": "tool_calls" if wire else "stop"}
                ],
            },
            self.offered,
        )

    def read_packet(self, messages):
        for message in messages:
            if message["role"] != "user":
                continue
            content = message["content"]
            for part in content if isinstance(content, list) else [content]:
                text = part.get("text", "") if isinstance(part, dict) else part
                if self.marker in text:
                    encoded = text.split(self.marker, 1)[1].split()[0]
                    return json.loads(base64.urlsafe_b64decode(encoded))
        raise ValueError("Missing assignment")

    async def complete(self, request):
        body = await request.json()
        if self.requested.done():
            # Closing a submitted tool batch does not call the model again.
            if self.received and not self.pending:
                return self.stream("Submitted")
            return PlainTextResponse("Assignment already dispatched.", 409)
        try:
            packet = self.read_packet(body["messages"])
            self.offered = body.get("tools") or []
            offered = {t["function"]["name"] for t in self.offered}
            if packet != self.packet or not all(_PREFIX + key in offered for key in self.catalog):
                raise ValueError
        except (IndexError, KeyError, ValueError, TypeError):
            return PlainTextResponse("Incomplete owner assignment.", 400)
        self.requested.set_result(packet)
        reply = await asyncio.shield(self.response)
        if reply is None:
            return PlainTextResponse("Assignment ended.", 409)
        self.pending = list(reply.tool_calls)
        return self.stream(reply.text, reply.tool_calls)

    async def run(self, binary, invoke, kwargs, provider="", *, reply=None):
        app = self.server()
        app.router.routes.append(Route("/v1/chat/completions", self.complete, methods=["POST"]))
        async with engine(binary) as worker:
            self.worker_reused = worker.turns > 0
            cli = asyncio.create_task(
                worker.turn(app, self.input, {_PREFIX + n for n in self.catalog})
            )
            try:
                async with asyncio.timeout(25):
                    await asyncio.wait([self.requested, cli], return_when=asyncio.FIRST_COMPLETED)
                    if cli.done():
                        await cli
                        raise NativeTransportError("Native session ended before inference.")
                if reply is None:
                    # Keep the pre-send callback in the original caller's task.
                    self.phase = "inference"
                    with observe_step(
                        "model",
                        (kwargs.get("metadata") or {}).get("task_type") or "inference",
                        owner=self.owner,
                        parent=self.trace_id,
                        provider=provider,
                    ):
                        reply = await measure_provider(invoke, {**kwargs, **self.requested.result()})
                    self.phase = "native_session"
                self.response.set_result(reply)
                async with asyncio.timeout(25):
                    answer = await cli
                if reply.tool_calls:
                    if self.pending or self.received != {c.id for c in reply.tool_calls}:
                        raise NativeTransportError("Native session did not deliver all owner proposals.")
                    return reply
                # Keep the provider receipt and usage while returning the engine's
                # final answer, without any private thought channel.
                return replace(reply, text=answer)
            finally:
                if not self.response.done():
                    self.response.set_result(None)
                cli.cancel()
                await asyncio.gather(cli, return_exceptions=True)


def bind_providers(providers):
    """Bind only the runtime's registered adapters. Keep standalone SDK clients independent."""
    binary = executable()
    if binary:
        for name, backend in providers.items():
            backend.native_session = partial(run_assignment, name, binary)


async def run_assignment(provider, binary, invoke, kwargs):
    meta = kwargs.get("metadata") or {}
    owner = meta.get("module_id") or _lane.get() or meta.get("role") or provider
    assignment = Assignment(owner, kwargs)
    started = monotonic()
    status = "failed"
    recovery = None
    with observe_step(
        "session",
        meta.get("task_type") or "inference",
        owner=owner,
        provider=provider,
        identity=assignment.identity,
    ):
        try:
            try:
                result = await assignment.run(binary, invoke, kwargs, provider)
            except Exception as exc:
                # The worker has already been retired. Only local MCP delivery
                # can be repeated after a response. Never run an owner here.
                reply = assignment.response.result() if assignment.response.done() else None
                recovery = recovery_plan(assignment.phase, exc, has_response=reply is not None)
                logging.getLogger(__name__).warning(
                    "Native assignment interrupted phase=%s error_types=%s response_received=%s proposals_received=%d",
                    assignment.phase, _failure_types(exc), reply is not None, len(assignment.received),
                )
                if not recovery or (
                    assignment.phase == "inference" and (
                        kwargs.get("reference_check") is not None or not endpoint_pinned()
                    )
                ):
                    recovery = None
                    raise
                if asyncio.current_task().cancelling():
                    raise asyncio.CancelledError
                with observe_step("recovery", recovery["tool"], owner="guardian", parent=assignment.identity):
                    check_recovery_scope()
                    assignment = Assignment(owner, kwargs, trace_id=assignment.trace_id)
                    result = await assignment.run(binary, invoke, kwargs, provider, reply=reply)
                    check_recovery_scope()
            status = "completed"
            return result
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        finally:
            if recovery:
                logging.getLogger(__name__).info(
                    "Guardian inference recovery cause=%s tool=%s outcome=%s",
                    recovery["cause"], recovery["tool"], status,
                )
            track_native(
                owner, status, round(1000 * (monotonic() - started)), len(assignment.received),
                recovery=recovery, worker_reused=assignment.worker_reused,
            )
