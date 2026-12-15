"""Run control: AX4LAB web interface."""

from __future__ import annotations

import asyncio
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from orchestrator.state import Mode
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID
from app import experiment_library
from app.runtime_requests import StartRunRequest, PlanningSetupActionRequest, ReviewedSetupProposalRequest


def install_run_control(app: FastAPI, services):
    @app.post("/api/planning/setup/actions")
    async def post_planning_setup_action(req: PlanningSetupActionRequest | ReviewedSetupProposalRequest) -> dict[str, object]:
        from orchestrator.experimental_setup import SetupConflict, SetupValidationError
        try:
            return await services.controller.planning_setup_action(req.model_dump())
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except SetupConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (SetupValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/planning/artifacts/{run_id}/{specimen_id}/{filename}")
    async def get_planning_artifact(run_id: str, specimen_id: str, filename: str) -> FileResponse:
        """Serve planning-generated STL, preview, and experiment spec artifacts."""
        try:
            path = services.controller.planning_artifact_path(run_id, specimen_id, filename)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not path.exists():
            raise HTTPException(status_code=404, detail="Planning artifact not found")
        return FileResponse(path)

    @app.post("/api/run/start")
    async def start_run(req: StartRunRequest) -> dict[str, object]:
        """Start a new orchestration run."""
        if req.experiment is not None:
            experiment_library.check_request(req.experiment)
            result = await services.run_runtime_graph(req.experiment.id, req)
            return result.get("run") or result
        if req.reviewed_plan is not None:
            from app.reviewed_run import start
            return await start(services.controller, req)
        experiment_library.check_request(None)
        if req.mode == "live":
            config = services._load_runtime_graph_config(PRIMARY_RUNTIME_GRAPH_ID)
            compiler = services._runtime_graph_compiler(config)
            errors = compiler.validate()
            if errors:
                return {"ok": False, "graph_id": PRIMARY_RUNTIME_GRAPH_ID, "errors": errors, "run": None}
            compiler.compile()
            dry_run_ok, dry_run_record = services._graph_live_dry_run_gate(config)
            if not dry_run_ok:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "GRAPH_DRY_RUN_REQUIRED",
                        "message": "Run graph dry-run on the active graph config before live execution.",
                        "graph_id": PRIMARY_RUNTIME_GRAPH_ID,
                        "has_record": bool(dry_run_record),
                    },
                )
        return await services.controller.start(
            mode=Mode(req.mode),
            goal=req.goal,
            backend=req.backend,
            fault=req.fault,
            fault_stage=req.fault_stage,
        )

    @app.post("/api/run/pause")
    async def pause_run() -> dict[str, object]:
        """Pause current run."""
        return await services.controller.pause()

    @app.post("/api/run/resume")
    async def resume_run() -> dict[str, object]:
        """Resume paused run."""
        return await services.controller.resume()

    @app.post("/api/run/stop")
    async def stop_run() -> dict[str, object]:
        """Stop current run."""
        return await services.controller.stop()

    @app.post("/api/run/safe-stop")
    async def safe_stop_run() -> dict[str, object]:
        """Request safe stop."""
        return await services.controller.safe_stop()

    @app.post("/api/run/emergency-stop")
    async def emergency_stop_run() -> dict[str, object]:
        """Immediately stop runtime and latch E-STOP recovery controls."""
        return await services._gui_emergency_stop("run")

    @app.post("/api/run/emergency-resume", response_model=None)
    async def emergency_resume_run() -> dict[str, object] | JSONResponse:
        """Clear E-STOP latch while preserving the current session."""
        return await services._gui_emergency_recovery("resume")

    @app.post("/api/run/emergency-reset", response_model=None)
    async def emergency_reset_run() -> dict[str, object] | JSONResponse:
        """Reset runtime state to fresh-server defaults after E-STOP."""
        return await services._gui_emergency_recovery("reset")

    @app.post("/api/runtime/start")
    async def start_runtime_compat(req: StartRunRequest) -> dict[str, object]:
        """Compatibility alias for package-specified runtime start."""
        return await start_run(req)

    @app.post("/api/runtime/pause")
    async def pause_runtime_compat() -> dict[str, object]:
        """Compatibility alias for package-specified runtime pause."""
        return await services.controller.pause()

    @app.post("/api/runtime/resume")
    async def resume_runtime_compat() -> dict[str, object]:
        """Compatibility alias for package-specified runtime resume."""
        return await services.controller.resume()

    @app.post("/api/runtime/stop")
    async def stop_runtime_compat() -> dict[str, object]:
        """Compatibility alias for package-specified runtime stop."""
        return await services.controller.stop()

    @app.post("/api/runtime/safe-stop")
    async def safe_stop_runtime_compat() -> dict[str, object]:
        """Compatibility alias for package-specified runtime safe-stop."""
        return await services.controller.safe_stop()

    @app.post("/api/runtime/emergency-stop")
    async def emergency_stop_runtime_compat() -> dict[str, object]:
        """Compatibility alias for package-specified runtime emergency-stop."""
        return await services._gui_emergency_stop("runtime")

    @app.post("/api/runtime/emergency-resume", response_model=None)
    async def emergency_resume_runtime_compat() -> dict[str, object] | JSONResponse:
        """Compatibility alias for package-specified runtime emergency resume."""
        return await services._gui_emergency_recovery("resume")

    @app.post("/api/runtime/emergency-reset", response_model=None)
    async def emergency_reset_runtime_compat() -> dict[str, object] | JSONResponse:
        """Compatibility alias for package-specified runtime emergency reset."""
        return await services._gui_emergency_recovery("reset")

    @app.get("/api/runs/{run_id}")
    async def get_runtime_run(run_id: str, tasks_only: bool = False) -> dict[str, object]:
        """Return run metadata and observational task attempts, not execution outcomes."""
        from agents.harness.projection import project_run_tasks
        from app.printer_wait_recovery import recorded_wait
        from app.run_recovery import run_directory

        unknown = HTTPException(status_code=404, detail=f"Unknown run_id={run_id}")
        try:
            run_dir = run_directory(services.controller._deps.run_root, run_id, exact_child=True)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid run_id") from exc
        except (OSError, RuntimeError) as exc:
            raise unknown from exc
        if run_id != services._current_run_id() and not run_dir.is_dir():
            raise unknown
        # The journal opens each path component without following symlinks. Keep
        # the leaf unresolved, and never scan an invalid or unknown run's journal.
        tasks = await project_run_tasks(run_id, coordinator=services.controller._deps.agent_context.harness_coordinator,
                                        journal_directory=run_dir / "harness")
        if tasks_only:
            return {"ok": True, "run_id": run_id, "task_snapshots": tasks}
        fields = {"ok": True, "run_id": run_id, "run_dir": str(run_dir), "task_snapshots": tasks}
        if run_id != services._current_run_id():
            if run_dir.is_symlink() or not run_dir.is_dir():
                raise unknown
            checkpoint = await asyncio.to_thread(recorded_wait, run_dir, run_id)
            if run_id != services._current_run_id():
                return {**fields, "active": False, "snapshot": None, "printer_wait_checkpoint": checkpoint}
        return {**fields, "active": True, "snapshot": services.controller.snapshot()}

    @app.post("/api/runs/{run_id}/pause")
    async def pause_runtime_run(run_id: str) -> dict[str, object]:
        """Pause the active run addressed by run_id."""
        services._require_current_run(run_id)
        return await services.controller.pause()

    @app.post("/api/runs/{run_id}/resume")
    async def resume_runtime_run(run_id: str) -> dict[str, object]:
        """Resume the active run addressed by run_id."""
        services._require_current_run(run_id)
        return await services.controller.resume()
