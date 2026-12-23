"""Objectives: AX4LAB web interface."""

from __future__ import annotations

import importlib.util
from fastapi import FastAPI, HTTPException
from objectives.authoring import objective_authoring_manifest
from app.objective_requests import (
    ObjectiveComposeRequest,
    ObjectiveManualDraftRequest,
    ObjectiveReferenceRequest,
    ObjectivePreviewRequest,
    ObjectiveRevisionRequest,
    ObjectiveApprovalRequest,
    ObjectiveActivationRequest,
    ObjectiveEvaluationRequest,
    ObjectiveCompareRequest,
)


def install_objectives(app: FastAPI, services):
    @app.get("/api/objectives/metrics")
    async def get_objective_metrics() -> dict[str, object]:
        """Return the allowlisted Metric Registry without filesystem metadata."""
        service = services._objective_service()
        return {
            "ok": True,
            "registry_version": service.registry.version_id,
            "metrics": [item.model_dump(mode="json") for item in service.registry.list()],
        }

    @app.get("/api/objectives/authoring-contract")
    async def get_objective_authoring_contract() -> dict[str, object]:
        """Return the bounded operator and unit contract used by manual editors."""
        return {"ok": True, **objective_authoring_manifest()}

    @app.get("/api/objectives/presets")
    async def get_objective_presets() -> dict[str, object]:
        """Return optional objective drafts without persisting or activating them."""
        service = services._objective_service()
        return {
            "ok": True,
            "registry_version": service.registry.version_id,
            "presets": [item.model_dump(mode="json") for item in service.list_presets()],
        }

    @app.get("/api/objectives/metrics/{metric_id}")
    async def get_objective_metric(metric_id: str) -> dict[str, object]:
        try:
            metric = services._objective_service().registry.get(metric_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Unknown objective metric: {metric_id}") from exc
        return {"ok": True, "metric": metric.model_dump(mode="json")}

    @app.post("/api/objectives/compose")
    async def post_objective_compose(req: ObjectiveComposeRequest) -> dict[str, object]:
        try:
            draft = await services._objective_service().compose(req.intent)
        except Exception as exc:
            raise services._objective_http_error(exc) from exc
        return {"ok": True, "draft": draft.model_dump(mode="json")}

    @app.post("/api/objectives/manual")
    async def post_objective_manual(req: ObjectiveManualDraftRequest) -> dict[str, object]:
        """Create one server-normalized operator-authored objective draft."""
        try:
            draft, validation = services._objective_service().create_manual_draft(
                req.spec,
                operator=req.operator,
                revision_of=req.revision_of,
            )
        except Exception as exc:
            raise services._objective_http_error(exc) from exc
        return {
            "ok": True,
            "source": "manual",
            "objective": draft.model_dump(mode="json"),
            "validation": validation.model_dump(mode="json"),
        }

    @app.post("/api/objectives/validate")
    async def post_objective_validate(req: ObjectiveReferenceRequest) -> dict[str, object]:
        try:
            validation = services._objective_service().validate(req.objective_id, req.version)
        except Exception as exc:
            raise services._objective_http_error(exc) from exc
        if not validation.valid:
            raise HTTPException(status_code=422, detail=validation.model_dump(mode="json"))
        return {"ok": True, "validation": validation.model_dump(mode="json")}

    @app.post("/api/objectives/preview")
    async def post_objective_preview(req: ObjectivePreviewRequest) -> dict[str, object]:
        try:
            preview = services._objective_service().preview(req.objective_id, req.version, req.observations)
        except Exception as exc:
            raise services._objective_http_error(exc) from exc
        if preview.usable_rows < 1:
            raise HTTPException(status_code=422, detail=preview.model_dump(mode="json"))
        return {"ok": True, "preview": preview.model_dump(mode="json")}

    @app.post("/api/objectives/revise")
    async def post_objective_revise(req: ObjectiveRevisionRequest) -> dict[str, object]:
        try:
            draft = await services._objective_service().revise(req.objective_id, req.instruction)
        except Exception as exc:
            raise services._objective_http_error(exc) from exc
        return {"ok": True, "draft": draft.model_dump(mode="json")}

    @app.post("/api/objectives/approve")
    async def post_objective_approve(req: ObjectiveApprovalRequest) -> dict[str, object]:
        try:
            decision = services._objective_service().approve(req.objective_id, req.version, operator=req.operator)
        except Exception as exc:
            raise services._objective_http_error(exc) from exc
        return {"ok": True, "decision": decision.model_dump(mode="json")}

    @app.post("/api/objectives/activate")
    async def post_objective_activate(req: ObjectiveActivationRequest) -> dict[str, object]:
        try:
            service = services._objective_service()
            if services.DISCONNECTED_LAB_ENABLED:
                if importlib.util.find_spec("app.campaign_revision") is None:
                    raise ValueError("Campaign activation requires the campaign revision module.")
                from app.campaign_revision import activate as activate_campaign_revision
                revision = activate_campaign_revision(services.controller, service, req)
                if revision is not None:
                    return {"ok": True, "campaign_revision": revision,
                            "original_binding": service.store.load_binding(req.run_id).model_dump(mode="json")}
            binding = service.activate(
                req.objective_id,
                req.version,
                run_id=req.run_id,
                operator=req.operator,
            )
        except Exception as exc:
            raise services._objective_http_error(exc) from exc
        return {"ok": True, "binding": binding.model_dump(mode="json")}

    @app.post("/api/objectives/evaluate")
    async def post_objective_evaluate(req: ObjectiveEvaluationRequest) -> dict[str, object]:
        try:
            evaluation = services._objective_service().evaluate(
                run_id=req.run_id,
                metrics=req.metrics,
                observation_id=req.observation_id,
                uncertainty=req.uncertainty,
                provenance_refs=req.provenance_refs,
                fidelity=req.fidelity,
            )
        except Exception as exc:
            raise services._objective_http_error(exc) from exc
        return {"ok": True, "evaluation": evaluation.model_dump(mode="json")}

    @app.post("/api/objectives/compare")
    async def post_objective_compare(req: ObjectiveCompareRequest) -> dict[str, object]:
        try:
            comparisons = services._objective_service().compare(req.candidates, req.observations)
        except Exception as exc:
            raise services._objective_http_error(exc) from exc
        return {"ok": True, "comparisons": comparisons}

    @app.get("/api/objectives/status")
    async def get_objective_status(run_id: str = "") -> dict[str, object]:
        try:
            service = services._objective_service()
            status = service.status(run_id=run_id)
            if services.DISCONNECTED_LAB_ENABLED and importlib.util.find_spec("app.campaign_revision") is not None:
                from app.campaign_revision import current_revision
                revision = current_revision(services.controller, service, run_id)
                if revision is not None:
                    status["campaign_revision"] = revision
            return status
        except Exception as exc:
            raise services._objective_http_error(exc) from exc
