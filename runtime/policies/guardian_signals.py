"""Collect alarms from state, tool and observation evidence."""

from __future__ import annotations

from typing import Any
from policies.graph_review import NOTICE, UNVERIFIED
from policies.guardian_risk import _alarm, _map_reason_code, _normalize_severity
from policies.guardian_filters import (
    _bool_any,
    _candidate_parameters,
    _has_any,
    _is_non_actuating,
    _runtime_mode,
)


PHYSICAL_STAGES = {"specimen", "vision", "manipulation", "equipment"}
TERMINAL_FAILURE_STATUSES = {"blocked", "failed", "fail", "error", "critical", "not_enabled"}
WARNING_STATUSES = {"warning", "warn", "degraded"}
ACTION_SHIELDED_TOOLS = {
    "experiment.evaluate",
    "printer.prepare",
    "printer.start",
    "printer.auto_eject",
    "lerobot.rollout.start",
    "lerobot.rollout_start",
    "robot.pick_place",
    "lerobot.manipulation.start",
    "lerobot.manipulation.prepare_service",
    "equipment.pyautogui.run",
    "utm.run_protocol",
    "graph.active_config.activate",
    "knowledge.memory.commit",
}


def tool_requires_action_shield(tool: str) -> bool:
    """Return True when a tool has physical, persistent, or runtime-mutating side effects."""
    name = str(tool or "").strip()
    if name in {"lerobot.rollout.stop", "lerobot.rollout.status", "lerobot.replay.stop", "lerobot.replay.status"}:
        return False
    if name == "lerobot.replay.start":
        return True
    if name in ACTION_SHIELDED_TOOLS:
        return True
    return name.startswith(("lerobot.rollout.", "printer.", "graph.active_config."))


def _resolved_mesh_check(receipt: dict[str, Any]) -> dict[str, Any] | None:
    """Identify only the superseded component count, leaving every other signal active."""
    from workspaces.design.meshing import BOUNDARY_FRAGMENT_MAX_FRACTION

    try:
        metadata = receipt["provider_metadata"]
        previous = metadata["legacy"]["serialized_mesh_cleanup"]["final_validation"]
        cleanup = metadata["boundary_cleanup"]
        current = receipt["checks"]
        before = receipt["artifacts"]["original_stl"]["sha256"]
        after = receipt["artifacts"]["stl"]["sha256"]
        removed = cleanup["removed_components"]
        fraction = cleanup["removed_volume_fraction"]
        if (receipt["ok"] is True and receipt["final_geometry_valid"] is True
                and receipt["quality"] == receipt["request"]["quality"] == "final"
                and receipt["request"]["boundary_cleanup"] is True
                and cleanup["status"] == "removed" and cleanup["policy"] == "tiny_boundary_fragments_v1"
                and type(removed) is int and removed > 0 and type(fraction) in (int, float)
                and 0 < fraction <= cleanup["max_removed_volume_fraction"] == BOUNDARY_FRAGMENT_MAX_FRACTION
                and all(isinstance(d, str) and len(d) == 64 and not set(d) - set("0123456789abcdef")
                        for d in (before, after))
                and before != after and previous["stl_sha256"] == before and current["stl_sha256"] == after
                and previous["ok"] is False and previous["reject_reasons"] == ["disconnected_components"]
                and previous["watertight"] is True and previous["disconnected_components"] == removed + 1
                and current["ok"] is True and current["watertight"] is True and current["within_envelope"] is True
                and current["disconnected_components"] == 1 and current["stl_reload"] == "passed"
                and current["provider_validation"]["ok"] is True and current["reject_reasons"] == []):
            return previous
    except (KeyError, TypeError):
        pass
    return None


