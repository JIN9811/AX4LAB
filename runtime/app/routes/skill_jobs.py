"""Skill jobs: AX4LAB web interface."""

from __future__ import annotations

import asyncio
import threading
from typing import Any
from fastapi import HTTPException
from utils.equipment_skill_runtime import EquipmentSkillRegistry, SkillContractError, canonical_sha256
from utils.equipment_skill_authoring_jobs import EquipmentSkillAuthoringJobManager, TERMINAL_STATUSES
from utils.equipment_runtime_service import EquipmentRuntimeContractError, EquipmentRuntimeService
from app.equipment_requests import EquipmentSkillDeploymentRequest


_EQUIPMENT_SKILL_AUTHORING_THREADS: dict[str, threading.Thread] = {}


_EQUIPMENT_SKILL_AUTHORING_THREADS_LOCK = threading.Lock()


_EQUIPMENT_SKILL_DEPLOYMENT_THREADS: dict[str, threading.Thread] = {}


_EQUIPMENT_SKILL_DEPLOYMENT_THREADS_LOCK = threading.Lock()


class _EquipmentSkillDeploymentStopped(RuntimeError):
    """Internal cooperative-stop signal raised only at deployment boundaries."""


class _EquipmentSkillAuthoringStopped(RuntimeError):
    """Internal cooperative-stop signal raised between persisted analysis chunks."""


def _stop_equipment_skill_authoring_at_boundary(
    manager: EquipmentSkillAuthoringJobManager,
    job_id: str,
    runtime_service: EquipmentRuntimeService,
    runtime: dict[str, Any] | None,
) -> bool:
    job = manager.get(job_id)
    if not job.get("stop_requested"):
        return False
    if runtime and str(runtime.get("lifecycle") or "").upper() not in TERMINAL_STATUSES | {"BLOCKED", "ABORTED"}:
        runtime_service.transition(
            runtime["execution_id"],
            "ABORTED",
            status="stopped",
            detail="Skill authoring stopped at a safe stage boundary",
            completion={"ok": False, "status": "stopped"},
            metadata={"agentic_progress": "STOPPED", "recording_id": job["recording_id"]},
        )
    manager.mark_stopped(job_id, "Stopped at a safe stage boundary")
    return True


def _equipment_skill_success(package: dict[str, Any]) -> dict[str, Any]:
    """Return one lifecycle package with the success flag expected by both GUIs."""
    return {"ok": True, **package}


