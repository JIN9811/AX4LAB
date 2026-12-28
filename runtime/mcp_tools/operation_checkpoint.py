"""Single-assignment MCP tools for the graph's existing decision checkpoints.

Tool IDs include the owning module, even when multiple modules offer the same
local verb. The active owner supplies the exact request and continuation. A
checkpoint is private to the invocation and has no operator HTTP address.
"""

from __future__ import annotations

from agents.harness.turn_trace import observe_step
from mcp import types
from mcp.server.lowlevel import Server
from mcp.shared.memory import create_connected_server_and_client_session


class Checkpoint:
    def __init__(self, owner, request, accept, *, aliases=None):
        self.server = server = Server("ax4lab-" + owner)
        self.values = []
        self.error = None
        self.names = {}
        self.offered = {}
        for row in request.tools:
            fn = row["function"]
            name = fn["name"]
            verb = aliases[name] if aliases else name
            operation = f"{owner}.{verb}"
            if operation in self.offered:
                raise ValueError("Duplicate owner operation")
            self.names[name] = operation
            self.offered[operation] = (
                verb,
                types.Tool(
                    name=operation,
                    description=fn.get("description", verb),
                    inputSchema=fn["parameters"],
                ),
            )

        @server.list_tools()
        async def discover():
            return [tool for _, tool in self.offered.values()]

        @server.call_tool(validate_input=False)
        async def submit(name, arguments):
            # The original owner parser knows the immutable evidence, optional
            # fields and exact JSON value types for this invocation.
            if name not in self.offered or self.values or self.error is not None:
                raise ValueError("Action unavailable for this checkpoint")
            verb, _ = self.offered[name]
            try:
                self.values.append(accept(verb, arguments))
            except Exception as exc:  # noqa: BLE001 - preserve owner exceptions across the private transport
                self.error = exc
                raise ValueError("Owner rejected this action") from None
            return {"operation": name, "status": "submitted"}

    async def invoke(self, call):
        # Keep any typed/private continuation in the owner process. The client
        # sees only a receipt, never an approval token or the run state.
        operation = self.names[call.name]
        with observe_step("checkpoint", operation, owner=operation.partition(".")[0]):
            async with create_connected_server_and_client_session(self.server) as client:
                result = await client.call_tool(operation, call.parsed_arguments())
            if self.error is not None:
                raise self.error
            if result.isError or len(self.values) != 1:
                raise ValueError("MCP assignment did not produce an owner action")
        return self.values[0]
