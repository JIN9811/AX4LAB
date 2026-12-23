"""Vision retries and operator teleoperation handoffs."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from copy import deepcopy
from orchestrator.state import AgentRuntimeStatus, Stage
from utils.vision_operator_intervention import (
    INTERVENTION_SCHEMA,
    VALID_CHECKPOINTS,
    mark_intervention_retrying,
)
from utils.operator_teleop_handoff import OperatorTeleopHandoffError


class OperatorInterventions:
    @staticmethod
    def _vision_retry_response(
        record: dict[str, Any],
        *,
        ok: bool = True,
        idempotent: bool = False,
        message: str = "",
    ) -> dict[str, Any]:
        """Return a bounded run-scoped Vision retry response for Live GUI."""
        return {
            "ok": bool(ok),
            "run_id": str(record.get("run_id") or ""),
            "checkpoint": str(record.get("checkpoint") or ""),
            "status": "retrying" if idempotent else str(record.get("status") or "unknown"),
            "reason": str(record.get("reason") or ""),
            "capture_path": str(record.get("capture_path") or ""),
            "capture_url": str(record.get("capture_url") or ""),
            "camera_key": str(record.get("camera_key") or ""),
            "retry_deadline_at": str(record.get("retry_deadline_at") or ""),
            "retry_count": int(record.get("retry_count") or 0),
            "rollout_stopped": bool(record.get("rollout_stopped")),
            "rollout_restarted": False,
            "idempotent": bool(idempotent),
            "message": message,
        }

    async def retry_vision_specimen_placement(
        self,
        *,
        run_id: str,
        checkpoint: str,
        placement_id: str = "",
        specimen_placed: bool = False,
        hands_clear: bool = False,
    ) -> dict[str, Any]:
        """Re-run only the existing Vision checkpoint for an operator placement retry."""
        if run_id != self._state.run_id:
            raise LookupError(f"Unknown active run_id={run_id}")
        if checkpoint == "existing_specimen":
            if not placement_id or specimen_placed is not True or hands_clear is not True:
                raise ValueError("Confirm placement and hands clear for this printer job.")
            return await self._confirm_existing_specimen(placement_id)
        if checkpoint not in VALID_CHECKPOINTS:
            raise ValueError(f"Unsupported vision intervention checkpoint={checkpoint!r}")

        record = self._state.run_metadata.get("vision_operator_intervention")
        if not isinstance(record, dict) or record.get("schema") != INTERVENTION_SCHEMA:
            raise ValueError("No active vision specimen-placement intervention is available")
        if record.get("checkpoint") != checkpoint:
            raise ValueError(
                "Vision intervention checkpoint mismatch: "
                f"expected={record.get('checkpoint')!r} received={checkpoint!r}"
            )
        if record.get("status") == "resolved":
            return self._vision_retry_response(record, idempotent=True, message="Vision checkpoint is already resolved.")
        if checkpoint == "utm_post_place" and record.get("status") == "retrying":
            return self._vision_retry_response(record, idempotent=True, message="UTM automatic recovery is still active.")
        if checkpoint == "utm_post_place" and not bool(record.get("rollout_stopped")):
            raise ValueError("UTM operator retry requires controlled rollout stop and camera-port return evidence")

        lock = self._vision_specimen_retry_locks.setdefault(run_id, asyncio.Lock())
        if lock.locked():
            return self._vision_retry_response(record, idempotent=True, message="Vision retry is already running.")

        async with lock:
            retry_record = mark_intervention_retrying(
                self._state.run_metadata,
                checkpoint=checkpoint,
                now=datetime.now(timezone.utc),
            )
            self._state.stage = Stage.VISION
            self._state.is_paused = True
            status = self._state.agent_status.setdefault(
                "vision_agent",
                AgentRuntimeStatus(mode=self._state.mode.value),
            )
            status.state = "running"
            status.success = None
            status.last_result = "operator_specimen_placement_retry"
            status.run_id = self._state.run_id
            status.loop_id = self._state.loop_count
            await self.emit_runtime_event(
                event_type="vision_specimen_retry_started",
                message="Vision specimen placement retry started.",
                payload={
                    "agent": "vision_agent",
                    "node_id": Stage.VISION.value,
                    "status": "running",
                    "checkpoint": checkpoint,
                    "vision_operator_intervention": retry_record,
                },
                run_id=run_id,
            )

            vision_agent = self._deps.agent_registry.get("vision_agent")
            result = await vision_agent.run(self._state, self._deps.agent_context)
            data = result.data if isinstance(result.data, dict) else {}
            self._merge_planning_agent_data(Stage.VISION, data)
            updated = self._state.run_metadata.get("vision_operator_intervention")
            if not isinstance(updated, dict) or updated.get("schema") != INTERVENTION_SCHEMA:
                status.state = "error"
                status.success = False
                status.last_result = "missing_vision_operator_intervention"
                raise RuntimeError("Vision retry did not return vision_operator_intervention.v1")

            resolved = updated.get("status") == "resolved"
            if resolved:
                requested_stage = str(data.get("requested_next_stage") or Stage.MANIPULATION.value)
                self._state.stage = Stage(requested_stage)
                self._state.is_paused = False
                status.state = "done"
                status.success = True
                status.last_result = result.summary
                self._vision_intervention_resume_event.set()
                event_type = "vision_specimen_retry_resolved"
                level = "INFO"
            elif updated.get("status") == "waiting_for_specimen":
                self._state.stage = Stage.VISION
                self._state.is_paused = True
                status.state = "waiting"
                status.success = None
                status.last_result = "specimen_not_detected"
                event_type = "operator_input_required"
                level = "WARNING"
            else:
                self._state.stage = Stage.VISION
                status.state = "waiting"
                status.success = None
                event_type = "vision_recovery_waiting"
                level = "WARNING"

            await self.emit_runtime_event(
                event_type=event_type,
                message=(
                    "Vision specimen placement checkpoint resolved."
                    if resolved
                    else "Place the specimen into the working area."
                ),
                payload={
                    "agent": "vision_agent",
                    "node_id": Stage.VISION.value,
                    "status": updated.get("status"),
                    "checkpoint": checkpoint,
                    "vision_operator_intervention": updated,
                    "pending_operator_input": not resolved,
                    "requires_response": not resolved,
                },
                level=level,
                run_id=run_id,
            )
            return self._vision_retry_response(
                updated,
                ok=bool(result.success),
                message=result.summary,
            )

    async def _confirm_existing_specimen(self, placement_id: str) -> dict[str, Any]:
        """Wake the same Vision node. This is neither a detection nor robot authorization."""
        from agents.vision.pickup import placement_matches
        from app.resume_routing import _guardian_resume_hold
        state = self._state
        record = state.run_metadata.get("vision_operator_intervention") or {}

        def require_current():
            task = getattr(self, "_run_task", None)
            # A synchronous Live chat handoff owns _run_starting for its full lifetime.
            active = (getattr(self, "_run_starting", False) or self._planning_handoff_active()
                      or (task and not task.done()))
            if (state is not self._state or not state.is_paused or state.stage != Stage.VISION
                    or not active
                    or self._test_scenario.is_submitting() or self._test_scenario.active
                    or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested
                    or self._active_safety_sources() or state.run_metadata.get("vision_operator_intervention") is not record
                    or record.get("placement_id") != placement_id
                    or not placement_matches(state, record, status="waiting_for_specimen")):
                raise ValueError("No matching active manual placement wait.")
            if hold := _guardian_resume_hold(self):
                raise ValueError(hold)

        require_current()
        status = await self._read_specimen_printer_completion_status()
        if rejection := await self._plc_service_start_rejection():
            raise ValueError(rejection.get("message") or "PLC safety review required.")
        require_current()
        if not self._existing_specimen_terminal(state.run_metadata["specimen_result"], status):
            raise ValueError("The assigned printer no longer confirms the completed empty-bed job.")
        # Reuse only the service scope of the original Run. This confirmation
        # cannot issue a task or grant permission to start a controller.
        if getattr(self, "_rs_service_review", None):
            from app.rs_startup import resume_services
            def current():
                require_current()
                return True
            try:
                await resume_services(self, current=current)
            except RuntimeError as exc:
                raise ValueError(str(exc)) from exc
            status = await self._read_specimen_printer_completion_status()
        # No await between revalidating the same challenge and consuming it.
        require_current()
        if not self._existing_specimen_terminal(state.run_metadata["specimen_result"], status):
            raise ValueError("The assigned printer no longer confirms the completed empty-bed job.")
        record.update(status="resolved", hands_clear=True, specimen_placed=True,
                      resolved_at=datetime.now(timezone.utc).isoformat())
        state.is_paused = False
        self._vision_intervention_resume_event.set()
        await self.emit_runtime_event(
            event_type="vision_specimen_retry_resolved", run_id=state.run_id,
            message="Operator confirmed placement and hands clear. Resuming Vision checks.",
            payload={"agent": "vision_agent", "node_id": Stage.VISION.value,
                     "vision_operator_intervention": dict(record), "operator_action": True})
        return self._vision_retry_response(record, message="Resuming Vision checks.")

    async def _wait_for_vision_intervention_resume(self) -> bool:
        """Keep the current Live tail alive during Vision placement or Guardian review."""
        record = self._state.run_metadata.get("vision_operator_intervention")
        vision_wait = self._state.stage == Stage.VISION and (
            isinstance(record, dict)
            and record.get("schema") == INTERVENTION_SCHEMA
            and record.get("run_id") in (None, "", self._state.run_id)
            and record.get("status") == "waiting_for_specimen"
        )
        recovery = self._state.run_metadata.get("guardian_recovery_wait")
        guardian_wait = self._state.stage == Stage.GUARDIAN and (
            isinstance(recovery, dict) and recovery.get("status") == "waiting"
            and recovery.get("run_id") == self._state.run_id
            and recovery.get("loop_id") == self._state.loop_count
        )
        if not (vision_wait or guardian_wait):
            return False
        if not self._state.is_paused:
            return True
        if self._vision_intervention_resume_event.is_set():
            self._vision_intervention_resume_event.clear()
        while self._state.is_paused:
            if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
                return False
            try:
                await asyncio.wait_for(self._vision_intervention_resume_event.wait(), timeout=0.25)
            except TimeoutError:
                continue
            self._vision_intervention_resume_event.clear()
        return True

    def teleop_handoff_status(self, *, run_id: str, handoff_token: str) -> dict[str, Any]:
        """Return one bounded operator-teleop handoff for the Manipulation Bridge popup."""
        return self._operator_teleop_handoffs.status(run_id, handoff_token)

    def confirm_teleop_handoff(
        self,
        *,
        run_id: str,
        handoff_token: str,
        teleop_session_id: str,
        teleop_evidence: dict[str, Any],
        confirmed_by: str,
    ) -> dict[str, Any]:
        """Record explicit operator completion after LeRobot proves the session stopped."""
        return self._operator_teleop_handoffs.confirm(
            run_id=run_id,
            handoff_token=handoff_token,
            teleop_session_id=teleop_session_id,
            teleop_evidence=teleop_evidence,
            confirmed_by=confirmed_by,
        )

    def bind_teleop_handoff_session(
        self,
        *,
        run_id: str,
        handoff_token: str,
        teleop_session_id: str,
    ) -> dict[str, Any]:
        """Bind a LeRobot session started by the handoff-scoped popup."""
        return self._operator_teleop_handoffs.bind_session(
            run_id=run_id,
            handoff_token=handoff_token,
            teleop_session_id=teleop_session_id,
        )

    def _cancel_operator_teleop_handoffs(self, *, reason: str) -> list[dict[str, Any]]:
        run_id = str(self._state.run_id or "")
        cancelled = self._operator_teleop_handoffs.cancel_run(run_id, reason=reason) if run_id else []
        for record in cancelled:
            session_id = str(record.get("teleop_session_id") or "")
            if not session_id:
                continue
            try:
                record["teleop_stop"] = self._deps.agent_context.tools.call(
                    "lerobot.teleoperate.stop",
                    {
                        "mode": self._state.mode.value,
                        "runtime_mode": self._state.mode.value,
                        "session_id": session_id,
                        "reason": reason,
                    },
                )
            except Exception as exc:
                record["teleop_stop"] = {
                    "ok": False,
                    "status": "FAILED",
                    "failure_code": "TELEOP_STOP_DURING_CANCEL_FAILED",
                    "message": str(exc),
                }
        return cancelled

    @staticmethod
    def _hybrid_operator_teleop_required(experiment_spec: dict[str, Any]) -> bool:
        policy = experiment_spec.get("execution_policy") if isinstance(experiment_spec.get("execution_policy"), dict) else {}
        return bool(
            policy.get("manipulation") == "preflight_only"
            and policy.get("lab_equipment") == "execute"
        )

    def _external_specimen_materialization_evidence(
        self,
        experiment_spec: dict[str, Any],
    ) -> tuple[bool, dict[str, Any]]:
        profile = experiment_spec.get("test_mode_profile") if isinstance(experiment_spec.get("test_mode_profile"), dict) else {}
        derived = profile.get("derived") if isinstance(profile.get("derived"), dict) else {}
        required = bool(derived.get("external_specimen_materialization_required"))
        if not required:
            return False, {"status": "not_required", "fresh": True}
        observation = (
            self._state.run_metadata.get("latest_vision_observation")
            if isinstance(self._state.run_metadata.get("latest_vision_observation"), dict)
            else {}
        )
        active_check = (
            observation.get("active_cam_ejection_check")
            if isinstance(observation.get("active_cam_ejection_check"), dict)
            else {}
        )
        readiness = (
            observation.get("transfer_readiness")
            if isinstance(observation.get("transfer_readiness"), dict)
            else {}
        )
        confirmed = bool(
            active_check.get("status") == "confirmed"
            and active_check.get("spc_autoejection_confirmed") is True
        ) or bool(readiness.get("ready") is True and readiness.get("status") != "preflight_only")
        evidence = {
            "status": "confirmed" if confirmed else "not_checked",
            "fresh": confirmed and not bool(active_check.get("stale") or readiness.get("stale")),
            "specimen_id": experiment_spec.get("specimen_id"),
            "active_cam_ejection_check": dict(active_check),
            "transfer_readiness": dict(readiness),
        }
        return required, evidence

    def _bind_operator_teleop_completion_for_utm_vision(self, handoff: dict[str, Any]) -> None:
        """Project a confirmed operator transfer into the existing post-place Vision contract."""
        session_id = str(handoff.get("teleop_session_id") or "")
        common = {
            "run_id": handoff.get("run_id"),
            "specimen_id": handoff.get("specimen_id"),
            "candidate_id": handoff.get("candidate_id"),
            "handoff_status": "needs_post_place_vision",
            "completion_status": "reported_complete",
            "session_id": session_id,
            "handoff_strategy": "operator_teleop",
            "tool": "lerobot.teleoperate.stop",
            "workflow": "teleoperate",
            "teleop_stop_verified": True,
            "robot_port_released": bool(handoff.get("robot_port_released")),
            "camera_returned_to_vision": bool(handoff.get("camera_returned_to_vision")),
            "post_place_interlock": {
                "schema": "post_place_interlock.v1",
                "session_id": session_id,
                "ungrasping_seen": True,
                "home_after_ungrasping": True,
                "ready_for_utm_snapshot": True,
                "source": "operator_teleop_confirmation",
            },
        }
        manipulation = self._state.run_metadata.get("manipulation_result")
        manipulation = dict(manipulation) if isinstance(manipulation, dict) else {}
        # The no-actuation preflight may describe a *would-run* rollout. Keep
        # that provenance, but do not attribute its autonomous telemetry to the
        # operator's independently stopped and resource-released session.
        previous_execution = {key: manipulation[key] for key in (
            "tool", "workflow", "execution_evidence", "runtime", "runtime_phase", "action_count") if key in manipulation}
        manipulation["pre_teleop_execution_provenance"] = deepcopy(previous_execution)
        for key in ("execution_evidence", "runtime", "runtime_phase", "action_count"):
            manipulation.pop(key, None)
        manipulation.update(common)
        self._state.run_metadata["manipulation_result"] = manipulation
        robot_task = self._state.run_metadata.get("robot_task_result")
        robot_task = dict(robot_task) if isinstance(robot_task, dict) else {}
        robot_task.update(common)
        robot_task["rollout_session_id"] = session_id
        self._state.run_metadata["robot_task_result"] = robot_task

    async def _wait_for_operator_teleop_handoff(
        self,
        experiment_spec: dict[str, Any],
        *,
        cycle_index: int,
        total_cycles: int,
    ) -> dict[str, Any]:
        required, materialization = self._external_specimen_materialization_evidence(experiment_spec)
        try:
            pending = self._operator_teleop_handoffs.create(
                run_id=str(self._state.run_id or ""),
                cycle_index=cycle_index,
                specimen_id=str(experiment_spec.get("specimen_id") or ""),
                candidate_id=str(experiment_spec.get("candidate_id") or ""),
                materialization_evidence=materialization,
                require_materialization=required,
            )
        except OperatorTeleopHandoffError as exc:
            blocked = {
                "schema": "operator_teleop_handoff.v1",
                "status": "blocked",
                "failure_code": str(exc),
                "run_id": self._state.run_id,
                "cycle_index": cycle_index,
                "specimen_id": experiment_spec.get("specimen_id"),
                "candidate_id": experiment_spec.get("candidate_id"),
                "materialization_evidence": materialization,
            }
            self._state.run_metadata["pending_operator_teleop_handoff"] = blocked
            return blocked
        self._state.run_metadata["pending_operator_teleop_handoff"] = pending
        self._state.is_paused = True
        await self._append_planning_message(
            {
                "role": "system",
                "content": (
                    "SYSTEM_EVENT: OPERATOR_TELEOP_HANDOFF_REQUIRED\n"
                    f"cycle={cycle_index}/{total_cycles}\n"
                    f"specimen_id={pending['specimen_id']}\n"
                    f"popup_url={pending['popup_url']}"
                ),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "ok": True,
                "pending_operator_input": True,
                "requires_response": True,
                "operator_teleop_handoff": pending,
                "cycle_index": cycle_index,
                "total_cycles": total_cycles,
            },
            event_type="pending_operator_teleop_handoff",
            level="WARNING",
            message="Manipulation preflight is waiting for operator teleop transfer.",
        )
        event = self._operator_teleop_handoffs.event(str(self._state.run_id or ""), pending["handoff_token"])
        while True:
            if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
                self._cancel_operator_teleop_handoffs(reason="run_control_stop")
                break
            try:
                await asyncio.wait_for(event.wait(), timeout=0.25)
                break
            except TimeoutError:
                continue
        current = self._operator_teleop_handoffs.status(
            str(self._state.run_id or ""), pending["handoff_token"]
        )
        self._state.is_paused = False
        self._state.run_metadata["pending_operator_teleop_handoff"] = current
        if current.get("status") == "operator_confirmed":
            self._bind_operator_teleop_completion_for_utm_vision(current)
        return current

    @staticmethod
    def _utm_vision_verification_from_observation(
        observation: dict[str, Any],
        *,
        specimen_id: str,
    ) -> dict[str, Any]:
        completion = (
            observation.get("vision_manipulation_completion")
            if isinstance(observation.get("vision_manipulation_completion"), dict)
            else {}
        )
        timestamp = str(completion.get("timestamp") or "")
        fresh = False
        if timestamp:
            try:
                observed_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                fresh = 0 <= (datetime.now(timezone.utc) - observed_at).total_seconds() <= 120
            except ValueError:
                fresh = False
        evidence_path = str(completion.get("evidence_path") or "")
        evidence_exists = bool(
            evidence_path
            and (
                "://" in evidence_path
                or Path(evidence_path).expanduser().is_file()
            )
        )
        identity_matches = str(completion.get("specimen_id") or "") == str(specimen_id or "")
        detected = completion.get("detected") is True
        return {
            **dict(completion),
            "fresh": fresh,
            "evidence_exists": evidence_exists,
            "identity_matches": identity_matches,
            "detected": detected,
            "status": "confirmed" if fresh and evidence_exists and identity_matches and detected else "blocked",
        }