def bind_skill_jobs(services):
    def _equipment_skill_registry() -> EquipmentSkillRegistry:
        return EquipmentSkillRegistry(services.EQUIPMENT_SKILL_ROOT)

    def _equipment_runtime_service() -> EquipmentRuntimeService:
        return EquipmentRuntimeService(services.EQUIPMENT_RUNTIME_ROOT)

    def _equipment_skill_authoring_job_manager() -> EquipmentSkillAuthoringJobManager:
        return EquipmentSkillAuthoringJobManager(services.EQUIPMENT_SKILL_AUTHORING_JOB_ROOT)

    def _run_equipment_skill_authoring_job(job_id: str) -> None:
        """Transfer, structure, annotate, and verify one Skill outside the request thread."""
        manager = _equipment_skill_authoring_job_manager()
        runtime_service = _equipment_runtime_service()
        job = manager.get(job_id)
        runtime: dict[str, Any] | None = None
        try:
            if _stop_equipment_skill_authoring_at_boundary(manager, job_id, runtime_service, runtime):
                return
            manager.update(
                job_id,
                stage="TRANSFERRING",
                progress=25,
                status_text="Transferring recording from selected Windows Worker",
            )
            sequence_id = f"recording-import-{job_id}"
            admitted = services._equipment_skill_model_snapshot()
            runtime = runtime_service.begin(
                sequence_id=sequence_id,
                run_id=sequence_id,
                experiment_id="equipment-skill-authoring",
                specimen_id="skill-package",
                profile_id=job["target_profile"],
                mode="live",
                worker={"worker_id": job["bridge_id"], "kind": "windows_pyautogui"},
                execution_ref={
                    "type": "skill",
                    "skill_id": job["skill_id"],
                    "version": job["version"],
                    "operation": "recording_import",
                },
                model_snapshot=admitted,
                metadata={"agentic_progress": "TRANSFERRING", "recording_id": job["recording_id"]},
            )
            runtime = runtime_service.transition(
                runtime["execution_id"],
                "PREFLIGHT",
                status="transferring",
                detail="selected worker recording accepted for transfer",
            )
            if _stop_equipment_skill_authoring_at_boundary(manager, job_id, runtime_service, runtime):
                return
            worker_result = services._equipment_bridge_for_profile(str(job["target_profile"])).get_recording(
                {
                    "recording_id": job["recording_id"],
                    "bridge_id": job["bridge_id"],
                    "force_live_bridge": True,
                }
            )
            if not worker_result.get("ok"):
                failure_code = str(worker_result.get("failure_code") or "PYAUTOGUI_RECORDING_TRANSFER_FAILED")
                message = str(worker_result.get("message") or "Selected worker recording transfer failed.")
                runtime_service.transition(
                    runtime["execution_id"],
                    "BLOCKED",
                    status="blocked",
                    detail=message,
                    failure={"failure_code": failure_code},
                    completion={"ok": False, "status": "blocked"},
                    metadata={"agentic_progress": "FAILED", "recording_id": job["recording_id"]},
                )
                manager.update(
                    job_id,
                    stage="FAILED",
                    progress=25,
                    status_text=message,
                    status="FAILED",
                    error={"failure_code": failure_code, "message": message},
                )
                return
            recording = {key: value for key, value in worker_result.items() if key not in {"ok", "tool", "mode", "bridge"}}
            if str(recording.get("recording_id") or "") != job["recording_id"]:
                raise SkillContractError("Selected worker returned a different recording identity.")
            if _stop_equipment_skill_authoring_at_boundary(manager, job_id, runtime_service, runtime):
                return
            manager.update(job_id, stage="STRUCTURING", progress=45, status_text="Structuring recorded actions into Skill steps")
            runtime = runtime_service.transition(
                runtime["execution_id"],
                "EXECUTING",
                status="building_skill",
                detail="saved recording transferred; building Linux Skill draft",
                evidence=[
                    {
                        "kind": "equipment_recording",
                        "recording_id": job["recording_id"],
                        "sha256": canonical_sha256(recording),
                        "timeline_id": str(recording.get("timeline_id") or ""),
                    }
                ],
                metadata={"agentic_progress": "STRUCTURING", "recording_id": job["recording_id"]},
            )
            registry = services._equipment_skill_registry()
            package = services._equipment_skill_registry().create_draft(
                recording=recording,
                skill_id=job["skill_id"],
                version=job["version"],
                target_profile=job["target_profile"],
                model_snapshot=admitted,
            )
            manager.update(job_id, stage="ANNOTATING", progress=70, status_text="Annotating Skill steps with the selected LLM")
            try:
                def update_annotation_progress(stage: str, completed: int, total: int) -> None:
                    if stage == "ANALYZING_TIMELINE":
                        progress = 70 + int(15 * completed / max(1, total))
                        status_text = f"Analyzing recording timeline chunk {completed}/{total}"
                    else:
                        progress = 86
                        status_text = "Synthesizing complete Skill annotation"
                    manager.update(job_id, stage=stage, progress=progress, status_text=status_text)

                annotations, model_snapshot = asyncio.run(
                    services._annotate_equipment_skill_with_selected_model(
                        package,
                        admitted=admitted,
                        progress_callback=update_annotation_progress,
                        stop_requested=lambda: bool(manager.get(job_id).get("stop_requested")),
                    )
                )
                package = registry.annotate(
                    job["skill_id"],
                    job["version"],
                    annotations,
                    model_snapshot=model_snapshot,
                    source="model",
                )
            except _EquipmentSkillAuthoringStopped:
                raise
            except Exception:
                try:
                    registry.delete(job["skill_id"], job["version"])
                except SkillContractError:
                    pass
                raise
            if _stop_equipment_skill_authoring_at_boundary(manager, job_id, runtime_service, runtime):
                return
            manager.update(
                job_id,
                stage="VALIDATING",
                progress=90,
                status_text="Validating recording provenance and annotation coverage",
            )
            runtime = runtime_service.transition(
                runtime["execution_id"],
                "VERIFYING",
                status="verifying",
                detail="Skill identity, recording provenance, and annotation coverage verified",
                metadata={"agentic_progress": "VALIDATING", "recording_id": job["recording_id"]},
            )
            if _stop_equipment_skill_authoring_at_boundary(manager, job_id, runtime_service, runtime):
                return
            review_step_count = sum(bool(step.get("review_required")) for step in package["annotations"].get("steps", []))
            review_required = review_step_count > 0
            runtime = runtime_service.transition(
                runtime["execution_id"],
                "COMPLETED",
                status="verified_complete",
                detail="annotated Skill created; human review required" if review_required else "recording transfer and annotated Skill creation completed",
                completion={"ok": True, "status": "verified_complete", "review_required": review_required},
                handoff={"status": "skill_review_required" if review_required else "skill_ready_for_compile"},
                metadata={"agentic_progress": "REVIEW_REQUIRED" if review_required else "READY", "recording_id": job["recording_id"]},
            )
            result = _equipment_skill_success(
                {
                    **package,
                    "review_required": review_required,
                    "review_step_count": review_step_count,
                    "transfer": {
                        "recording_id": job["recording_id"],
                        "source_worker": job["bridge_id"],
                        "fallback_used": False,
                    },
                    "equipment_runtime_execution": runtime,
                    "equipment_runtime_projection": EquipmentRuntimeService.project(runtime),
                }
            )
            manager.update(
                job_id,
                stage="COMPLETED",
                progress=100,
                status_text=(
                    f"Annotated Skill {job['skill_id']}@{job['version']} requires review of {review_step_count} step(s)"
                    if review_required else f"Annotated Skill {job['skill_id']}@{job['version']} is ready"
                ),
                status="COMPLETED",
                result=result,
            )
        except Exception as exc:
            current = manager.get(job_id)
            if current.get("stop_requested"):
                _stop_equipment_skill_authoring_at_boundary(manager, job_id, runtime_service, runtime)
                return
            message = str(exc) or exc.__class__.__name__
            if runtime and str(runtime.get("lifecycle") or "").upper() not in {"COMPLETED", "BLOCKED", "ABORTED"}:
                try:
                    runtime_service.transition(
                        runtime["execution_id"],
                        "BLOCKED",
                        status="blocked",
                        detail=message,
                        failure={"failure_code": "SKILL_AUTHORING_FAILED"},
                        completion={"ok": False, "status": "blocked"},
                        metadata={"agentic_progress": "FAILED", "recording_id": job["recording_id"]},
                    )
                except EquipmentRuntimeContractError:
                    pass
            manager.update(
                job_id,
                stage="FAILED",
                progress=int(current.get("progress") or 0),
                status_text=message,
                status="FAILED",
                error={"failure_code": "SKILL_AUTHORING_FAILED", "message": message},
            )

    def _launch_equipment_skill_authoring_job(job_id: str) -> None:
        def run_and_release() -> None:
            try:
                _run_equipment_skill_authoring_job(job_id)
            finally:
                with _EQUIPMENT_SKILL_AUTHORING_THREADS_LOCK:
                    _EQUIPMENT_SKILL_AUTHORING_THREADS.pop(job_id, None)

        thread = threading.Thread(target=run_and_release, name=f"skill-authoring-{job_id[-8:]}", daemon=True)
        with _EQUIPMENT_SKILL_AUTHORING_THREADS_LOCK:
            _EQUIPMENT_SKILL_AUTHORING_THREADS[job_id] = thread
        thread.start()

    def _run_equipment_skill_deployment_job(job_id: str) -> None:
        """Deploy one exact validated Skill while persisting stage progress."""
        manager = _equipment_skill_authoring_job_manager()
        job = manager.get(job_id)

        def update_progress(stage: str, progress: int, status_text: str) -> None:
            manager.update(job_id, stage=stage, progress=progress, status_text=status_text)

        def stop_requested() -> bool:
            return bool(manager.get(job_id).get("stop_requested"))

        try:
            if stop_requested():
                manager.mark_stopped(job_id, "Deployment stopped before preflight")
                return
            result = services._execute_equipment_skill_deployment(
                job["skill_id"],
                job["version"],
                EquipmentSkillDeploymentRequest(bridge_id=job["bridge_id"]),
                progress_callback=update_progress,
                stop_requested=stop_requested,
            )
            manager.update(
                job_id,
                stage="DEPLOYED",
                progress=100,
                status_text=f"Skill {job['skill_id']}@{job['version']} deployed",
                status="COMPLETED",
                result=result,
            )
        except _EquipmentSkillDeploymentStopped as exc:
            manager.mark_stopped(job_id, str(exc))
        except Exception as exc:
            current = manager.get(job_id)
            detail = exc.detail if isinstance(exc, HTTPException) and isinstance(exc.detail, dict) else {}
            message = str(detail.get("message") or str(exc) or exc.__class__.__name__)
            manager.update(
                job_id,
                stage="FAILED",
                progress=int(current.get("progress") or 0),
                status_text=message,
                status="FAILED",
                error={
                    "failure_code": str(detail.get("failure_code") or "SKILL_DEPLOYMENT_FAILED"),
                    "message": message,
                },
            )

    def _launch_equipment_skill_deployment_job(job_id: str) -> None:
        def run_and_release() -> None:
            try:
                _run_equipment_skill_deployment_job(job_id)
            finally:
                with _EQUIPMENT_SKILL_DEPLOYMENT_THREADS_LOCK:
                    _EQUIPMENT_SKILL_DEPLOYMENT_THREADS.pop(job_id, None)

        thread = threading.Thread(target=run_and_release, name=f"skill-deployment-{job_id[-8:]}", daemon=True)
        with _EQUIPMENT_SKILL_DEPLOYMENT_THREADS_LOCK:
            _EQUIPMENT_SKILL_DEPLOYMENT_THREADS[job_id] = thread
        thread.start()

    return (
        _equipment_skill_registry,
        _equipment_runtime_service,
        _equipment_skill_authoring_job_manager,
        _run_equipment_skill_authoring_job,
        _launch_equipment_skill_authoring_job,
        _run_equipment_skill_deployment_job,
        _launch_equipment_skill_deployment_job,
    )
