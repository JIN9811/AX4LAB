"""Run recovery: AX4LAB web interface."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, StrictBool, Field
from fastapi.responses import JSONResponse
from agents.equipment.qm100t_cycle import TrialParameters
from app.runtime_requests import VisionSpecimenPlacementRetryRequest


class CompressionApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    robot_run_id: str = Field(pattern="^[a-f0-9]{32}$")
    profile_id: str
    test_no: str
    flow_digest: str = Field(pattern="^[a-f0-9]{64}$")
    parameters: TrialParameters
    specimen_centered: StrictBool
    workcell_clear: StrictBool
    protections_ready: StrictBool
    operator_present: StrictBool
    confirm_compression_only: StrictBool


class CollectionApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    test_no: str
    specimen_id: str
    flow_digest: str = Field(pattern="^[a-f0-9]{64}$")
    source_execution_id: str = Field(pattern="^equipment-[a-f0-9]{32}$")
    confirm_collection_only: StrictBool


class ResultReviewApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    test_no: str
    specimen_id: str
    flow_digest: str = Field(pattern="^[a-f0-9]{64}$")
    source_execution_id: str = Field(pattern="^equipment-[a-f0-9]{32}$")
    csv_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    confirm_review_only: StrictBool


class DisposalApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    robot_run_id: str = Field(pattern="^[a-f0-9]{32}$")
    test_no: str
    specimen_id: str
    session_id: str
    csv_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    task_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    task_id: str
    revision: int = Field(ge=1)
    confirm_disposal: StrictBool
    continue_results: StrictBool = False
    arms_and_path_clear: StrictBool
    platen_and_bin_ready: StrictBool


class PointerApproval(CompressionApproval):
    source_execution_id: str = Field(pattern="^equipment-[a-f0-9]{32}$")
    retry_first_click: StrictBool


class RefreshCompression(CompressionApproval):
    held_checkpoint: str
    request_fresh_placement: StrictBool


class PlacementApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    robot_run_id: str = Field(pattern="^[a-f0-9]{32}$")
    placement_id: str = Field(pattern="^[a-f0-9]{32}$")
    specimen_placed: StrictBool
    empty_pan: StrictBool
    clear_platen: StrictBool
    hands_clear: StrictBool


class SceneApproval(PlacementApproval):
    no_motion: StrictBool


class ReturnApproval(PlacementApproval):
    empty_return_confirmed: StrictBool
    removal_confirmed: StrictBool = False


def install_run_recovery(app: FastAPI, services):
    from app import saved_runs, run_programs
    saved_runs.install(app, services)
    run_programs.install(app, services)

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
    async def restore_printer_wait_checkpoint(run_id: str, empty_pan_confirmed: bool = False) -> dict[str, object]:
        from app.printer_wait_recovery import restore_checkpoint
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return restore_checkpoint(services.controller, run_id, empty_pan_confirmed=empty_pan_confirmed)
            except (ValueError, OSError, KeyError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/restore-scene-review")
    async def restore_scene_review(run_id: str):
        from app import scene_recovery
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return scene_recovery.restore(services.controller, run_id)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/retry-scene")
    async def retry_scene(run_id: str, req: SceneApproval):
        from app import scene_recovery
        services._require_current_run(run_id)
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await scene_recovery.retry(services.controller, run_id, req)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/review-empty-return")
    async def review_empty_return(run_id: str):
        """Recheck late console evidence. Cannot approve or start a robot task."""
        from app import late_observation
        services._require_current_run(run_id)
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await late_observation.attach(services.controller, run_id)
            except saved_runs.ERRORS as exc:
                raise HTTPException(status_code=409, detail="No matching unconsumed observation review") from exc

    @app.post("/api/runs/{run_id}/recovery/restore-empty-return")
    async def restore_empty_return(run_id: str):
        from app import scene_recovery
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return scene_recovery.restore(services.controller, run_id, returned=True)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/retry-empty-return")
    async def retry_empty_return(run_id: str, req: ReturnApproval):
        from app import scene_recovery
        services._require_current_run(run_id)
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await scene_recovery.retry(services.controller, run_id, req, returned=True)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/restore-compression-observation")
    async def restore_compression_observation(run_id: str):
        from app import compression_observation
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await compression_observation.restore(services.controller,run_id)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/refresh-compression-observation")
    async def refresh_compression_observation(run_id: str,req: RefreshCompression):
        from app import compression_observation
        services._require_current_run(run_id)
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await compression_observation.start(services.controller,run_id,req,
                                                           services._equipment_skill_flow_payload)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/restore-compression")
    async def restore_compression(run_id: str):
        from app import compression_recovery
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await compression_recovery.restore(services.controller,run_id)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/restore-qm-collection")
    async def restore_qm_collection(run_id: str):
        from app import qm_collection_review
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await qm_collection_review.restore(services.controller,run_id)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/retry-qm-collection")
    async def retry_qm_collection(run_id: str, req: CollectionApproval):
        from app import qm_collection_review
        services._require_current_run(run_id)
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await qm_collection_review.start(services.controller,run_id,req,services)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/restore-qm-result")
    async def restore_qm_result(run_id: str):
        from app import qm_result_review
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await qm_result_review.restore(services.controller,run_id)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/retry-qm-result")
    async def retry_qm_result(run_id: str, req: ResultReviewApproval):
        from app import qm_result_review
        services._require_current_run(run_id)
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await qm_result_review.start(services.controller,run_id,req,services)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/restore-qm-disposal")
    async def restore_qm_disposal(run_id: str):
        from app import qm_disposal
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await qm_disposal.restore(services.controller,run_id)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/start-qm-disposal")
    async def start_qm_disposal(run_id: str, req: DisposalApproval):
        from app import qm_disposal
        services._require_current_run(run_id)
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await qm_disposal.start(services.controller,run_id,req,services)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/restore-qm-pointer")
    async def restore_qm_pointer(run_id: str):
        from app import qm_pointer_review
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await qm_pointer_review.restore(services.controller,run_id)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/retry-qm-pointer")
    async def retry_qm_pointer(run_id: str, req: PointerApproval):
        from app import qm_pointer_review
        services._require_current_run(run_id)
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await qm_pointer_review.start(services.controller,run_id,req,services)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/compression-only")
    async def confirm_compression(run_id: str, req: CompressionApproval):
        from app import compression_recovery
        services._require_current_run(run_id)
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await compression_recovery.start(services.controller,run_id,req,
                                                        services._equipment_skill_flow_payload)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                raise HTTPException(status_code=409,detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/restore-terminal-review")
    async def restore_terminal_review(run_id: str):
        from app import terminal_review
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await terminal_review.restore(services.controller,run_id)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/recovery/verify-terminal/{robot_run_id}")
    async def verify_terminal(run_id: str, robot_run_id: str):
        from app import terminal_review
        services._require_current_run(run_id)
        async with services.controller._error_resume_lock:
            _require_idle_admission()
            try:
                return await terminal_review.finish(services.controller,run_id,robot_run_id)
            except (ValueError, OSError, KeyError, TypeError) as exc:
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
                **req.model_dump(exclude_unset=True),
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