def _repeated_knowledge_peak(payload: dict[str, Any], summary: dict[str, Any]) -> bool:
    """Match a completed scoring window whose sole quality warning is already a Knowledge failure tag."""
    try:
        knowledge = payload["knowledge"]
        memory = knowledge["knowledge_report"]["experiment_memory"]
        metrics = memory["metrics"]
        quality = memory["quality"]
        tags = ["peak_at_curve_boundary"]
        # A separate diagnostic, changed schema or incomplete window keeps the generic alarm.
        return (
            memory["schema_version"] == "experiment_knowledge_v1"
            and metrics["curve_quality"] is summary
            and knowledge["failure_tags"] == quality["warnings"] == summary["warnings"] == tags
            and quality["ok_for_bo"] is False and quality["exclusion_reasons"] == ["failure_tags"]
            and metrics["peak_force_limit_reached"] is True and metrics["energy_absorption_limit_reached"] is True
            and summary.keys() == {"ok", "point_count", "warnings", "monotonic_displacement_ratio",
                                   "planned_end_displacement_mm", "measured_end_travel_mm", "peak_at_planned_end"}
            and type(summary["point_count"]) is int and summary["point_count"] >= 10
            and type(summary["monotonic_displacement_ratio"]) in (float, int)
            and 0.95 <= summary["monotonic_displacement_ratio"] <= 1.0
            and summary["peak_at_planned_end"] is False and summary["planned_end_displacement_mm"] is None
            and type(summary["measured_end_travel_mm"]) in (float, int)
            and 0 < summary["measured_end_travel_mm"] == metrics["full_curve_displacement_at_peak_mm"]
        )
    except (KeyError, TypeError):
        return False


# Current alarms are projected separately from these retained records.
_AUDIT_KEYS = frozenset({
    "history", "historical_logs", "audit_log", "incident_records",
    "previous_attempts", "prior_attempts", "retry_history", "execution_history",
})


