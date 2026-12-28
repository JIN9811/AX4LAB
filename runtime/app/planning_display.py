"""Planning transcript compaction and Live state projections for the controller."""
from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from agents.base_agent import live_route
from app.live_presentation import current_facts, observation_axes, observation_parameters
from orchestrator.langgraph_runtime import compact_runtime_payload
from utils.ids import make_planning_session_id

PLANNING_TRANSCRIPT_MEMORY_LIMIT = 50
PLANNING_RESUME_CONTEXT_KEY = "_planning_resume_context"
# Routing flags must survive both the event stream and later session snapshots.
OPERATOR_FLAGS = ("blocks_workflow", "requires_ack", "requires_response", "requires_approval",
                  "requires_human_approval", "requires_user_input", "requires_operator_input",
                  "needs_operator_input", "pending_operator_input", "requires_design_inputs",
                  "requires_connection_info")


class PlanningDisplay:
    """Project existing runtime state; transcript state belongs to the host controller."""

    @staticmethod
    def _select_runtime_fields(source: Any, keys: tuple[str, ...] | list[str]) -> dict[str, Any]:
        """Select only operator-facing fields from a bulky runtime object."""
        if not isinstance(source, dict):
            return {}
        return {key: compact_runtime_payload(source.get(key)) for key in keys if key in source and source.get(key) is not None}

    @classmethod
    def _planning_display_analysis(cls, analysis: Any) -> dict[str, Any]:
        """Keep the normalized curve usable after Live GUI payload compaction."""
        compact = cls._select_runtime_fields(
            analysis,
            (
                "ok",
                "objective_score",
                "uncertainty",
                "recommendation",
                "summary",
                "utm_metrics",
                "utm_curve",
                "stress_strain_curve",
                "specimen_geometry",
                "data_quality_gate",
                "fem_metrics",
                "cae_metrics",
                "quality_gate",
                "fem_utm_comparison",
                "multifidelity_comparison",
                "trust_score",
                "fidelity_records",
                "analysis_artifacts",
                "bo_handoff",
            ),
        )
        source = analysis if isinstance(analysis, dict) else {}
        fem_job = cls._select_runtime_fields(
            source.get("fem_job"),
            ("job_id", "run_id", "loop_key", "specimen_id", "status"),
        )
        if fem_job:
            compact["fem_job"] = fem_job
        curve = source.get("stress_strain_curve") if isinstance(source.get("stress_strain_curve"), dict) else {}
        rows = curve.get("preview") if isinstance(curve.get("preview"), list) else curve.get("points") if isinstance(curve.get("points"), list) else []
        if rows:
            # Analysis already retains bucket extrema within 200 points. A second
            # 80-point uniform pass can discard the very peaks/drops it preserved.
            limit = 200
            if len(rows) > limit:
                indices = [round(index * (len(rows) - 1) / (limit - 1)) for index in range(limit)]
                rows = [rows[index] for index in indices]
            curve_payload = compact_runtime_payload({key: value for key, value in curve.items() if key not in {"preview", "points"}})
            curve_payload["preview"] = [compact_runtime_payload(row) for row in rows]
            compact["stress_strain_curve"] = curve_payload
        return compact

    @classmethod
    def _planning_display_slicer_settings(cls, settings: Any) -> dict[str, Any]:
        return cls._select_runtime_fields(
            settings,
            (
                "printer_profile",
                "material",
                "slicer_profile_hint",
                "layer_height_mm",
                "first_layer_height_mm",
                "nozzle_diameter_mm",
                "bed_temperature_c",
                "first_layer_bed_temperature_c",
                "slow_first_layer_enabled",
                "first_layer_speed_mm_s",
                "wall_thickness_mm",
                "cell_size_mm",
                "relative_density",
                "skirt_enabled",
                "bottom_cap_enabled",
                "top_cap_enabled",
                "top_bottom_cap",
                "skin_thickness_mm",
                "expected_mass_g",
                "input_model_path",
                "output_gcode_path",
                "simulated",
                "resolved_command",
            ),
        )

    @classmethod
    def _planning_display_fabrication_report(cls, report: Any) -> dict[str, Any]:
        if not isinstance(report, dict):
            return {}
        compact = cls._select_runtime_fields(
            report,
            (
                "schema",
                "fabrication_intent",
                "digital_thread",
                "fabrication_outcome",
                "quality_gates",
                "experiment_evaluation_ref",
            ),
        )
        if isinstance(compact.get("quality_gates"), list):
            compact["quality_gates"] = compact["quality_gates"][:12]
        process_plan = cls._select_runtime_fields(
            report.get("process_plan"),
            (
                "layer_height_mm",
                "first_layer_height_mm",
                "nozzle_diameter_mm",
                "bed_temperature_c",
                "first_layer_bed_temperature_c",
                "adhesion_policy",
                "cap_skin_policy",
                "ejection_policy",
                "estimated_mass_g",
                "estimated_print_time_min",
            ),
        )
        printer_runtime = cls._select_runtime_fields(
            report.get("printer_runtime"),
            (
                "provider",
                "selected_printer",
                "device_screen",
                "preprint_gate",
                "readiness_levels",
                "operator_actions",
                "autoejection",
                "autoejection_handoff",
                "prepare_status",
                "mode",
                "path",
                "upload",
                "transfer_wait",
                "start",
                "ejection",
                "step_trace",
            ),
        )
        monitoring_plan = cls._select_runtime_fields(
            report.get("monitoring_plan"),
            (
                "observe_printer_bridge_status",
                "observe_printer_transport_status",
                "observe_transfer_idle",
                "observe_camera_after_print",
                "layerwise_monitoring_available",
                "defect_classes",
            ),
        )
        if process_plan:
            compact["process_plan"] = process_plan
        if printer_runtime:
            if isinstance(printer_runtime.get("step_trace"), list):
                printer_runtime["step_trace"] = printer_runtime["step_trace"][-16:]
            compact["printer_runtime"] = printer_runtime
        if monitoring_plan:
            compact["monitoring_plan"] = monitoring_plan
        return compact

    @classmethod
    def _planning_display_specimen_result(cls, specimen: Any) -> dict[str, Any]:
        """Keep Specimen Making details shown in Live GUI without raw geometry/report payloads."""
        if not isinstance(specimen, dict):
            return {}
        tool_result = specimen.get("tool_result") if isinstance(specimen.get("tool_result"), dict) else {}
        printer = specimen.get("printer") if isinstance(specimen.get("printer"), dict) else tool_result.get("printer", {})
        printer_transport = specimen.get("printer_transport") if isinstance(specimen.get("printer_transport"), dict) else tool_result.get("printer_transport", {})
        print_result = specimen.get("print_result") if isinstance(specimen.get("print_result"), dict) else tool_result.get("print_result", {})
        compact = cls._select_runtime_fields(
            specimen,
            (
                "specimen_id",
                "candidate_id",
                "geometry_hash",
                "stl_path",
                "sliced_path",
                "handoff_package_path",
                "printer_prepare_status",
                "device_assignment",
                "printer_mode",
                "printer_path",
                "printer_completion_verified",
                "autoejection_completion_verified",
                "expected_mass_g",
                "expected_print_time_min",
            ),
        )
        compact.update(
            {
                "fabrication_report": cls._planning_display_fabrication_report(specimen.get("fabrication_report")),
                "slicer_settings": cls._planning_display_slicer_settings(specimen.get("slicer_settings") or tool_result.get("slicer_settings")),
                "selected_printer": cls._select_runtime_fields(
                    specimen.get("selected_printer") or tool_result.get("selected_printer"),
                    ("profile_id", "label", "provider", "model", "host", "serial_number"),
                ),
                "device_screen": cls._select_runtime_fields(
                    specimen.get("device_screen") or tool_result.get("device_screen"),
                    ("connection", "actions", "status", "camera", "temperatures", "job"),
                ),
                "preprint_gate": cls._select_runtime_fields(
                    specimen.get("preprint_gate") or tool_result.get("preprint_gate") or tool_result.get("start_gate"),
                    ("state", "technical_ready_for_start", "approval_ready_for_start", "ready_for_live_print", "blockers", "checks"),
                ),
                "operator_actions": compact_runtime_payload(
                    specimen.get("operator_actions") or tool_result.get("operator_actions") or []
                ),
                "readiness_levels": compact_runtime_payload(
                    specimen.get("readiness_levels") or tool_result.get("readiness_levels") or []
                ),
                "autoejection": cls._select_runtime_fields(
                    specimen.get("autoejection") or tool_result.get("autoejection") or tool_result.get("autoejection_gate"),
                    ("status", "blockers", "provider", "requested", "method", "handoff", "checks"),
                ),
                "autoejection_handoff": cls._select_runtime_fields(
                    specimen.get("autoejection_handoff") or tool_result.get("autoejection_handoff") or tool_result.get("handoff"),
                    (
                        "schema",
                        "status",
                        "provider",
                        "routine_id",
                        "recommended_consumer_agent",
                        "next_owner",
                        "next_tool",
                        "requires_guardian_approval",
                        "requires_operator_confirmation",
                        "requires_provider_executor",
                        "motion_started",
                        "dry_run_only",
                    ),
                ),
                "printer_transport": cls._select_runtime_fields(printer_transport, ("transport", "storage", "upload_endpoint", "start_endpoint", "remote_path")),
                "printer": cls._select_runtime_fields(printer, ("state", "status", "provider", "storage", "transfer", "job", "host_configured")),
                "slicer_result": cls._select_runtime_fields(specimen.get("slicer_result") or tool_result.get("slicer_result"), ("ok", "failure_code", "elapsed_sec", "simulated", "sliced_path")),
                "gcode_validation": cls._select_runtime_fields(specimen.get("gcode_validation") or tool_result.get("gcode_validation"), ("ok", "failure_code", "violations")),
                "print_result": cls._select_runtime_fields(print_result, ("status", "failure_code", "set_ready", "upload", "transfer_wait", "start")),
                "printer_completion_wait": cls._select_runtime_fields(
                    specimen.get("printer_completion_wait"),
                    ("schema", "status", "source", "printer_path", "poll_count", "last_status", "samples"),
                ),
                "ejection_result": cls._select_runtime_fields(specimen.get("ejection_result") or tool_result.get("ejection_result"), ("status", "failure_code", "method", "resolved", "object_bounds", "attempts")),
                "vision_completion_signal": cls._select_runtime_fields(
                    specimen.get("vision_completion_signal"),
                    ("schema", "signal", "status", "confirmed", "specimen_detected", "consumer_agent"),
                ),
                "vision_verification": cls._select_runtime_fields(
                    specimen.get("vision_verification"),
                    ("schema", "status", "confirmed", "source_agent", "consumer_agent", "vision_signal"),
                ),
                "active_cam_ejection_check": cls._select_runtime_fields(
                    specimen.get("active_cam_ejection_check"),
                    ("schema", "status", "specimen_detected", "spc_autoejection_confirmed", "image_path"),
                ),
                "specimen_agent_report": cls._select_runtime_fields(
                    specimen.get("specimen_agent_report"),
                    ("schema", "printer_completion", "autoejection_gate", "handoff_status"),
                ),
                "step_trace": compact_runtime_payload((specimen.get("step_trace") or tool_result.get("step_trace") or [])[-16:]),
            }
        )
        return {key: value for key, value in compact.items() if value not in ({}, [], None)}

    @classmethod
    def _planning_display_equipment_fields(cls, entry: dict[str, Any]) -> dict[str, Any]:
        """Flatten Lab Equipment runtime evidence into the fields consumed by the chat card."""
        equipment = entry.get("equipment") if isinstance(entry.get("equipment"), dict) else {}
        report = entry.get("equipment_report") if isinstance(entry.get("equipment_report"), dict) else equipment.get("equipment_report", {})
        result = entry.get("equipment_result") if isinstance(entry.get("equipment_result"), dict) else equipment.get("equipment_result", {})
        data_ledger = entry.get("data_ledger") if isinstance(entry.get("data_ledger"), dict) else report.get("data_ledger", {})
        data_acquisition = entry.get("data_acquisition") if isinstance(entry.get("data_acquisition"), dict) else report.get("data_acquisition", {})
        if not data_acquisition and isinstance(data_ledger, dict):
            data_acquisition = data_ledger
        compact: dict[str, Any] = {
            "equipment_runtime_event": cls._select_runtime_fields(
                entry.get("equipment_runtime_event") or result,
                ("tool", "sequence_id", "program_id", "bridge", "mode", "status", "step", "host", "bridge_host"),
            ),
            "macro_command": cls._select_runtime_fields(entry.get("macro_command") or report.get("control_trace"), ("command_id", "program_id", "target_ui", "step", "status", "detail")),
            "visual_assertion": cls._select_runtime_fields(entry.get("visual_assertion") or report.get("visual_verification"), ("checkpoint", "status", "ok", "target_ui", "confidence", "screenshot_artifact", "detail", "screen_checks_passed", "screen_checks_total")),
            "physical_cross_check": cls._select_runtime_fields(entry.get("physical_cross_check") or report.get("physical_verification"), ("status", "ok", "check_id", "target_ui", "detail", "all_required_ok", "vision_motion_confirmed", "specimen_alignment_ok", "fixture_safe_to_access")),
            "data_acquisition": cls._select_runtime_fields(data_acquisition, ("status", "artifact_or_path", "windows_path", "linux_path", "sha256", "row_count_probe", "save_method", "artifact_pull_status", "parse_probe", "detail")),
            "recovery": cls._select_runtime_fields(entry.get("recovery") or report.get("recovery"), ("status", "failure_step", "failure_code", "failure_detail", "recommended_action")),
            "command_id": entry.get("command_id") or result.get("sequence_id"),
            "data_file_ref": entry.get("data_file_ref") or result.get("result_file") or (data_ledger.get("linux_path") if isinstance(data_ledger, dict) else None),
            "windows_host": entry.get("windows_host"),
        }
        return {key: value for key, value in compact.items() if value not in ({}, [], None, "")}

    @staticmethod
    def _planning_agent_id_for_role(role: str) -> str:
        mapping = {
            "operator": "Operator",
            "orchestrator": "OrchestratorAgent",
            "design_ai": "DesignAgent",
            "printer_ai": "SpecimenMakingAgent",
            "specimen_ai": "SpecimenMakingAgent",
            "vision_ai": "VisionAgent",
            "manipulation_ai": "ManipulationAgent",
            "equipment_ai": "LabEquipmentAgent",
            "analysis_ai": "AnalysisAgent",
            "knowledge_ai": "KnowledgeAgent",
            "bo_ai": "BOAgent",
            "guardian": "GuardianAgent",
            "guardian_ai": "GuardianAgent",
            "system": "System",
        }
        clean_role = str(role or "").strip().lower()
        return mapping.get(clean_role, clean_role or "System")

    @staticmethod
    def _planning_parse_system_event(content: str) -> tuple[str, dict[str, str]]:
        """Parse legacy SYSTEM_EVENT blocks without changing the stored content."""
        text = str(content or "").strip()
        if not text.startswith("SYSTEM_EVENT:"):
            return "", {}
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        event_name = lines[0].split(":", 1)[1].strip() if lines else ""
        fields: dict[str, str] = {}
        for line in lines[1:]:
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            clean_key = re.sub(r"[^a-zA-Z0-9_]+", "_", key.strip()).strip("_").lower()
            if clean_key:
                fields[clean_key] = value.strip()
        return event_name, fields

    @classmethod
    def _classify_planning_message(cls, entry: dict[str, Any]) -> dict[str, Any]:
        """Assign display routing metadata for Live GUI chat/report/backend surfaces."""
        if not isinstance(entry, dict):
            return {
                "message_class": "system_event",
                "surface": ["backend"],
                "visibility": "internal",
                "agent_id": "System",
            }
        role = str(entry.get("role") or "system").strip().lower()
        content = str(entry.get("content") or "")
        message_type = str(entry.get("message_type") or "").strip().lower()
        agent_id = str(entry.get("agent_id") or cls._planning_agent_id_for_role(role))
        severity = str(entry.get("severity") or entry.get("level") or "").strip().lower()
        system_event_name, system_event_fields = cls._planning_parse_system_event(content)
        has_artifacts = any(
            key in entry
            for key in (
                "artifacts",
                "specimen_artifacts",
                "fem_artifacts",
                "artifact_pair",
                "bo_result",
            )
        )
        has_report_payload = has_artifacts or any(
            key in entry
            for key in (
                "experiment_spec",
                "specimen",
                "analysis",
                "knowledge",
                "equipment_runtime_event",
                "equipment_result",
                "vision_signal",
            )
        )
        requires_user_action = bool(
            entry.get("requires_response")
            or entry.get("pending_operator_input")
            or entry.get("requires_design_inputs")
            or entry.get("requires_connection_info")
            or entry.get("requires_human_approval")
        )
        classification: dict[str, Any] = {
            "agent_id": agent_id,
            "severity": severity or ("warning" if message_type in {"warning", "approval", "incident"} else "info"),
        }
        if system_event_name:
            event_key = re.sub(r"[^a-zA-Z0-9_.:-]+", "_", system_event_name.strip().lower()).strip("_") or "system"
            is_handoff = "handoff" in event_key
            is_timeline = is_handoff or any(token in event_key for token in ("cycle", "workflow", "trigger", "node_failed", "halted", "complete"))
            classification.update(
                {
                    "message_class": "handoff_event" if is_handoff else "system_event",
                    "surface": ["timeline", "backend"] if is_timeline else ["backend"],
                    "visibility": "internal",
                    "event_type": f"planning.{event_key}",
                    "event_fields": system_event_fields,
                }
            )
            return classification
        if role == "operator":
            classification.update({"message_class": "operator_input", "surface": ["chat"], "visibility": "user"})
            return classification
        if role == "system":
            classification.update({"message_class": "system_event", "surface": ["backend"], "visibility": "internal"})
            return classification
        if message_type in {"approval", "warning", "incident"} or severity in {"warning", "error", "failed"}:
            surfaces = ["chat", "backend"]
            if role in {"printer_ai", "specimen_ai", "equipment_ai", "manipulation_ai", "vision_ai"}:
                surfaces.append("io")
            if has_report_payload:
                surfaces.append("report")
            classification.update(
                {
                    "message_class": "guardian_event" if role == "guardian" else "error_event" if severity in {"error", "failed"} else "agent_chat",
                    "surface": list(dict.fromkeys(surfaces)),
                    "visibility": "user" if requires_user_action or role == "guardian" else "mixed",
                }
            )
            return classification
        if entry.get("pendingReasoning"):
            classification.update({"message_class": "agent_chat", "surface": ["chat"], "visibility": "user"})
            return classification
        surfaces = ["chat"] if content.strip() else []
        if has_report_payload:
            surfaces.append("report")
        if has_artifacts:
            surfaces.append("artifacts")
        if role in {"printer_ai", "specimen_ai", "equipment_ai", "manipulation_ai", "vision_ai"} and has_report_payload:
            surfaces.append("io")
        if not surfaces:
            surfaces = ["backend"]
        classification.update(
            {
                "message_class": "agent_chat" if "chat" in surfaces else "agent_report",
                "surface": list(dict.fromkeys(surfaces)),
                "visibility": "user" if "chat" in surfaces else "internal",
            }
        )
        return classification

    def _compact_planning_message_for_storage(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Keep transcript messages useful while dropping bulky runtime internals."""
        if not isinstance(entry, dict):
            return {}
        entry = {**entry, **self._classify_planning_message(entry)}
        scalar_keys = (
            "next_design_preview",
            "role",
            "content",
            "timestamp",
            "model",
            "ok",
            "schema",
            "message_type",
            "message_class",
            "surface",
            "visibility",
            "event_type",
            "event_fields",
            "agent_id",
            "severity",
            "cycle_index",
            "total_cycles",
            *OPERATOR_FLAGS,
            "missing_design_inputs",
            "pendingReasoning",
            "reasoning",
            "goal",
            "constraints",
            "operator_intent",
            "input_source",
            "conversation_input",
            "knowledge_request",
            "command_id",
            "program_id",
            "check_id",
            "shielded_tool",
            "decision",
            "reason_code",
            "risk_score",
            "signal_id",
            "zone_id",
            "confidence",
            "stability_ms",
            "windows_host",
            "data_file_ref",
            "failure_code",
        )
        compact = {key: compact_runtime_payload(entry.get(key)) for key in scalar_keys if key in entry}
        if "content" in entry:
            compact["content"] = str(entry.get("content") or "")
        if "experiment_spec" in entry:
            compact["experiment_spec"] = self._planning_display_spec(entry.get("experiment_spec"))
        if "artifacts" in entry:
            compact["artifacts"] = self._planning_display_artifacts(entry.get("artifacts"))
        if "specimen_artifacts" in entry:
            compact["specimen_artifacts"] = self._planning_display_artifacts(entry.get("specimen_artifacts"))
        if "fem_artifacts" in entry:
            compact["fem_artifacts"] = self._planning_display_artifacts(entry.get("fem_artifacts"))
        if "artifact_pair" in entry:
            compact["artifact_pair"] = self._planning_display_artifact_pair(entry.get("artifact_pair"))
        if "design_candidate" in entry and "experiment_spec" not in compact:
            compact["experiment_spec"] = self._planning_display_spec(entry.get("design_candidate"))
        if "specimen" in entry:
            compact["specimen"] = self._planning_display_specimen_result(entry.get("specimen"))
        if entry.get("role") == "equipment_ai" or "equipment" in entry or "equipment_result" in entry:
            compact.update(self._planning_display_equipment_fields(entry))
        if "analysis" in entry:
            analysis = entry.get("analysis") if isinstance(entry.get("analysis"), dict) else {}
            compact["analysis"] = self._planning_display_analysis(analysis)
        if "vision_signal" in entry:
            compact["vision_signal"] = compact_runtime_payload(entry.get("vision_signal"))
        if "knowledge" in entry:
            knowledge = entry.get("knowledge") if isinstance(entry.get("knowledge"), dict) else {}
            compact["knowledge"] = self._select_runtime_fields(
                knowledge,
                (
                    "retrieval_coverage",
                    "local_chunks",
                    "web_results",
                    "failure_pattern_count",
                    "success_pattern_count",
                    "agent_performance_count",
                    "evolution_pack_count",
                    "graph_backend_status",
                    "artifact_paths",
                ),
            )
        if "bo_result" in entry:
            compact["bo_result"] = self._planning_display_bo_result(entry.get("bo_result"))
        if "research_advice" in entry:
            compact["research_advice"] = entry["research_advice"]
        compact.update(self._planning_knowledge_metadata(entry))
        if "research_advice" in compact:
            # The frozen report is authoritative; derive its display reference on read.
            compact.pop("research_advice_ref", None)
        for key in ("module_runtime", "module_step_trace", "vision_cross_check_event", "guardian_gate"):
            value = entry.get(key)
            if isinstance(value, dict):
                compact[key] = compact_runtime_payload(value)
            elif isinstance(value, list):
                compact[key] = compact_runtime_payload(value[:12])
        return {key: value for key, value in compact.items() if value not in ({}, [], None)}

    def _json_safe_planning_message(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Detach planning messages from large live objects and make them JSONL-safe."""
        compact_entry = self._compact_planning_message_for_storage(entry)
        try:
            return json.loads(json.dumps(compact_entry, ensure_ascii=False, default=str))
        except Exception:
            if entry.get("attachment_scope"):
                raise ValueError("Cannot save the scoped attachment transcript.")
            return {
                "role": str(entry.get("role") or "system"),
                "content": str(entry.get("content") or ""),
                "timestamp": str(entry.get("timestamp") or datetime.now(timezone.utc).isoformat()),
                "serialization_error": True,
            }

    def _seed_planning_transcript_count(self) -> None:
        """Initialize transcript count from disk when a running server reuses a file."""
        if self._planning_message_total:
            return
        path = self._planning_transcript_path()
        if not path.exists():
            return
        try:
            with path.open("r", encoding="utf-8") as handle:
                self._planning_message_total = sum(1 for line in handle if line.strip())
        except OSError:
            self._planning_message_total = max(self._planning_message_total, len(self._planning_messages))

    def _reset_planning_transcript(self) -> None:
        """Select a fresh session directory without deleting prior evidence."""
        from app.planning_recovery import close_review
        close_review(self, reset=True)
        self._test_scenario.cancel()
        self._planning_messages = []
        self._test_input_revision += 1
        self._planning_message_total = 0
        self._planning_session_id = make_planning_session_id()
        self._canonical_planning_transcript_path = (
            self._logger_bundle.run_dir / "planning_sessions" / self._planning_session_id / "live_planning_transcript.jsonl")
        self._experimental_setup_store = None
        self._experimental_setup_session = None

    def _record_planning_message(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Persist the full chat message to disk and keep only a recent memory window."""
        if entry.get("role") == "operator" and self._test_scenario.is_submitting():
            entry = {**entry, "input_source": "test_scenario"}
        self._seed_planning_transcript_count()
        stored = self._json_safe_planning_message(entry)
        if route := live_route():
            stored["live_route_revision"] = route["route_revision"]
            stored["live_run_id"] = self._state.run_id
        index = self._planning_message_total
        stored.setdefault("message_id", f"planning-msg-{index + 1:06d}")
        stored["transcript_index"] = index
        path = self._planning_transcript_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(stored, ensure_ascii=False, default=str) + "\n")
                if "research_advice" in stored:
                    handle.flush()
                    os.fsync(handle.fileno())
            self._planning_message_total = index + 1
        except OSError:
            if "research_advice" in stored:
                raise
            # Keep the GUI usable even if disk persistence is temporarily unavailable.
            self._planning_message_total = max(self._planning_message_total, index + 1)
        self._planning_messages.append(stored)
        if len(self._planning_messages) > PLANNING_TRANSCRIPT_MEMORY_LIMIT:
            del self._planning_messages[: len(self._planning_messages) - PLANNING_TRANSCRIPT_MEMORY_LIMIT]
        return stored

    def _compact_planning_message_for_event(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Keep SSE/recent-event payloads small; full messages are in the transcript file."""
        entry = {**entry, **self._classify_planning_message(entry)}
        compact_keys = {
            "next_design_preview",
            "role",
            "content",
            "timestamp",
            "model",
            "ok",
            "schema",
            "message_type",
            "message_class",
            "surface",
            "visibility",
            "event_type",
            "event_fields",
            "agent_id",
            "severity",
            "message_id",
            "transcript_index",
            "pendingReasoning",
            "cycle_index",
            *OPERATOR_FLAGS,
            "input_source",
        }
        compact = {key: entry.get(key) for key in compact_keys if key in entry}
        compact.update(self._planning_knowledge_metadata(entry))
        compact["has_full_transcript_record"] = True
        compact["has_artifacts"] = any(
            key in entry
            for key in (
                "artifacts",
                "specimen_artifacts",
                "fem_artifacts",
                "bo_result",
                "equipment",
                "vision",
                "analysis",
                "knowledge",
            )
        )
        return compact

    @staticmethod
    def _planning_knowledge_metadata(entry: dict[str, Any]) -> dict[str, Any]:
        """Project retrieval state without source or private-memory content."""
        result: dict[str, Any] = {}
        if isinstance(entry.get("attachment_scope"), dict):
            result["attachment_scope"] = {k: entry["attachment_scope"].get(k) for k in ("run_id", "session_id", "route_revision")}
        if entry.get("standalone_attachment_answer") is True:
            result["standalone_attachment_answer"] = True
        if isinstance(entry.get("document_span"), dict):
            result["document_span"] = {k: entry["document_span"].get(k) for k in ("start", "length", "answer_sha256", "source_sha256")}
        if isinstance(entry.get("evidence_recall"), dict):
            r = entry["evidence_recall"]
            result["evidence_recall"] = {k: deepcopy(r[k][:2]) for k in ("retrieved_ids", "delivered_ids", "cited_ids", "citation_spans", "sources") if isinstance(r.get(k), list)}
        if isinstance(entry.get("attachment"), dict):
            result["attachment"] = {k: entry["attachment"].get(k) for k in ("filename", "mime_type", "size_bytes", "sha256")}
        if entry.get("knowledge_request") is True:
            result["knowledge_request"] = True
        if entry.get("memory_management") is True:
            result["memory_management"] = True
        if entry.get("research_advice_only") is True:
            result["research_advice_only"] = True
        report = entry.get("research_advice")
        if isinstance(report, dict):
            from app.research_advice import report_reference
            ref = report_reference(report)
            if ref is None:
                result["research_advice_unavailable"] = True
            else:
                result["research_advice_ref"] = ref
        metadata = entry.get("citation_metadata")
        if isinstance(metadata, dict):
            result["citation_metadata"] = {key: metadata[key] for key in ("authority", "scope_ref", "revision") if key in metadata}
        delivery = entry.get("knowledge_delivery")
        if isinstance(delivery, dict):
            keys = ("status", "stage", "reason", "scope_ref", "revision", "request_id", "consumer_binding",
                    "run_id", "loop_id", "attempt_id", "citation_ids", "delivered_citation_ids", "used_citation_ids",
                    "created_at", "updated_at", "as_of")
            result["knowledge_delivery"] = {key: deepcopy(delivery[key]) for key in keys if key in delivery}
        sources = entry.get("sources")
        if isinstance(sources, list):
            result["sources"] = [{key: deepcopy(source[key]) for key in
                                  ("citation_id", "record_id", "title", "topic_id", "revision", "source_revision", "freshness")
                                  if key in source}
                                 for source in sources[:12] if isinstance(source, dict)]
        receipt = entry.get("memory_receipt")
        if isinstance(receipt, dict):
            result["memory_receipt"] = {key: deepcopy(receipt[key]) for key in ("status", "record_id", "revision", "kind") if key in receipt}
        pending = entry.get("memory_pending_command")
        if isinstance(pending, dict):
            result["memory_pending_command"] = {key: deepcopy(pending[key]) for key in
                                                ("action", "target_id", "expected_revision", "endpoint") if key in pending}
        return {key: value for key, value in result.items() if value not in ({}, [], None)}

    @staticmethod
    def _planning_display_spec(spec: Any) -> dict[str, Any]:
        """Return only specimen/design fields needed for Live GUI cards."""
        if not isinstance(spec, dict):
            return {}
        keys = (
            "score_semantics",
            "design_evaluation",
            "candidate_id",
            "specimen_id",
            "geometry_type",
            "structure_type",
            "geometry_request",
            "specimen_size_mm",
            "cell_size_mm",
            "wall_thickness_mm",
            "relative_density",
            "porosity",
            "expected_mass_g",
            "expected_print_time_min",
            "expected_objective_proxy_score",
            "predicted_objective",
            "uncertainty",
            "risk_score",
            "tpms_surface",
            "tpms_thickness",
            "orientation_deg",
            "top_cap_enabled",
            "bottom_cap_enabled",
            "skirt_enabled",
        )
        result = {key: spec.get(key) for key in keys if key in spec}
        # Keep explicitly configured Guardian limits available to both status routes.
        for key in ("target_load_n", "expected_load_n", "load_n", "max_print_time_min", "print_time_min"):
            if type(spec.get(key)) in (float, int):
                result[key] = spec[key]
        limits = spec.get("constraints")
        if isinstance(limits, dict):
            keep = {k: limits[k] for k in ("max_load_n", "max_force_n", "max_print_time_min")
                    if type(limits.get(k)) in (float, int)}
            if keep:
                result["constraints"] = keep
        # The Live observer needs the admitted profile before Equipment publishes its report.
        # Keep configuration, connection details and QM inputs out of the compact payload.
        trial = spec.get("qm100t_trial")
        devices = spec.get("experiment_devices")
        profile = (spec.get("equipment_profile_id")
                   or (trial.get("profile_id") if isinstance(trial, dict) else None)
                   or (devices.get("utm") if isinstance(devices, dict) else None))
        if isinstance(profile, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", profile):
            result["equipment_profile_id"] = profile
        return result

    @classmethod
    def _planning_display_artifacts(cls, artifacts: Any) -> dict[str, Any]:
        """Keep artifact links but drop filesystem/debug payloads from chat snapshots."""
        if not isinstance(artifacts, dict):
            return {}
        keys = (
            "preview_url",
            "stl_url",
            "experiment_spec_url",
            "contour_url",
            "report_url",
            "gcode_url",
            "download_url",
            "preview_path",
            "stl_path",
            "experiment_spec_path",
        )
        compact = {key: artifacts.get(key) for key in keys if artifacts.get(key)}
        return compact

    @classmethod
    def _planning_display_artifact_pair(cls, pair: Any) -> dict[str, Any]:
        if not isinstance(pair, dict):
            return {}
        compact: dict[str, Any] = {}
        for key in ("previous", "next"):
            item = pair.get(key) if isinstance(pair.get(key), dict) else {}
            if not item:
                continue
            compact[key] = {
                "label": item.get("label") or ("Previous shape" if key == "previous" else "Next shape"),
                "artifacts": cls._planning_display_artifacts(item.get("artifacts")),
                "experiment_spec": cls._planning_display_spec(item.get("experiment_spec")),
            }
        return compact

    @classmethod
    def _planning_display_bo_result(cls, bo_result: Any) -> dict[str, Any]:
        """Keep only BO fields needed for operator-facing Live GUI summaries."""
        if not isinstance(bo_result, dict):
            return {}
        compact: dict[str, Any] = {}
        lhs_visualization = cls._lhs_visualization_from_result(bo_result)
        if lhs_visualization:
            compact["lhs_visualization"] = compact_runtime_payload(lhs_visualization)
        visualization = cls._bo_visualization_from_result(bo_result)
        if visualization:
            compact["visualization"] = compact_runtime_payload(visualization)
        for key in (
            "ok", "run_id", "experiment_id", "failure_code",
            "strategy",
            "benchmark_strategy",
            "acquisition",
            "status",
            "summary",
            "budget",
            "bo_backend",
            "optimization_phase",
            "backend_active",
            "selection_rule",
            "failure_penalty",
        ):
            if key in bo_result:
                value = bo_result.get(key)
                compact[key] = value[:500] if isinstance(value, str) else value
        search = bo_result.get("catalog_search")
        if isinstance(search, dict):
            compact["catalog_search"] = cls._planning_scalar_summary(search, keys=(
                "parameter", "bounds", "unit", "kind", "phase", "index", "initial_design_size", "search_id", "seed"))
            projection = bo_result.get("projection")
            if (isinstance(projection, dict) and projection.get("parameter") == search.get("parameter")
                    and bo_result.get("optimization_phase") == "propose_design"):
                compact["projection"] = {"parameter": projection["parameter"], "mode": projection.get("mode"), **{
                    axis: list(values) for axis in ("x", "mean", "lower_95", "upper_95")
                    if isinstance(values := projection.get(axis), list)
                    and 2 <= len(values) <= 128 and all(type(v) in (int, float) for v in values)}}
        if isinstance(search, dict) or bo_result.get("optimization_phase") in {"final_report", "awaiting_observations", "scheduled_design"}:
            decision = bo_result.get("decision") or {}
            compact["decision"] = cls._planning_scalar_summary(decision, keys=("assessment", "pending_specimens"))
            if isinstance(decision.get("design_only"), dict):
                compact["decision"]["design_only"] = cls._planning_scalar_summary(
                    decision["design_only"], keys=("seed", "cell_size_mm", "wall_thickness_mm", "used_as_training_point"))
            integrity = bo_result.get("observation_integrity") or {}
            compact["observation_integrity"] = cls._planning_scalar_summary(
                integrity, keys=("accepted_count", "rejected_count", "objective_hash"))
            fields = ("ordinal", "observation_id", "metric_name", "unit", "fidelity", "variable", "value")
            for key in ("catalog_observation", "best_observation"):
                if isinstance(bo_result.get(key), dict):
                    compact[key] = cls._planning_scalar_summary(bo_result[key], keys=fields)
            if isinstance(bo_result.get("observations"), list):
                compact["observations"] = [cls._planning_scalar_summary(row, keys=fields)
                                           for row in bo_result["observations"][:100]
                                           if isinstance(row, dict) and row.get("observation_id")]
        initial_design = bo_result.get("initial_design") if isinstance(bo_result.get("initial_design"), dict) else {}
        if initial_design:
            compact["initial_design"] = {
                key: initial_design.get(key)
                for key in ("sampler", "completed", "target", "next_index", "seed", "status")
                if key in initial_design
            }
        for key in ("recommendation", "next_design_request", "prior_summary"):
            if isinstance(bo_result.get(key), dict):
                compact[key] = compact_runtime_payload(bo_result.get(key))
        reasoning = bo_result.get("reasoning") if isinstance(bo_result.get("reasoning"), dict) else {}
        if reasoning:
            compact["reasoning"] = cls._planning_scalar_summary(reasoning, keys=("source", "preference", "rationale", "recommendation"))
        artifacts = bo_result.get("artifacts") if isinstance(bo_result.get("artifacts"), dict) else {}
        if artifacts:
            compact["artifacts"] = cls._planning_scalar_summary(artifacts)
        benchmark = bo_result.get("benchmark") if isinstance(bo_result.get("benchmark"), dict) else {}
        if benchmark:
            compact["benchmark"] = cls._planning_scalar_summary(benchmark, keys=("strategy", "acquisition", "best_score", "iteration_count", "budget", "ok"))
            strategies = cls._bo_strategies_from_result(bo_result)
            if strategies:
                compact["benchmark"]["strategies"] = {
                    str(name): cls._planning_display_bo_strategy(payload)
                    for name, payload in strategies.items()
                    if isinstance(payload, dict)
                }
        ranking = bo_result.get("candidate_ranking")
        if isinstance(ranking, list):
            compact["candidate_ranking"] = [compact_runtime_payload(item) for item in ranking[:3] if isinstance(item, dict)]
        return compact

    @classmethod
    def _planning_display_bo_strategy(cls, payload: dict[str, Any]) -> dict[str, Any]:
        """Preserve the compact BO curve and acquisition trace needed by Live GUI plots."""
        compact = cls._planning_scalar_summary(
            payload,
            keys=("strategy", "acquisition", "best_score", "iteration_count", "budget", "backend_active"),
        )
        curve = payload.get("curve")
        if isinstance(curve, list):
            compact["curve"] = [
                cls._planning_scalar_summary(item, keys=("step", "best_score", "score", "candidate_id"))
                for item in curve[-24:]
                if isinstance(item, dict)
            ]
        surrogate_trace = payload.get("surrogate_trace")
        if isinstance(surrogate_trace, list):
            trace: list[dict[str, Any]] = []
            for item in surrogate_trace[-24:]:
                if not isinstance(item, dict):
                    continue
                entry = cls._planning_scalar_summary(
                    item,
                    keys=("iteration", "acquisition", "acquisition_value", "score", "candidate_id"),
                )
                selected = item.get("selected") if isinstance(item.get("selected"), dict) else {}
                if selected:
                    entry["selected"] = cls._planning_scalar_summary(
                        selected,
                        keys=("acquisition_value", "source_strategy", "parameters"),
                    )
                trace.append(entry)
            compact["surrogate_trace"] = trace
        return compact

    @classmethod
    def _compact_planning_message_for_display(cls, entry: dict[str, Any]) -> dict[str, Any]:
        """Build the small message object returned to the browser on every refresh."""
        if not isinstance(entry, dict):
            return {}
        entry = {**entry, **cls._classify_planning_message(entry)}
        scalar_keys = (
            "live_route_revision",
            "live_run_id",
            "next_design_preview",
            "role",
            "content",
            "timestamp",
            "ok",
            "schema",
            "message_type",
            "message_class",
            "surface",
            "visibility",
            "event_type",
            "event_fields",
            "agent_id",
            "severity",
            "message_id",
            "transcript_index",
            "cycle_index",
            "total_cycles",
            *OPERATOR_FLAGS,
            "missing_design_inputs",
            "pendingReasoning",
            "reasoning",
            "command_id",
            "program_id",
            "check_id",
            "shielded_tool",
            "decision",
            "reason_code",
            "risk_score",
            "signal_id",
            "zone_id",
            "confidence",
            "stability_ms",
            "windows_host",
            "data_file_ref",
            "failure_code",
        )
        compact = {key: entry.get(key) for key in scalar_keys if key in entry}
        if ("research_advice" not in entry and isinstance(compact.get("content"), str)
                and len(compact["content"]) > 1800):
            compact["content"] = compact["content"][:1800] + "..."
        if isinstance(compact.get("reasoning"), str) and len(compact["reasoning"]) > 1200:
            compact["reasoning"] = compact["reasoning"][:1200] + "..."
        model = str(entry.get("model") or "")
        if model:
            compact["model"] = model.splitlines()[0][:140]
        if "experiment_spec" in entry:
            compact["experiment_spec"] = cls._planning_display_spec(entry.get("experiment_spec"))
        if "artifacts" in entry:
            compact["artifacts"] = cls._planning_display_artifacts(entry.get("artifacts"))
        if "specimen_artifacts" in entry:
            compact["specimen_artifacts"] = cls._planning_display_artifacts(entry.get("specimen_artifacts"))
        if "fem_artifacts" in entry:
            compact["fem_artifacts"] = cls._planning_display_artifacts(entry.get("fem_artifacts"))
        if "artifact_pair" in entry:
            compact["artifact_pair"] = cls._planning_display_artifact_pair(entry.get("artifact_pair"))
        if "specimen" in entry:
            compact["specimen"] = cls._planning_display_specimen_result(entry.get("specimen"))
        if "bo_result" in entry:
            compact["bo_result"] = cls._planning_display_bo_result(entry.get("bo_result"))
        if "analysis" in entry:
            analysis = entry.get("analysis") if isinstance(entry.get("analysis"), dict) else {}
            compact["analysis"] = cls._planning_display_analysis(analysis)
        compact.update(cls._planning_knowledge_metadata(entry))
        if compact.get("research_advice_ref"):
            from app.research_advice import render
            compact["content"] = render(entry["research_advice"])
        elif compact.get("research_advice_unavailable"):
            compact["content"] = "The stored recommendation could not be verified."
        # Agent reports can use state.run_metadata; avoid shipping bulky per-message internals every poll.
        for key in (
            "module_runtime",
            "equipment_runtime_event",
            "macro_command",
            "equipment_result",
            "data_ledger",
            "data_acquisition",
            "visual_assertion",
            "physical_cross_check",
            "recovery",
            "handoff_packet",
            "vision_signal",
            "vision_cross_check_event",
            "guardian_gate",
        ):
            value = entry.get(key)
            if isinstance(value, dict):
                compact[key] = compact_runtime_payload(value)
            elif isinstance(value, list):
                compact[key] = compact_runtime_payload(value[:12])
        return compact

    @classmethod
    def _compact_planning_payload(cls, value: Any, *, depth: int = 0) -> Any:
        """Trim bulky nested runtime payloads before sending repeated Live GUI snapshots."""
        large_context_keys = {
            "source_stage_context",
            "handoff_packet",
            "utm_data_ready",
            "prior_evaluations",
            "raw_trace",
            "raw_events",
            "full_payload",
            "full_context",
        }
        if depth >= 6:
            if isinstance(value, dict):
                return {"_truncated": "depth_limit", "keys": list(value.keys())[:16]}
            if isinstance(value, list):
                return {"_truncated": "depth_limit", "items": len(value)}
            text = str(value)
            return text[:300] + "..." if len(text) > 300 else value
        if isinstance(value, dict):
            compact: dict[str, Any] = {}
            for key, child in value.items():
                key_text = str(key)
                if key_text in large_context_keys:
                    compact[key_text] = {
                        "_omitted": "large_runtime_context",
                        "type": type(child).__name__,
                        "keys": list(child.keys())[:16] if isinstance(child, dict) else None,
                        "items": len(child) if isinstance(child, (dict, list)) else None,
                    }
                    continue
                compact[key_text] = cls._compact_planning_payload(child, depth=depth + 1)
            return compact
        if isinstance(value, list):
            limit = 24
            items = [cls._compact_planning_payload(item, depth=depth + 1) for item in value[:limit]]
            if len(value) > limit:
                items.append({"_truncated_items": len(value) - limit})
            return items
        if isinstance(value, str) and len(value) > 4000:
            return value[:4000] + "..."
        return value

    @classmethod
    def _planning_scalar_summary(cls, value: Any, *, keys: tuple[str, ...] = ()) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {}
        default_keys = (
            "schema", "status", "ok", "summary", "decision", "reason", "reason_code",
            "failure_code", "candidate_id", "specimen_id", "geometry_type", "objective_score",
            "uncertainty", "score", "risk_score", "created_at", "artifact_path", "report_url",
            "preview_url", "stl_url", "gcode_path", "result_file", "linux_path",
            "incident_id", "alert_id", "device_class", "component", "severity",
            "blocks_workflow", "requires_ack", "corrective_action", "lifecycle", "resolved_at",
        )
        out: dict[str, Any] = {}
        for key in (*default_keys, *keys):
            if key not in value:
                continue
            item = value.get(key)
            if isinstance(item, str):
                out[key] = item[:500]
            elif isinstance(item, (int, float, bool)) or item is None:
                out[key] = item
            elif isinstance(item, list):
                out[key] = item[:6]
            elif isinstance(item, dict):
                out[key] = {str(k): v for k, v in list(item.items())[:12] if isinstance(v, (str, int, float, bool)) or v is None}
        return out

    @classmethod
    def _planning_list_summary(cls, value: Any, limit: int = 4) -> list[Any]:
        if not isinstance(value, list):
            return []
        return [cls._planning_scalar_summary(item) if isinstance(item, dict) else item for item in value[-limit:]]

    @classmethod
    def _compact_planning_run_metadata(cls, metadata: Any) -> dict[str, Any]:
        """Return a Live-GUI-sized run_metadata allowlist.

        The full runtime metadata can contain repeated STL/FEM/BO/history payloads.
        Live polling must never serialize those raw structures on every refresh.
        """
        if not isinstance(metadata, dict):
            return {}

        skip_keys = {
            "latest_vision_observation",
            "vision_vision_report",
            "manipulation_manipulation_report",
            "specimen_fabrication_report",
            "equipment_handoff_packet",
            "module_runtime",
            "module_step_trace",
            "module_step_results",
            "workspace_runtime_events",
            "runtime_artifacts",
            "raw_trace",
            "raw_events",
            "source_stage_context",
            "full_context",
            "full_payload",
            "raw_input_sidecar",
            "stl_text",
            "stl_bytes",
            "mesh_vertices",
            "mesh_faces",
        }
        allow_keys = {
            "live_presentation_id",
            "active_safety_sources",
            "pending_specimen_input",
            "printer_wait_recovery",
            "planning_cycle_contract",
            "run_clock",
            "mission_contract",
            "latest_mission_contract",
            "latest_orchestration_plan",
            "latest_orchestrator_followup",
            "latest_orchestrator_decision",
            "latest_orchestrator_handoff",
            "latest_orchestrator_control_plane",
            "latest_orchestrator_parallel_checks",
            "latest_operator_followup",
            "operator_followup_context",
            "latest_loop_reflection",
            "design_report",
            "latest_design_agent_report",
            "design_candidate",
            "fabrication_report",
            "latest_specimen_agent_report",
            "specimen_result",
            "specimen_execution",
            "specimen_fabricated",
            "vision_report",
            "latest_vision_agent_report",
            "latest_active_cam_artifact",
            "latest_utm_completion_artifact",
            "vision_signal",
            "vision_operator_intervention",
            "pending_operator_teleop_handoff",
            "operator_teleop_handoff",
            "manipulation_report",
            "latest_manipulation_agent_report",
            "manipulation_result",
            "manipulation_execution",
            "initial_manipulation_execution",
            "utm_verifications",
            "utm_clear_execution",
            "utm_clear_requirement",
            "utm_clear_next_stage",
            "guardian_recovery_wait",
            "robot_task_result",
            "equipment_report",
            "equipment_result",
            "equipment_handoff",
            "utm_data_ready",
            "latest_analysis",
            "knowledge",
            "knowledge_report",
            "knowledge_context",
            "bo_agent",
            "lhs_visualization",
            "lhs_visualization_steps",
            "bo_visualization",
            "bo_initial_design",
            "bo_recommended_constraints",
            "next_design_request",
            "orchestrator_design_contract",
            "guardian",
            "latest_guardian_gate",
            "latest_guardian_gate_decision",
            "latest_guardian_decision",
            "safe_stop_verified",
            "guardian_health_observation",
            "safe_stop_confirmed",
            "safety_budget",
            "risk_budget",
            "runtime_approvals",
            "approval_blocked_stage",
            "approval_rejection",
            "active_module_step",
            "runtime_graph",
            "backend",
            "mode",
            "active_models",
            "inference_backend",
        }
        list_limits = {
            "orchestration_plans": 4,
            "handoff_packets": 3,
            "orchestrator_handoff_packets": 3,
            "orchestrator_followups": 4,
            "orchestrator_decision_register": 30,
            "loop_reflections": 6,
            "orchestrator_parallel_checks": 4,
            "operator_followup_queue": 8,
            "operator_followups": 8,
            "tool_call_records": 6,
            "incident_records": 6,
            "hardware_alerts": 6,
            "corrective_actions": 12,
            "guardian_contracts": 4,
            "guardian_gates": 6,
            "guardian_approval_queue": 20,
        }

        compact: dict[str, Any] = {}
        # Preserve small delivery receipts before stripping heavyweight agent payloads.
        # Do not traverse historical checkpoints or nested input contexts.
        receipts: dict[str, dict[str, Any]] = {}
        receipt_seen: set[int] = set()
        receipt_budget = 8192
        def collect_delivery(value: Any, depth: int = 0) -> None:
            nonlocal receipt_budget
            if depth > 10 or receipt_budget <= 0 or not isinstance(value, (dict, list)):
                return
            if id(value) in receipt_seen:
                return
            receipt_seen.add(id(value))
            receipt_budget -= 1
            if isinstance(value, list):
                for item in value[-64:]:
                    collect_delivery(item, depth + 1)
            elif isinstance(value, dict):
                delivery = value.get("knowledge_delivery")
                if isinstance(delivery, dict) and delivery.get("consumer_binding"):
                    fields = ("consumer_binding", "run_id", "loop_id", "attempt_id", "request_id",
                              "receipt_id", "decision_id", "stage", "status", "use_status",
                              "citation_ids", "used_citation_ids", "created_at", "updated_at", "as_of")
                    receipt = {key: deepcopy(delivery[key]) for key in fields if key in delivery}
                    identity = str(delivery.get("receipt_id") or delivery.get("request_id") or
                                   (delivery.get("consumer_binding"), delivery.get("run_id"), delivery.get("loop_id")))
                    receipts[identity] = {"knowledge_delivery": receipt}
                for key, item in value.items():
                    if key not in {"knowledge_delivery", "context", "scope", "trace", "request_payload", "source_stage_context",
                                   "raw_trace", "raw_events", "full_context", "full_payload", "prior_evaluations",
                                   "mesh_vertices", "mesh_faces", "stl_bytes", "orchestrator_checkpoints"}:
                        collect_delivery(item, depth + 1)
        collect_delivery(metadata.get("knowledge_delivery_receipts"))
        # Current agent receipts take priority over historical reports.
        for key, value in metadata.items():
            if key.endswith("_agent_payload"):
                collect_delivery(value)
        for key, value in metadata.items():
            if key.endswith("_agent_payload") or key in allow_keys or key.endswith("_decision_register"):
                collect_delivery(value)
        compact["knowledge_delivery_receipts"] = list(receipts.values())
        resume = metadata.get(PLANNING_RESUME_CONTEXT_KEY)
        if isinstance(resume, dict) and resume.get("kind") == "planning_cycle_series":
            compact["planning_resume_context"] = {
                key: resume[key] for key in ("kind", "cycle_index", "total_cycles", "phase") if key in resume
            }
        for key, value in metadata.items():
            key_text = str(key)
            if key_text in skip_keys or key_text.endswith("_agent_payload"):
                continue
            include = key_text in allow_keys or key_text in list_limits or key_text.endswith("_handoff_packet") or key_text.endswith("_decision_register") or key_text.endswith("_metrics")
            if not include:
                continue
            if key_text in list_limits and isinstance(value, list):
                report_keys = {
                    "guardian_approval_queue": ("approval_id", "run_id", "stage", "title"),
                    "tool_call_records": ("record_id", "call_id", "run_id", "stage", "tool", "guardian_decision", "guardian_reason_code"),
                    "orchestrator_decision_register": ("run_id", "decision_id", "approval_id", "authority",
                                                       "loop_id", "stage", "selected", "rationale"),
                    "incident_records": ("run_id", "source", "stage", "risk_class", "loop_id", "message", *OPERATOR_FLAGS),
                    "hardware_alerts": ("run_id", "stage", "loop_id", "device_id", "tool", "message",
                                        "last_seen_at", "repeat_count"),
                }.get(key_text, ())
                compact[key_text] = [
                    cls._planning_scalar_summary(item, keys=report_keys) if isinstance(item, dict) else item
                    for item in value[-list_limits[key_text]:]
                ]
                continue
            if key_text == "design_report" and isinstance(value, dict) and value.get("evaluation_semantics") == "evidence_based_v1":
                compact[key_text] = {**cls._planning_scalar_summary(value),
                    **{key: compact_runtime_payload(value[key]) for key in
                       ("design_evaluation", "handoff_to_specimen", "objective") if key in value}}
                if isinstance(value.get("design_decision"), dict):
                    compact[key_text]["design_decision"] = {key: item for key, item in value["design_decision"].items()
                                                            if key != "trace"}
                continue
            if key_text in {
                "design_report", "fabrication_report", "vision_report", "manipulation_report",
                "equipment_report", "equipment_result", "equipment_handoff", "utm_data_ready",
                "latest_analysis", "guardian", "latest_guardian_gate", "latest_guardian_gate_decision",
                "latest_guardian_decision", "latest_orchestrator_parallel_checks",
            } and isinstance(value, dict):
                compact[key_text] = cls._planning_scalar_summary(value)
                continue
            if key_text == "runtime_graph" and isinstance(value, dict):
                compact[key_text] = {k: value[k] for k in ("graph_id", "graph_hash", "graph_version",
                    "graph_version_id", "primary", "experiment") if k in value}
                continue
            compact[key_text] = compact_runtime_payload(value)

        if isinstance(compact.get("last_stage_payload"), dict):
            payload = compact["last_stage_payload"]
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            compact["last_stage_payload"] = {
                "stage": payload.get("stage"),
                "data_keys": sorted(str(key) for key in data.keys())[:40],
            }
        if isinstance(metadata.get("last_stage_payload"), dict) and "last_stage_payload" not in compact:
            payload = metadata.get("last_stage_payload") or {}
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            compact["last_stage_payload"] = {
                "stage": payload.get("stage"),
                "data_keys": sorted(str(key) for key in data.keys())[:40],
            }
        if isinstance(metadata.get("specimen_result"), dict):
            compact["specimen_result"] = cls._planning_display_specimen_result(metadata.get("specimen_result"))
        if isinstance(metadata.get("bo_agent"), dict):
            compact["bo_agent"] = cls._planning_display_bo_result(metadata.get("bo_agent"))
        if isinstance(metadata.get("knowledge"), dict):
            knowledge = metadata.get("knowledge")
            compact["knowledge"] = cls._select_runtime_fields(
                compact_runtime_payload(knowledge),
                (
                    "retrieval_coverage",
                    "local_chunks",
                    "web_results",
                    "failure_pattern_count",
                    "success_pattern_count",
                    "agent_performance_count",
                    "evolution_pack_count",
                    "graph_backend_status",
                    "artifact_paths",
                    "knowledge_report",
                    "evolution_proposal",
                ),
            )
        if isinstance(metadata.get("workcell"), dict):
            compact["workcell"] = cls._select_runtime_fields(metadata["workcell"],
                ("run_id", "id", "stage", "status", "reason", "at"))
        # Keep the small event tails intact. An unresolved incident can outlive
        # both the event page and the six most recent records. Retain only the
        # display fields, never the connection identity or raw device response.
        prior = {}
        for key, identity in (("incident_records", "incident_id"), ("hardware_alerts", "alert_id")):
            records = metadata.get(key)
            if not isinstance(records, list):
                continue
            fields = (identity, "source", "run_id", "loop_id", "stage", "status", "lifecycle",
                      "severity", "reason_code", "failure_code", "device_id", "device_class", "tool",
                      "message", "summary", "created_at", "last_seen_at", "repeat_count",
                      "resolved_at", *OPERATOR_FLAGS)
            older = [row for row in records[:-list_limits[key]] if isinstance(row, dict) and row.get(identity)]
            retained = [row for row in older if (row.get("lifecycle") or row.get("status")) in
                        ("active", "blocked", "open", "pending") or row.get("resolved_at")]
            if retained:
                prior[key] = [{field: value[:500] if isinstance(value, str) else value for field in fields
                               if isinstance(value := row.get(field), (str, int, float, bool))}
                              for row in retained]
        if prior:
            compact["attention_history"] = prior
        if isinstance(metadata.get("guardian_gates"), list):
            from policies.guardian_condition import open_blocker
            gates = metadata["guardian_gates"]
            older_holds = [row for row in gates[:-20] if isinstance(row, dict) and open_blocker(row)]
            # Tool calls can displace all warning gates from the Live window.
            # Keep only the fields needed to correlate a notice or a verified resolution.
            incidents = metadata.get("incident_records")
            if isinstance(incidents, list) and len(gates) > 20:
                ids = {item["incident_id"] for item in incidents if isinstance(item, dict)
                       and item.get("source") == "guardian_gate" and isinstance(item.get("incident_id"), str)}
                linked = [g for g in gates[:-20] if isinstance(g, dict) and isinstance(g.get("gate_id"), str)]
                targets = {a["resolved_by"] for g in linked if g["gate_id"] in ids
                           and isinstance(a := g.get("audit_log"), dict) and a.get("lifecycle") == "resolved"
                           and isinstance(a.get("resolved_by"), str)}
                fields = ("gate_id", "run_id", "experiment_id", "loop_id", "stage", "phase",
                          "decision", "reason_code", "ok_for_next_stage", "ok_for_bo", "created_at",
                          "status", "severity", *OPERATOR_FLAGS)
                history = []
                for gate in linked:
                    if gate["gate_id"] not in ids and gate["gate_id"] not in targets:
                        continue
                    row = cls._select_runtime_fields(gate, fields)
                    row["audit_log"] = cls._select_runtime_fields(gate.get("audit_log"),
                        ("lifecycle", "resolved_by", "resolved_at"))
                    if isinstance(gate.get("alarms"), list):
                        row["alarms"] = [cls._select_runtime_fields(a, ("reason_code", "severity", *OPERATOR_FLAGS))
                                         for a in gate["alarms"]]
                    history.append(row)
                if history:
                    compact["guardian_attention_gates"] = history
            compact["guardian_gates"] = [
                cls._select_runtime_fields(item, ("gate_id", "run_id", "experiment_id", "loop_id", "stage", "phase",
                    "agent", "tool", "action", "audit_log", "decision", "reason_code", "risk_score", "risk_vector",
                    "alarms", "ok_for_next_stage", "ok_for_bo", "created_at", "status", "severity", *OPERATOR_FLAGS))
                for item in [*older_holds, *gates[-20:]]
                if isinstance(item, dict)
            ]
        return compact

    @classmethod
    def _compact_planning_state_for_display(cls, state_json: Any) -> dict[str, Any]:
        """Return only the state fields the Live GUI needs on frequent refreshes."""
        if not isinstance(state_json, dict):
            return {}
        metadata = state_json.get("run_metadata") if isinstance(state_json.get("run_metadata"), dict) else {}
        compact_metadata = cls._compact_planning_run_metadata(metadata)
        from policies.guardian_usage import observed
        compact_metadata["guardian_observed"] = observed(state_json)
        if "live_presentation_id" in compact_metadata:
            compact_metadata["live_presentation_facts"] = current_facts(state_json)
        axes = observation_axes(metadata.get("live_presentation"), state_json.get("run_id"))
        evaluations = state_json.get("experiment_evaluations") if isinstance(state_json.get("experiment_evaluations"), list) else []
        agent_status = state_json.get("agent_status") if isinstance(state_json.get("agent_status"), dict) else {}
        return {
            "run_id": state_json.get("run_id", ""),
            "experiment_id": state_json.get("experiment_id", ""),
            "mode": state_json.get("mode", ""),
            "stage": state_json.get("stage", ""),
            "active_goal": state_json.get("active_goal", ""),
            "device_health": compact_runtime_payload(state_json.get("device_health", {})),
            "current_experiment_spec": cls._planning_display_spec(state_json.get("current_experiment_spec")),
            "current_experiment_objective": compact_runtime_payload(state_json.get("current_experiment_objective", {})),
            # Candidate comparisons need identity, units and producer, not raw
            # curves/artifacts. The generic last-three scalar summary drops
            # those fields and makes completed experiments look unassessed.
            "experiment_evaluations": [
                {
                    **cls._planning_scalar_summary(item, keys=("run_id", "source", "tool", "fidelity", "specimen_id")),
                    "objective": cls._select_runtime_fields(item.get("objective", {}), ("metric_name", "unit", "name")),
                    "specimen_geometry": cls._select_runtime_fields(item.get("specimen_geometry", {}), ("mass_g", "mass_source", "mass_evidence")),
                    "parameters": observation_parameters(item, axes),
                }
                for item in evaluations[-256:] if isinstance(item, dict)
            ],
            "active_session_id": state_json.get("active_session_id", ""),
            "latest_observations": cls._planning_scalar_summary(state_json.get("latest_observations", {})),
            "latest_analysis": cls._planning_scalar_summary(state_json.get("latest_analysis", {})),
            "retry_counters": compact_runtime_payload(state_json.get("retry_counters", {})),
            "run_metadata": compact_metadata,
            "agent_status": compact_runtime_payload(agent_status),
            "fault_injection": compact_runtime_payload(state_json.get("fault_injection", {})),
            "is_paused": bool(state_json.get("is_paused", False)),
            "stop_requested": bool(state_json.get("stop_requested", False)),
            "safe_stop_requested": bool(state_json.get("safe_stop_requested", False)),
            "emergency_stop_requested": bool(state_json.get("emergency_stop_requested", False)),
            "loop_count": state_json.get("loop_count", 0),
        }
