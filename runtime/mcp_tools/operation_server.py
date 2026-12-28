"""Streamable HTTP for operator tools and in-process MCP for assigned modules."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.shared.memory import create_connected_server_and_client_session
from starlette.datastructures import Headers
from starlette.routing import Route

from mcp_tools.operation_receipts import Receipts
from mcp_tools.operation_schemas import _private, describe_tool
from orchestrator.module_tools import ModuleToolRegistryProxy
from orchestrator.state import Stage

PAGE_SIZE = 64
CATALOG = "ax4lab://workbench/catalog"
RECENT = "ax4lab://workbench/receipts"


class WorkerLeases:
    """Keep worker credentials in the dispatch process, bound to the acquired session."""

    prefix = "equipment.pyautogui.computer_use_"
    fields = ("execution_id", "run_id", "cycle_id", "specimen_id", "equipment_profile_id")

    def __init__(self):
        self.lock = threading.Lock()
        self.active = {}

    def call(self, tools, name, payload):
        if not name.startswith(self.prefix):
            return tools.call(name, payload)
        op = name[len(self.prefix) :]
        scope = tuple(payload.get(k) for k in self.fields)
        sid = payload.get("session_id")
        with self.lock:
            self.active = {k: v for k, v in self.active.items() if v[0] > monotonic()}
            lease = self.active.get((sid, scope))
        if lease and op != "acquire":
            payload = {**payload, "lease_token": lease[1]}
        result = tools.call(name, payload)
        if isinstance(result, dict) and result.get("ok"):
            with self.lock:
                if op == "acquire" and result.get("session_id") and result.get("lease_token"):
                    duration = result.get("lease_seconds") or payload.get("lease_seconds") or 3600
                    self.active[result["session_id"], scope] = (
                        monotonic() + float(duration),
                        result["lease_token"],
                    )
                elif op == "release":
                    self.active.pop((sid, scope), None)
        return result


def _public(value):
    if isinstance(value, list):
        return [_public(v) for v in value]
    if isinstance(value, dict):
        return {k: _public(v) for k, v in value.items() if not _private(k)}
    return value


def _failure(message, receipt=None):
    return types.CallToolResult(
        isError=True,
        content=[types.TextContent(type="text", text=message)],
        _meta={"ax4lab/receipt": receipt} if receipt else None,
    )


def operation_server(
    tools, *, receipts=None, artifact_root=None, retry_key=None, leases=None, current=None
):
    """The caller supplies the actual scoped registry. No client-specified owner is accepted."""
    server = Server("ax4lab")
    leases = leases or WorkerLeases()
    names = frozenset(tools.list_tools())
    descriptions = {}

    def describe(name):
        if name not in descriptions:
            descriptions[name] = describe_tool(tools, name)
        return descriptions[name]

    @server.list_tools()
    async def discover(request: types.ListToolsRequest) -> types.ListToolsResult:
        cursor = request.params.cursor if request and request.params else None
        # A name cursor stays stable if an earlier package is removed between pages.
        visible = sorted(n for n in names if not cursor or n > cursor)
        page = visible[:PAGE_SIZE]
        return types.ListToolsResult(
            tools=[types.Tool(name=n, **describe(n)) for n in page],
            nextCursor=page[-1] if len(visible) > PAGE_SIZE else None,
        )

    @server.list_resources()
    async def resources():
        pairs = [(CATALOG, "Assigned operations")]
        if receipts is not None:
            pairs.append((RECENT, "Latest operator receipts"))
        return [
            types.Resource(uri=url, name=name, mimeType="application/json") for url, name in pairs
        ]

    @server.read_resource()
    async def read(uri):
        if str(uri) == CATALOG:
            value = [{"id": n, **describe(n)} for n in sorted(names)]
        elif str(uri) == RECENT and receipts is not None:
            value = await asyncio.to_thread(receipts.latest)
        else:
            raise ValueError("Resource unavailable in this assignment.")
        return json.dumps(value, allow_nan=False)

    # Each owning handler already validates its payload. In particular, a schema
    # projection must not silently discard plugin parameters or apply defaults.
    @server.call_tool(validate_input=False)
    async def execute(name: str, arguments: dict[str, Any]):
        if current and not current():
            return _failure("This module assignment has ended.")
        if name not in names or name not in tools.list_tools():
            return _failure("Operation unavailable in this assignment.")
        if arguments != _public(arguments) or "output_dir" in arguments:
            return _failure("This argument belongs to the host.")
        meta = server.request_context.meta
        key = retry_key or (meta and (meta.model_extra or {}).get("ax4lab/idempotencyKey"))
        if key is not None and (not isinstance(key, str) or not key.strip()):
            return _failure("Invalid idempotency key.")
        return await asyncio.to_thread(dispatch, name, arguments, key)

    def dispatch(name, arguments, key):
        try:
            call_id, existing = (
                receipts.start(name, arguments, key) if receipts else (uuid4().hex, None)
            )
        except ValueError:
            return _failure("Idempotency key already used with different arguments.")
        if existing:
            return types.CallToolResult(
                isError=existing["status"] != "completed",
                structuredContent={"duplicate": True, "receipt": existing},
                content=[types.TextContent(type="text", text=json.dumps(existing))],
            )
        try:
            if name == "geometry.generate_metamaterial_stl" and "geometry_request" in arguments:
                if not artifact_root:
                    raise PermissionError("Artifact owner unavailable.")
                arguments = {**arguments, "output_dir": str(artifact_root / call_id)}
            raw = leases.call(tools, name, arguments)
            data = _public(jsonable_encoder(raw))
            if not isinstance(data, dict):
                data = {"result": data}
            text = json.dumps(data, allow_nan=False, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001 - plugin errors may contain credentials
            # A failed transport can follow a successful physical effect.
            if receipts:
                receipts.finish(call_id, "unconfirmed", {})
            return _failure(f"{name} failed ({type(exc).__name__}). Receipt {call_id}.", call_id)
        failed = (
            data.get("ok") is False
            or data.get("success") is False
            or data.get("status") in ("failed", "error", "blocked", "approval_required")
        )
        if receipts:
            receipts.finish(call_id, "failed" if failed else "completed", data)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=text)],
            structuredContent=data,
            isError=failed,
            _meta={"ax4lab/receipt": call_id},
        )

    return server


class OperatorEndpoint:
    """Operator transport behind the application's existing RequestBoundary."""

    def __init__(self, controller: Callable, memory_root: Path):
        self.controller = controller
        self.receipts = Receipts(memory_root)
        self.leases = WorkerLeases()
        self.artifacts = memory_root / "workbench" / "artifacts"

    def server(self, key=None):
        host = self.controller()
        registry, state = host._deps.agent_context.tools, host._state
        # Installed bindings are visible only via the actual module proxy which
        # holds its step ticket and admission callback, never via a forged role.
        public = [n for n in registry.list_tools() if registry.installed_tool(n) is None]
        proxy = ModuleToolRegistryProxy(
            registry, public, getattr(state, "stage", Stage.IDLE), state=state
        )
        return operation_server(
            proxy,
            receipts=self.receipts,
            artifact_root=self.artifacts,
            retry_key=key,
            leases=self.leases,
        )

    async def call(self, *, name, arguments, key):
        """One explicit tool selection from the operator's conversation."""
        async with create_connected_server_and_client_session(self.server(key)) as client:
            result = await client.call_tool(name, arguments)
        data = result.structuredContent or {}
        receipt = (result.meta or {}).get("ax4lab/receipt") or (data.get("receipt") or {}).get("id")
        if data.get("duplicate"):
            answer = f"{name} was already submitted. See receipt {receipt}."
        elif result.isError:
            answer = data.get("message") or (
                result.content[0].text if not data else f"{name} failed."
            )
        else:
            answer = data.get("message") or f"{name} returned {data.get('status', 'a result')}."
        return {
            "ok": not result.isError,
            "operation": name,
            "receipt_id": receipt,
            "answer": str(answer),
            "result": data,
        }

    async def __call__(self, scope, receive, send):
        from starlette.exceptions import HTTPException
        from starlette.requests import Request
        from starlette.responses import JSONResponse

        from app.device_selection import local

        try:
            local(Request(scope))
        except HTTPException as exc:
            return await JSONResponse({"detail": exc.detail}, status_code=exc.status_code)(
                scope, receive, send
            )
        server = self.server(Headers(scope=scope).get("idempotency-key"))
        manager = StreamableHTTPSessionManager(server, stateless=True, json_response=True)
        async with manager.run():
            await manager.handle_request(scope, receive, send)


def install_operations(app, controller, memory_root):
    endpoint = OperatorEndpoint(controller, memory_root)
    app.router.routes.append(Route("/mcp", endpoint, methods=["POST", "GET", "DELETE"], name="mcp"))
    return endpoint
