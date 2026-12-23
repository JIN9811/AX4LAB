"""Optional code-owned module bindings for the existing agent registry."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Callable

from pydantic import BaseModel

from agents.base_agent import BaseAgent


@dataclass(frozen=True)
class OwnerContract:
    """Installed-only hooks, not accepted from the graph or a package descriptor."""

    metadata: tuple[str, ...] = ()
    state_fields: tuple[str, ...] = ()
    evidence: Callable[[Any], Any] | None = None
    native_inputs: tuple[tuple[str, type[BaseModel]], ...] = ()
    validate_result: Callable[[dict], bool] | None = None
    standalone_decisions: bool = True

    def __post_init__(self):
        names = set()
        for tool, model in self.native_inputs:
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tool) or tool in names:
                raise ValueError("Invalid or duplicate native tool")
            names.add(tool)
            if (not issubclass(model, BaseModel) or model.model_config.get("extra") != "forbid"
                    or {"reason", "evidence_refs"} & model.model_fields.keys()):
                raise ValueError("Native argument model must be closed and omit envelope fields")

    def check_arguments(self, tool, fields):
        model = dict(self.native_inputs).get(tool)
        if model:
            model.model_validate(fields, strict=True)


@dataclass(frozen=True)
class AgentModule:
    """Installed code supplies callables; public metadata never grants execution."""

    module_id: str
    agent_name: str
    version: str
    factory: Callable[[], BaseAgent]
    descriptor_json: str
    project_report: Callable[[dict, dict], dict] | None = None
    frontend_root: Path | None = None
    owner: OwnerContract | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", self.module_id):
            raise ValueError("Invalid module ID")
        if not self.agent_name or not self.version or not callable(self.factory):
            raise ValueError("Module requires an agent name, version and code factory")
        descriptor = json.loads(self.descriptor_json)
        if not isinstance(descriptor, dict):
            raise ValueError("Module description must be an object")
        if {"id", "kind", "agent_name", "version", "handler", "schema"} & descriptor.keys():
            raise ValueError("Module metadata must not override registered identity")

    def describe(self) -> dict[str, Any]:
        """Return a detached, serializable contract without callables/local paths."""
        return {
            **json.loads(self.descriptor_json),
            "schema": "ax4lab.agent_module.v1",
            "kind": "agent",
            "id": self.module_id,
            "agent_name": self.agent_name,
            "version": self.version,
            "handler": f"agent.{self.agent_name}",
        }
