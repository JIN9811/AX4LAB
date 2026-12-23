"""Knowledge stores: AX4LAB web interface."""

from __future__ import annotations

from typing import Any
from fastapi import HTTPException
from knowledge.graph_backend import NullGraphBackend
from knowledge.relation_store import RelationStore
from knowledge.service import KnowledgeService
from knowledge.manuals.service import ManualKnowledgeService
from knowledge.reconciliation_service import KnowledgeReconciliationService, KnowledgeReconciliationWorker
from knowledge.stores import JsonlKnowledgeStore


def _manual_knowledge_context(
    query: str,
    *,
    purpose: str,
    product_hint: str = "",
    version_hint: str = "",
    top_k: int = 6,
) -> dict[str, Any]:
    from mcp_tools.source_tools import retired_manual_context
    return retired_manual_context(query, purpose=purpose)


def _knowledge_reconciliation_worker() -> KnowledgeReconciliationWorker:
    """Knowledge graph reconciliation is retired; never create a worker."""
    raise HTTPException(status_code=410, detail="Knowledge graph reconciliation retired")


def _knowledge_relation_summary() -> dict[str, object]:
    """Compatibility status for old snapshots; no graph worker or disk scan."""
    return {"examined": 0, "proposed": 0, "auto_approved": 0, "pending": 0,
            "rejected_deferred": 0, "worker_status": "retired", "worker_running": False,
            "review_url": "/knowledge"}


def bind_knowledge_stores(services):
    def _knowledge_store() -> JsonlKnowledgeStore:
        """Return the file-backed Knowledge memory store."""
        return JsonlKnowledgeStore(memory_root=services.KNOWLEDGE_MEMORY_ROOT, run_root=services.RUNTIME_PATHS.run_root)

    def _markdown_store():
        from knowledge.markdown_runtime import store_for
        return store_for(memory_root=services.KNOWLEDGE_MEMORY_ROOT, runtime_root=services.RUNTIME_PATHS.runtime_root)

    def _knowledge_graph_backend():
        """Return optional Knowledge graph backend from environment.

    Neo4j is optional. If disabled or unavailable with fail-open enabled, the
    backend returns disabled/JSON fallback status and does not break runtime APIs.
    """
        return services.graph_backend_from_env(services.RUNTIME_PATHS.repository_root, paths=services.RUNTIME_PATHS)

    def _knowledge_service() -> KnowledgeService:
        """Return the shared durable Knowledge service for API and CLI parity."""
        return KnowledgeService(services.RUNTIME_PATHS.repository_root, backend=NullGraphBackend(status="retired"), paths=services.RUNTIME_PATHS)

    def _manual_knowledge_service() -> ManualKnowledgeService:
        """Return source-separated, citation-preserving manual retrieval."""
        return ManualKnowledgeService(project_root=services.RUNTIME_PATHS.repository_root,
            manual_data_root=services.RUNTIME_PATHS.memory_root / "knowledge/manual_rag",
            registry_path=services.RUNTIME_PATHS.system_root / "knowledge/manuals/registry.yaml")

    def _legacy_knowledge_reconciliation_worker() -> KnowledgeReconciliationWorker:



        if services._KNOWLEDGE_RECONCILIATION_WORKER is None:
            knowledge_service = KnowledgeService.from_env(services.RUNTIME_PATHS.repository_root, paths=services.RUNTIME_PATHS)
            reconciliation = KnowledgeReconciliationService(
                project_root=services.RUNTIME_PATHS.repository_root,
                knowledge_service=knowledge_service,
                agent_context=services.controller._deps.agent_context,
                store=RelationStore(services.RUNTIME_PATHS.memory_root / "knowledge/reconciliation"),
            )
            services._KNOWLEDGE_RECONCILIATION_KNOWLEDGE_SERVICE = knowledge_service
            services._KNOWLEDGE_RECONCILIATION_SERVICE = reconciliation
            services._KNOWLEDGE_RECONCILIATION_WORKER = KnowledgeReconciliationWorker(reconciliation)
        return services._KNOWLEDGE_RECONCILIATION_WORKER

    def _knowledge_reconciliation_service() -> KnowledgeReconciliationService:
        """Return the service owned by the shared app worker."""
        worker = services._knowledge_reconciliation_worker()
        return worker.service

    def _legacy_knowledge_relation_summary() -> dict[str, object]:
        defaults: dict[str, object] = {
            "examined": 0,
            "proposed": 0,
            "auto_approved": 0,
            "pending": 0,
            "rejected_deferred": 0,
            "worker_status": "unavailable",
            "worker_running": False,
            "review_url": "/knowledge#relations",
        }
        try:
            worker = services._knowledge_reconciliation_worker()
            store = worker.service.store
            stats = store.stats()
            decisions = store.list_decisions(limit=2000)
            automatic = sum(
                1
                for item in decisions
                if str(item.get("decision_source") or "") == "automatic"
                and str(item.get("decision") or "") in {"approved", "revised_approved"}
            )
            worker_state = worker.status()
            return {
                "examined": int(stats.get("examined_work", 0)),
                "proposed": int(stats.get("proposed", 0)),
                "auto_approved": automatic,
                "pending": int(stats.get("pending", 0)),
                "rejected_deferred": int(stats.get("rejected", 0)) + int(stats.get("deferred", 0)),
                "worker_status": str(worker_state.get("status") or "idle"),
                "worker_running": bool(worker_state.get("running", False)),
                "review_url": "/knowledge#relations",
            }
        except Exception as exc:
            return {**defaults, "error": str(exc)[:500]}

    return (
        _knowledge_store,
        _markdown_store,
        _knowledge_graph_backend,
        _knowledge_service,
        _manual_knowledge_service,
        _legacy_knowledge_reconciliation_worker,
        _knowledge_reconciliation_service,
    )
