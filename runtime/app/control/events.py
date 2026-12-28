"""Normalize events and project stage, profile and transcript data."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any
from agents.execution_graph import EXECUTION_TRACE_SCHEMA
from agents.harness.projection import (
    current_task_event_payload,
    is_task_identifier,
    project_task_metadata,
    task_event_message,
    task_event_type,
)
from app.live_presentation import current_facts
from logging_system.event_logger import log_system_event
from orchestrator.langgraph_runtime import compact_runtime_payload
from utils.ids import make_event_id
from app.planning_display import OPERATOR_FLAGS, PlanningDisplay
from app.control.contracts import _TASK_EVENT_ID, _TASK_EVENT_STAGES, _task_event_timestamp


class RuntimeEvents:
    @staticmethod
    def _equipment_step_label(step: str) -> str:
        step_upper = str(step or "").upper()
        if "SCREEN" in step_upper or "ASSERT" in step_upper:
            return "화면 상태 검증"
        if "PHYSICAL" in step_upper or "MOTION" in step_upper:
            return "물리 동작 검증"
        if "SAVE" in step_upper or "EXPORT" in step_upper:
            return "저장/내보내기"
        if "PULL_ARTIFACT" in step_upper:
            return "Linux 데이터 회수"
        if "PARSE" in step_upper:
            return "데이터 파싱 검증"
        if "FOCUS" in step_upper:
            return "UTM 창 포커스"
        if "START" in step_upper or "EXECUTE" in step_upper:
            return "등록 프로토콜 실행"
        if "DONE" in step_upper:
            return "장비 단계 완료"
        return "장비 제어"

    @staticmethod
    def _equipment_event_metadata(event: dict[str, Any]) -> dict[str, Any]:
        step = str(event.get("step") or "")
        step_upper = step.upper()
        status = str(event.get("status") or "unknown")
        detail = str(event.get("detail") or "")
        command_id = str(event.get("command_id") or event.get("sequence_id") or "")
        program_id = str(event.get("program_id") or "")
        target_ui = str(
            event.get("target_ui")
            or event.get("target_window")
            or event.get("window_title")
            or event.get("target_app")
            or ("UTM software" if program_id.startswith("utm_") else "")
        )
        data_file_ref = str(event.get("data_file_ref") or event.get("linux_path") or event.get("local_path") or event.get("windows_path") or detail or "")
        failure_code = str(event.get("failure_code") or event.get("code") or "")
        metadata: dict[str, Any] = {
            "command_id": command_id,
            "program_id": program_id,
            "windows_host": str(event.get("windows_host") or event.get("bridge_host") or event.get("host") or ""),
            "macro_command": {
                "command_id": command_id,
                "program_id": program_id,
                "step": step,
                "status": status,
                "target_ui": target_ui,
                "detail": detail,
            },
        }
        if "SCREEN" in step_upper or "ASSERT" in step_upper:
            metadata["visual_assertion"] = {
                "step": step,
                "status": status,
                "detail": detail,
                "checkpoint": str(event.get("checkpoint") or detail or step),
                "confidence": event.get("confidence"),
                "screenshot_artifact": event.get("screenshot_artifact") or event.get("artifact_id"),
                "target_ui": target_ui,
                "ok": status not in {"blocked", "failed", "error"},
            }
        if "PHYSICAL" in step_upper or "MOTION" in step_upper:
            metadata["physical_cross_check"] = {
                "step": step,
                "status": status,
                "detail": detail,
                "check_id": event.get("check_id"),
                "target_ui": target_ui,
                "ok": status not in {"blocked", "failed", "error"},
            }
        if any(token in step_upper for token in ("SAVE", "EXPORT", "PULL_ARTIFACT", "PARSE", "WAIT_FOR_FILE")):
            metadata["data_file_ref"] = data_file_ref
            metadata["data_acquisition"] = {
                "step": step,
                "status": status,
                "detail": detail,
                "artifact_or_path": data_file_ref,
                "windows_path": event.get("windows_path"),
                "linux_path": event.get("linux_path") or event.get("local_path"),
                "sha256": event.get("sha256"),
                "size_bytes": event.get("size_bytes"),
                "row_count_probe": event.get("row_count_probe"),
                "columns_probe": event.get("columns_probe"),
                "save_method": event.get("save_method"),
                "artifact_pull_status": event.get("artifact_pull_status"),
                "parse_probe": "PARSE" in step_upper,
            }
        if status in {"blocked", "failed", "error"}:
            metadata["recovery"] = {
                "status": "operator_review_required",
                "failure_step": step,
                "failure_code": failure_code,
                "failure_detail": detail,
                "recommended_action": "장비 화면, Windows bridge log, Vision cross-check, UTM export artifact를 확인한 뒤 재시도하세요.",
            }
        return {key: value for key, value in metadata.items() if value not in (None, "", {}, [])}

    async def _on_tool_event(self, event: dict[str, Any]) -> None:
        """Stream hardware tool step progress into the Live GUI conversation."""
        if not self._planning_bootstrapped or not isinstance(event, dict):
            return
        tool = str(event.get("tool", ""))
        if tool not in {"printer.prepare", "equipment.pyautogui.run", "vision.equipment_cross_check", "guardian.tool_shield"} and not tool.startswith("lerobot."):
            return
        step = str(event.get("step", "STEP"))
        status = str(event.get("status", "unknown"))
        status_key = status.strip().lower()
        detail = event.get("detail")
        suffix = f" ({detail})" if detail not in (None, "") else ""
        attention_statuses = {"blocked", "failed", "error", "warning", "approval_required"}
        needs_operator_attention = status_key in attention_statuses or any(
            bool(event.get(key))
            for key in (
                "requires_human_approval",
                "requires_approval",
                "requires_response",
                "pending_operator_input",
                "blocks_workflow",
            )
        )
        tool_event_role = str(event.get("role") or "").strip()
        if not tool_event_role:
            if tool == "guardian.tool_shield":
                tool_event_role = "guardian_ai"
            elif tool.startswith("lerobot."):
                tool_event_role = "manipulation_ai"
            elif tool in {"equipment.pyautogui.run", "vision.equipment_cross_check"}:
                tool_event_role = "equipment_ai"
            else:
                tool_event_role = "printer_ai"
        if not needs_operator_attention:
            await self._broadcast_controller_event(
                {
                    "event_id": make_event_id(),
                    "run_id": self._state.run_id,
                    "experiment_id": self._state.experiment_id,
                    "timestamp_stage": self._state.stage.value,
                    "event_type": "planning_tool_step",
                    "type": "tool.step",
                    "level": "INFO",
                    "severity": "info",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "graph_id": self._active_graph_id,
                    "node_id": self._state.stage.value,
                    "module_id": self._state.stage.value,
                    "agent": self._planning_agent_id_for_role(tool_event_role),
                    "status": status,
                    "message": f"{tool} step {step} {status}{suffix}",
                    "payload": {
                        "surface": ["backend", "io"],
                        "visibility": "internal",
                        "tool": tool,
                        "step": step,
                        "status": status,
                        "detail": detail,
                        "check_id": event.get("check_id", ""),
                        "program_id": event.get("program_id", ""),
                        "sequence_id": event.get("sequence_id", ""),
                        "source": "live_gui_tool_event",
                    },
                    "state": self._state.model_dump(mode="json"),
                }
            )
            return
        if tool == "guardian.tool_shield":
            shielded_tool = str(event.get("shielded_tool") or "runtime tool")
            decision = str(event.get("decision") or status)
            reason_code = str(event.get("reason_code") or detail or "")
            gate = event.get("guardian_gate") if isinstance(event.get("guardian_gate"), dict) else {}
            message_type = "approval" if event.get("requires_human_approval") else "warning" if status in {"warning", "approval_required"} else "incident" if status in {"blocked", "failed", "error"} else "status"
            await self._append_planning_message(
                {
                    "schema": "live_chat_message.v1",
                    "role": "guardian_ai",
                    "message_type": message_type,
                    "content": f"Guardian action shield: {shielded_tool} -> {decision}{suffix}",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "model": "guardian_agent",
                    "ok": status_key not in attention_statuses,
                    "tool": tool,
                    "shielded_tool": shielded_tool,
                    "decision": decision,
                    "reason_code": reason_code,
                    "risk_score": event.get("risk_score", gate.get("risk_score", 0.0)),
                    "guardian_gate": gate,
                    "guardian_decision": event.get("guardian_decision", gate.get("guardian_decision", {})),
                    "guardian_contract": event.get("guardian_contract", gate.get("guardian_contract", {})),
                    "requires_human_approval": bool(event.get("requires_human_approval")),
                    "blocks_workflow": bool(event.get("blocks_workflow")),
                    "guardian_runtime_event": event,
                },
                event_type="planning_guardian_tool_shield",
                message=f"guardian.tool_shield {shielded_tool} {decision}",
                level="ERROR" if status_key in {"blocked", "failed", "error"} else "WARNING" if status_key in {"warning", "approval_required"} else "INFO",
            )
            return
        if tool.startswith("lerobot."):
            await self._append_planning_message(
                {
                    "role": "manipulation_ai",
                    "content": f"Manipulation Agent / LeRobot 단계 진행: {step} -> {status}{suffix}",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "model": "manipulation_agent",
                    "ok": status_key not in attention_statuses,
                    "lerobot_runtime_event": event,
                },
                event_type="planning_lerobot_step",
                message=f"{tool} step {step} {status}",
                level="ERROR" if status_key in {"blocked", "failed", "error"} else "WARNING" if status_key in {"warning", "approval_required"} else "INFO",
            )
            return
        if tool == "vision.equipment_cross_check":
            check_id = str(event.get("check_id") or "")
            check_suffix = f" · check={check_id}" if check_id else ""
            await self._append_planning_message(
                {
                    "schema": "live_chat_message.v1",
                    "role": "equipment_ai",
                    "message_type": "signal" if step.startswith("VISION_CHECK:") else "status",
                    "content": f"Equipment Agent Vision 물리검증: {step} -> {status}{check_suffix}{suffix}",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "model": "equipment_agent",
                    "ok": status_key not in attention_statuses,
                    "tool": tool,
                    "check_id": check_id,
                    "equipment_runtime_event": event,
                    "vision_cross_check_event": event,
                },
                event_type="planning_equipment_vision_check",
                message=f"vision.equipment_cross_check step {step} {status}",
                level="ERROR" if status_key in {"blocked", "failed", "error"} else "WARNING" if status_key in {"warning", "approval_required"} else "INFO",
            )
            return
        if tool == "equipment.pyautogui.run":
            semantic_label = self._equipment_step_label(step)
            metadata = self._equipment_event_metadata(event)
            message_type = self._equipment_step_message_type(step, status)
            await self._append_planning_message(
                {
                    "schema": "live_chat_message.v1",
                    "role": "equipment_ai",
                    "message_type": message_type,
                    "content": f"Equipment Agent {semantic_label}: {step} -> {status}{suffix}",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "model": "equipment_agent",
                    "ok": status_key not in attention_statuses,
                    "tool": tool,
                    "equipment_runtime_event": event,
                    **metadata,
                },
                event_type="planning_equipment_step",
                message=f"equipment.pyautogui.run step {step} {status}",
                level="ERROR" if status_key in {"blocked", "failed", "error"} else "WARNING" if status_key in {"warning", "approval_required"} else "INFO",
            )
            return
        await self._append_planning_message(
            {
                "role": "printer_ai",
                "content": f"Specimen Making Agent 단계 진행: {step} -> {status}{suffix}",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": "specimen_agent",
                "ok": status_key not in attention_statuses,
                "printer_runtime_event": event,
            },
            event_type="planning_printer_step",
            message=f"printer.prepare step {step} {status}",
            level="ERROR" if status_key in {"blocked", "failed", "error"} else "WARNING" if status_key in {"warning", "approval_required"} else "INFO",
        )

    def _apply_inference_backend(self, backend: str | None) -> None:
        """Switch the central inference backend without touching individual agents."""
        clean_backend = str(backend or "").strip().lower()
        if not clean_backend:
            self._merge_runtime_profile_metadata()
            return
        if self._run_task and not self._run_task.done():
            raise RuntimeError("Cannot switch inference backend while a run is active.")
        self._deps.agent_context.set_active_backend(clean_backend)
        self._merge_runtime_profile_metadata()

    def _merge_runtime_profile_metadata(self) -> None:
        """Refresh backend/model metadata without discarding run evidence."""
        runtime_profile = self._runtime_profile()
        existing = self._state.run_metadata if isinstance(self._state.run_metadata, dict) else {}
        self._state.run_metadata = {**existing, **runtime_profile}

    def _log_controller_event(self, event: dict[str, Any]) -> None:
        """Persist controller-origin Runtime IDE events to the structured run log."""
        try:
            payload = dict(event.get("payload", {})) if isinstance(event.get("payload"), dict) else {}
            payload.setdefault("runtime_event_type", event.get("type", event.get("event_type", "")))
            payload.setdefault("graph_id", event.get("graph_id", ""))
            payload.setdefault("node_id", event.get("node_id", ""))
            payload.setdefault("module_id", event.get("module_id", ""))
            payload.setdefault("status", event.get("status", ""))
            from app.planning_recovery import display_only, passive_printer_poll
            idle_poll = (event.get("event_type") == "workspace_monitor_snapshot"
                         and (event.get("state") or {}).get("stage") == "idle"
                         and passive_printer_poll(event, payload))
            if display_only(event, payload) or idle_poll:
                view = {k: event.get(k) for k in ("event_id", "run_id", "ts", "event_type", "node_id")}
                with (self._logger_bundle.run_dir / "display_events.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(view) + "\n")
                return
            log_system_event(
                self._logger_bundle.logger,
                run_id=str(event.get("run_id") or self._state.run_id),
                level=str(event.get("level") or event.get("severity") or "INFO"),
                event_type=str(event.get("type") or event.get("event_type") or "runtime.event"),
                message=str(event.get("message") or "Runtime event"),
                payload=payload,
            )
        except Exception:
            return

    async def _broadcast_controller_event(self, event: dict[str, Any]) -> None:
        """Persist and broadcast a controller-origin Runtime IDE event."""
        if task_event_type(event):
            event = self._current_task_envelope(event)
            if event is None:
                return
        self._log_controller_event(event)
        await self._broadcast_event(event)

    @staticmethod
    def _compact_event_payload_for_display(payload: Any) -> dict[str, Any]:
        """Return a tiny event payload for high-frequency Live GUI polling."""
        if not isinstance(payload, dict):
            return {}
        keep = {
            "agent", "agent_id", "node_id", "module_id", "stage", "status", "mode", "ok",
            "from_stage", "to_stage",
            "attention_id", "checkpoint", "view_action", "presentation_only", "loop_index", "invocation_id",
            "specimen_id", "layout_digest",
            "workspace", "workflow", "step", "detail", "surface", "visibility",
            "tool", "tool_name", "requested_tool", "program_id", "check_id",
            "sequence_id",
            "failure_code", "reason_code", "decision", "risk_score", "title", "reason",
            *OPERATOR_FLAGS, "safety_class", "approval_id",
            "artifact_id", "artifact_path", "report_url", "preview_url", "stl_url",
            "graph_id", "run_id", "experiment_id", "summary", "message", "action",
            "compiled_graph", "errors", "graph_hash", "graph_version", "graph_version_id",
            "graph_version_path", "source", "source_action", "latest", "target_agent_id", "selected_agent_id",
            "target_agent", "target_node_id", "target_event_key",
            "selected_agent", "selected_agent_label", "selected_view", "ask_scope",
            "selected_node_id", "selected_graph_node_id", "trace_id", "selected_trace_id",
            "event_key", "selected_event_key", "selected_event_id", "selected_event_type",
            "selected_report_section", "selected_report_section_text",
            "selected_report_section_text_excerpt", "run_context", "live_run_id",
            "live_mode", "live_stage", "live_is_running", "live_active_goal",
            "chat_mode", "chat_target_mode", "pinned_finding", "pinned_at", "reviewed_at",
            "attention_kind", "attention_action", "attention_event_key", "attention_event_type",
            "attention_agent_id", "attention_node_id", "attention_trace_id", "attention_message",
            "operator_source",
            "module_runtime",
            "retry_policy",
        }
        out: dict[str, Any] = {}
        if payload.get("schema") == EXECUTION_TRACE_SCHEMA:
            keep.update(("schema", "graph_revision"))
            edge = payload.get("edge")
            if isinstance(edge, dict):
                out["edge"] = {key: edge[key][:500] for key in ("source", "target", "on", "kind")
                               if isinstance(edge.get(key), str)}
        for key, value in payload.items():
            key_text = str(key)
            if key_text == "latest" and isinstance(value, dict):
                latest = {str(k): v for k, v in value.items()
                          if k in {"role", "content", "timestamp", "message_id", "transcript_index", "ok", "model",
                                   "message_type", "message_class", "surface", "visibility", "agent_id", "severity",
                                   "cycle_index", *OPERATOR_FLAGS}
                          and isinstance(v, (str, int, float, bool))}
                latest["content"] = str(latest.get("content") or "")[:500]
                knowledge_metadata = PlanningDisplay._planning_knowledge_metadata(value)
                if knowledge_metadata:
                    # This buffer feeds SSE/recent-event polling. Knowledge-bound
                    # messages retain their content only in the authorized
                    # transcript/page route, never in the compact cache.
                    latest.pop("content", None)
                latest.update(knowledge_metadata)
                out[key_text] = latest
            elif key_text == "job_ids" and payload.get("source") == "synthetic_rehearsal" and isinstance(value, list):
                # The only multi-command rehearsal stage records one goal for each arm.
                out[key_text] = [job for job in value[:2] if isinstance(job, str) and len(job) <= 192]
                if type(payload.get("attempt_index")) is int:
                    out["attempt_index"] = payload["attempt_index"]
                for field in ("specimen_id", "route_digest", "cas_execution_id"):
                    if isinstance(payload.get(field), str):
                        out[field] = payload[field][:192]
            elif key_text in keep:
                if isinstance(value, (str, int, float, bool)) or value is None:
                    text = str(value) if isinstance(value, str) else value
                    out[key_text] = text[:500] if isinstance(text, str) else text
                elif isinstance(value, list):
                    out[key_text] = value[:8]
                elif isinstance(value, dict):
                    out[key_text] = {str(k): v for k, v in list(value.items())[:12] if isinstance(v, (str, int, float, bool)) or v is None}
            elif key_text in {"guardian_gate", "guardian_decision", "guardian_contract"} and isinstance(value, dict):
                out[key_text] = {
                    str(k): value.get(k)
                    for k in ("gate_id", "stage", "phase", "decision", "reason_code", "risk_score", "ok_for_next_stage", "ok_for_bo",
                              "run_id", "loop_id", "status", "severity", "created_at", *OPERATOR_FLAGS)
                    if k in value and isinstance(value[k], (str, int, float, bool))
                }
                if key_text == "guardian_gate" and isinstance(value.get("alarms"), list):
                    out[key_text]["alarms"] = [
                        {k: alarm[k] for k in ("reason_code", "severity", *OPERATOR_FLAGS)
                         if isinstance(alarm.get(k), (str, bool))} if isinstance(alarm, dict) else {}
                        for alarm in value["alarms"]
                    ]
            elif key_text in {"alert_id", "guardian_gate_id", "incident_id", "resolved_at"}:
                if isinstance(value, str) and len(value) <= 192:
                    out[key_text] = value
            elif key_text == "incident_record" and isinstance(value, dict):
                # The Live warning list correlates a gate and its incident by ID.
                # Do not expose the underlying evidence bundle or recovery details.
                out[key_text] = {
                    k: v for k, v in value.items()
                    if (k in {"incident_id", "run_id", "source", "status", "stage", "resolved_at", "severity"}
                        and isinstance(v, str) and len(v) <= 192) or (k in OPERATOR_FLAGS and isinstance(v, bool))
                }
            elif key_text == "hardware_alert" and isinstance(value, dict):
                out[key_text] = {
                    str(k): value.get(k)
                    for k in (
                        "alert_id",
                        "device_id",
                        "run_id",
                        "lifecycle",
                        "resolved_at",
                        "device_class",
                        "component",
                        "severity",
                        "failure_code",
                        "reason_code",
                        "status",
                        "message",
                        "blocks_workflow",
                        "requires_ack",
                        "guardian_route_hint",
                    )
                    if k in value and (isinstance(value.get(k), (str, int, float, bool)) or value.get(k) is None)
                }
            elif key_text == "artifact" and isinstance(value, dict):
                out[key_text] = {
                    str(k): value.get(k)
                    for k in ("path", "key", "type", "label", "kind", "mime_type")
                    if k in value and (isinstance(value.get(k), (str, int, float, bool)) or value.get(k) is None)
                }
            elif key_text == "monitor_snapshot" and isinstance(value, dict):
                out[key_text] = compact_runtime_payload(value)
            elif key_text == "visualization" and isinstance(value, dict):
                out[key_text] = compact_runtime_payload(value)
        return out

    def _compact_event_for_buffer(self, event: dict[str, Any]) -> dict[str, Any]:
        """Store display-sized events in RAM; durable evidence remains in logs/artifacts."""
        kind = task_event_type(event)
        if kind:
            payload = project_task_metadata(event.get("payload"))
            graph_id = event.get("graph_id")
            event_id = event.get("event_id")
            ts = _task_event_timestamp(event.get("ts"))
            timestamp = _task_event_timestamp(event.get("timestamp"))
            status = payload.get("status", "")
            level = "ERROR" if status == "failed" else "WARNING" if status == "cancelled" else "INFO"
            event = {**event, "type": kind, "event_type": kind, "message": task_event_message(payload),
                     "event_id": event_id if type(event_id) is str and _TASK_EVENT_ID.fullmatch(event_id) else "",
                     "ts": ts or timestamp, "timestamp": timestamp or ts,
                     "level": level, "severity": level.lower(),
                     "graph_id": graph_id if is_task_identifier(graph_id) else "atr_closed_loop",
                     "node_id": payload.get("node_id", ""), "module_id": payload.get("module_id", ""),
                     "status": status, "agent": ""}
        else:
            payload = self._compact_event_payload_for_display(event.get("payload", {}))
            if event.get("event_type") == "route_design_progress":
                # Only this session's ORC can consume these events. Generic list
                # compaction would drop session_id and truncate the edit sequence.
                from app.route_conversation import compact_progress
                payload = compact_progress(event.get("payload"))
        compact = {
            "event_id": event.get("event_id", ""),
            "run_id": event.get("run_id", ""),
            "experiment_id": event.get("experiment_id", ""),
            "timestamp_stage": event.get("timestamp_stage", ""),
            "event_type": event.get("event_type", event.get("type", "")),
            "type": event.get("type", event.get("event_type", "")),
            "level": event.get("level", event.get("severity", "INFO")),
            "severity": event.get("severity", str(event.get("level", "INFO")).lower()),
            "message": str(event.get("message", ""))[:600],
            "ts": event.get("ts", event.get("timestamp", "")),
            "timestamp": event.get("timestamp", event.get("ts", "")),
            "graph_id": event.get("graph_id", "atr_closed_loop"),
            "node_id": event.get("node_id", ""),
            "module_id": event.get("module_id", ""),
            "agent": event.get("agent", ""),
            "status": event.get("status", ""),
            "payload": payload,
        }
        return {key: value for key, value in compact.items() if value not in (None, "")}

    def _current_task_envelope(self, event: dict[str, Any]) -> dict[str, Any] | None:
        run_id = self._state.run_id
        if event.get("run_id") != run_id or current_task_event_payload(event, run_id) is None:
            return None
        experiment_id = event.get("experiment_id")
        stage = event.get("timestamp_stage")
        # A task event is only attempt metadata, not a state or review snapshot.
        return self._compact_event_for_buffer({
            **event,
            "experiment_id": (experiment_id if is_task_identifier(experiment_id)
                              and experiment_id == self._state.experiment_id else ""),
            "timestamp_stage": (stage if is_task_identifier(stage)
                                and (stage in _TASK_EVENT_STAGES or stage == self._state.stage.value) else ""),
        })

    async def _broadcast_event(self, event: dict[str, Any]) -> None:
        if task_event_type(event):
            event = self._current_task_envelope(event)
            if event is None:
                return
        review_sink = getattr(self, "review_event_sink", None)
        if review_sink is not None:
            try:
                state = self._state
                layout = state.run_metadata.get("live_presentation")
                if layout and (event.get("run_id") or (event.get("state") or {}).get("run_id")) == state.run_id:
                    review_sink({**event, "_review_layout": layout, "_review_facts": current_facts(state)})
                else:
                    review_sink(event)
            except Exception:
                pass  # Archival failure cannot change the experiment outcome.
        compact_event = self._compact_event_for_buffer(event)
        self._trace.add(compact_event)
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for queue in self._event_queues:
            try:
                queue.put_nowait(compact_event)
            except asyncio.QueueFull:
                stale.append(queue)
        for queue in stale:
            self._event_queues.discard(queue)
        if (event.get("event_type") == "orchestrator.handoff_waiting"
                and event.get("run_id") == self._state.run_id):
            await self._append_planning_message(
                {"role": "orchestrator", "content": event["message"], "ok": False, "message_type": "warning",
                 "requires_response": True, "timestamp": event["ts"]},
                event_type="planning_handoff_waiting", level="WARNING", message=event["message"])
        if (event.get("event_type", event.get("type")) == "design.candidate_ready"
                and (event.get("payload") or {}).get("run_id") == self._state.run_id):
            await self._publish_initial_lhs_visualization()

    def _workspace_artifact_payloads(self, result: dict[str, Any]) -> list[dict[str, Any]]:
        """Extract artifact-like workspace outputs for Runtime IDE lineage."""
        artifacts: list[dict[str, Any]] = []

        def walk(value: Any, path: str) -> None:
            if isinstance(value, dict):
                key = path.split(".")[-1]
                has_artifact_fields = any(
                    field in value
                    for field in {
                        "path",
                        "url",
                        "preview_url",
                        "download_url",
                        "stl_path",
                        "sliced_path",
                        "gcode_path",
                        "log_path",
                        "dataset_path",
                        "checkpoint_path",
                        "output_dir",
                        "report_url",
                        "contour_url",
                    }
                )
                if key in {"artifact", "artifacts", "specimen_artifacts", "fem_artifacts"} or has_artifact_fields:
                    artifacts.append({"key": path or "result", "value": value})
                for child_key, child in value.items():
                    walk(child, f"{path}.{child_key}" if path else str(child_key))
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    walk(child, f"{path}[{index}]")

        walk(result, "result")
        return artifacts
