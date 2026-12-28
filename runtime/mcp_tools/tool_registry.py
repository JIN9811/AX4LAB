"""
File purpose:
- Dynamic registry for MCP-compatible tools with structured inputs/outputs.

Key classes/functions:
- ToolRegistry

Inputs/outputs:
- Input: tool name and parameter payload
- Output: tool execution dictionary

Dependencies:
- collections.abc.Callable

Modification guide:
- Safe places to edit: registration helpers
- Risky places to edit: execution contract used by agents
- Related files: mcp_tools/mock_tools.py, agents/*.py
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from device_bridges.module_contract import BridgeTool
from experiments.job_queue import DeviceJobQueue
from utils.agent_artifact_archive import record_tool_artifact

ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]


DeviceKey = str | Callable[[dict[str, Any]], str]
InputSchema = dict[str, Any] | type[BaseModel]


class ToolRegistry:
    """Runtime registry for pluggable tools."""

    def __init__(self, job_queue: DeviceJobQueue | None = None) -> None:
        self._tools: dict[str, ToolHandler] = {}
        self._metadata: dict[str, tuple[str, InputSchema | None]] = {}
        self._tool_devices: dict[str, DeviceKey] = {}
        self._resources: dict[str, Any] = {}
        self._job_queue = job_queue or DeviceJobQueue()
        self._installed: dict[str, BridgeTool] = {}
        self._claim_root = None

    def install_bridges(self, modules, *, memory_root):
        """Validate a startup batch before publishing any names to this registry."""
        staged = {}
        for module in modules:
            if module.install is None:
                continue
            declared = module.describe().get("tools")
            tools = tuple(module.install())
            if (not tools or not isinstance(declared, list) or len(declared) != len(tools)
                    or not all(isinstance(tool, BridgeTool) for tool in tools)
                    or set(declared) != {tool.name for tool in tools}):
                raise ValueError("Bridge bindings must match declared tools")
            for tool in tools:
                from agents.module_discovery import installed_contracts
                if tool.owner not in installed_contracts():
                    raise ValueError("Unregistered bridge owner: " + tool.owner)
                if tool.name in self._tools or tool.name in self._installed or tool.name in staged:
                    raise ValueError("Duplicate installed tool: " + tool.name)
                staged[tool.name] = tool
        if self._claim_root is not None and self._claim_root != memory_root:
            raise ValueError("Cannot change the workcell ownership root")
        self._claim_root = memory_root
        self._installed.update(staged)

    def installed_tool(self, name):
        return self._installed.get(name)

    def register(
        self,
        name: str,
        handler: ToolHandler,
        *,
        device: DeviceKey | None = None,
        description: str = "",
        input_schema: InputSchema | None = None,
    ) -> None:
        """Register or replace a handler and its optional public discovery metadata."""
        if name in self._installed:
            raise ValueError("Cannot shadow an installed tool")
        self._tools[name] = handler
        self._metadata[name] = (description, input_schema)
        if device:
            self._tool_devices[name] = device
        else:
            self._tool_devices.pop(name, None)

    def tool_metadata(self, name: str) -> tuple[str, InputSchema | None]:
        """Return discovery metadata without handing the caller an execution function."""
        if name in self._installed:
            handler = self._installed[name].handler
            return getattr(handler, "description", ""), getattr(handler, "input_schema", None)
        return self._metadata[name]

    def register_resource(self, name: str, resource: Any) -> None:
        """Expose a shared runtime resource without making it an executable tool."""
        self._resources[name] = resource

    def resource(self, name: str) -> Any | None:
        """Return a shared runtime resource registered by a tool package."""
        return self._resources.get(name)

    def call(self, name: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call a registered tool by name."""
        if name in self._installed:
            raise PermissionError("Installed tool requires its owning module context")
        if name not in self._tools:
            raise KeyError(f"Tool not found: {name}")
        normalized = dict(payload or {})
        archived = ({key: value for key, value in normalized.items()
                     if key not in {'_cancel_event', '_progress_callback'}}
                    if name in {'cae.prepare_static_analysis', 'cae.run_static_analysis'} else normalized)
        record_tool_artifact("tool_started", name, archived)
        try:
            if name in self._tool_devices:
                device = self._tool_devices[name]
                result = self._job_queue.submit_sync(
                    device=device(normalized) if callable(device) else device,
                    tool_name=name,
                    handler=self._tools[name],
                    payload=normalized,
                )
            else:
                result = self._tools[name](normalized)
        except Exception as exc:
            record_tool_artifact("tool_failed", name, {"error_type": type(exc).__name__})
            raise
        record_tool_artifact("tool_result", name, result)
        return result

    def list_tools(self) -> list[str]:
        """Return sorted list of registered tool names."""
        return sorted(self._tools.keys() | self._installed.keys())

    @property
    def device_job_queue(self) -> DeviceJobQueue:
        """Share the process-owned queue with adapters that supply their own local handler."""
        return self._job_queue

    def queue_status(self) -> dict[str, Any]:
        """Return current device queue/session history."""
        return self._job_queue.status()
