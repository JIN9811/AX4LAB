"""SPC lifecycle projection and run-scoped printer prerequisite verification.

No function here actuates a device. Vision uses the prerequisite check before
accepting physical ejection evidence; the display uses the same check.
"""
from typing import Any

from orchestrator.state import AgentRuntimeStatus, Mode, OrchestratorState, Stage


def retains_part_on_bed(specimen: dict[str, Any]) -> bool:
    """Use the job receipt, not a mutable printer preference or a camera guess."""
    receipt = specimen.get("print_result") or {}
    return receipt.get("post_print_action") in {"lower_bed", "default"}


def merge_printer_evidence(*, existing: Any, incoming: dict[str, Any]) -> dict[str, Any]:
    """A partial update may omit an immutable receipt, but never copy it across jobs."""
    if not isinstance(existing, dict) or not existing.get("printer_completion_wait"):
        return incoming
    previous = existing["printer_completion_wait"]
    current = incoming.get("printer_completion_wait") or {}
    old_id = previous.get("specimen_id") or existing.get("specimen_id")
    new_id = current.get("specimen_id") or incoming.get("specimen_id")
    if not old_id or new_id != old_id:
        return incoming
    for key in ("run_id", "loop_id", "specimen_id"):
        if key in current and key in previous and current[key] != previous[key]:
            return incoming
    jobs = {str(job) for record in (existing, incoming) for job in (
        record.get("print_job_id"), (record.get("printer_completion_wait") or {}).get("task_id"),
        ((record.get("print_result") or {}).get("post_publish_status") or {}).get("task_id")) if job}
    if len(jobs) > 1 or (current and not retains_part_on_bed(existing)):
        return incoming
    merged = dict(incoming)
    for key in ("printer_completion_wait", "printer_completion_verified", "print_result", "print_job_id",
                "specimen_agent_report", "autoejection_completion_verified", "fabrication_report",
                "specimen_fabricated", "vision_completion_signal", "active_cam_ejection_check", "vision_verification"):
        if key in existing:
            merged[key] = existing[key]
    return merged


def current_printer_execution_verified(state: OrchestratorState, specimen: dict[str, Any]) -> bool:
    """Physical image checks cannot substitute for this cycle's printer execution.

    This verifies the printer-job prerequisite, not that an ejection physically
    succeeded. Virtual fixtures retain their separate simulated semantics.
    """
    path = str(specimen.get("printer_path") or "")
    physical = path in {"installed_printer", "physical_print", "actual_print", "bambulab_x2d", "live", "bambu"}
    if not physical:
        intent = (specimen.get("fabrication_report") or {}).get("fabrication_intent") or {}
        physical = intent.get("physical_intent") is True
    if not physical:
        return True
    receipt = specimen.get("printer_completion_wait") or {}
    specimen_id = state.current_experiment_spec.get("specimen_id")
    return bool(
        specimen_id
        and receipt.get("status") == "complete"
        and receipt.get("run_id") == state.run_id
        and receipt.get("loop_id") == state.loop_count
        and receipt.get("specimen_id") == specimen_id
        and receipt.get("completion_scope") == "printer_job_only"
    )


def confirm_printer_pickup(state, specimen, observation, paths):
    """Identical camera and job checks in a graph run and a manual recheck."""
    if retains_part_on_bed(specimen):
        return False
    signal = observation.get("spc_autoejection_confirmation") or {}
    camera = observation.get("active_cam_ejection_check") or {}
    if (not isinstance(signal, dict) or not isinstance(camera, dict)
            or not current_printer_execution_verified(state, specimen)
            or (signal and signal.get("confirmed") is not True)
            or (camera and camera.get("spc_autoejection_confirmed") is not True)):
        return False
    binding = specimen.get("device_assignment")
    if not binding:
        return bool(signal or camera)
    from experiments.transfer_mass import job_id
    action = binding.get("action") or {}
    identity = state.current_experiment_spec.get("specimen_id")
    job = job_id(specimen)
    if not (paths and specimen.get("printer_completion_verified") is True
            and not state.current_experiment_spec.get("fabrication_route")
            and job and job == str((specimen.get("printer_completion_wait") or {}).get("task_id") or "")
            and action.get("run_id") == state.run_id and action.get("cycle") == state.loop_count
            and identity and action.get("specimen_id") == camera.get("specimen_id") == specimen.get("specimen_id") == identity
            and camera.get("camera_key") and camera["camera_key"] == binding.get("camera_key")
            and binding.get("station") and camera.get("capture_path") and camera.get("status") == "confirmed"):
        return False
    from device_bridges.bambu_bridge import PrinterDeviceBridgeManager
    from device_bridges.printer_fleet.dispatch import reconcile
    from utils.config_loader import load_all_configs
    manager = PrinterDeviceBridgeManager.from_devices_config(
        load_all_configs(paths.runtime_root / "configs", paths=paths),
        repo_root=paths.repository_root, paths=paths)
    return reconcile(manager, binding, dict(printer_profile_id=binding["printer_profile_id"],
                                           task_id=job, cleared=True))["station_released"]


