"""Exercise MCP transports using real dispatch paths and non-device handlers."""

import asyncio
import json
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.memory import create_connected_server_and_client_session

from backends.tool_calling import LLMToolCall, NativeToolRequest
from device_bridges.module_contract import BridgeModule, BridgeTool
from mcp_tools.operation_checkpoint import Checkpoint
from mcp_tools.operation_server import OperatorEndpoint, install_operations, operation_server
from mcp_tools.tool_registry import ToolRegistry
from orchestrator.module_context import ModuleRuntimeContext
from orchestrator.state import Stage


def host(registry):
    return NS(
        _deps=NS(agent_context=NS(tools=registry)), _state=NS(stage=Stage.IDLE, run_metadata={})
    )


@pytest.mark.asyncio
async def test_operator_transport_paging_and_receipts(tmp_path):
    app = FastAPI()
    registry = ToolRegistry()
    hits = []
    for i in range(68):
        name = f"sample.read_{i:02}"
        registry.register(
            name, lambda payload: hits.append(payload) or {"ok": True, "job_id": "j1"}
        )
    controller = host(registry)
    endpoint = install_operations(app, lambda: controller, tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as web:
        assert (
            await web.post("/mcp", headers={"Origin": "https://external.invalid"})
        ).status_code == 403
        async with (
            streamable_http_client("http://127.0.0.1/mcp", http_client=web) as (r, w, _),
            ClientSession(r, w) as client,
        ):
            await client.initialize()
            page = await client.list_tools()
            assert len(page.tools) == 64
            registry.register("sample.read_99", dict)
            last = await client.list_tools(page.nextCursor)
            assert [t.name for t in page.tools + last.tools] == registry.list_tools()
            assert not last.nextCursor and not hits
            assert (await client.call_tool("unavailable", {})).isError
            meta = {"ax4lab/idempotencyKey": "one"}
            result = await client.call_tool(name, {"mode": "read"}, meta=meta)
            assert result.structuredContent == {"ok": True, "job_id": "j1"}
            dup = await client.call_tool(name, {"mode": "read"}, meta=meta)
            assert dup.structuredContent["receipt"]["id"] == result.meta["ax4lab/receipt"]
            conflict = await client.call_tool(name, {"mode": "other"}, meta=meta)
            assert conflict.isError
            assert len((await client.list_resources()).resources) == 2
            summary = await client.read_resource("ax4lab://workbench/receipts")
            assert json.loads(summary.contents[0].text)[name]["reference"] == "j1"
            assert hits == [{"mode": "read"}]
    assert endpoint.receipts.lookup("one")["status"] == "completed"
    retry = await OperatorEndpoint(lambda: controller, tmp_path).call(
        name=name, arguments={"mode": "read"}, key="one"
    )
    assert retry["result"]["duplicate"] and len(hits) == 1


@pytest.mark.asyncio
async def test_concurrent_delivery_keeps_owner_queue_and_unknown_outcome(tmp_path):
    registry = ToolRegistry()
    hits = []

    def interrupted(payload):
        hits.append(payload)
        raise RuntimeError("private owner detail")

    registry.register("sample.task", interrupted, device="sample")
    owner = host(registry)
    endpoint = OperatorEndpoint(lambda: owner, tmp_path)

    def invoke():
        return endpoint.call(name="sample.task", arguments={}, key="task")

    first, second = await asyncio.gather(invoke(), invoke())
    assert len(hits) == 1 and not first["ok"] and not second["ok"]
    assert endpoint.receipts.lookup("task")["status"] == "unconfirmed"
    assert "private owner detail" not in str((first, second))
    assert (await invoke())["result"]["duplicate"]
    assert len(hits) == 1


@pytest.mark.asyncio
async def test_installed_tool_only_through_current_assignment(tmp_path):
    registry = ToolRegistry()
    name = "extension.read"
    binding = BridgeTool(
        name, "analysis", "read", lambda payload: {"ok": True, "value": payload["n"]}
    )
    registry.install_bridges(
        [BridgeModule("extension", "1.0.0", json.dumps({"tools": [name]}), lambda: (binding,))],
        memory_root=tmp_path,
    )
    owner = host(registry)
    assert not (
        await OperatorEndpoint(lambda: owner, tmp_path).call(name=name, arguments={}, key="x")
    )["ok"]
    config = {"id": "analysis", "tools": [name]}
    ctx = ModuleRuntimeContext(
        NS(tools=registry, active_backend="vllm"),
        config,
        Stage.ANALYSIS,
        current_module=lambda: config,
        bound_owner="analysis",
    )
    async with create_connected_server_and_client_session(ctx.mcp_server()) as client:
        assert [t.name for t in (await client.list_tools()).tools] == [name]
        result = await client.call_tool(name, {"n": 7})
        assert result.structuredContent == {"ok": True, "value": 7}
        config["tools"] = []
        assert (await client.call_tool(name, {"n": 8})).isError


@pytest.mark.asyncio
async def test_scoped_owner_action_one_delivery_and_no_cross_role():
    native = NativeToolRequest(
        [
            {
                "type": "function",
                "function": {
                    "name": "accept",
                    "parameters": {"type": "object", "properties": {"n": {"type": "integer"}}},
                },
            }
        ]
    )
    seen = []
    binding = Checkpoint("analysis", native, lambda verb, args: seen.append(verb) or args["n"])
    async with create_connected_server_and_client_session(binding.server) as client:
        assert (await client.call_tool("bo.accept", {"n": 2})).isError
    call = LLMToolCall("id1", "accept", '{"n":2}')
    assert await binding.invoke(call) == 2
    with pytest.raises(ValueError):
        await binding.invoke(call)
    assert seen == ["accept"]


@pytest.mark.asyncio
async def test_worker_lease_is_not_exposed_to_client():
    registry = ToolRegistry()
    prefix = "equipment.pyautogui.computer_use_"
    registry.register(
        prefix + "acquire", lambda p: {"ok": True, "session_id": "abc", "lease_token": "private"}
    )
    registry.register(prefix + "status", lambda p: {"ok": p.get("lease_token") == "private"})
    registry.register(prefix + "release", lambda p: {"ok": True})
    async with create_connected_server_and_client_session(operation_server(registry)) as client:
        assert "private" not in str(await client.call_tool(prefix + "acquire", {"run_id": "a"}))
        payload = {"run_id": "a", "session_id": "abc"}
        assert (await client.call_tool(prefix + "status", payload)).structuredContent["ok"]
        assert (await client.call_tool(prefix + "status", {**payload, "run_id": "b"})).isError
        assert (
            await client.call_tool(prefix + "status", {**payload, "leaseToken": "private"})
        ).isError
        await client.call_tool(prefix + "release", payload)
        assert (await client.call_tool(prefix + "status", payload)).isError