def _collect_alarm_signals(payload: dict[str, Any]) -> list[dict[str, Any]]:
    alarms: list[dict[str, Any]] = []

    def add(reason: str, severity: str, message: str, path: str) -> None:
        clean_message = str(message or reason).strip()
        if not clean_message:
            return
        alarms.append(
            {
                "reason_code": _map_reason_code(reason or clean_message),
                "severity": _normalize_severity(severity),
                "message": clean_message,
                "source_path": path,
            }
        )

    def walk(value: Any, path: str, *, passive_vision: bool = False, previous_check=None, advisory: bool = False) -> None:
        if (isinstance(value, dict) and value.get('schema') == 'hardware_alert.v1'
                and value.get('lifecycle') == 'resolved' and value.get('resolution')
                and value.get('blocks_workflow') is False):
            return  # Audited history must not become a new payload alarm.
        if isinstance(value, dict):
            if value.get("schema") == "ax4lab.geometry_receipt.v1":
                previous_check = _resolved_mesh_check(value)
            # Knowledge retains Guardian history for retrieval and audit. Only
            # its explicitly projected active hardware alerts are current gate
            # inputs; replaying incident/gate history would manufacture a new
            # alarm on every Knowledge pass.
            if value.get("schema") == "guardian_incident_evidence.v1":
                current_fields = {
                    key: value[key]
                    for key in (
                        "failure_code",
                        "error_code",
                        "incident_code",
                        "requires_operator_input",
                        "requires_connection_info",
                        "requires_human_approval",
                        "requires_approval",
                        "blocks_workflow",
                        "safe_stop_recommended",
                    )
                    if key in value
                }
                if current_fields:
                    walk(current_fields, f"{path}.current")
                walk(value.get("active_hardware_alerts", []), f"{path}.active_hardware_alerts")
                return
            # Optional Equipment observers are diagnostic, not mandatory gates.
            # Keep their unavailable-link evidence, without masking safety signals.
            if value.get("phase") == "vision":
                passive_vision = (
                    value.get("kind") == "vision_observation"
                    and value.get("blocking") is False
                )
            if value.get("blocking") is True or value.get("blocks_workflow") is True or value.get("kind") == "vision_gate":
                advisory = False
            elif value.get("blocking") is False and value.get("phase") != "vision":
                advisory = True
            status = str(value.get("status") or value.get("handoff_status") or value.get("guardian_status") or "").strip().lower()
            failure = value.get("failure_code") or value.get("error_code") or value.get("incident_code")
            message = str(value.get("message") or value.get("error") or failure or status or "")
            if failure:
                severity = str(value.get("severity") or ("warning" if advisory else "blocking"))
                if (passive_vision and failure in {
                        "EQUIPMENT_VISION_LINK_UNAVAILABLE", "UTM_INSUFFICIENT_TEMPORAL_EVIDENCE"}
                        and not value.get("severity")):
                    severity = "warning"
                add(str(failure), severity, message, path)
            elif status in TERMINAL_FAILURE_STATUSES:
                default_severity = "blocking" if not advisory and _is_top_level_status_path(path) else "warning"
                add(status, str(value.get("severity") or default_severity), message or status, path)
            elif status in WARNING_STATUSES:
                if (path == "payload.guardian.graph_gate_pressure" and value.get("primary_reason") == UNVERIFIED
                        and value.get("warning_gate_count") == 1 and not value.get("active_gate_count")
                        and not value.get("active_incident_count")):
                    add(UNVERIFIED, str(value.get("severity") or "warning"), NOTICE, path)
                else:
                    add(status, str(value.get("severity") or "warning"), message or status, path)
            elif value.get("ok") is False:
                # Analysis sets curve_quality.ok from the warnings below. A second
                # generic alarm adds no evidence. Preserve independent failures.
                warnings = value.get("warnings")
                curve_summary = (
                    path in {"payload.analysis.utm_metrics.curve_quality", "payload.metrics.curve_quality",
                             "payload.analysis.knowledge_payload.metrics.curve_quality",
                             "payload.knowledge_payload.metrics.curve_quality",
                             "payload.experiment_evaluation.metrics.curve_quality"}
                    and "point_count" in value and not message and not value.get("severity")
                    and isinstance(warnings, list) and any(isinstance(item, str) and item.strip() for item in warnings)
                )
                if path == "payload.knowledge.knowledge_report.experiment_memory.metrics.curve_quality":
                    curve_summary = _repeated_knowledge_peak(payload, value)
                if not curve_summary and not (value is previous_check and not message and not value.get("severity")):
                    add("RESULT_NOT_OK", str(value.get("severity") or "warning"), message or "ok=false", path)

            boolean_blockers = (
                ("requires_operator_input", "MISSING_REQUIRED_INPUT"),
                ("requires_connection_info", "MISSING_REQUIRED_INPUT"),
                ("requires_human_approval", "HUMAN_APPROVAL_REQUIRED"),
                ("requires_approval", "HUMAN_APPROVAL_REQUIRED"),
                ("blocks_workflow", "WORKFLOW_BLOCKED"),
                ("safe_stop_recommended", "SYSTEM_SAFE_STOP_RECOMMENDED"),
            )
            is_module_safety_config = path.endswith("module_runtime.safety")
            for key, reason in boolean_blockers:
                if is_module_safety_config and key in {"requires_human_approval", "requires_approval"}:
                    continue
                if value.get(key) is True:
                    severity = "critical" if key == "safe_stop_recommended" else "blocking"
                    if key in {"requires_human_approval", "requires_approval"}:
                        severity = "warning"
                    add(reason, severity, message or key, f"{path}.{key}")

            for key, items in value.items():
                key_lower = str(key).lower()
                if key_lower == "guardian_incident_failure_tags":
                    continue
                if _is_blocking_signal_key(key_lower):
                    if key_lower.endswith("blocking_reason") and status not in TERMINAL_FAILURE_STATUSES:
                        continue
                    severity = "warning" if advisory or "agent_performance_records" in path else "blocking"
                    reason_hint = "MISSING_REQUIRED_INPUT" if "missing" in key_lower or "required" in key_lower else None
                    _add_sequence_items(add, items, severity, f"{path}.{key}", reason_hint=reason_hint)
                elif _is_warning_signal_key(key_lower):
                    _add_sequence_items(add, items, "warning", f"{path}.{key}")

            confidence = value.get("confidence")
            if isinstance(confidence, (int, float)) and float(confidence) < 0.5:
                from utils.utm_area_score import is_area_projection
                if not is_area_projection(value):
                    add("VISION_CONFIDENCE_LOW", "warning", f"confidence={confidence}", f"{path}.confidence")

            for key, child in value.items():
                if key in {"raw", "raw_output", "prompt"} or key in _AUDIT_KEYS:
                    continue
                # A validated terminal decision's prompt snapshot is historical
                # input, not another execution result. Current owner outputs,
                # mandatory gates and explicit safety signals stay inspected.
                if (key == "evidence" and value.get("schema") == "equipment_decision.v1"
                        and value.get("status") == "accepted" and value.get("scope_valid") is True
                        and (value.get("request") or {}).get("tool") == "accept_workflow_result"):
                    continue
                walk(child, f"{path}.{key}" if path else str(key), previous_check=previous_check,
                     advisory=advisory or _is_warning_signal_key(str(key).lower()),
                     passive_vision=passive_vision and key in {"vision_result", "operator_attention", "evidence", "results"})
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{path}[{index}]", passive_vision=passive_vision, advisory=advisory, previous_check=previous_check)

    walk(payload, "payload")
    return alarms


