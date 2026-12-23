"""Module execution: AX4LAB web interface."""

from __future__ import annotations

from typing import Any
from graphs import ModuleConfig, ModuleConfigStore


def _execution_graph_paths(compiled) -> list[dict[str, Any]]:
    """Enumerate all acyclic outcome paths without invoking owner functions."""
    if compiled is None:
        return []
    paths: list[dict[str, Any]] = []

    def walk(node_id: str, nodes: list[str], edges: list[dict[str, str]]) -> None:
        if node_id in compiled.terminals:
            paths.append({"nodes": nodes, "edges": edges, "terminal": node_id})
            return
        for edge in compiled.edges:
            if edge.source == node_id:
                walk(edge.target, [*nodes, edge.target], [*edges, edge.describe()])

    walk(compiled.entry, [compiled.entry], [])
    return paths


def _module_dry_run_summary(sequence: list[dict[str, object]]) -> dict[str, object]:
    """Summarize draft module dry-run sequence for operator evidence panels."""
    pre = [item for item in sequence if item.get("phase") == "pre_execution"]
    internal = [item for item in sequence if item.get("phase") == "internal_graph"]
    execution_nodes = [item for item in sequence if item.get("phase") == "execution_graph"]
    executable = [item for item in sequence if item.get("executable")]
    checkpoints = [item for item in sequence if not item.get("executable")]
    handlers = sorted({str(item.get("handler") or "") for item in sequence if item.get("handler")})
    draft = any(bool(item.get("draft")) for item in sequence)
    return {
        "step_count": len(sequence),
        "pre_execution_count": len(pre),
        "internal_graph_count": len(internal),
        "execution_graph_count": len(execution_nodes),
        "executable_count": len(executable),
        "checkpoint_count": len(checkpoints),
        "draft": draft,
        "handler_count": len(handlers),
        "handlers": handlers,
        "ordered_step_ids": [str(item.get("id") or "") for item in sequence],
        "first_step_id": str(sequence[0].get("id") or "") if sequence else "",
        "last_step_id": str(sequence[-1].get("id") or "") if sequence else "",
    }


def bind_module_execution(services):
    def _module_execution_catalog(module_id: str):
        """Return a code-owned operation catalog for explicitly migrated modules."""
        installed = services._installed_agent_module(module_id)
        if installed is not None:
            agent = services.controller._deps.agent_registry.get_installed(installed.agent_name)
            catalog = getattr(agent, "execution_catalog", None)
            if callable(catalog):
                return catalog()
        if module_id == "orchestrator":
            from agents.core.orchestrator.execution import orchestrator_execution_catalog

            agent = services.controller._deps.agent_registry.get_installed(services.controller._deps.orchestrator_agent_name)
            return orchestrator_execution_catalog(agent, context=None, handlers=None)
        return None

    def _compiled_module_execution_graph(module_id: str, module: dict[str, Any]):
        """Compile a detached module graph for validation or structural preview."""
        graph = module.get("execution_graph")
        catalog = _module_execution_catalog(module_id)
        if not isinstance(graph, dict) or catalog is None:
            return None
        from agents.execution_graph import compile_execution_graph

        return compile_execution_graph(graph, catalog)

    def _module_dry_run_sequence(module_id: str, payload: dict[str, Any] | None = None) -> list[dict[str, object]]:
        """Return the configured internal module step order without executing handlers/tools."""
        module_payload = payload or services._module_config_payload(module_id)
        normalized = ModuleConfigStore.normalize_payload(dict(module_payload))
        module = normalized.get("module", {}) if isinstance(normalized, dict) else {}
        if not isinstance(module, dict):
            return []
        try:
            module = ModuleConfig.model_validate(module).model_dump(mode="json", exclude_none=True)
        except Exception:
            return []
        module_status = str(module.get("status") or "").strip().lower()
        execution = module.get("execution") if isinstance(module.get("execution"), dict) else {}
        graph_binding = module.get("graph") if isinstance(module.get("graph"), dict) else {}
        is_draft = module_status == "draft" or module.get("enabled") is False or execution.get("active") is False or graph_binding.get("attached") is False
        internal_graph = module.get("internal_graph", [])
        if not isinstance(internal_graph, list):
            return []
        sequence: list[dict[str, object]] = []
        pre_execution = module.get("pre_execution", []) if isinstance(module, dict) else []
        if isinstance(pre_execution, list):
            for index, step in enumerate(pre_execution, start=1):
                item = step if isinstance(step, dict) else {}
                if item.get("enabled", True) is False:
                    continue
                handler = str(item.get("handler") or "").strip()
                sequence.append(
                    {
                        "step": len(sequence) + 1,
                        "id": item.get("id", f"pre_step_{index}"),
                        "label": item.get("label", item.get("id", f"pre_step_{index}")),
                        "handler": handler,
                        "kind": item.get("kind", "pre_stage"),
                        "phase": "pre_execution",
                        "handler_configured": bool(handler),
                        "executable": (not is_draft) and handler.startswith("agent."),
                        "module_status": module_status or "active",
                        "draft": is_draft,
                    }
                )
        compiled = _compiled_module_execution_graph(module_id, module)
        paths = _execution_graph_paths(compiled)
        if compiled is not None and paths:
            nodes = {node.id: node for node in compiled.nodes}
            for node_id in paths[0]["nodes"]:
                node = nodes[node_id]
                sequence.append(
                    {
                        "step": len(sequence) + 1,
                        "id": node.id,
                        "label": node.label,
                        "handler": node.handler,
                        "kind": "execution_node",
                        "phase": "execution_graph",
                        "handler_configured": True,
                        "executable": not is_draft,
                        "module_status": module_status or "active",
                        "draft": is_draft,
                        "area": node.area,
                    }
                )
            return sequence
        for index, step in enumerate(internal_graph, start=1):
            item = step if isinstance(step, dict) else {}
            configured_handler = str(item.get("handler") or "").strip()
            display_handler = configured_handler or str(module.get("handler", ""))
            sequence.append(
                {
                    "step": len(sequence) + 1,
                    "id": item.get("id", f"step_{index}"),
                    "label": item.get("label", item.get("id", f"step_{index}")),
                    "handler": display_handler,
                    "kind": item.get("kind", "internal_step"),
                    "phase": "internal_graph",
                    "handler_configured": bool(configured_handler),
                    "executable": (not is_draft) and configured_handler.startswith("agent."),
                    "module_status": module_status or "active",
                    "draft": is_draft,
                }
            )
        return sequence

    def _module_dry_run_evidence(module_id: str, payload: dict[str, Any]) -> dict[str, object]:
        """Build an honest structural preview without invoking owner functions."""
        sequence = _module_dry_run_sequence(module_id, payload)
        normalized = ModuleConfigStore.normalize_payload(dict(payload))
        module = normalized.get("module", {}) if isinstance(normalized, dict) else {}
        compiled = _compiled_module_execution_graph(module_id, module) if isinstance(module, dict) else None
        return {
            "ok": True,
            "module_id": module_id,
            "mode": "structural_preview",
            "executes_owner_functions": False,
            "graph_revision": compiled.revision if compiled is not None else "",
            "paths": _execution_graph_paths(compiled),
            "sequence": sequence,
            "summary": _module_dry_run_summary(sequence),
        }

    return (
        _module_execution_catalog,
        _compiled_module_execution_graph,
        _module_dry_run_sequence,
        _module_dry_run_evidence,
    )
