"""Run recovery: AX4LAB web interface."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from app.runtime_requests import VisionSpecimenPlacementRetryRequest


def install_run_recovery(app: FastAPI, services):
    def _require_idle_admission() -> None:
        if services.controller._admitting_execution:
            raise HTTPException(status_code=409, detail="Execution admission already in progress.")

    @app.post("/api/runs/{run_id}/recovery/restore")
    async def restore_error_run_checkpoint(run_id: str) -> dict[str, object]:
        """Restore an integrity-checked error checkpoint without starting execution."""
        from app.run_recovery import restore_checkpoint
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            rejection = await services.controller._plc_service_start_rejection()
            if rejection:
                return rejection
            try:
                return restore_checkpoint(services.controller, run_id)
            except (ValueError, OSError, KeyError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/restore-printer-wait")
    async def restore_printer_wait_checkpoint(run_id: str) -> dict[str, object]:
        from app.printer_wait_recovery import restore_checkpoint
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return restore_checkpoint(services.controller, run_id)
            except (ValueError, OSError, KeyError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/restore-equipment-selection")
    async def restore_equipment_selection_checkpoint(run_id: str) -> dict[str, object]:
        from app.equipment_selection_checkpoint import restore_checkpoint
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return restore_checkpoint(services.controller, run_id)
            except (ValueError, OSError, KeyError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runtime/hot-reload/equipment-support")
    async def hot_reload_equipment_support() -> dict[str, object]:
        """Reload tested stateless support code only; never live device/control classes."""
        from app.safe_hot_reload import reload_equipment_support
        async with services.controller._error_resume_lock:
            try:
                return await reload_equipment_support(services.controller)
            except (ValueError, OSError, SyntaxError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/vision/specimen-placement-retry")
    async def retry_vision_specimen_placement(
        run_id: str,
        req: VisionSpecimenPlacementRetryRequest,
    ) -> dict[str, object]:
        """Retry only the active Vision specimen-placement checkpoint for this run."""
        services._require_current_run(run_id)
        try:
            return await services.controller.retry_vision_specimen_placement(
                run_id=run_id,
                checkpoint=req.checkpoint,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/stop")
    async def stop_runtime_run(run_id: str) -> dict[str, object]:
        """Stop the active run addressed by run_id."""
        services._require_current_run(run_id)
        return await services.controller.stop()

    @app.post("/api/runs/{run_id}/emergency-stop")
    async def emergency_stop_runtime_run(run_id: str) -> dict[str, object]:
        """Emergency-stop the active run addressed by run_id."""
        services._require_current_run(run_id)
        return await services._gui_emergency_stop("runs")

    @app.post("/api/runs/{run_id}/emergency-resume", response_model=None)
    async def emergency_resume_runtime_run(run_id: str) -> dict[str, object] | JSONResponse:
        """Clear E-STOP latch for the active run addressed by run_id."""
        services._require_current_run(run_id)
        return await services._gui_emergency_recovery("resume")

    @app.post("/api/runs/{run_id}/emergency-reset", response_model=None)
    async def emergency_reset_runtime_run(run_id: str) -> dict[str, object] | JSONResponse:
        """Reset the active run addressed by run_id to fresh-server defaults."""
        services._require_current_run(run_id)
        return await services._gui_emergency_recovery("reset")

    return restore_printer_wait_checkpoint