def _vision_operator_intervention_alarms(
    *,
    payload: dict[str, Any],
    stage: str,
    phase: str,
) -> list[dict[str, Any]]:
    if stage != "vision" or phase != "post":
        return []
    record = payload.get("vision_operator_intervention")
    if not isinstance(record, dict):
        return []
    if (
        record.get("schema") != "vision_operator_intervention.v1"
        or record.get("reason") != "specimen_not_detected"
        or record.get("status") not in {"waiting_for_specimen", "retrying"}
    ):
        return []
    return [
        _alarm(
            "SPECIMEN_NOT_DETECTED",
            "warning",
            "A fresh vision frame is valid, but the specimen is not present in the expected workspace.",
            "payload.vision_operator_intervention",
        )
    ]


def _is_blocking_signal_key(key: str) -> bool:
    """Return True for agent-specific keys that should block or pause the workflow."""
    normalized = str(key or "").lower()
    exact = {
        "blocking_reason",
        "block_reason",
        "blocking_reasons",
        "blockers",
        "missing_fields",
        "required_missing",
        "missing_required_fields",
        "required_fields_missing",
        "issues",
        "errors",
    }
    return normalized in exact or normalized.endswith(("_blocking_reason", "_blockers", "_missing_fields", "_errors"))


def _is_warning_signal_key(key: str) -> bool:
    """Return True for agent-specific warning/risk/near-miss list keys."""
    normalized = str(key or "").lower()
    exact = {
        "warning",
        "warnings",
        "risk_flags",
        "failure_tags",
        "quality_flags",
        "near_misses",
        "alerts",
    }
    return normalized in exact or normalized.endswith(("_warning", "_warnings", "_risk_flags", "_failure_tags", "_quality_flags", "_alerts"))


def _add_sequence_items(add: Any, items: Any, severity: str, path: str, *, reason_hint: str | None = None) -> None:
    for item in items if isinstance(items, list) else [items]:
        if isinstance(item, dict):
            reason = reason_hint or item.get("failure_code") or item.get("reason_code") or item.get("code") or item.get("status") or item.get("message")
            message = item.get("message") or item.get("summary") or reason
            if reason:
                default = "warning" if item.get("blocking") is False else severity
                add(str(reason), str(item.get("severity") or default), str(message), path)
        elif isinstance(item, str) and item.strip():
            add(reason_hint or item, severity, item, path)


