"""Knowledge: AX4LAB web interface."""

from __future__ import annotations

from typing import Any
from fastapi import FastAPI, HTTPException
from knowledge.graph_importer import import_store_to_graph
from knowledge.graphify_bridge import import_project_graph
from knowledge.schemas import EvolutionOutcomeRecord
from knowledge.reconciliation_service import GraphRevisionConflict, KnowledgeReconciliationService
from app.runtime_requests import (
    KnowledgeRelationDecisionRequest,
    KnowledgeRelationRevisionRequest,
    KnowledgeGraphEditRequest,
)
from app.routes.knowledge_stores import _knowledge_relation_summary


def install_knowledge(app: FastAPI, services):
    @app.get("/api/knowledge/evolution-packs")
    async def get_knowledge_evolution_packs(target_type: str | None = None, target_id: str | None = None, limit: int = 20) -> dict[str, object]:
        """List Knowledge-built improvement evidence packs."""
        packs = services._knowledge_store().list_evolution_packs(target_type=target_type, target_id=target_id, limit=limit)
        return {"ok": True, "target_type": target_type or "", "target_id": target_id or "", "packs": [pack.model_dump(mode="json") for pack in packs]}

    @app.get("/api/knowledge/agent-performance")
    async def get_knowledge_agent_performance(agent_id: str | None = None, limit: int = 50) -> dict[str, object]:
        """List Knowledge Agent performance ledger entries."""
        records = services._knowledge_store().list_agent_performance(agent_id=agent_id, limit=limit)
        return {"ok": True, "agent_id": agent_id or "", "records": [record.model_dump(mode="json") for record in records]}

    @app.get("/api/knowledge/failure-patterns")
    async def get_knowledge_failure_patterns(agent_id: str | None = None, stage: str | None = None, limit: int = 50) -> dict[str, object]:
        """List repeated/current failure patterns known to Knowledge Agent."""
        records = services._knowledge_store().list_failure_patterns(limit=limit * 4)
        if agent_id:
            records = [record for record in records if agent_id in record.affected_agents]
        if stage:
            records = [record for record in records if stage in record.affected_agents]
        return {"ok": True, "records": [record.model_dump(mode="json") for record in records[-limit:]]}

    @app.get("/api/knowledge/success-patterns")
    async def get_knowledge_success_patterns(agent_id: str | None = None, limit: int = 50) -> dict[str, object]:
        """List reusable success/skill cards known to Knowledge Agent."""
        records = services._knowledge_store().list_success_patterns(limit=limit * 4)
        if agent_id:
            records = [record for record in records if record.agent_id == agent_id]
        return {"ok": True, "agent_id": agent_id or "", "records": [record.model_dump(mode="json") for record in records[-limit:]]}

    @app.get("/api/knowledge/evolution-outcomes")
    async def get_knowledge_evolution_outcomes(target_id: str | None = None, limit: int = 50) -> dict[str, object]:
        """List before/after attribution records for activated variants."""
        records = services._knowledge_store().list_evolution_outcomes(target_id=target_id, limit=limit)
        return {"ok": True, "target_id": target_id or "", "records": [record.model_dump(mode="json") for record in records]}

    @app.post("/api/knowledge/evolution-outcomes")
    async def post_knowledge_evolution_outcome(payload: dict[str, object]) -> dict[str, object]:
        """Append an operator/replay-reviewed evolution outcome record."""
        try:
            record = EvolutionOutcomeRecord.model_validate(payload)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        services._knowledge_store().append_evolution_outcome(record)
        await services.controller.emit_runtime_event(
            event_type="knowledge.evolution_outcome.recorded",
            message=f"Evolution outcome recorded: {record.target_type}:{record.target_id}",
            payload={"record": record.model_dump(mode="json")},
            level="INFO",
        )
        return {"ok": True, "record": record.model_dump(mode="json")}

    @app.get("/api/knowledge/relations/status")
    async def get_knowledge_relation_status() -> dict[str, object]:
        """Return one shared reconciliation queue and worker status."""
        worker = services._knowledge_reconciliation_worker()
        service = worker.service
        scan = service.scan_gaps(limit=100)
        return {
            "ok": bool(scan.get("ok", False)),
            "worker": worker.status(),
            "relations": service.store.stats(),
            "gaps": scan.get("gaps", []),
            "gap_count": len(scan.get("gaps", [])),
            "graph_revision": scan.get("graph_revision", ""),
        }

    @app.get("/api/knowledge/relations/summary")
    async def get_knowledge_relation_summary() -> dict[str, object]:
        """Return compact persisted relation review state without a graph scan."""
        return {"ok": True, "relation_reconciliation": _knowledge_relation_summary()}

    @app.post("/api/knowledge/relations/scan")
    async def post_knowledge_relation_scan(payload: dict[str, object] | None = None) -> dict[str, object]:
        """Run bounded deterministic gap detection without invoking an LLM."""
        raw = payload or {}
        try:
            limit = max(1, min(int(raw.get("limit") or 100), 500))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="limit must be an integer") from exc
        return services._knowledge_reconciliation_service().scan_gaps(limit=limit)

    @app.post("/api/knowledge/relations/reconcile")
    async def post_knowledge_relation_reconcile(payload: dict[str, object] | None = None) -> dict[str, object]:
        """Run one operator-requested reconciliation batch using the selected loaded model."""
        raw = payload or {}
        try:
            limit = max(1, min(int(raw.get("limit") or 10), 10))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="limit must be an integer") from exc
        return await services._knowledge_reconciliation_service().reconcile_batch(limit=limit, background=False)

    @app.get("/api/knowledge/relations/proposals")
    async def get_knowledge_relation_proposals(status: str = "", limit: int = 100) -> dict[str, object]:
        """List immutable relation proposals with their resolved status."""
        service = services._knowledge_reconciliation_service()
        proposals = service.store.list_proposals(status=status.strip(), limit=max(1, min(limit, 500)))
        return {"ok": True, "status": status.strip(), "proposals": [item.as_dict() for item in proposals]}

    @app.get("/api/knowledge/relations/decisions")
    async def get_knowledge_relation_decisions(limit: int = 200) -> dict[str, object]:
        """Return immutable relation and graph-edit decision history."""
        store = services._knowledge_reconciliation_service().store
        return {
            "ok": True,
            "decisions": store.list_decisions(limit=max(1, min(limit, 1000))),
            "graph_edit_decisions": store.list_graph_edit_decisions(limit=max(1, min(limit, 1000))),
        }

    @app.get("/api/knowledge/relations/{proposal_id}")
    async def get_knowledge_relation_proposal(proposal_id: str) -> dict[str, object]:
        """Return one proposal and bounded accepted graph context."""
        service = services._knowledge_reconciliation_service()
        proposal = service.store.get_proposal(proposal_id)
        if proposal is None:
            raise HTTPException(status_code=404, detail="relation proposal not found")
        context = service.backend.query(
            {"kind": "reconciliation_context", "node_id": proposal.source_id, "limit": 100, "include_properties": True}
        )
        return {"ok": True, "proposal": proposal.as_dict(), "context": context}

    def _assert_relation_request_current(
        proposal_id: str,
        req: KnowledgeRelationDecisionRequest,
    ) -> KnowledgeReconciliationService:
        service = services._knowledge_reconciliation_service()
        try:
            service.assert_proposal_current(
                proposal_id,
                version=req.proposal_version,
                graph_context_hash=req.graph_context_hash,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GraphRevisionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return service

    @app.post("/api/knowledge/relations/{proposal_id}/approve")
    async def post_knowledge_relation_approve(proposal_id: str, req: KnowledgeRelationDecisionRequest) -> dict[str, object]:
        service = _assert_relation_request_current(proposal_id, req)
        try:
            return service.approve(proposal_id, operator=req.operator, rationale=req.rationale)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/knowledge/relations/{proposal_id}/revise-approve")
    async def post_knowledge_relation_revise_approve(proposal_id: str, req: KnowledgeRelationRevisionRequest) -> dict[str, object]:
        service = _assert_relation_request_current(proposal_id, req)
        try:
            return service.revise_and_approve(
                proposal_id,
                target_id=req.target_id,
                relation_type=req.relation_type,
                rationale=req.rationale,
                operator=req.operator,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/knowledge/relations/{proposal_id}/reject")
    async def post_knowledge_relation_reject(proposal_id: str, req: KnowledgeRelationDecisionRequest) -> dict[str, object]:
        service = _assert_relation_request_current(proposal_id, req)
        return service.reject(proposal_id, operator=req.operator, rationale=req.rationale)

    @app.post("/api/knowledge/relations/{proposal_id}/defer")
    async def post_knowledge_relation_defer(proposal_id: str, req: KnowledgeRelationDecisionRequest) -> dict[str, object]:
        service = _assert_relation_request_current(proposal_id, req)
        return service.defer(proposal_id, operator=req.operator, rationale=req.rationale)

    @app.post("/api/knowledge/relations/{proposal_id}/re-evaluate")
    async def post_knowledge_relation_re_evaluate(proposal_id: str, req: KnowledgeRelationDecisionRequest) -> dict[str, object]:
        service = _assert_relation_request_current(proposal_id, req)
        result = service.re_evaluate(proposal_id)
        services._knowledge_reconciliation_worker().wake()
        return result

    @app.post("/api/knowledge/graph/edit/validate")
    async def post_knowledge_graph_edit_validate(req: KnowledgeGraphEditRequest) -> dict[str, object]:
        try:
            return services._knowledge_reconciliation_service().validate_graph_edit(
                graph_revision=req.graph_revision,
                changes=req.changes,
                operator=req.operator,
                draft_id=req.draft_id,
            )
        except GraphRevisionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/knowledge/graph/edit/apply")
    async def post_knowledge_graph_edit_apply(req: KnowledgeGraphEditRequest) -> dict[str, object]:
        try:
            return services._knowledge_reconciliation_service().apply_graph_edit(
                graph_revision=req.graph_revision,
                changes=req.changes,
                operator=req.operator,
                draft_id=req.draft_id,
            )
        except GraphRevisionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/knowledge/graph/health")
    async def get_knowledge_graph_health() -> dict[str, object]:
        """Return optional Knowledge graph backend health.

    The graph backend is a mirror/index. JSONL memory remains authoritative.
    """
        backend = services._knowledge_graph_backend()
        try:
            return backend.health()
        finally:
            backend.close()

    @app.get("/api/knowledge/manuals/status")
    async def get_manual_knowledge_status() -> dict[str, Any]:
        service = services._manual_knowledge_service()
        try:
            return service.status()
        finally:
            service.close()

    @app.post("/api/knowledge/manuals/ingest")
    async def post_manual_knowledge_ingest() -> dict[str, Any]:
        service = services._manual_knowledge_service()
        try:
            return service.ingest()
        finally:
            service.close()

    @app.post("/api/knowledge/manuals/query")
    async def post_manual_knowledge_query(payload: dict[str, Any]) -> dict[str, Any]:
        service = services._manual_knowledge_service()
        try:
            try:
                return service.query(dict(payload))
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            service.close()

    @app.get("/api/knowledge/manuals/graph")
    async def get_manual_knowledge_graph(limit: int = 100, view: str = "semantic") -> dict[str, Any]:
        service = services._manual_knowledge_service()
        try:
            try:
                selected_view = str(view or "semantic").strip().lower()
                if selected_view not in {"semantic", "evidence"}:
                    raise ValueError("manual graph view must be semantic or evidence")
                return service.graph(limit=max(1, min(int(limit), 300)), view=selected_view)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            service.close()

    @app.get("/api/knowledge/ontology")
    async def get_knowledge_ontology() -> dict[str, object]:
        """Return the active immutable AX4LAB ontology definition summary."""
        service = services._knowledge_service()
        try:
            registry = service.registry
            return {
                "ok": True,
                "version_id": registry.version_id,
                "classes": sorted(registry.class_names),
                "relations": {
                    name: {"domain": list(rule.source_classes), "range": list(rule.target_classes)}
                    for name, rule in registry.relation_rules.items()
                },
                "event_families": sorted(registry.event_families),
            }
        finally:
            service.close()

    @app.post("/api/knowledge/ontology/validate")
    async def post_knowledge_ontology_validate(payload: dict[str, object]) -> dict[str, object]:
        """Validate a complete Knowledge event without mutating graph state."""
        service = services._knowledge_service()
        try:
            report = service.validator.validate_event(dict(payload))
            return {"ok": report.ok, "errors": list(report.errors), "missing_fields": list(report.missing_fields)}
        finally:
            service.close()

    @app.get("/api/knowledge/graph/stats")
    async def get_knowledge_graph_stats() -> dict[str, object]:
        """Return graph health, ontology version, and durable outbox counts."""
        service = services._knowledge_service()
        try:
            return service.status()
        finally:
            service.close()

    @app.get("/api/knowledge/activity")
    async def get_knowledge_activity(run_id: str = "", limit: int = 20) -> dict[str, object]:
        """Return recorded per-cycle Knowledge activity for Live GUI and Workspace."""
        service = services._knowledge_service()
        try:
            return service.activity(run_id=run_id.strip(), limit=max(1, min(limit, 100)))
        finally:
            service.close()

    @app.post("/api/knowledge/graph/sync")
    async def post_knowledge_graph_sync(payload: dict[str, object] | None = None) -> dict[str, object]:
        """Replay a bounded batch of pending Knowledge events."""
        payload = payload or {}
        try:
            limit = max(1, min(int(payload.get("limit") or 100), 1000))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="limit must be an integer") from exc
        service = services._knowledge_service()
        try:
            return service.sync(limit=limit)
        finally:
            service.close()

    @app.post("/api/knowledge/graph/query")
    async def post_knowledge_graph_query(payload: dict[str, object]) -> dict[str, object]:
        """Execute an allowlisted graph query plan; raw Cypher is forbidden."""
        service = services._knowledge_service()
        try:
            try:
                return service.query(dict(payload))
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            service.close()

    @app.post("/api/knowledge/graph/import")
    async def post_knowledge_graph_import(payload: dict[str, object] | None = None) -> dict[str, object]:
        """Import recent file-backed Knowledge memory into the optional graph backend."""
        payload = payload or {}
        try:
            limit = max(1, min(int(payload.get("limit") or 500), 5000))
        except Exception:
            limit = 500
        backend = services._knowledge_graph_backend()
        try:
            result = import_store_to_graph(services._knowledge_store(), backend, limit=limit)
        finally:
            backend.close()
        await services.controller.emit_runtime_event(
            event_type="knowledge.graph_import.completed",
            message=f"Knowledge graph import completed: backend={result.get('backend')} records={result.get('records', 0)}",
            payload={"result": result},
            level="INFO" if result.get("ok", True) else "WARNING",
        )
        return result

    @app.get("/api/knowledge/graph/query")
    async def get_knowledge_graph_query(
        kind: str = "summary",
        node_id: str = "",
        target_type: str = "",
        target_id: str = "",
        q: str = "",
        limit: int = 50,
        include_properties: bool = False,
    ) -> dict[str, object]:
        """Query optional Knowledge graph backend with safe high-level query modes."""
        backend = services._knowledge_graph_backend()
        try:
            result = backend.query({"kind": kind, "node_id": node_id, "target_type": target_type, "target_id": target_id, "q": q, "limit": limit, "include_properties": include_properties})
        finally:
            backend.close()
        return result

    @app.post("/api/knowledge/graphify/scan")
    async def post_knowledge_graphify_scan(payload: dict[str, object] | None = None) -> dict[str, object]:
        """Create Graphify-compatible project graph artifacts for the current AX4LAB checkout."""
        payload = payload or {}
        sources = payload.get("sources") if isinstance(payload.get("sources"), list) else None
        source_paths = [str(item) for item in sources] if sources else None
        max_file_bytes = max(1024, min(int(payload.get("max_file_bytes") or 256_000), 5_000_000))
        out_dir_raw = payload.get("out_dir")
        out_dir = services.resolve_path(str(out_dir_raw)) if out_dir_raw else services.RUNTIME_PATHS.memory_root / "knowledge/graphify"
        result = services.scan_project_graph(
            services.resolve_path("."),
            out_dir=out_dir,
            source_paths=source_paths,
            max_file_bytes=max_file_bytes,
            run_external_graphify=bool(payload.get("external_graphify", False)),
        )
        await services.controller.emit_runtime_event(
            event_type="knowledge.graphify_scan.completed",
            message=f"Knowledge Graphify scan completed: nodes={result.get('node_count', 0)} edges={result.get('edge_count', 0)}",
            payload={"result": result},
            level="INFO" if result.get("ok", True) else "WARNING",
        )
        return result

    @app.post("/api/knowledge/graphify/import")
    async def post_knowledge_graphify_import(payload: dict[str, object] | None = None) -> dict[str, object]:
        """Import Graphify-compatible project graph artifacts into the optional graph backend."""
        payload = payload or {}
        graph_raw = payload.get("graphify_json")
        graph_json = services.resolve_path(str(graph_raw)) if graph_raw else services.RUNTIME_PATHS.memory_root / "knowledge/graphify/project_graph.json"
        if not graph_json.exists():
            return {"ok": False, "error": f"graphify JSON not found: {graph_json}", "hint": "run /api/knowledge/graphify/scan first"}
        runtime_limit = max(1, min(int(payload.get("runtime_limit") or 500), 5000))
        include_runtime = bool(payload.get("include_runtime_memory", True))
        backend = services._knowledge_graph_backend()
        try:
            result = import_project_graph(backend, graph_json, include_runtime_memory=include_runtime, store=services._knowledge_store() if include_runtime else None, runtime_limit=runtime_limit)
        finally:
            backend.close()
        await services.controller.emit_runtime_event(
            event_type="knowledge.graphify_import.completed",
            message=f"Knowledge Graphify import completed: backend={result.get('backend')} project_nodes={result.get('project_nodes', 0)}",
            payload={"result": result},
            level="INFO" if result.get("ok", True) else "WARNING",
        )
        return result

    @app.get("/api/knowledge/run-context")
    async def get_knowledge_run_context(agent_id: str = "", run_id: str | None = None) -> dict[str, object]:
        """Return the latest per-run Knowledge report context when available."""
        selected_run = run_id or services._current_run_id()
        try:
            report = services._knowledge_store().read_run_artifact(selected_run, "knowledge_report")
        except Exception:
            report = {}
        return {"ok": True, "agent_id": agent_id, "run_id": selected_run, "knowledge_report": report}

    @app.get("/api/knowledge/bo-context")
    async def get_knowledge_bo_context(objective_id: str | None = None, limit: int = 20) -> dict[str, object]:
        """Return Knowledge memory useful for BO/Design context."""
        store = services._knowledge_store()
        failures = [record.model_dump(mode="json") for record in store.list_failure_patterns(limit=limit)]
        successes = [record.model_dump(mode="json") for record in store.list_success_patterns(limit=limit)]
        return {"ok": True, "objective_id": objective_id or "", "failure_patterns": failures, "success_patterns": successes}

    @app.get("/api/knowledge/safety-context")
    async def get_knowledge_safety_context(stage: str | None = None, limit: int = 20) -> dict[str, object]:
        """Return Knowledge memory useful for Guardian/safety gates."""
        records = services._knowledge_store().list_failure_patterns(limit=limit * 3)
        if stage:
            records = [record for record in records if stage in record.affected_agents]
        return {"ok": True, "stage": stage or "", "risk_patterns": [record.model_dump(mode="json") for record in records[-limit:]]}

    return (
        post_knowledge_graphify_scan,
        post_knowledge_graphify_import,
    )
