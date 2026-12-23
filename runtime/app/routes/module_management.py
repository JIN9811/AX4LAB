"""Module management: AX4LAB web interface."""

from __future__ import annotations

from pathlib import Path
import yaml
from typing import Any
from app.live_presentation import manifest_presentation
from graphs import ModuleConfigStore
from graphs.generated_adapter import GENERATED_MODULE_HANDLER_ID
from utils.yaml_cache import read_yaml
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID
from app.routes.objective_access import LIVE_AGENT_DEFINITIONS
from app.routes.module_views import _agent_manifest_icon_path, _agent_manifest_short
from app.routes.graph_catalog import _module_category
from app.routes.module_designer import _module_id_from_graph_node_module_id


def _module_management_runtime_effect() -> dict[str, object]:
    """Describe what module-management load/unload changes and does not change."""
    return {
        "scope": "management_workspace",
        "changes_graph_config": False,
        "changes_runtime_execution": False,
        "requires_validate_dry_run_save_for_activation": True,
    }


def _module_declared_output_contracts(module: dict[str, Any]) -> list[str]:
    """Return output contract identifiers declared by module.yaml."""
    outputs: list[str] = []

    def add(value: object) -> None:
        if isinstance(value, str):
            clean = value.strip()
            if clean and clean not in outputs:
                outputs.append(clean)
        elif isinstance(value, list):
            for entry in value:
                add(entry)

    add(module.get("output_contracts"))
    io_contract = module.get("io_contract") if isinstance(module.get("io_contract"), dict) else {}
    add(io_contract.get("output"))
    return outputs


def _module_supervisor_policy_gate(module: dict[str, Any]) -> dict[str, object]:
    """Check whether supervisor_policy required outputs are declared by the module."""
    policy = module.get("supervisor_policy") if isinstance(module.get("supervisor_policy"), dict) else {}
    required_outputs = []
    if isinstance(policy.get("required_outputs"), list):
        for item in policy.get("required_outputs", []):
            clean = str(item or "").strip()
            if clean and clean not in required_outputs:
                required_outputs.append(clean)
    declared_outputs = _module_declared_output_contracts(module)
    missing_outputs = [item for item in required_outputs if item not in declared_outputs]
    return {
        "present": bool(policy),
        "required_outputs": required_outputs,
        "declared_outputs": declared_outputs,
        "missing_outputs": missing_outputs,
        "ok": not missing_outputs,
    }


def _module_activation_status(
    *,
    status: str,
    contract_ready: bool,
    graph_attached: bool,
    validation_errors: list[str],
    executable_count: int,
    ready_for_live_activation: bool,
) -> str:
    """Return a compact lifecycle label without changing runtime activation."""
    if ready_for_live_activation:
        return "active_graph_attached"
    if status == "draft" and not graph_attached:
        return "draft_unattached"
    if not contract_ready:
        return "contract_incomplete"
    if not graph_attached:
        return "contract_ready_unattached"
    if validation_errors:
        return "validation_blocked"
    if executable_count < 1:
        return "dry_run_blocked"
    return "inactive"


