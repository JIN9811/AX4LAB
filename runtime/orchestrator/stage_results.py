"""Merge stage results and preserve intervention state."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from orchestrator.state import AgentRuntimeStatus, Stage
from utils.active_cam_artifact import apply_active_cam_artifact_update
from utils.utm_completion_artifact import apply_utm_completion_artifact_update
from utils.manipulation_execution import sync_manipulation_execution_status
from utils.specimen_execution import sync_specimen_execution_status, confirm_printer_pickup, retains_part_on_bed, merge_printer_evidence
from orchestrator.runtime_payload import compact_runtime_payload


class StageResults:
    @staticmethod
    def _agent_now_iso(agent: Any) -> str:
        """Return agent timestamp with a safe fallback for adapter/test agents."""
        now_iso = getattr(agent, "now_iso", None)
        if callable(now_iso):
            try:
                return str(now_iso())
            except Exception:
                pass
        return datetime.now(timezone.utc).isoformat()

    def _ensure_agent_status(self, name: str) -> AgentRuntimeStatus:
        if name not in self._state.agent_status:
            self._state.agent_status[name] = AgentRuntimeStatus(mode=self._state.mode.value)
        return self._state.agent_status[name]

    def _merge_agent_data(self, stage: Stage, data: dict[str, Any]) -> None:
        if stage == Stage.DESIGN:
            from agents.design.execution import BoundDesignHandoff
            if isinstance(data, BoundDesignHandoff):
                data.verify(self._state)  # No await before committing this spec and its handoff evidence.
        compact_data = compact_runtime_payload(data) if isinstance(data, dict) else data
        if isinstance(data, dict):
            self._state.run_metadata[f"{stage.value}_agent_payload"] = compact_data
            if isinstance(data.get("design_report"), dict):
                self._state.run_metadata["design_report"] = compact_runtime_payload(data["design_report"])
            if isinstance(data.get("design_agent_report"), dict):
                self._state.run_metadata["latest_design_agent_report"] = compact_runtime_payload(data["design_agent_report"])
            if isinstance(data.get("design_candidate"), dict):
                self._state.run_metadata["design_candidate"] = compact_runtime_payload(data["design_candidate"])
            if isinstance(data.get("handoff_packet"), dict):
                self._state.run_metadata[f"{stage.value}_handoff_packet"] = compact_runtime_payload(data["handoff_packet"])
                packets = self._state.run_metadata.get("handoff_packets")
                if not isinstance(packets, list):
                    packets = []
                packets.append({"stage": stage.value, "packet": compact_runtime_payload(data["handoff_packet"])})
                self._state.run_metadata["handoff_packets"] = packets[-20:]
            if isinstance(data.get("decisions"), list):
                self._state.run_metadata[f"{stage.value}_decision_register"] = compact_runtime_payload(data["decisions"])
            if isinstance(data.get("metrics"), dict):
                self._state.run_metadata[f"{stage.value}_metrics"] = compact_runtime_payload(data["metrics"])
            if isinstance(data.get("mission_contract"), dict):
                self._state.run_metadata["mission_contract"] = compact_runtime_payload(data["mission_contract"])
                self._state.run_metadata["latest_mission_contract"] = compact_runtime_payload(data["mission_contract"])
            if isinstance(data.get("orchestration_plan"), dict):
                plans = self._state.run_metadata.get("orchestration_plans")
                if not isinstance(plans, list):
                    plans = []
                plans.append(compact_runtime_payload(data["orchestration_plan"]))
                self._state.run_metadata["orchestration_plans"] = plans[-20:]
                self._state.run_metadata["latest_orchestration_plan"] = compact_runtime_payload(data["orchestration_plan"])
            if isinstance(data.get("orchestrator_control_plane"), dict):
                self._state.run_metadata["latest_orchestrator_control_plane"] = compact_runtime_payload(data["orchestrator_control_plane"])
            if isinstance(data.get("fabrication_report"), dict):
                self._state.run_metadata["fabrication_report"] = compact_runtime_payload(data["fabrication_report"])
                self._state.run_metadata[f"{stage.value}_fabrication_report"] = compact_runtime_payload(data["fabrication_report"])
            if isinstance(data.get("specimen_agent_report"), dict):
                self._state.run_metadata["latest_specimen_agent_report"] = compact_runtime_payload(data["specimen_agent_report"])
            if isinstance(data.get("specimen_fabricated"), dict):
                self._state.run_metadata["specimen_fabricated"] = compact_runtime_payload(data["specimen_fabricated"])
            if isinstance(data.get("printer_preflight"), dict):
                self._state.run_metadata["printer_preflight"] = compact_runtime_payload(data["printer_preflight"])
            if isinstance(data.get("vision_report"), dict):
                self._state.run_metadata["vision_report"] = compact_runtime_payload(data["vision_report"])
                self._state.run_metadata[f"{stage.value}_vision_report"] = compact_runtime_payload(data["vision_report"])
            if isinstance(data.get("vision_preflight"), dict):
                self._state.run_metadata["vision_preflight"] = compact_runtime_payload(data["vision_preflight"])
            if isinstance(data.get("vision_agent_report"), dict):
                self._state.run_metadata["latest_vision_agent_report"] = compact_runtime_payload(data["vision_agent_report"])
            if isinstance(data.get("vision_signal"), dict):
                self._state.run_metadata["vision_signal"] = compact_runtime_payload(data["vision_signal"])
            if isinstance(data.get("vision_operator_intervention"), dict):
                self._state.run_metadata["vision_operator_intervention"] = compact_runtime_payload(
                    data["vision_operator_intervention"]
                )
            if isinstance(data.get("active_cam_artifact_update"), dict):
                apply_active_cam_artifact_update(
                    self._state.run_metadata,
                    compact_runtime_payload(data["active_cam_artifact_update"]),
                )
            if isinstance(data.get("utm_completion_artifact_update"), dict):
                apply_utm_completion_artifact_update(
                    self._state.run_metadata,
                    compact_runtime_payload(data["utm_completion_artifact_update"]),
                )
            if isinstance(data.get("manipulation_report"), dict):
                self._state.run_metadata["manipulation_report"] = compact_runtime_payload(data["manipulation_report"])
                self._state.run_metadata[f"{stage.value}_manipulation_report"] = compact_runtime_payload(data["manipulation_report"])
            if isinstance(data.get("manipulation_agent_report"), dict):
                self._state.run_metadata["latest_manipulation_agent_report"] = compact_runtime_payload(data["manipulation_agent_report"])
            if isinstance(data.get("manipulation_preflight"), dict):
                self._state.run_metadata["manipulation_preflight"] = compact_runtime_payload(data["manipulation_preflight"])
            if isinstance(data.get("robot_task_result"), dict):
                self._state.run_metadata["robot_task_result"] = compact_runtime_payload(data["robot_task_result"])
                self._state.run_metadata[f"{stage.value}_robot_task_result"] = compact_runtime_payload(data["robot_task_result"])

        if "experiment_spec" in data:
            self._state.current_experiment_spec = compact_runtime_payload(data["experiment_spec"])
        if "experiment_objective" in data:
            self._state.current_experiment_objective = compact_runtime_payload(data["experiment_objective"])
        if "experiment_evaluation" in data and isinstance(data["experiment_evaluation"], dict):
            self._state.experiment_evaluations.append(compact_runtime_payload(data["experiment_evaluation"]))
        specimen_result = data.get("specimen_result") if isinstance(data.get("specimen_result"), dict) else {}
        if specimen_result:
            if stage != Stage.SPECIMEN:
                specimen_result = merge_printer_evidence(
                    existing=self._state.run_metadata.get("specimen_result"), incoming=specimen_result)
            self._state.run_metadata["specimen_result"] = compact_runtime_payload(specimen_result)
        if isinstance(specimen_result.get("experiment_evaluation"), dict):
            self._state.experiment_evaluations.append(compact_runtime_payload(specimen_result["experiment_evaluation"]))
        if "observation" in data:
            if "utm_clear_execution" in data:
                self._state.latest_observations.update(compact_runtime_payload(data["observation"]))
            else:
                self._state.latest_observations = compact_runtime_payload(data["observation"])
            if isinstance(data["observation"], dict):
                self._state.run_metadata["latest_vision_observation"] = compact_runtime_payload(data["observation"])
                self._merge_vision_completion_into_specimen_result(data["observation"], data)
        if "analysis" in data:
            analysis_payload = compact_runtime_payload(data["analysis"])
            if isinstance(analysis_payload, dict):
                self._state.latest_analysis.update(analysis_payload)
        if "manipulation" in data:
            self._state.run_metadata["manipulation_result"] = compact_runtime_payload(data["manipulation"])
            self._state.latest_analysis["last_grasp_score"] = float(data["manipulation"].get("grasp_score", 0.0))
        if isinstance(data.get("equipment_preflight"), dict):
            self._state.run_metadata["equipment_preflight"] = compact_runtime_payload(data["equipment_preflight"])
        if "equipment_result" in data:
            equipment_result = data["equipment_result"] if isinstance(data["equipment_result"], dict) else {}
            self._state.run_metadata["equipment_result"] = compact_runtime_payload(equipment_result)
            if isinstance(data.get("equipment_report"), dict):
                self._state.run_metadata["equipment_report"] = compact_runtime_payload(data["equipment_report"])
            if isinstance(data.get("utm_data_ready"), dict):
                self._state.run_metadata["utm_data_ready"] = compact_runtime_payload(data["utm_data_ready"])
            if "equipment_handoff" in data:
                self._state.run_metadata["equipment_handoff"] = compact_runtime_payload(data["equipment_handoff"])
            self._state.latest_analysis["equipment_ok"] = bool(equipment_result.get("ok", False))
            self._state.latest_analysis["equipment_status"] = str(equipment_result.get("status") or "")
            self._state.latest_analysis["equipment_program_id"] = str(equipment_result.get("program_id") or "")
            result_file = equipment_result.get("result_file") or equipment_result.get("utm_csv_path")
            if result_file:
                self._state.latest_analysis["equipment_result_file"] = str(result_file)
            failure_code = equipment_result.get("failure_code")
            if failure_code:
                self._state.latest_analysis["equipment_failure_code"] = str(failure_code)
        hardware_alerts_raw = data.get("hardware_alerts") if isinstance(data.get("hardware_alerts"), list) else []
        hardware_alert_single = data.get("hardware_alert") if isinstance(data.get("hardware_alert"), dict) else None
        hardware_alerts = [dict(item) for item in hardware_alerts_raw if isinstance(item, dict)]
        if hardware_alert_single:
            hardware_alerts.append(dict(hardware_alert_single))
        incident_records_raw = data.get("incident_records") if isinstance(data.get("incident_records"), list) else []
        incident_records = [dict(item) for item in incident_records_raw if isinstance(item, dict)]
        if hardware_alerts:
            stored_alerts = self._state.run_metadata.setdefault("hardware_alerts", [])
            if not isinstance(stored_alerts, list):
                stored_alerts = []
                self._state.run_metadata["hardware_alerts"] = stored_alerts
            seen_alert_ids = {str(item.get("alert_id")) for item in stored_alerts if isinstance(item, dict)}
            for alert in hardware_alerts:
                alert_id = str(alert.get("alert_id") or "")
                if alert_id and alert_id in seen_alert_ids:
                    incident = alert.get("incident_record")
                    if isinstance(incident, dict):
                        incident_records.append(dict(incident))
                    continue
                from utils.hardware_alert_lifecycle import record_alert, is_active
                alert = record_alert(self._state, alert)
                guardian_decision = alert.get("guardian_decision")
                if isinstance(guardian_decision, dict):
                    self._state.run_metadata["latest_guardian_decision"] = guardian_decision
                incident = alert.get("incident_record")
                if isinstance(incident, dict):
                    incident_records.append(dict(incident))
                device_class = str(alert.get("device_class") or "hardware")
                failure = str(alert.get("failure_code") or alert.get("status") or "alert")
                severity = str(alert.get("severity") or "warning")
                if is_active(alert):
                    self._state.device_health[device_class] = f"{severity}:{failure}"
        if incident_records:
            self._record_incident_records(incident_records)
        if "knowledge" in data:
            self._state.run_metadata["knowledge"] = compact_runtime_payload(data["knowledge"])
        if "bo_result" in data:
            self._state.run_metadata["bo_agent"] = compact_runtime_payload(data["bo_result"])
            lhs = data["bo_result"].get("lhs_visualization") if isinstance(data["bo_result"], dict) else None
            if isinstance(lhs, dict) and lhs.get("run_id") == self._state.run_id:
                self._state.run_metadata["lhs_visualization"] = compact_runtime_payload(lhs)
            visualization = self._bo_visualization_from_result(data)
            if visualization:
                compact_visualization = compact_runtime_payload(visualization)
                self._state.run_metadata["bo_visualization"] = compact_visualization
                steps = self._state.run_metadata.get("bo_visualization_steps")
                if not isinstance(steps, list):
                    steps = []
                step_summary = {
                    "run_id": str(visualization.get("run_id") or self._state.run_id),
                    "step": int(visualization.get("step") or 0),
                    "selected_parameter": str((visualization.get("view") or {}).get("selected_parameter") or ""),
                    "generated_at": str(visualization.get("generated_at") or ""),
                }
                if not steps or steps[-1] != step_summary:
                    steps.append(step_summary)
                self._state.run_metadata["bo_visualization_steps"] = steps[-80:]
        if "experiment_spec_update" in data and isinstance(data["experiment_spec_update"], dict):
            self._state.run_metadata["bo_recommended_constraints"] = dict(data["experiment_spec_update"])
        if "guardian" in data:
            self._state.run_metadata["guardian"] = compact_runtime_payload(data["guardian"])
        self._state.run_metadata["last_stage_payload"] = {"stage": stage.value, "data": compact_data}
        sync_manipulation_execution_status(self._state, stage)
        sync_specimen_execution_status(self._state, stage, data)
        from utils.utm_clear_cycle import merge_utm_clear_cycle
        merge_utm_clear_cycle(self._state, stage, data)

    async def _pause_for_guardian_recovery(
        self, *, stage: Stage, status: AgentRuntimeStatus, result_data: dict[str, Any],
        blocked_reason: str = "",
    ) -> bool:
        """A recovery recommendation is not completion of the current experiment."""
        if stage != Stage.GUARDIAN:
            return False
        guardian = result_data.get("guardian")
        guardian = guardian if isinstance(guardian, dict) else {}
        decision = guardian.get("decision")
        if decision not in ("continue", "stop", "error"):
            blocked_reason = blocked_reason or "No valid decision was received from this Guardian attempt."
        from policies.guardian_gate_lifecycle import advisory_retry
        if not blocked_reason and (decision != "continue" or advisory_retry(guardian)
                                   or guardian.get("action") not in {"recover", "retry"}):
            previous = self._state.run_metadata.get("guardian_recovery_wait")
            if isinstance(previous, dict) and previous.get("run_id") == self._state.run_id and previous.get("loop_id") == self._state.loop_count:
                if previous.get("status") == "waiting" and guardian.get("decision") == "continue":
                    from agents.core.guardian.agent import GuardianAgent
                    from orchestrator.approval_binding import fingerprint
                    if (previous.get("route_digest") != fingerprint(self.approval_binding(stage))
                            or GuardianAgent._resolve_graph_gate_pressure(self._state)["status"] == "fail"):
                        self._state.is_paused = True
                        status.state, status.success = "waiting", None
                        return True
                previous["status"] = "resolved" if guardian.get("decision") == "continue" else "stopped"
            return False
        record = {
            "schema": "guardian_recovery_wait.v1", "status": "waiting",
            "run_id": self._state.run_id, "loop_id": self._state.loop_count,
            "specimen_id": self._state.current_experiment_spec.get("specimen_id", ""),
            "action": "review" if blocked_reason else guardian["action"],
            "reason": blocked_reason or guardian.get("reason", "Recovery review required"),
            "graph_gate_pressure": compact_runtime_payload(guardian.get("graph_gate_pressure", {})),
        }
        from orchestrator.approval_binding import fingerprint
        binding = self.approval_binding(stage)
        record["condition_id"] = fingerprint([record["run_id"], self._state.experiment_id,
                                              record["loop_id"], stage.value, record["specimen_id"]])
        record["route_digest"] = fingerprint(binding)
        record["revision"] = fingerprint([binding, record["action"], record["reason"], record["graph_gate_pressure"]])
        previous = self._state.run_metadata.get("guardian_recovery_wait") or {}
        repeated = all(previous.get(key) == record[key] for key in ("status", "condition_id", "revision"))
        self._state.run_metadata["guardian_recovery_wait"] = record
        self._state.stage = Stage.GUARDIAN
        self._state.is_paused = True
        status.state, status.success = "waiting", None
        status.last_result = str(record["reason"])
        if repeated:
            return True
        await self._emit(
            event_type="operator_input_required",
            message="Guardian recovery requires review; retaining the current specimen and cycle. No new fabrication started.",
            payload={"agent": "guardian_agent", "node_id": "guardian", "status": "waiting",
                     "guardian_recovery_wait": record, "pending_operator_input": True, "requires_response": True},
            level="WARNING",
        )
        return True

    async def _pause_for_vision_intervention(
        self,
        *,
        stage: Stage,
        agent_name: str,
        status: AgentRuntimeStatus,
        result_data: dict[str, Any],
    ) -> bool:
        if stage != Stage.VISION:
            return False
        intervention = result_data.get("vision_operator_intervention")
        if not isinstance(intervention, dict):
            return False
        manual = (intervention.get("checkpoint") == "existing_specimen"
                  and intervention.get("reason") == "manual_placement_required")
        if (
            intervention.get("schema") != "vision_operator_intervention.v1"
            or (not manual and intervention.get("reason") != "specimen_not_detected")
            or intervention.get("status") != "waiting_for_specimen"
        ):
            return False
        stored = compact_runtime_payload(intervention)
        self._state.run_metadata["vision_operator_intervention"] = stored
        self._state.stage = Stage.VISION
        self._state.is_paused = True
        status.state = "waiting"
        status.last_result = intervention["reason"]
        status.success = None
        await self._emit(
            event_type="operator_input_required",
            message=("Vision: place the specimen on the lowered printer bed and confirm hands clear."
                     if manual else "Vision is waiting for the specimen to be placed in the working area."),
            payload={
                "agent": agent_name,
                "node_id": stage.value,
                "status": "waiting",
                "checkpoint": intervention.get("checkpoint"),
                "vision_operator_intervention": stored,
                "pending_operator_input": True,
                "requires_response": True,
            },
            level="WARNING",
        )
        return True

    def _merge_vision_completion_into_specimen_result(
        self,
        observation: dict[str, Any],
        data: dict[str, Any] | None = None,
    ) -> None:
        """Attach active-cam Vision verification back to the specimen completion record."""
        if not isinstance(observation, dict):
            return
        # The post-manipulation Vision pass owns only the UTM placement gate.
        # It must not replace the earlier active-camera confirmation that closes
        # the Specimen Making Agent's ejection task.
        decision = str((data or {}).get("transition_decision") or "")
        if decision in {"vision_utm_monitoring", "vision_equipment_handoff"}:
            return
        confirmation = observation.get("spc_autoejection_confirmation")
        active_check = observation.get("active_cam_ejection_check")
        if not isinstance(confirmation, dict) and not isinstance(active_check, dict):
            return
        specimen = self._state.run_metadata.get("specimen_result")
        if not isinstance(specimen, dict) or retains_part_on_bed(specimen):
            return
        updated = dict(specimen)
        confirmed = confirm_printer_pickup(self._state, specimen, observation, getattr(self._ctx, "paths", None))
        if isinstance(confirmation, dict):
            updated["vision_completion_signal"] = compact_runtime_payload(dict(confirmation))
        if isinstance(active_check, dict):
            updated["active_cam_ejection_check"] = compact_runtime_payload(dict(active_check))
        signal = data.get("vision_signal") if isinstance(data, dict) and isinstance(data.get("vision_signal"), dict) else {}
        updated["vision_verification"] = {
            "schema": "specimen_completion_vision_verification.v1",
            "status": "confirmed" if confirmed else "observed",
            "confirmed": confirmed,
            "source_agent": "vision_agent",
            "consumer_agent": "specimen_agent",
            "vision_signal": compact_runtime_payload(dict(signal)) if isinstance(signal, dict) else {},
        }
        updated["autoejection_completion_verified"] = confirmed
        fabrication = dict(updated.get("fabrication_report")) if isinstance(updated.get("fabrication_report"), dict) else {}
        if fabrication:
            outcome = dict(fabrication.get("fabrication_outcome")) if isinstance(fabrication.get("fabrication_outcome"), dict) else {}
            outcome.update({
                "autoejection_status": "complete" if confirmed else "awaiting_vision_confirmation",
                "vision_confirmation_status": "confirmed" if confirmed else "not_confirmed",
            })
            fabrication["fabrication_outcome"] = outcome
            updated["fabrication_report"] = fabrication
            self._state.run_metadata["fabrication_report"] = compact_runtime_payload(fabrication)
            self._state.run_metadata["specimen_fabrication_report"] = compact_runtime_payload(fabrication)
        fabricated = dict(updated.get("specimen_fabricated")) if isinstance(updated.get("specimen_fabricated"), dict) else {}
        if fabricated:
            summary = dict(fabricated.get("fabrication_summary")) if isinstance(fabricated.get("fabrication_summary"), dict) else {}
            summary.update({
                "autoejection_status": "complete" if confirmed else "awaiting_vision_confirmation",
                "vision_confirmation_status": "confirmed" if confirmed else "not_confirmed",
            })
            fabricated["fabrication_summary"] = summary
            updated["specimen_fabricated"] = fabricated
            self._state.run_metadata["specimen_fabricated"] = compact_runtime_payload(fabricated)
        agent_report = dict(updated.get("specimen_agent_report")) if isinstance(updated.get("specimen_agent_report"), dict) else {}
        if agent_report:
            gate = dict(agent_report.get("autoejection_gate")) if isinstance(agent_report.get("autoejection_gate"), dict) else {}
            gate.update({"status": "complete" if confirmed else "waiting", "vision_confirmed": confirmed})
            agent_report["autoejection_gate"] = gate
            updated["specimen_agent_report"] = agent_report
            compact_agent_report = compact_runtime_payload(agent_report)
            self._state.run_metadata["specimen_agent_report"] = compact_agent_report
            self._state.run_metadata["latest_specimen_agent_report"] = compact_agent_report
        self._state.run_metadata["specimen_result"] = compact_runtime_payload(updated)

    def _apply_fault_injection(self) -> None:
        fault_stage = str(self._state.fault_injection.get("stage", ""))
        fault_name = str(self._state.fault_injection.get("fault", "none"))
        if self._state.mode.value == "fault-injection" and fault_name != "none" and fault_stage == self._state.stage.value:
            raise RuntimeError(f"Injected fault at stage={fault_stage}: {fault_name}")
