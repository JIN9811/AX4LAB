"""Runtime catalog: AX4LAB web interface."""

from __future__ import annotations

import hashlib
from fastapi import FastAPI, HTTPException
from graphs import GraphConfig
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID
from app import experiment_library
from app.runtime_requests import IdeRevisionRequest
from app.routes.bridge_descriptors import _graph_config_digest
from app.routes.graph_catalog import _graph_list_item, _module_list_item
from app.routes.module_designer import _module_id_from_graph_node_module_id


def install_runtime_catalog(app: FastAPI, services):
    async def _emit_graph_validation_failed(
        *,
        graph_id: str,
        action: str,
        errors: list[str],
    ) -> None:
        """Emit a standard Runtime IDE graph validation failure event."""
        await services.controller.emit_runtime_event(
            event_type="graph.validation_failed",
            message=f"Runtime graph {graph_id} validation failed during {action}.",
            level="ERROR",
            payload={
                "graph_id": graph_id,
                "node_id": "runtime_ide",
                "status": "failed",
                "action": action,
                "errors": list(errors),
            },
        )

    async def _emit_graph_compiled(
        *,
        graph_id: str,
        action: str,
        compiled_graph: dict[str, object],
        graph_evidence: dict[str, object] | None = None,
    ) -> None:
        """Emit a standard Runtime IDE graph compiled event."""
        await services.controller.emit_runtime_event(
            event_type="graph.compiled",
            message=f"Runtime graph {graph_id} compiled for {action}.",
            payload={
                "graph_id": graph_id,
                "node_id": "runtime_ide",
                "status": "compiled",
                "action": action,
                "compiled_graph": compiled_graph,
                **dict(graph_evidence or {}),
            },
        )

    def _graph_dry_run_sequence(
        config: GraphConfig,
        max_steps: int = 24,
        *,
        start_stage: str = "idle",
    ) -> list[dict[str, object]]:
        """Simulate configured stage transitions without calling agents or device tools."""
        stage = start_stage or "idle"
        if stage not in config.stage_dispatch and stage not in config.terminal_stages:
            raise HTTPException(status_code=400, detail=f"Unknown dry-run start_stage={stage}")
        sequence: list[dict[str, object]] = []
        seen: set[str] = set()
        nodes_by_id = {node.id: node for node in config.nodes}
        for step_index in range(max_steps):
            node_id = config.node_for_stage(stage)
            node = nodes_by_id.get(node_id or "")
            module_id = _module_id_from_graph_node_module_id(node.module_id if node else None)
            module_runtime = services._module_runtime_summary(module_id) if module_id else {}
            graph_handler = str(node.handler) if node else ""
            module_handler = str(module_runtime.get("handler") or "") if module_runtime else ""
            effective_handler = module_handler or graph_handler
            transition_candidates = config.transition_candidates(stage)
            next_stage = config.next_stage(stage, guardian_decision="continue", state_metadata={})
            selected_transition = next((candidate for candidate in transition_candidates if str(candidate.get("to_stage")) == next_stage), {})
            sequence.append(
                {
                    "step": step_index + 1,
                    "stage": stage,
                    "node_id": node_id,
                    "node_label": node.label if node else "",
                    "node_kind": node.kind if node else "",
                    "graph_handler": graph_handler,
                    "module_id": module_id,
                    "module_handler": module_handler,
                    "effective_handler": effective_handler,
                    "module_runtime": module_runtime,
                    "next_stage": next_stage,
                    "transition_candidates": transition_candidates,
                    "selected_transition": selected_transition,
                }
            )
            if stage == "guardian" and next_stage == "design":
                break
            if next_stage in config.terminal_stages:
                break
            if next_stage in seen:
                break
            seen.add(stage)
            stage = next_stage
        return sequence

    @app.get("/api/graphs")
    async def get_runtime_graphs() -> dict[str, object]:
        """List runtime graph configs exposed to the GUI/IDE."""
        graphs = [_graph_list_item(config, path) for _graph_id, path, config in services._graph_config_items()]
        for path in sorted(experiment_library.root().glob("exp_*.json")):
            if experiment_library.saved(path.stem):
                try:
                    config = services._load_runtime_graph_config(path.stem)
                except (HTTPException, ValueError, OSError):
                    continue
                graphs.append({**_graph_list_item(config, path), "immutable": True,
                               "name": config.metadata["experimental_package"]["display_name"]})
        selected = getattr(services.controller, "_experiment_selection", None)
        return {"ok": True, "active_graph_id": selected["id"] if selected else PRIMARY_RUNTIME_GRAPH_ID, "graphs": graphs}

    def _module_file_digest(module_id: str) -> str:
        path = services._module_config_store().module_path(module_id)
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "missing"

    def _ide_revision(config: GraphConfig) -> dict:
        ids = {_module_id_from_graph_node_module_id(node.module_id) for node in config.nodes if node.module_id}
        return {"graph_digest": _graph_config_digest(config),
                "module_digests": {name: services._module_file_digest(name) for name in sorted(ids) if name}}

    def _require_ide_revision(config: GraphConfig, req: IdeRevisionRequest) -> dict:
        actual = _ide_revision(config)
        specified = req.expected_graph_digest is not None or req.expected_module_digests is not None
        if specified and (req.expected_graph_digest != actual["graph_digest"]
                          or req.expected_module_digests != actual["module_digests"]):
            raise HTTPException(status_code=409, detail="Graph or module configuration changed. Reload and review the active version.")
        return actual

    @app.get("/api/graphs/{graph_id}")
    async def get_runtime_graph(graph_id: str) -> dict[str, object]:
        """Return one runtime graph config."""
        config = services._load_runtime_graph_config(graph_id)
        revision = _ide_revision(config)
        return {"ok": True, "graph": config.model_dump(mode="json"), "graph_hash": revision["graph_digest"], **revision}

    @app.get("/api/handlers")
    async def get_runtime_handlers() -> dict[str, object]:
        """Return allowlisted graph handler ids and runtime-call metadata."""
        registry = services._runtime_graph_handler_registry()
        return {"ok": True, "handlers": registry.names(), "handler_metadata": registry.metadata_all()}

    @app.get("/api/planning/chat/catalog")
    @app.get("/api/workbench/catalog")
    def get_operation_catalog():
        from mcp_tools.catalog import operations
        catalog = operations(services.controller._deps.agent_context.tools, services.RUNTIME_MODULE_ROOT)
        endpoint = getattr(app.state, "operation_endpoint", None)
        if endpoint:
            recent = endpoint.receipts.latest()
            for row in catalog["operations"]:
                row["lastReceipt"] = recent.get(row["id"])
        return catalog

    @app.get("/api/tools")
    async def get_runtime_tools() -> dict[str, object]:
        """Return registered ToolRegistry names for module allowlist editing."""
        tools = sorted(services._registered_tool_names())
        return {"ok": True, "tools": tools, "count": len(tools)}

    @app.get("/api/modules")
    async def get_runtime_modules() -> dict[str, object]:
        """List editable module configs exposed to the Runtime IDE."""
        modules = [_module_list_item(path) for path in sorted(services.RUNTIME_MODULE_ROOT.glob("*/module.yaml"))]
        categories: dict[str, int] = {}
        for module in modules:
            category = str(module.get("category") or "runtime")
            categories[category] = categories.get(category, 0) + 1
        return {"ok": True, "modules": modules, "categories": categories, "loaded_module_ids": sorted(services._RUNTIME_MODULE_MANAGEMENT_LOADED)}

    return (
        _emit_graph_validation_failed,
        _emit_graph_compiled,
        _graph_dry_run_sequence,
        _module_file_digest,
        _ide_revision,
        _require_ide_revision,
    )