def bind_module_management(services):
    def _module_payload_by_id(module_root: Path | None = None) -> dict[str, dict[str, Any]]:
        """Return active module payloads keyed by module id."""
        modules: dict[str, dict[str, Any]] = {}
        for module_path in sorted((module_root or services.RUNTIME_MODULE_ROOT).glob("*/module.yaml")):
            try:
                raw = read_yaml(module_path) or {}
            except (OSError, yaml.YAMLError):
                continue
            module = raw.get("module", raw) if isinstance(raw, dict) else {}
            if not isinstance(module, dict):
                continue
            module_id = str(module.get("id") or module_path.parent.name).strip()
            if module_id:
                modules[module_id] = module
        return modules

    def _module_attached_to_primary_graph(module_id: str, module: dict[str, Any]) -> bool:
        """Return whether a module is attached to the primary executable graph."""
        graph_binding = module.get("graph") if isinstance(module.get("graph"), dict) else {}
        if graph_binding.get("attached") is False:
            return False
        try:
            config = services._load_runtime_graph_config(PRIMARY_RUNTIME_GRAPH_ID)
        except Exception:
            return bool(graph_binding.get("attached"))
        safe_module_id = ModuleConfigStore.safe_module_id(module_id)
        for node in config.nodes:
            if _module_id_from_graph_node_module_id(node.module_id) == safe_module_id:
                return True
        return bool(graph_binding.get("attached"))

    def _module_management_lifecycle(module_id: str, payload: dict[str, Any]) -> dict[str, object]:
        """Summarize module execution lifecycle state for GUI/CUI parity."""
        normalized = ModuleConfigStore.normalize_payload(dict(payload))
        module = normalized.get("module", {}) if isinstance(normalized, dict) else {}
        if not isinstance(module, dict):
            module = {}
        metadata = module.get("metadata") if isinstance(module.get("metadata"), dict) else {}
        execution = module.get("execution") if isinstance(module.get("execution"), dict) else {}
        status = str(module.get("status") or metadata.get("status") or "active")
        enabled = bool(module.get("enabled", status != "draft"))
        handler = str(module.get("handler") or "").strip()
        pending_registration = bool(metadata.get("pending_handler_registration"))
        graph_attached = _module_attached_to_primary_graph(module_id, module)
        validation_errors = services._validate_module_payload(module_id, normalized)
        dry_run = services._module_dry_run_evidence(module_id, normalized)
        summary = dry_run.get("summary") if isinstance(dry_run.get("summary"), dict) else {}
        executable_count = int(summary.get("executable_count") or 0)
        execution_capability = str(execution.get("capability") or "")
        supervisor_policy_gate = _module_supervisor_policy_gate(module)
        contract_ready = (
            status != "draft"
            and enabled
            and bool(handler)
            and handler != "runtime.step_complete"
            and execution_capability != "ui_only"
            and not pending_registration
        )
        activation_requirements = [
            {
                "id": "edit_module_contract",
                "label": "Edit module contract",
                "ok": contract_ready,
                "detail": "enabled non-draft module with an allowlisted executable handler",
            },
            {
                "id": "attach_graph_node",
                "label": "Attach graph node",
                "ok": graph_attached,
                "detail": "active graph references this module",
            },
            {
                "id": "validate_module",
                "label": "Validate module",
                "ok": not validation_errors,
                "detail": "module schema and handler/tool references are valid",
            },
            {
                "id": "module_dry_run_executable",
                "label": "Dry-run executable path",
                "ok": executable_count > 0,
                "detail": "module dry-run has at least one executable step",
            },
        ]
        if supervisor_policy_gate["present"]:
            missing_outputs = supervisor_policy_gate.get("missing_outputs", [])
            detail = (
                "required outputs declared in module output contracts"
                if not missing_outputs
                else f"missing supervisor required outputs: {', '.join(str(item) for item in missing_outputs)}"
            )
            activation_requirements.append(
                {
                    "id": "supervisor_policy_outputs",
                    "label": "Supervisor policy outputs",
                    "ok": bool(supervisor_policy_gate["ok"]),
                    "detail": detail,
                }
            )
        ready_for_live_activation = all(bool(item["ok"]) for item in activation_requirements)
        next_required_action = next((str(item["id"]) for item in activation_requirements if not item["ok"]), "none")
        return {
            "module_status": status,
            "enabled": enabled,
            "execution_capability": str(execution.get("capability") or ""),
            "handler": handler,
            "pending_handler_registration": pending_registration,
            "management_loaded": module_id in services._RUNTIME_MODULE_MANAGEMENT_LOADED,
            "graph_attached": graph_attached,
            "executable_count": executable_count,
            "validation_errors": validation_errors,
            "activation_requirements": activation_requirements,
            "ready_for_live_activation": ready_for_live_activation,
            "next_required_action": next_required_action,
            "supervisor_policy_gate": supervisor_policy_gate,
            "activation_status": _module_activation_status(
                status=status,
                contract_ready=contract_ready,
                graph_attached=graph_attached,
                validation_errors=validation_errors,
                executable_count=executable_count,
                ready_for_live_activation=ready_for_live_activation,
            ),
            "dry_run_summary": summary,
        }

    def _runtime_agent_manifests_payload(graph_id: str | None = None, *, include_unattached: bool = False) -> dict[str, object]:
        """Merge graph, module, and optional UI descriptors into Live GUI agent manifests."""
        from agents.core.orchestrator.capabilities import OwnerCatalog

        if graph_id is None:
            catalog = (getattr(services.controller, "_execution_owner_catalog", None)
                       if getattr(services.controller, "_owner_catalog_run_id", None) == services.controller._state.run_id else None)
            if catalog is None and "live_presentation" not in services.controller._state.run_metadata:
                catalog = services.controller._planning_setup_catalog()
            config = catalog.graph_config if catalog is not None else None
        else:
            config = services._load_runtime_graph_config(graph_id)
            catalog = OwnerCatalog(services.controller._deps.agent_registry, config,
                                   graph_root=services.RUNTIME_MODULE_ROOT.parent).snapshot()
        presentation = manifest_presentation(services.controller, catalog, preview=graph_id is not None)
        # On process restore, only display identities survive. Never reconstruct an
        # execution catalog (or borrow another graph) from a UI snapshot.
        restored = {row["module_id"]: row for row in presentation.get("owners", [])} if catalog is None else {}
        nodes = config.nodes if config else []
        bindings = catalog.bindings() if catalog is not None else []
        # Presentation/generated adapters are graph modules too, even though they
        # do not register an agent.* owner in the capability catalog.
        active_modules = {_module_id_from_graph_node_module_id(node.module_id) for node in nodes} | set(restored)
        bindings_by_node = {row["node_id"]: row for row in bindings if row["role"] != "pre_execution"}
        module_root = catalog.graph_root / "modules" if catalog else services.RUNTIME_MODULE_ROOT
        modules = _module_payload_by_id(module_root)
        nodes_by_stage = {str(node.stage): node for node in nodes if node.stage}
        nodes_by_module: dict[str, Any] = {}
        for node in nodes:
            module_id = _module_id_from_graph_node_module_id(node.module_id)
            if module_id and module_id not in nodes_by_module:
                nodes_by_module[module_id] = node

        manifests: list[dict[str, object]] = []
        seen_modules: set[str] = set()
        seen_agents: set[str] = set()

        def build_manifest(agent_id: str, label: str, stage: str, module_id: str, order: int,
                           owner_binding: dict | None = None) -> dict[str, object]:
            module = modules.get(module_id, {}) if module_id and module_id != "objective" else {}
            ui, ui_path = services._module_ui_payload(module_id, module_root=module_root)
            node = nodes_by_module.get(module_id) or nodes_by_stage.get(stage)
            if module_id in restored:
                owner_binding = restored[module_id]["bindings"][0]
                order = list(restored).index(module_id) + 2
            if owner_binding is not None:
                node = next((value for value in nodes if value.id == owner_binding["node_id"]), node)
            if agent_id not in {"objective", "orchestrator"} and node:
                order = next(index for index, value in enumerate(nodes) if value.id == node.id) + 2
            metadata = module.get("metadata") if isinstance(module.get("metadata"), dict) else {}
            execution = module.get("execution") if isinstance(module.get("execution"), dict) else {}
            safety = module.get("safety") if isinstance(module.get("safety"), dict) else {}
            runtime_contract = module.get("runtime_contract") if isinstance(module.get("runtime_contract"), dict) else {}
            binding = owner_binding if owner_binding is not None else (bindings_by_node.get(node.id, {}) if node else {})
            handler = str(binding.get("handler") or module.get("handler") or (node.handler if node else "") or "runtime.step_complete")
            status = str(module.get("status") or metadata.get("status") or "active")
            if agent_id == "objective":
                capability = "ui_only"
                kind = "ui_only"
                enabled = True
            else:
                capability = str(execution.get("capability") or "")
                if not capability:
                    capability = "generated_adapter" if handler == GENERATED_MODULE_HANDLER_ID else "allowlisted_agent" if handler.startswith("agent.") else "ui_only"
                kind = str(module.get("kind") or (node.kind if node else "") or ("sidecar" if agent_id == "orchestrator" else "agent"))
                enabled = bool(module.get("enabled", status != "draft"))
            manifest_label = str(ui.get("label") or module.get("label") or label or module_id or agent_id)
            short = str(ui.get("short") or _agent_manifest_short(agent_id, manifest_label))
            icon = str(ui.get("icon") or _agent_manifest_icon_path(agent_id))
            chat = ui.get("chat") if isinstance(ui.get("chat"), dict) else runtime_contract.get("chat_policy") if isinstance(runtime_contract.get("chat_policy"), dict) else {}
            installed = services._installed_agent_module(module_id)
            return {
                "id": agent_id,
                "label": manifest_label,
                "short": short,
                "stage": stage,
                "module_id": module_id,
                "handler": handler,
                "kind": kind,
                "enabled": enabled,
                "status": status,
                "category": _module_category(module) if module else ("ui" if agent_id == "objective" else "runtime"),
                "execution_capability": capability,
                "icon": short[:1] or "A",
                "iconPath": icon,
                "chat": chat,
                "cards": ui.get("cards", []) if isinstance(ui.get("cards"), list) else [],
                "report_sections": ui.get("report_sections", []) if isinstance(ui.get("report_sections"), list) else [],
                "renderer": ui.get("renderer", {}) if isinstance(ui.get("renderer"), dict) else {},
                "bridge_refs": module.get("device_bridge_contracts", []) if isinstance(module.get("device_bridge_contracts"), list) else [],
                "tools": module.get("tools", []) if isinstance(module.get("tools"), list) else [],
                "output_contracts": module.get("output_contracts", []) if isinstance(module.get("output_contracts"), list) else [],
                "io_contract": module.get("io_contract", {}) if isinstance(module.get("io_contract"), dict) else {},
                "runtime_contract": runtime_contract,
                "implementation": installed.describe() if installed else None,
                "activation": {"source": "applied_graph", "included": bool(binding) or module_id in active_modules or agent_id in {"objective", "orchestrator"},
                               "owner": binding.get("owner", ""), "role": binding.get("role", "core")},
                "safety": safety,
                "editable": bool(module.get("editable", True)) if module else False,
                "graph_node_id": node.id if node else binding.get("node_id", ""),
                "graph_node_kind": node.kind if node else "",
                "graph_stage": node.stage if node else stage,
                "graph_position": node.position if node else {},
                "module_path": str(module_root / module_id / "module.yaml") if module_id and module_id != "objective" else "",
                "ui_path": ui_path,
                "source": "graph_module_ui_manifest",
                "order": order,
            }

        for order, item in enumerate(LIVE_AGENT_DEFINITIONS):
            agent_id = str(item.get("agent_id") or item.get("module_id") or "").strip()
            module_id = str(item.get("module_id") or agent_id).strip()
            if agent_id not in {"objective", "orchestrator"} and module_id not in active_modules:
                continue
            manifest = build_manifest(
                agent_id=agent_id,
                label=str(item.get("label") or agent_id),
                stage=str(item.get("stage") or agent_id),
                module_id=module_id,
                order=order,
            )
            manifests.append(manifest)
            seen_agents.add(agent_id)
            if module_id and module_id != "objective":
                seen_modules.add(module_id)

        for module_id, module in sorted(modules.items()):
            if module_id in seen_modules or (module_id not in active_modules and not include_unattached):
                continue
            agent_id = module_id
            node = nodes_by_module.get(module_id)
            stage = str(node.stage or module_id) if node else module_id
            manifest = build_manifest(
                agent_id=agent_id,
                label=str(module.get("label") or module_id),
                stage=stage,
                module_id=module_id,
                order=next((index for index, value in enumerate(nodes) if value.id == node.id), len(manifests)) if node else len(manifests),
            )
            manifest["id"] = agent_id if agent_id not in seen_agents else f"{agent_id}_module"
            manifests.append(manifest)
            seen_agents.add(str(manifest["id"]))

        # Pre-execution owners can be admitted by another module without owning a
        # standalone node. Their installed frontend must follow that same binding.
        represented_owners = {str(item["handler"]).removeprefix("agent.") for item in manifests}
        for binding in bindings:
            installed = services.controller._deps.agent_registry.module_for_agent(binding["owner"])
            if installed is None or binding["owner"] in represented_owners:
                continue
            module_id = installed.module_id
            agent_id = module_id if module_id not in seen_agents else f"{module_id}_owner"
            manifests.append(build_manifest(agent_id, module_id, module_id,
                                            module_id, len(manifests), owner_binding=binding))
            represented_owners.add(binding["owner"])
            seen_agents.add(agent_id)

        categories: dict[str, int] = {}
        for item in manifests:
            category = str(item.get("category") or "runtime")
            categories[category] = categories.get(category, 0) + 1
        return {
            "ok": True,
            "graph_id": config.id if config else presentation.get("graph_id", ""),
            "graph_version": config.version if config else "",
            "agents": sorted(manifests, key=lambda item: item["order"]),
            "presentation": presentation,
            "count": len(manifests),
            "categories": categories,
            "source_endpoints": ["/api/graphs/atr_closed_loop", "/api/modules", "/api/runtime/agent-manifests"],
        }

    return (
        _module_management_lifecycle,
        _runtime_agent_manifests_payload,
    )
