"""Bo settings: AX4LAB web interface."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from fastapi import FastAPI, HTTPException
from agents.bo.agent import BOAgent
from experiments.bo_visualization import validate_bo_visualization
from experiments.lhs_design_visualization import validate_lhs_design_visualization
from app.objective_requests import BOAgentRequest
from app.routes.credentials import _read_workspace_settings, _write_workspace_settings
from app.settings_fabrication import BO_LOCK, register_bo


def install_bo_settings(app: FastAPI, services):
    def load_campaign():
        with BO_LOCK:
            return _read_workspace_settings(services.BO_WORKSPACE_SETTINGS_PATH)

    def normalize_campaign(req):
        if req.llambo_study is not None:
            raise HTTPException(409, "LLAMBO studies are proposal-only and are not saved as campaign settings.")
        settings, warnings = BOAgent.normalize_settings(req.model_dump())
        saved: dict[str, Any] = {**settings, "objective": req.objective, "mode": req.mode}
        return saved, warnings

    def save_campaign(req):
        with BO_LOCK:
            saved, warnings = normalize_campaign(req)
            _write_workspace_settings(services.BO_WORKSPACE_SETTINGS_PATH, saved)
            return saved, warnings

    @app.get("/api/bo/config")
    async def get_bo_config(visualization_only: bool = False) -> dict[str, object]:
        """Return BO Workspace defaults and recent BO state."""
        if visualization_only:
            # Plot refreshes never need the run history, device state, or GP refit.
            # Select before serialization so large unrelated metadata is not copied.
            state = services.controller._state.model_dump(mode="json", include={
                "run_id": True,
                "run_metadata": {"bo_visualization", "lhs_visualization"},
            })
            metadata = state.get("run_metadata", {})
            run_id = str(state.get("run_id") or "")
            def current_plot(key, validate, attach):
                plot = metadata.get(key, {})
                try:
                    validate(plot)
                except (TypeError, ValueError):
                    return {}
                if str(plot.get("run_id") or "") != run_id:
                    return {}
                return attach(plot, run_id)
            return {
                "ok": True, "run_id": run_id,
                "recent_visualization": current_plot("bo_visualization", validate_bo_visualization, services._attach_bo_artifact_urls),
                "recent_lhs_visualization": current_plot("lhs_visualization", validate_lhs_design_visualization, services._attach_lhs_artifact_urls),
            }
        snapshot = services.controller.snapshot()
        state = snapshot.get("state", {}) if isinstance(snapshot.get("state"), dict) else {}
        metadata = state.get("run_metadata", {}) if isinstance(state.get("run_metadata"), dict) else {}
        saved = load_campaign()
        recent_lhs_visualization = metadata.get("lhs_visualization", {})
        try:
            validate_lhs_design_visualization(recent_lhs_visualization)
        except (TypeError, ValueError):
            recent_lhs_visualization = {}
        recent_visualization = metadata.get("bo_visualization", {})
        try:
            validate_bo_visualization(recent_visualization)
        except (TypeError, ValueError):
            recent_visualization = {}
            run_dir_value = (snapshot.get("logs") or {}).get("run_dir") if isinstance(snapshot.get("logs"), dict) else ""
            result_dir = Path(str(run_dir_value)) / "runtime" / "bo" if run_dir_value else None
            if result_dir and result_dir.is_dir():
                result_paths = sorted(result_dir.glob("*_bo_agent_result.json"), key=lambda path: path.stat().st_mtime, reverse=True)
                for result_path in result_paths[:20]:
                    try:
                        result_payload = json.loads(result_path.read_text(encoding="utf-8"))
                        bo_result = result_payload.get("bo_result", result_payload) if isinstance(result_payload, dict) else {}
                        candidate = bo_result.get("visualization", {}) if isinstance(bo_result, dict) else {}
                        validate_bo_visualization(candidate)
                        if state.get("run_id") and candidate.get("run_id") != state.get("run_id"):
                            continue
                        recent_visualization = candidate
                        break
                    except (OSError, json.JSONDecodeError, TypeError, ValueError):
                        continue
        visualization = dict(recent_visualization) if isinstance(recent_visualization, dict) else {}
        objective_trace = visualization.get("objective_trace") if isinstance(visualization.get("objective_trace"), dict) else {}
        backend = visualization.get("backend") if isinstance(visualization.get("backend"), dict) else {}
        bo_agent = metadata.get("bo_agent") if isinstance(metadata.get("bo_agent"), dict) else {}
        parameter_space = bo_agent.get("parameter_space") if isinstance(bo_agent.get("parameter_space"), dict) else {}
        if (
            visualization
            and backend.get("active") == "botorch"
            and objective_trace.get("path_mode") != "continuous_2d_gp_path"
            and parameter_space
        ):
            cache_key = (
                str(visualization.get("run_id") or state.get("run_id") or ""),
                int(visualization.get("step") or 0),
                str(visualization.get("generated_at") or ""),
            )
            upgraded = services._BO_VISUALIZATION_UPGRADE_CACHE.get(cache_key)
            if upgraded is None:
                bo_metadata = bo_agent.get("metadata") if isinstance(bo_agent.get("metadata"), dict) else {}
                try:
                    upgraded = services.rebuild_legacy_continuous_objective_trace(
                        visualization,
                        parameter_space=parameter_space,
                        random_seed=int(bo_metadata.get("random_seed") or 7),
                    )
                except (RuntimeError, TypeError, ValueError):
                    upgraded = visualization
                services._BO_VISUALIZATION_UPGRADE_CACHE[cache_key] = upgraded
                while len(services._BO_VISUALIZATION_UPGRADE_CACHE) > 16:
                    services._BO_VISUALIZATION_UPGRADE_CACHE.pop(next(iter(services._BO_VISUALIZATION_UPGRADE_CACHE)))
            visualization = dict(upgraded)
        visualization_run_id = str(state.get("run_id") or visualization.get("run_id") or "")
        recent_visualization = services._attach_bo_artifact_urls(visualization, visualization_run_id)
        lhs_visualization = dict(recent_lhs_visualization) if isinstance(recent_lhs_visualization, dict) else {}
        lhs_run_id = str(state.get("run_id") or lhs_visualization.get("run_id") or "")
        recent_lhs_visualization = services._attach_lhs_artifact_urls(lhs_visualization, lhs_run_id)
        from orchestrator.setup_design_space import catalog_review
        review = catalog_review(services.controller)
        return {
            "ok": True,
            **({"catalog_setup": review} if review is not None else {}),
            "defaults": BOAgent.defaults(),
            "saved": saved,
            "settings_path": str(services.BO_WORKSPACE_SETTINGS_PATH),
            "recent": metadata.get("bo_agent", {}),
            "recent_lhs_visualization": recent_lhs_visualization,
            "lhs_visualization_steps": metadata.get("lhs_visualization_steps", []),
            "recent_visualization": recent_visualization,
            "visualization_steps": metadata.get("bo_visualization_steps", []),
            "state": state,
        }

    @app.post("/api/bo/config")
    async def save_bo_config(req: BOAgentRequest) -> dict[str, object]:
        """Persist BO Workspace settings for future GUI sessions."""
        saved, warnings = save_campaign(req)
        return {
            "ok": True,
            "saved": saved,
            "warnings": warnings,
            "settings_path": str(services.BO_WORKSPACE_SETTINGS_PATH),
        }

    register_bo(app, services, load_campaign, normalize_campaign, save_campaign)
    return get_bo_config
