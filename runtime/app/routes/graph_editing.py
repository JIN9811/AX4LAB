"""Graph editing: AX4LAB web interface."""

from __future__ import annotations

from datetime import datetime, timezone
import yaml
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from graphs import GraphConfig, load_graph_config
from graphs.schema import GraphNode
from orchestrator.state import Mode
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID
from app import experiment_library
from app.runtime_requests import (
    StartRunRequest,
    RuntimeGraphSaveRequest,
    RuntimeGraphSaveVersionRequest,
    RuntimeGraphYamlImportRequest,
    RuntimeGraphDryRunRequest,
)
from app.routes.bridge_descriptors import _graph_config_digest
from app.routes.module_designer import _module_id_from_graph_node_module_id


class RuntimeStageDraft(BaseModel):
    graph: GraphConfig
    node: GraphNode


def install_graph_editing(app: FastAPI, services):
    def _recheck_active_revision(graph_id: str, revision: dict) -> None:
        active = services._load_runtime_graph_config(graph_id)
        if services._ide_revision(active) != revision:
            raise HTTPException(409, "Graph or module changed during validation. Reload and review the active version.")

    @app.post("/api/graphs/{graph_id}/attach-stage")
    async def attach_runtime_stage(graph_id: str, req: RuntimeStageDraft) -> dict:
        """Return an editing draft only. Logical routes still require review and validation."""
        graph, node = req.graph, req.node
        module_id = _module_id_from_graph_node_module_id(node.module_id)
        if not module_id or not node.id or not node.stage or graph.id != graph_id:
            raise HTTPException(status_code=400, detail="Expected matching graph and a module stage.")
        owner = services._module_config_payload(module_id)["module"]
        if owner.get("handler") != node.handler:
            raise HTTPException(status_code=400, detail="Handler must match the installed module.")
        if node.stage in graph.stage_dispatch or any(
            n.id == node.id or n.stage == node.stage or
            (n.stage and n.handler == node.handler and node.handler.startswith("agent.")) for n in graph.nodes
        ):
            raise HTTPException(status_code=409, detail="Stage or agent already attached. Edit the existing node.")
        try:
            graph.edges.extend(graph.stage_edges(node.stage, node.id))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        graph.nodes.append(node)
        graph.stage_dispatch[node.stage] = node.id
        return {"ok": True, "graph": graph.model_dump(mode="json")}

    @app.post("/api/graphs/{graph_id}/validate")
    async def validate_runtime_graph(graph_id: str) -> dict[str, object]:
        """Validate the runtime graph against the current handler allowlist."""
        config = services._load_runtime_graph_config(graph_id)
        compiler = services._runtime_graph_compiler(config)
        errors = compiler.validate()
        if errors:
            await services._emit_graph_validation_failed(graph_id=graph_id, action="validate", errors=errors)
        return {"ok": not errors, "graph_id": graph_id, "errors": errors}

    @app.post("/api/graphs/{graph_id}/validate-draft")
    async def validate_runtime_graph_draft(graph_id: str, req: RuntimeGraphSaveRequest) -> dict[str, object]:
        """Validate and compile-check a draft graph payload without writing a version."""
        if not req.graph:
            raise HTTPException(status_code=400, detail="Missing graph payload.")
        try:
            config = GraphConfig.model_validate(req.graph)
        except Exception as exc:
            errors = [str(exc)]
            await services._emit_graph_validation_failed(graph_id=graph_id, action="validate-draft", errors=errors)
            return {"ok": False, "graph_id": graph_id, "errors": errors, "compiled": False}
        if graph_id != config.id:
            raise HTTPException(status_code=400, detail=f"graph_id path/body mismatch: {graph_id} != {config.id}")
        compiler = services._runtime_graph_compiler(config)
        errors = compiler.validate()
        if errors:
            await services._emit_graph_validation_failed(graph_id=graph_id, action="validate-draft", errors=errors)
            return {"ok": False, "graph_id": graph_id, "errors": errors, "compiled": False}
        compiler.compile()
        compiled_graph = compiler.summary()
        await services._emit_graph_compiled(graph_id=graph_id, action="validate-draft", compiled_graph=compiled_graph, graph_evidence=services._graph_version_evidence(graph_id, config))
        return {"ok": True, "graph_id": graph_id, "errors": [], "compiled": True,
                "compiled_graph": compiled_graph, "module_lifecycle": _graph_module_lifecycle_preview(config)}

    def _graph_module_lifecycle_preview(draft: GraphConfig) -> dict[str, object]:
        """Compare owner bindings without applying the draft or contacting equipment."""
        from agents.core.orchestrator.capabilities import OwnerCatalog

        applied = services.controller._planning_setup_catalog()
        draft_catalog = OwnerCatalog(services.controller._deps.agent_registry, draft,
                                     graph_root=services.RUNTIME_MODULE_ROOT.parent).snapshot()
        current = {row["owner"] for row in applied.bindings()}
        proposed = {row["owner"] for row in draft_catalog.bindings()}
        return {
            "applied_graph_id": applied.graph_config.id,
            "draft_graph_id": draft.id,
            "applied": sorted(current), "draft": sorted(proposed),
            "added": sorted(proposed - current), "removed": sorted(current - proposed),
            "retained": sorted(current & proposed),
            "running": bool(services.controller.snapshot().get("is_running")),
            "history_preserved": True,
            "affected_surfaces": ["Execution admission", "Live GUI", "Owner/setup discovery"],
        }

    @app.post("/api/graphs/{graph_id}/compile")
    async def compile_runtime_graph(graph_id: str) -> dict[str, object]:
        """Compile the active graph without starting agents or hardware."""
        config = services._load_runtime_graph_config(graph_id)
        compiler = services._runtime_graph_compiler(config)
        errors = compiler.validate()
        if errors:
            await services._emit_graph_validation_failed(graph_id=graph_id, action="compile", errors=errors)
            return {"ok": False, "graph_id": graph_id, "errors": errors, "compiled": False}
        compiler.compile()
        compiled_graph = compiler.summary()
        await services._emit_graph_compiled(graph_id=graph_id, action="compile", compiled_graph=compiled_graph, graph_evidence=services._graph_version_evidence(graph_id, config))
        return {"ok": True, "graph_id": graph_id, "errors": [], "compiled": True, "compiled_graph": compiled_graph}

    @app.post("/api/graphs/{graph_id}/export-yaml", response_class=PlainTextResponse)
    async def export_runtime_graph_yaml(graph_id: str, req: RuntimeGraphSaveRequest | None = None) -> PlainTextResponse:
        """Export an active or draft graph payload as canonical YAML."""
        payload = dict(req.graph) if req and req.graph else services._graph_config_payload(graph_id)
        try:
            config = GraphConfig.model_validate(payload)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid graph payload: {exc}") from exc
        if graph_id != config.id:
            raise HTTPException(status_code=400, detail=f"graph_id path/body mismatch: {graph_id} != {config.id}")
        body = yaml.safe_dump({"graph": config.model_dump(mode="json")}, sort_keys=False, allow_unicode=True)
        return PlainTextResponse(
            content=body,
            media_type="application/x-yaml",
            headers={"Content-Disposition": f'attachment; filename="{config.id}.yaml"'},
        )

    @app.post("/api/graphs/{graph_id}/import-yaml")
    async def import_runtime_graph_yaml(graph_id: str, req: RuntimeGraphYamlImportRequest) -> dict[str, object]:
        """Parse, validate, and compile-check an imported graph YAML draft without activation."""
        try:
            raw = yaml.safe_load(req.yaml_text) or {}
        except yaml.YAMLError as exc:
            errors = [f"YAML parse error: {exc}"]
            await services._emit_graph_validation_failed(graph_id=graph_id, action="import-yaml", errors=errors)
            return {"ok": False, "graph_id": graph_id, "errors": errors, "compiled": False, "graph": None}
        if not isinstance(raw, dict):
            errors = ["YAML root must be an object"]
            await services._emit_graph_validation_failed(graph_id=graph_id, action="import-yaml", errors=errors)
            return {"ok": False, "graph_id": graph_id, "errors": errors, "compiled": False, "graph": None}
        graph_payload = raw.get("graph", raw)
        try:
            config = GraphConfig.model_validate(graph_payload)
        except Exception as exc:
            errors = [str(exc)]
            await services._emit_graph_validation_failed(graph_id=graph_id, action="import-yaml", errors=errors)
            return {"ok": False, "graph_id": graph_id, "errors": errors, "compiled": False, "graph": None}
        if graph_id != config.id:
            errors = [f"graph_id path/body mismatch: {graph_id} != {config.id}"]
            await services._emit_graph_validation_failed(graph_id=graph_id, action="import-yaml", errors=errors)
            raise HTTPException(status_code=400, detail=errors[0])
        compiler = services._runtime_graph_compiler(config)
        errors = compiler.validate()
        if errors:
            await services._emit_graph_validation_failed(graph_id=graph_id, action="import-yaml", errors=errors)
            return {
                "ok": False,
                "graph_id": graph_id,
                "errors": errors,
                "compiled": False,
                "compiled_graph": None,
                "graph": config.model_dump(mode="json"),
            }
        compiler.compile()
        compiled_graph = compiler.summary()
        await services._emit_graph_compiled(graph_id=graph_id, action="import-yaml", compiled_graph=compiled_graph, graph_evidence=services._graph_version_evidence(graph_id, config))
        return {
            "ok": True,
            "graph_id": graph_id,
            "errors": [],
            "compiled": True,
            "compiled_graph": compiled_graph,
            "graph": config.model_dump(mode="json"),
        }

    @app.get("/api/graphs/{graph_id}/versions")
    async def get_runtime_graph_versions(graph_id: str) -> dict[str, object]:
        """List saved graph config versions."""
        services._graph_config_payload(graph_id)
        return {"ok": True, "graph_id": graph_id, "versions": services._graph_version_store(graph_id).list_versions(graph_id)}

    @app.get("/api/graphs/{graph_id}/versions/{version_id}")
    async def get_runtime_graph_version(graph_id: str, version_id: str) -> dict[str, object]:
        """Return one saved graph config version without activating it."""
        services._graph_config_payload(graph_id)
        try:
            version = services._graph_version_store(graph_id).read_version(graph_id, version_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "graph_id": graph_id, "version": version}

    @app.put("/api/graphs/{graph_id}")
    async def save_runtime_graph(graph_id: str, req: RuntimeGraphSaveRequest) -> dict[str, object]:
        """Validate, version, and optionally activate a Runtime IDE graph config."""
        if experiment_library.saved(graph_id):
            raise HTTPException(409, "Saved experiments are immutable. Use Save as experiment.")
        if services.controller.snapshot().get("is_running") and req.activate:
            raise HTTPException(status_code=409, detail="Cannot modify runtime graph while a run is active.")
        if not req.graph:
            raise HTTPException(status_code=400, detail="Missing graph payload.")
        try:
            config = GraphConfig.model_validate(req.graph)
        except Exception as exc:
            errors = [str(exc)]
            await services._emit_graph_validation_failed(graph_id=graph_id, action="save", errors=errors)
            return {"ok": False, "graph_id": graph_id, "errors": errors, "version": None, "dry_run": {"ok": False, "sequence": [], "dry_run_record": {}}}
        if graph_id != config.id:
            errors = [f"graph_id path/body mismatch: {graph_id} != {config.id}"]
            await services._emit_graph_validation_failed(graph_id=graph_id, action="save", errors=errors)
            raise HTTPException(status_code=400, detail=errors[0])
        revision = services._ide_revision(config)
        compiler = services._runtime_graph_compiler(config)
        errors = compiler.validate()
        if errors:
            await services._emit_graph_validation_failed(graph_id=graph_id, action="save", errors=errors)
            return {"ok": False, "graph_id": graph_id, "errors": errors, "version": None, "dry_run": {"ok": False, "sequence": [], "dry_run_record": {}}}
        compiler.compile()
        compiled_graph = compiler.summary()
        dry_run = services._graph_dry_run_evidence(config=config, compiled_graph=compiled_graph, record_live_gate=False)
        await services._emit_graph_compiled(graph_id=graph_id, action="save", compiled_graph=compiled_graph, graph_evidence=services._graph_version_evidence(graph_id, config))
        if req.activate and services.controller.snapshot().get("is_running"):
            raise HTTPException(status_code=409, detail="A run started while validating the draft.")
        payload = config.model_dump(mode="json")
        with services._module_config_store().locked(editing=True):
            if req.activate:
                services._require_ide_revision(services._load_runtime_graph_config(graph_id), req)
                if services._ide_revision(config) != revision:
                    raise HTTPException(409, "Module changed while validating the graph draft.")
            store = services._graph_version_store(graph_id)
            version = store.save_version(graph_id, payload, reason=req.reason, author=req.author)
            if req.activate:
                store.write_active(payload)
                dry_run["dry_run_record"] = services._record_graph_dry_run(
                    config=config, revision=revision,
                    options=RuntimeGraphDryRunRequest(start_stage=str(dry_run.get("start_stage") or "idle"), max_steps=24),
                    sequence=dry_run.get("sequence", []),
                    compiled_graph=compiled_graph,
                )
        return {
            **(revision if req.activate else {}),
            "ok": True,
            "graph_id": graph_id,
            "errors": [],
            "version": version,
            "activated": req.activate,
            "compiled_graph": compiled_graph,
            "dry_run": dry_run,
            "dry_run_record": dry_run.get("dry_run_record", {}),
        }

    @app.post("/api/graphs/{graph_id}/save-version")
    async def save_runtime_graph_version_compat(graph_id: str, req: RuntimeGraphSaveVersionRequest | None = None) -> dict[str, object]:
        """Compatibility endpoint for package-specified graph version saves.

    Unlike the Runtime IDE PUT endpoint, this package endpoint defaults to
    version-only writes. Activation still requires an explicit activate=true.
    """
        payload = req or RuntimeGraphSaveVersionRequest()
        graph_payload = dict(payload.graph) if payload.graph else services._graph_config_payload(graph_id)
        result = await save_runtime_graph(
            graph_id,
            RuntimeGraphSaveRequest(
                graph=graph_payload,
                reason=payload.reason,
                author=payload.author,
                activate=payload.activate,
            ),
        )
        if result.get("ok"):
            await services.controller.emit_runtime_event(
                event_type="graph_version_saved",
                message=f"Graph version saved: {graph_id}",
                payload={
                    "graph_id": graph_id,
                    "version": result.get("version"),
                    "activated": result.get("activated"),
                    "compatibility_endpoint": f"/api/graphs/{graph_id}/save-version",
                },
                level="INFO",
            )
        result["compatibility"] = "atr_live_gui_package"
        result["save_version_endpoint"] = True
        return result

    @app.post("/api/graphs/{graph_id}/dry-run")
    async def dry_run_runtime_graph(graph_id: str, req: RuntimeGraphDryRunRequest | None = None) -> dict[str, object]:
        """Run a non-device transition simulation for the active graph or a supplied draft graph."""
        options = req or RuntimeGraphDryRunRequest()
        draft_mode = bool(options.graph)
        if draft_mode:
            try:
                config = GraphConfig.model_validate(options.graph)
            except Exception as exc:
                errors = [str(exc)]
                await services._emit_graph_validation_failed(graph_id=graph_id, action="dry-run-draft", errors=errors)
                return {"ok": False, "graph_id": graph_id, "errors": errors, "sequence": [], "draft": True}
            if graph_id != config.id:
                raise HTTPException(status_code=400, detail=f"graph_id path/body mismatch: {graph_id} != {config.id}")
        else:
            config = services._load_runtime_graph_config(graph_id)
            revision = services._require_ide_revision(config, options)
        compiler = services._runtime_graph_compiler(config)
        errors = compiler.validate()
        if errors:
            await services._emit_graph_validation_failed(graph_id=graph_id, action="dry-run-draft" if draft_mode else "dry-run", errors=errors)
            return {"ok": False, "graph_id": graph_id, "errors": errors, "sequence": [], "draft": draft_mode}
        compiler.compile()
        compiled_graph = compiler.summary()
        sequence = services._graph_dry_run_sequence(config, max_steps=options.max_steps, start_stage=options.start_stage)
        if draft_mode:
            dry_run_record = {
                "graph_id": config.id,
                "digest": _graph_config_digest(config),
                "dry_run_at": datetime.now(timezone.utc).isoformat(),
                "start_stage": options.start_stage,
                "max_steps": options.max_steps,
                "step_count": len(sequence),
                "compiled_graph": compiled_graph,
                "draft": True,
                "live_gate_recorded": False,
            }
        else:
            with services._module_config_store().locked():
                _recheck_active_revision(graph_id, revision)
                dry_run_record = services._record_graph_dry_run(config=config, options=options, sequence=sequence,
                                                                compiled_graph=compiled_graph, revision=revision)
        await services._emit_graph_compiled(graph_id=graph_id, action="dry-run-draft" if draft_mode else "dry-run", compiled_graph=compiled_graph, graph_evidence=services._graph_version_evidence(graph_id, config))
        return {
            "ok": True,
            "graph_id": graph_id,
            "errors": [],
            "start_stage": options.start_stage,
            "sequence": sequence,
            "compiled_graph": compiled_graph,
            "dry_run_record": dry_run_record,
            "draft": draft_mode,
        }

    @app.get("/api/graphs/{graph_id}/dry-run-gate")
    async def get_runtime_graph_dry_run_gate(graph_id: str) -> dict[str, object]:
        """Return active-config dry-run gate status for live Runtime IDE execution."""
        config = services._load_runtime_graph_config(graph_id)
        dry_run_ok, dry_run_record = services._graph_live_dry_run_gate(config)
        return {
            "ok": True,
            "graph_id": graph_id,
            "gate_ok": dry_run_ok,
            "has_record": bool(dry_run_record),
            "dry_run_record": dry_run_record,
        }

    @app.post("/api/graphs/{graph_id}/run")
    async def run_runtime_graph(graph_id: str, req: StartRunRequest) -> dict[str, object]:
        """Compile-check one graph config and start it through the shared LangGraph run loop."""
        if req.experiment is not None:
            experiment_library.check_request(req.experiment)
            if req.experiment.id != graph_id or req.reviewed_plan is not None:
                raise HTTPException(409, "Conflicting experiment references.")
        if req.reviewed_plan is not None:
            from app.reviewed_run import start
            return await start(services.controller, req, graph_id=graph_id)
        experiment_library.admit(services.controller, graph_id, live=req.mode == "live")
        config_path = services._graph_config_path(graph_id)
        config = load_graph_config(config_path)
        revision = services._require_ide_revision(config, req)
        compiler = services._runtime_graph_compiler(config)
        errors = compiler.validate()
        if errors:
            await services._emit_graph_validation_failed(graph_id=graph_id, action="run", errors=errors)
            return {"ok": False, "graph_id": graph_id, "errors": errors, "run": None}
        compiler.compile()
        compiled_graph = compiler.summary()
        metadata = config.metadata if isinstance(config.metadata, dict) else {}
        if graph_id != PRIMARY_RUNTIME_GRAPH_ID and req.mode == "live" and not bool(metadata.get("executable_from_runtime_ide")):
            raise HTTPException(
                status_code=400,
                detail="Workspace template graph live run is disabled by graph metadata; use test/replay/fault-injection or set executable_from_runtime_ide=true after validation.",
            )
        dry_run_ok, dry_run_record = services._graph_live_dry_run_gate(config)
        if req.mode == "live" and not dry_run_ok:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "GRAPH_DRY_RUN_REQUIRED",
                    "message": "Run graph dry-run on the active graph config before live execution.",
                    "graph_id": graph_id,
                    "has_record": bool(dry_run_record),
                },
            )
        graph_evidence = services._graph_version_evidence(graph_id, config)
        _recheck_active_revision(graph_id, revision)
        run = await services.controller.start(
            mode=Mode(req.mode),
            goal=req.goal,
            backend=req.backend,
            fault=req.fault,
            fault_stage=req.fault_stage,
            graph_id=graph_id,
            graph_config_path=services._graph_config_runtime_path(config_path),
            graph_hash=str(graph_evidence.get("graph_hash") or ""),
            graph_version=str(graph_evidence.get("graph_version") or ""),
            graph_version_id=str(graph_evidence.get("graph_version_id") or ""),
            graph_version_path=str(graph_evidence.get("graph_version_path") or ""),
        )
        await services._emit_graph_compiled(graph_id=graph_id, action="run", compiled_graph=compiled_graph, graph_evidence=graph_evidence)
        return {
            "ok": bool(run.get("ok")),
            "graph_id": graph_id,
            "graph_hash": graph_evidence.get("graph_hash", ""),
            "graph_version": graph_evidence.get("graph_version", ""),
            "graph_version_id": graph_evidence.get("graph_version_id", ""),
            "errors": [],
            "run": run,
            "compiled_graph": compiled_graph,
            "dry_run_record": dry_run_record if req.mode == "live" else services._RUNTIME_GRAPH_DRY_RUN_RECORDS.get(graph_id, {}),
        }

    return run_runtime_graph
