"""Installed bridge bindings. Public descriptors never select executable code."""
from dataclasses import dataclass
import json
import re
from typing import Any, Callable


@dataclass(frozen=True)
class BridgeTool:
    name: str
    owner: str
    effect: str
    handler: Callable[[dict], dict]
    resources: tuple[str, ...] = ()
    approval: Callable[[Any, dict], str | None] | None = None
    verify: Callable[[str, dict, dict], bool] | None = None

    def __post_init__(self):
        if (not re.fullmatch(r"[a-z][a-z0-9_.]*", self.name)
                or not re.fullmatch(r"[a-z][a-z0-9_]*", self.owner)
                or not callable(self.handler)):
            raise ValueError("Invalid installed tool binding")
        if self.effect == "read":
            if self.resources or self.approval or self.verify:
                raise ValueError("Read tool must not declare a device effect")
        elif (self.effect != "device" or not isinstance(self.resources, tuple) or not self.resources
              or any(not r or r.strip() != r for r in self.resources)
              or len(set(self.resources)) != len(self.resources)
              or not callable(self.approval) or not callable(self.verify)):
            raise ValueError("Device tools require resources, approval and evidence verification")


@dataclass(frozen=True)
class BridgeModule:
    module_id: str
    version: str
    descriptor_json: str
    install: Callable[[], tuple[BridgeTool, ...]] | None = None

    def __post_init__(self):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", self.module_id):
            raise ValueError("Invalid bridge ID")
        if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", self.version):
            raise ValueError("Bridge version must be exact major.minor.patch")
        data = json.loads(self.descriptor_json)
        if not isinstance(data, dict) or {"schema", "id", "version", "kind"} & data.keys():
            raise ValueError("Invalid bridge metadata or identity override")

    def describe(self) -> dict[str, Any]:
        return {**json.loads(self.descriptor_json), "schema": "ax4lab.bridge_module.v1",
                "kind": "device_bridge", "id": self.module_id, "version": self.version}