def _verified_transfer(state, data, execution):
    """Project a finished transfer without representing it as ActiveCam ejection."""
    from agents.manipulation.saved_task import placement_context
    action = state.run_metadata.get("manipulation_result") or {}
    completion = (data.get("observation") or {}).get("vision_manipulation_completion") or {}
    return bool(
        data.get("transition_decision") == "vision_equipment_handoff"
        and completion.get("schema") == "vision_manipulation_completion.v1"
        and not completion.get("virtualized") and state.mode == Mode.LIVE
        and all(completion.get(k) == execution[k] for k in ("run_id", "loop_id", "specimen_id"))
        and completion.get("detected") is True and completion.get("ready_to_stop_rollout") is True
        and completion.get("rollout_stopped") is True and completion.get("evidence_path")
        and action.get("handoff_status") == "ready_for_equipment"
        and action.get("completion_status") == "verified_complete"
        and placement_context(state, completion.get("session_id"))
        and current_printer_execution_verified(state, state.run_metadata.get("specimen_result") or {})
    )


def sync_specimen_execution_status(
    state: OrchestratorState, stage: Stage, data: dict[str, Any] | None = None, *, failed: bool = False,
) -> None:
    data = data or {}
    metadata = state.run_metadata
    if stage == Stage.SPECIMEN and not failed:
        # Only a new SPC result starts an execution. Never reuse old Vision flags.
        specimen = data.get("specimen_result") or {}
        report = specimen.get("fabrication_report") or {}
        outcome = report.get("fabrication_outcome") or {}
        if (outcome.get("requires_after_print_confirmation") is not True
                or outcome.get("status") == "preflight_complete"):
            metadata.pop("specimen_execution", None)
            return
        metadata["specimen_execution"] = {
            "run_id": state.run_id, "loop_id": state.loop_count,
            "specimen_id": specimen.get("specimen_id") or state.current_experiment_spec.get("specimen_id", ""),
            "state": "running", "success": None,
        }
    elif stage not in {Stage.SPECIMEN, Stage.VISION}:
        return

    execution = metadata.get("specimen_execution")
    if not isinstance(execution, dict) or (
        execution.get("run_id") != state.run_id or execution.get("loop_id") != state.loop_count
        or execution.get("specimen_id") != state.current_experiment_spec.get("specimen_id")
    ):
        return
    embedded = bool(state.current_experiment_spec.get("fabrication_route"))
    if failed:
        execution.update(state="error", success=False)
    elif stage == Stage.VISION and embedded:
        if execution.get("state") != "running" or not _verified_transfer(state, data, execution):
            return
        execution.update(state="done", success=True)
    elif stage == Stage.VISION:
        # Later UTM observation owns placement verification, not fabrication.
        if retains_part_on_bed(metadata.get("specimen_result") or {}):
            return
        if data.get("transition_decision") in {"vision_utm_monitoring", "vision_equipment_handoff"}:
            return
        signal = data.get("vision_signal") or {}
        matching = (
            signal.get("run_id") == execution["run_id"]
            and signal.get("specimen_id") == execution["specimen_id"]
            and signal.get("loop_id") in (execution["loop_id"], f"loop-{execution['loop_id']}")
        )
        if not matching or execution.get("state") == "error":
            return
        observation = data.get("observation") or {}
        confirmation = observation.get("spc_autoejection_confirmation")
        active_check = observation.get("active_cam_ejection_check")
        if not isinstance(confirmation, dict) and not isinstance(active_check, dict):
            return
        # If both forms are present, neither may contradict confirmation.
        checks = []
        if isinstance(confirmation, dict):
            checks.append(confirmation.get("confirmed") is True and confirmation.get("status") == "confirmed")
        if isinstance(active_check, dict):
            checks.append(active_check.get("spc_autoejection_confirmed") is True and active_check.get("status") == "confirmed")
        specimen = metadata.get("specimen_result") or {}
        verified = all(checks) and current_printer_execution_verified(state, specimen)
        if specimen.get("device_assignment"):
            verified = verified and specimen.get("autoejection_completion_verified") is True
        execution.update(state="done" if verified else "running", success=True if verified else None)

    status = state.agent_status.setdefault("specimen_agent", AgentRuntimeStatus(mode=state.mode.value))
    status.state, status.success = execution["state"], execution["success"]
    status.last_result = {
        "done": "Specimen transfer verified at UTM" if embedded else "Specimen ejection verified by ActiveCam",
        "error": "Specimen execution failed or was blocked",
    }.get(execution["state"], "Printer execution / transfer pending" if embedded
          else "Printer execution / ActiveCam verification pending")
