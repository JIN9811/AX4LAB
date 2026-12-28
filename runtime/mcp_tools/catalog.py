"""Join operator-visible registrations and role actions without granting execution."""

from collections import defaultdict
from pathlib import Path

import yaml

from agents.module_discovery import installed_contracts
from mcp_tools.operation_schemas import describe_tool


def operations(registry, modules: Path) -> dict:
    declared = defaultdict(set)
    actions = {}
    unreadable = []
    contracts = installed_contracts()
    for path in sorted(modules.glob("*/module.yaml")):
        try:
            row = yaml.safe_load(path.read_text(encoding="utf-8"))["module"]
            owner = row["id"]
            if not isinstance(owner, str):
                raise TypeError
            for tool in row.get("tools") or []:
                if isinstance(tool, str):
                    declared[tool].add(owner)
            contract = contracts.get(owner)
            schemas = dict(contract.native_inputs) if contract else {}
            for name in (row.get("harness") or {}).get("allowed_tools") or []:
                if not isinstance(name, str):
                    continue
                key = f"{owner}.{name}"
                actions[key] = {
                    "id": key,
                    "owner": owner,
                    "name": name,
                    "binding": "role",
                    "transportName": key,
                    "description": f"Submit {name} at the current {owner} decision.",
                    "dispatch": "checkpoint" if contract else "unavailable",
                    "inputSchema": schemas[name].model_json_schema() if name in schemas else None,
                }
        except (ValueError, OSError, AttributeError, TypeError, KeyError, yaml.YAMLError):
            unreadable.append(path.parent.name)
    registered = set(registry.list_tools())
    rows = []
    for name in sorted(registered | declared.keys()):
        binding = registry.installed_tool(name)
        rows.append(
            {
                "id": name,
                "transportName": name,
                "dispatch": "owner"
                if binding
                else "registry"
                if name in registered
                else "unavailable",
                **(describe_tool(registry, name) if name in registered else {}),
                "declared_by": sorted(declared[name]),
                "registered": name in registered,
                "binding": "bridge"
                if binding
                else "registry"
                if name in registered
                else "unavailable",
                "owner": binding.owner if binding else None,
                "effect": binding.effect if binding else None,
            }
        )
    return {"operations": rows, "actions": list(actions.values()), "unreadable": unreadable}
