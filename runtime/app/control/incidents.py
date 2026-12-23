"""Translate device failures into Guardian evidence and incident records."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from orchestrator.state import Stage
from policies.guardian_risk import OWNER_REVIEW_CODES
from utils.ids import make_event_id


class IncidentHandling:
    @staticmethod
    def _first_failure_code(payload: Any) -> str:
        if isinstance(payload, dict):
            value = payload.get("failure_code") or payload.get("error_code") or payload.get("code")
            if value:
                return str(value)
            for item in payload.values():
                found = IncidentHandling._first_failure_code(item)
                if found:
                    return found
        if isinstance(payload, list):
            for item in payload:
                found = IncidentHandling._first_failure_code(item)
                if found:
                    return found
        return ""

    @classmethod
    def _is_transient_printer_communication_issue(cls, payload: Any) -> bool:
        """Treat short printer telemetry gaps as recoverable, not as final hardware faults."""
        failure_code = cls._first_failure_code(payload).upper()
        if failure_code in cls.TRANSIENT_PRINTER_COMMUNICATION_FAILURE_CODES:
            return True
        texts: list[str] = []
        if isinstance(payload, dict):
            for key in ("status", "state", "message", "error", "detail"):
                value = payload.get(key)
                if value not in (None, ""):
                    texts.append(str(value))
        else:
            texts.append(str(payload or ""))
        haystack = " ".join(texts).lower()
        return any(status in haystack for status in cls.TRANSIENT_PRINTER_COMMUNICATION_STATUSES)

    @staticmethod
    def _hardware_alert_component(workspace: str, tool: str, failure_code: str, message: str) -> tuple[str, str, str]:
        code = failure_code.upper()
        text = f"{tool} {message}".lower()
        if workspace == "lerobot" or code.startswith("LEROBOT"):
            if "CAMERA" in code or "camera" in text:
                return "robot", "camera", "Robot camera stream/capture path"
            if "POLICY" in code:
                return "robot", "policy_runtime", "Pi0.5/LeRobot policy checkpoint/runtime"
            if "CALIBRATION" in code:
                return "robot", "calibration", "ROBOTIS leader/follower calibration"
            if "ROLLOUT_ALREADY_ACTIVE" in code:
                return "robot", "rollout_scheduler", "LeRobot rollout concurrency guard"
            if "PORT" in code:
                return "robot", "robot_io_port", "ROBOTIS follower/leader serial port"
            if "PROCESS" in code or "RUNTIME" in code:
                return "robot", "pi05_runtime", "Pi0.5 conda/runtime process"
            return "robot", "lerobot_bridge", "LeRobot bridge"
        if workspace == "printer" or code.startswith("PRINTER") or code.startswith("SLICER") or code.startswith("GCODE") or code.startswith("BAMBU"):
            if code.startswith("BAMBU"):
                if "FTPS" in code or "UPLOAD" in code or "STORAGE" in code:
                    return "printer", "bambu_ftps_storage", "Bambu Lab FTPS storage/upload path"
                if "MQTT" in code:
                    return "printer", "bambu_mqtt", "Bambu Lab MQTT telemetry/control bridge"
                if "AUTOEJECTION" in code:
                    return "printer", "bambu_autoejection", "Bambu Lab autoejection routine gate"
                return "printer", "bambu_bridge", "Bambu Lab device bridge"
            if code.startswith("SLICER"):
                return "printer", "slicer", "Slicer pipeline"
            if code.startswith("GCODE"):
                return "printer", "gcode_safety", "Printer G-code safety gate"
            if "STORAGE" in code or "UPLOAD" in code:
                return "printer", "printer_storage", "printer bridge storage/upload path"
            if "START" in code or "READY" in code or "JOB" in code:
                return "printer", "printer_job", "printer bridge print job state"
            return "printer", "printer_bridge", "Printer bridge"
        if workspace == "equipment" or code.startswith("PYAUTOGUI"):
            if "TOKEN" in code or "URL" in code or "UNREACHABLE" in code:
                return "equipment", "windows_pyautogui_bridge", "Windows PyAutoGUI bridge connection"
            return "equipment", "lab_equipment_program", "Lab equipment macro/program bridge"
        if workspace == "cae" or code.startswith("CAE"):
            return "analysis", "cae_solver", "CAE/FEM solver bridge"
        if code.startswith("UTM"):
            return "equipment", "utm_bridge", "UTM data/acquisition bridge"
        return workspace or "hardware", "device_bridge", "Hardware bridge"

    @staticmethod
    def _hardware_alert_severity(failure_code: str, status: str) -> str:
        code = failure_code.upper()
        clean_status = status.lower()
        if any(token in code for token in ("UNSAFE", "EMERGENCY", "STOP_FAILED", "COLLISION")):
            return "critical"
        if "ALREADY_ACTIVE" in code or clean_status in {"busy", "retryable", "waiting"}:
            return "warning"
        if failure_code or clean_status in {"blocked", "failed", "error", "not_enabled"}:
            return "blocking"
        return "warning"

    @staticmethod
    def _hardware_alert_recovery_hint(device_class: str, component: str, failure_code: str) -> str:
        code = failure_code.upper()
        if code in OWNER_REVIEW_CODES:
            return "Review the recorded decision and device results before retrying the affected stage."
        if component == "robot_io_port":
            return "Reconnect/check ROBOTIS follower/leader USB, rerun port detection, then retry the same stage."
        if component == "camera":
            return "Check camera cable/index/by-id mapping, run camera test, then refresh Vision/Manipulation readiness."
        if component == "policy_runtime":
            return "Select a valid local policy checkpoint or policy repo, then rerun rollout preflight."
        if component == "calibration":
            return "Run LeRobot calibration interactively in terminal, then retry GUI rollout/teleoperation."
        if component == "rollout_scheduler":
            return "Stop the active rollout session before starting another inference request."
        if component == "pi05_runtime":
            return "Inspect the Pi0.5 session log, conda env, CUDA availability, and policy compatibility."
        if device_class == "printer":
            return "Check printer bridge status, connection memory, storage, slicer/G-code gate, then rerun printer preflight."
        if device_class == "equipment":
            return "Check the selected equipment bridge host/token/program list, then rerun the bridge test."
        if device_class == "analysis":
            return "Check solver installation/input mesh/BC settings, then rerun CAE analysis."
        if "REQUIRED" in code:
            return "Fill the required configuration field and rerun preflight."
        return "Inspect the hardware workspace status and rerun the affected device preflight."

    @staticmethod
    def _guardian_reason_code(device_class: str, component: str, failure_code: str, status: str) -> str:
        code = failure_code.upper()
        clean_status = status.lower()
        if code in OWNER_REVIEW_CODES:
            return code
        if "REQUIRED" in code:
            return "MISSING_REQUIRED_INPUT"
        if component == "policy_runtime":
            return "ROBOT_POLICY_UNAPPROVED"
        if component in {"robot_io_port", "camera", "windows_pyautogui_bridge", "printer_storage"}:
            return "HEARTBEAT_LOST" if "UNREACHABLE" in code or "LOST" in code else "DEVICE_UNHEALTHY"
        if component == "rollout_scheduler":
            return "HUMAN_APPROVAL_REQUIRED" if "ALREADY_ACTIVE" in code else "ROBOT_ACTION_OUT_OF_BOUNDS"
        if component == "lab_equipment_program":
            return "UTM_MACRO_MISMATCH"
        if device_class == "printer":
            return "DEVICE_UNHEALTHY"
        if device_class == "analysis":
            return "DATA_QUALITY_LOW"
        if clean_status in {"blocked", "failed", "error", "not_enabled"}:
            return "DEVICE_UNHEALTHY"
        return "CONTRACT_SCHEMA_INVALID"

    @staticmethod
    def _guardian_risk_score(severity: str) -> float:
        if severity == "critical":
            return 0.93
        if severity == "blocking":
            return 0.78
        if severity == "warning":
            return 0.45
        return 0.25

    @staticmethod
    def _guardian_action_for_severity(severity: str) -> str:
        if severity == "critical":
            return "safe_stop"
        if severity == "blocking":
            return "block"
        if severity == "warning":
            return "allow_with_warning"
        return "allow"

    @staticmethod
    def _guardian_risk_vector(device_class: str, severity: str) -> dict[str, float]:
        base = IncidentHandling._guardian_risk_score(severity)
        vector = {
            "hardware": min(base, 1.0),
            "vision": 0.0,
            "robot": 0.0,
            "equipment": 0.0,
            "data": 0.0,
            "optimization": 0.0,
            "self_evolution": 0.0,
            "operator": 0.0,
        }
        if device_class == "robot":
            vector["robot"] = min(base, 1.0)
        elif device_class == "equipment":
            vector["equipment"] = min(base, 1.0)
        elif device_class == "printer":
            vector["hardware"] = min(max(base, 0.55), 1.0)
            vector["equipment"] = max(vector["equipment"], min(base * 0.6, 1.0))
        elif device_class == "analysis":
            vector["data"] = min(base, 1.0)
        else:
            vector["hardware"] = min(base, 1.0)
        return vector

    def _hardware_alert_for_result(
        self,
        *,
        workspace: str,
        tool: str,
        result: dict[str, Any],
        stage: Stage | None,
        agent: str,
        workflow: str,
        status: str,
    ) -> dict[str, Any] | None:
        clean_status = status.lower()
        if bool(result.get("ok", False)) and clean_status not in {"blocked", "failed", "error", "not_enabled"}:
            explicit_failure = result.get("failure_code") or result.get("error_code")
            if not explicit_failure:
                return None
        failure_code = self._first_failure_code(result)
        if bool(result.get("ok", False)) and not failure_code:
            return None
        if not failure_code and clean_status not in {"blocked", "failed", "error", "not_enabled"}:
            return None
        message = str(result.get("message") or result.get("error") or result.get("status") or failure_code or "hardware alert")
        device_class, component, hardware = self._hardware_alert_component(workspace, tool, failure_code, message)
        severity = self._hardware_alert_severity(failure_code, status)
        blocks_workflow = severity in {"blocking", "critical"}
        reason_code = self._guardian_reason_code(device_class, component, failure_code, status)
        guardian_decision = self._guardian_action_for_severity(severity)
        risk_score = self._guardian_risk_score(severity)
        risk_vector = self._guardian_risk_vector(device_class, severity)
        alert_id = make_event_id()
        stage_value = stage.value if isinstance(stage, Stage) else workspace
        created_at = datetime.now(timezone.utc).isoformat()
        contract = {
            "schema_version": "guardian_contract.v1",
            "run_id": self._state.run_id,
            "loop_id": int(self._state.loop_count),
            "stage": stage_value,
            "status": "blocked" if blocks_workflow else "warning",
            "confidence": 1.0,
            "artifact_refs": [],
            "provenance_refs": [alert_id],
            "requires_human_approval": blocks_workflow,
            "ok_for_next_stage": not blocks_workflow,
            "ok_for_bo": False,
            "failure_code": failure_code or status,
            "risk_flags": [reason_code, device_class, component],
        }
        decision_record = {
            "schema": "guardian_decision.v1",
            "decision_id": alert_id,
            "decision": guardian_decision,
            "reason_code": reason_code,
            "risk_score": risk_score,
            "risk_vector": risk_vector,
            "dominant_risks": [key for key, value in risk_vector.items() if value >= 0.5],
            "requires_human_approval": blocks_workflow,
            "recommended_action": guardian_decision,
        }
        recovery_hint = self._hardware_alert_recovery_hint(device_class, component, failure_code)
        incident_record = {
            "schema": "incident_record.v1",
            "incident_id": alert_id,
            "run_id": self._state.run_id,
            "experiment_id": self._state.experiment_id,
            "stage": stage_value,
            "source": "hardware_alert",
            "risk_class": device_class,
            "component": component,
            "severity": severity,
            "reason_code": reason_code,
            "failure_code": failure_code or status,
            "message": message,
            "detected_by": ["controller", "guardian_sidecar"],
            "guardian_decision": guardian_decision,
            "corrective_action": recovery_hint,
            "created_at": created_at,
        }
        from utils.hardware_alert_lifecycle import stamp_alert
        return stamp_alert({
            "schema": "hardware_alert.v1",
            "alert_id": alert_id,
            "device_class": device_class,
            "device": hardware,
            "component": component,
            "workspace": workspace,
            "tool": tool,
            "agent": agent,
            "stage": stage_value,
            "workflow": workflow or str(result.get("workflow") or tool),
            "severity": severity,
            "failure_code": failure_code or status,
            "status": status,
            "message": message,
            "blocks_workflow": blocks_workflow,
            "requires_ack": blocks_workflow and not (
                tool == 'printer.status' and failure_code == 'BAMBU_DEVICE_ERROR' and severity != 'critical'),
            "guardian_route_hint": "stop" if severity == "critical" else "recover" if blocks_workflow else "continue_with_warning",
            "reason_code": reason_code,
            "risk_score": risk_score,
            "risk_vector": risk_vector,
            "guardian_contract": contract,
            "guardian_decision": decision_record,
            "incident_record": incident_record,
            "recovery_hint": recovery_hint,
            "created_at": created_at,
        }, self._state, result)

    def _append_guardian_event(self, event: dict[str, Any]) -> None:
        """Append Guardian-readable incidents without relying only on in-memory state."""
        try:
            path = self._logger_bundle.run_dir / "guardian_events.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=True, default=str) + "\n")
        except Exception:
            return

    def _record_incident_records(self, records: list[dict[str, Any]] | tuple[dict[str, Any], ...]) -> None:
        stored = self._state.run_metadata.setdefault("incident_records", [])
        if not isinstance(stored, list):
            stored = []
            self._state.run_metadata["incident_records"] = stored
        seen = {str(item.get("incident_id") or item.get("id") or "") for item in stored if isinstance(item, dict)}
        for record in records:
            if not isinstance(record, dict):
                continue
            copied = dict(record)
            incident_id = str(copied.get("incident_id") or copied.get("id") or "")
            if incident_id and incident_id in seen:
                continue
            stored.append(copied)
            if incident_id:
                seen.add(incident_id)
            self._append_guardian_event(copied)
        del stored[:-100]

    def _record_hardware_alert(self, alert: dict[str, Any]) -> None:
        from utils.hardware_alert_lifecycle import record_alert, is_active
        alert = record_alert(self._state, alert)
        guardian_decision = alert.get("guardian_decision")
        if isinstance(guardian_decision, dict):
            self._state.run_metadata["latest_guardian_decision"] = guardian_decision
        incident_record = alert.get("incident_record")
        if isinstance(incident_record, dict):
            self._record_incident_records([incident_record])
        device_class = str(alert.get("device_class") or "hardware")
        failure_code = str(alert.get("failure_code") or alert.get("status") or "alert")
        severity = str(alert.get("severity") or "warning")
        if device_class and is_active(alert):
            self._state.device_health[device_class] = f"{severity}:{failure_code}"

    async def _on_model_call(self, *, task_type: str, model: str, role: str, backend: str) -> None:
        """Keep active vLLM deployments warm while a Live GUI/run workflow is progressing."""
        if backend != "vllm" or self._deps.agent_context.active_backend != "vllm":
            return
        self._cancel_pending_vllm_transition()

    @staticmethod
    def _equipment_step_message_type(step: str, status: str) -> str:
        step_upper = str(step or "").upper()
        status_lower = str(status or "").lower()
        if status_lower in {"blocked", "failed", "error"}:
            return "warning"
        if any(token in step_upper for token in ("PULL_ARTIFACT", "PARSE_PROBE", "SAVE_EXPORT", "WAIT_FOR_EXPORT")):
            return "artifact"
        if "SCREEN" in step_upper or "ASSERT" in step_upper:
            return "signal"
        if "DONE" in step_upper:
            return "handoff"
        return "tool_call"
