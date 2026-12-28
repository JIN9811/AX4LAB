"""Discovery uses declarations and never needs a live bridge."""

import json

from jsonschema import Draft202012Validator
from pydantic import BaseModel, Field

from mcp_tools.operation_schemas import describe_tool
from mcp_tools.tool_registry import ToolRegistry


def unused(_payload):
    raise AssertionError("Discovery must not execute anything")


def test_plugin_schema_projection_and_replacement():
    class Request(BaseModel):
        query: str
        callback: str = Field(alias="_progress_callback")
        password: str = "private"
        access_token: str = Field(alias="accessToken")
        key: str = Field(alias="X-API-Key")

    registry = ToolRegistry()
    registry.register("plugin.search", unused, description="Search.", input_schema=Request)
    details = describe_tool(registry, "plugin.search")
    assert details["description"] == "Search."
    assert details["inputSchema"]["required"] == ["query"]
    assert set(details["inputSchema"]["properties"]) == {"query"}
    assert "private" not in json.dumps(details)
    replacement = {"type": "object", "properties": {"limit": {"type": "integer"}}}
    registry.register("plugin.search", unused, input_schema=replacement)
    assert describe_tool(registry, "plugin.search") == {
        "description": "plugin.search",
        "inputSchema": replacement,
    }
    registry.register("plugin.search", unused)
    assert describe_tool(registry, "plugin.search")["inputSchema"]["properties"] == {}


def test_saved_task_and_control_schemas_preserve_owner_fields():
    registry = ToolRegistry()
    for name in ("lerobot.manipulation.status", "lerobot.record.control", "lerobot.train.start"):
        registry.register(name, unused)
    task = describe_tool(registry, "lerobot.manipulation.status")["inputSchema"]
    Draft202012Validator.check_schema(task)
    assert {"mtc_task", "research", "robot_run_id"} == set(task["required"])
    assert "revision" in task["properties"]["mtc_task"]["required"]
    assert "run_id" in task["properties"]["research"]["required"]
    controls = describe_tool(registry, "lerobot.record.control")["inputSchema"]["properties"]
    assert "retry" in controls["action"]["enum"]
    assert "policy_type" not in controls
    training = describe_tool(registry, "lerobot.train.start")["inputSchema"]["properties"]
    assert "policy_type" in training and "output_dir" not in training
    training["policy_type"]["type"] = "boolean"
    assert (
        describe_tool(registry, "lerobot.train.start")["inputSchema"]["properties"]["policy_type"][
            "type"
        ]
        == "string"
    )


def test_metadata_changes_neither_validation_nor_owner_payload():
    registry = ToolRegistry()
    registry.register(
        "plugin.project",
        dict,
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "default": "default"},
                "config": {"type": "object", "properties": {"token": {"default": "private"}}},
            },
        },
    )
    assert "private" not in json.dumps(describe_tool(registry, "plugin.project"))
    assert registry.call("plugin.project", {"extension": 3}) == {"extension": 3}