def _pre_tool_alarm_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the part of a proposed tool payload that should be scanned as direct alarms."""
    skip_keys = {
        "source_stage_context",
        "previous_stage_context",
        "observation",
        "guardian_gate",
        "guardian_contract",
        "guardian_decision",
        "incident_records",
        "corrective_actions",
        "vision_report",
        "vision_signal",
        "agent_signals",
    }
    return {key: value for key, value in payload.items() if key not in skip_keys}


def _tool_action_alarm_signals(
    *,
    payload: dict[str, Any],
    state: Any,
    stage: str,
    phase: str,
    tool: str,
    action: str,
) -> list[dict[str, Any]]:
    """Return deterministic pre-action alarms for side-effecting runtime tools."""
    name = str(tool or "").strip()
    if not name or not tool_requires_action_shield(name):
        return []
    if str(phase or "").lower() != "action" and not str(action or "").startswith(("pre_tool", "post_tool")):
        return []
    if str(action or "").startswith("post_tool"):
        return []

    alarms: list[dict[str, Any]] = []

    def add(reason: str, severity: str, message: str, source_path: str) -> None:
        alarms.append(_alarm(reason, severity, message, source_path))

    mode = _runtime_mode(payload=payload, state=state)
    if name == "lerobot.manipulation.prepare_service":
        actual = getattr(state, "mode", None)
        if (getattr(actual, "value", actual) != "live" or mode != "live"
                or stage != "manipulation" or not payload.get("run_id")
                or payload["run_id"] != getattr(state, "run_id", None)
                or payload.get("confirm_live_execute") is not True):
            add("HUMAN_APPROVAL_REQUIRED", "blocking", "RS startup requires reviewed Live consent", "payload.run_id")
        return alarms
    if mode != "live":
        return alarms

    if name == "lerobot.manipulation.start":
        if payload.get("confirm_live_execute") is not True:
            add("HUMAN_APPROVAL_REQUIRED", "blocking", "Live MTC execution requires operator confirmation", "payload.confirm_live_execute")
        return alarms

    if name == "lerobot.replay.start":
        if not _bool_any(payload, ("confirm_live_execute",)):
            add("HUMAN_APPROVAL_REQUIRED", "warning", "live replay requires explicit operator confirmation", "payload.confirm_live_execute")
        if not _has_any(payload, ("dataset_repo_id",)) or not _has_any(payload, ("dataset_path",)):
            add("MISSING_REQUIRED_INPUT", "blocking", "live replay requires a local recorded dataset identity", "payload.dataset_path")
        return alarms

    if _is_non_actuating(payload):
        return alarms

    if name in {"lerobot.rollout.start", "lerobot.rollout_start", "robot.pick_place"}:
        if not _bool_any(payload, ("confirm_live_execute", "operator_confirmed", "human_approved")):
            add(
                "HUMAN_APPROVAL_REQUIRED",
                "warning",
                "live robot rollout requires explicit operator confirmation before execution",
                "payload.confirm_live_execute",
            )
        if name.startswith("lerobot") and not _has_any(payload, ("policy_path", "policy_repo_id", "policy_checkpoint_path", "checkpoint_path")):
            add("ROBOT_POLICY_UNAPPROVED", "blocking", "live robot rollout requires an approved policy reference", "payload.policy")
        return alarms

    if name in {"equipment.pyautogui.run", "utm.run_protocol"}:
        if not _has_any(payload, ("program_id", "protocol_id", "macro_id")):
            add("MISSING_REQUIRED_INPUT", "blocking", "live equipment macro requires program_id/protocol_id", "payload.program_id")
        if not _bool_any(
            payload,
            (
                "confirm_live_execute",
                "confirm_execute",
                "confirm_physical_setup_safe",
                "confirm_setup_gui_execute",
                "operator_confirmed",
                "human_approved",
            ),
        ):
            add("HUMAN_APPROVAL_REQUIRED", "warning", "live equipment macro requires explicit operator confirmation", "payload.confirm_live_execute")
        return alarms

    if name in {"printer.prepare", "printer.start", "printer.auto_eject", "experiment.evaluate"}:
        if name == "experiment.evaluate":
            execution = payload.get("execution") if isinstance(payload.get("execution"), dict) else {}
            bridge = str(execution.get("bridge") or payload.get("bridge") or "").lower()
            requested_tool = str(execution.get("requested_tool") or payload.get("requested_tool") or "").lower()
            if bridge not in {"printer", "auto"} and not requested_tool.startswith("printer."):
                return alarms
            if not bool(execution.get("allow_physical")) and not _bool_any(payload, ("allow_physical", "allow_test_printer_live")):
                add("MISSING_REQUIRED_INPUT", "blocking", "live printer experiment requires execution.allow_physical=true", "payload.execution.allow_physical")
                return alarms
            params = _candidate_parameters(payload)
            print_request = params.get("print") if isinstance(params.get("print"), dict) else {}
            confirmed = _bool_any(params, ("allow_physical", "allow_test_printer_live", "confirm_physical_print", "physical_intent")) or _bool_any(
                print_request,
                ("confirm_physical_print", "physical_intent"),
            )
            starts = bool(print_request.get("start_immediately", not bool(execution.get("dry_run"))))
            if starts and not confirmed:
                add("HUMAN_APPROVAL_REQUIRED", "warning", "live printer start requires explicit physical print confirmation", "payload.candidate.parameters.print")
            return alarms

        print_request = payload.get("print") if isinstance(payload.get("print"), dict) else {}
        starts = bool(print_request.get("start_immediately") or payload.get("start_immediately") or name in {"printer.start", "printer.auto_eject"})
        if not starts:
            return alarms
        if not _bool_any(payload, ("allow_physical", "allow_test_printer_live", "confirm_physical_print", "physical_intent")) and not _bool_any(
            print_request,
            ("confirm_physical_print", "physical_intent"),
        ):
            add("HUMAN_APPROVAL_REQUIRED", "warning", "live printer action requires explicit physical print/ejection confirmation", "payload.print")
        return alarms

    if name in {"graph.active_config.activate", "knowledge.memory.commit"}:
        if not _bool_any(payload, ("human_approved", "operator_confirmed", "approved", "approval_resolved")):
            add("HUMAN_APPROVAL_REQUIRED", "warning", f"{name} requires an explicit operator approval record", "payload.human_approved")
    return alarms


def _state_alarm_signals(*, state: Any, stage: str, phase: str) -> list[dict[str, Any]]:
    alarms: list[dict[str, Any]] = []
    if bool(getattr(state, "emergency_stop_requested", False)):
        alarms.append(_alarm("OPERATOR_STOP_REQUESTED", "critical", "emergency_stop_requested flag is set", "state.emergency_stop_requested"))
    if bool(getattr(state, "safe_stop_requested", False)):
        alarms.append(_alarm("OPERATOR_STOP_REQUESTED", "critical", "safe_stop_requested flag is set", "state.safe_stop_requested"))
    if bool(getattr(state, "stop_requested", False)):
        alarms.append(_alarm("OPERATOR_STOP_REQUESTED", "blocking", "stop_requested flag is set", "state.stop_requested"))
    if phase == "pre":
        from utils.hardware_alert_lifecycle import active_alerts
        for alert in active_alerts(state):
            if not isinstance(alert, dict) or not bool(alert.get("blocks_workflow", False)):
                continue
            alert_stage = str(alert.get("stage") or alert.get("workspace") or "").lower()
            if stage not in PHYSICAL_STAGES and alert_stage not in {stage, "runtime"}:
                continue
            alarms.append(
                _alarm(
                    str(alert.get("failure_code") or "DEVICE_UNHEALTHY"),
                    str(alert.get("severity") or "blocking"),
                    str(alert.get("message") or alert.get("failure_code") or "blocking hardware alert"),
                    "state.run_metadata.hardware_alerts",
                )
            )
    return alarms


def _is_top_level_status_path(path: str) -> bool:
    """Treat only the root stage status as a hard block without extra evidence."""
    return str(path or "payload") == "payload"
