"""Ide contract: AX4LAB web interface."""

from __future__ import annotations

from typing import Any
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID
from app.routes.bridge_descriptors import _graph_config_digest, _normalized_bridge_manifests
from app.routes.graph_catalog import _module_category, _module_list_item


def bind_ide_contract(services):
    def _graph_config_payload(graph_id: str = PRIMARY_RUNTIME_GRAPH_ID) -> dict[str, object]:
        """Return one config-driven LangGraph definition as JSON-safe data."""
        config = services._load_runtime_graph_config(graph_id)
        return config.model_dump(mode="json")

    def _runtime_ide_contract_payload(snapshot: dict[str, Any] | None = None) -> dict[str, object]:
        """Expose the actual runtime graph/module/bridge contract consumed by Runtime IDE."""
        snapshot = snapshot or {}
        state = snapshot.get("state", {}) if isinstance(snapshot.get("state"), dict) else {}
        run_metadata = state.get("run_metadata", {}) if isinstance(state.get("run_metadata"), dict) else {}
        try:
            config = (services.controller._active_graph_config() if snapshot.get("is_running") or getattr(services.controller, "_experiment_selection", None)
                      else services._load_runtime_graph_config(PRIMARY_RUNTIME_GRAPH_ID))
            graph_payload = config.model_dump(mode="json")
            pinned = snapshot.get("run_graph") or run_metadata.get("runtime_graph") or {}
            matches = (not pinned.get("graph_hash") or pinned["graph_hash"] == _graph_config_digest(config))
            graph_metadata = graph_payload.get("metadata", {}) if isinstance(graph_payload.get("metadata"), dict) else {}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "graph_id": PRIMARY_RUNTIME_GRAPH_ID}

        module_contracts: list[dict[str, object]] = []
        for module_path in sorted(services.RUNTIME_MODULE_ROOT.glob("*/module.yaml")):
            try:
                item = _module_list_item(module_path)
                module_payload = services._module_config_payload(str(item.get("id") or module_path.parent.name))
            except Exception as exc:
                module_contracts.append({"module_id": module_path.parent.name, "error": str(exc), "path": str(module_path)})
                continue
            module = module_payload.get("module", {}) if isinstance(module_payload.get("module"), dict) else {}
            metadata = module.get("metadata") if isinstance(module.get("metadata"), dict) else {}
            module_contracts.append({
                "module_id": str(module.get("id") or item.get("id") or module_path.parent.name),
                "label": str(module.get("label") or item.get("label") or module_path.parent.name),
                "handler": str(module.get("handler") or item.get("handler") or ""),
                "category": item.get("category", _module_category(module)),
                "llm_role": str(module.get("llm_role") or ""),
                "tools": list(module.get("tools") or []),
                "runtime_contract": module.get("runtime_contract", {}) if isinstance(module.get("runtime_contract"), dict) else {},
                "device_bridge_contracts": module.get("device_bridge_contracts", []) if isinstance(module.get("device_bridge_contracts"), list) else [],
                "output_contracts": module.get("output_contracts", []) if isinstance(module.get("output_contracts"), list) else [],
                "io_contract": module.get("io_contract", {}) if isinstance(module.get("io_contract"), dict) else {},
                "safety": module.get("safety", {}) if isinstance(module.get("safety"), dict) else {},
                "source_path": str(metadata.get("python_source_path") or metadata.get("source_path") or ""),
                "path": str(module_path),
            })

        supervisor_evidence_keys = [
            "latest_mission_contract",
            "latest_orchestration_plan",
            "latest_orchestrator_parallel_checks",
            "latest_orchestrator_followup",
            "orchestrator_decision_register",
            "latest_orchestrator_handoff",
            "latest_loop_reflection",
        ]
        supervisor_evidence = {key: run_metadata.get(key) for key in supervisor_evidence_keys if key in run_metadata}
        bridge_health = state.get("device_health", {}) if isinstance(state.get("device_health"), dict) else {}
        normalized_bridges = _normalized_bridge_manifests(graph_metadata, bridge_health)

        return {
            "ok": True,
            "graph_id": graph_payload.get("id", PRIMARY_RUNTIME_GRAPH_ID),
            "graph_version": graph_payload.get("version", ""),
            "stage_handlers": {n.stage: n.handler for n in config.nodes
                               if matches and n.stage and config.stage_dispatch.get(n.stage) == n.id},
            "runtime_planes": graph_metadata.get("runtime_planes", []),
            "device_bridges": normalized_bridges,
            "runtime_contract_map": graph_metadata.get("runtime_contract_map", {}),
            "module_contracts": module_contracts,
            "supervisor_evidence": supervisor_evidence,
            "device_health": bridge_health,
            "active_stage": state.get("stage", ""),
            "run_id": snapshot.get("run_id") or state.get("run_id") or services._current_run_id(),
            "source_endpoints": ["/api/graphs/atr_closed_loop", "/api/modules", "/api/runtime/agent-manifests", "/api/bridges", "/api/state", "/api/devices/state", "/api/guardian/status"],
        }

    return (
        _graph_config_payload,
        _runtime_ide_contract_payload,
    )
