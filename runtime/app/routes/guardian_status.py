"""Guardian status: AX4LAB web interface."""

from __future__ import annotations

from fastapi import HTTPException
from policies.guardian_usage import observed as observed_usage


def bind_guardian_status(services):
    def _guardian_status_payload(run_id: str | None = None, *, snapshot: dict[str, object] | None = None) -> dict[str, object]:
        """Build a graph-wide Guardian monitor payload for Live GUI and Runtime IDE consumers."""
        snapshot = snapshot if isinstance(snapshot, dict) else services.controller.planning_snapshot()
        state = snapshot.get("state", {}) if isinstance(snapshot.get("state"), dict) else {}
        active_run_id = str(state.get("run_id") or services._current_run_id() or "")
        requested_run_id = str(run_id or active_run_id)
        historical = bool(requested_run_id and requested_run_id != active_run_id)
        if historical and not services._safe_run_dir(requested_run_id).exists():
            raise HTTPException(status_code=404, detail=f"Unknown run_id={requested_run_id}")
        if historical:
            # The current controller cannot attest to another run's instruments or gates.
            state = {}
            snapshot = {}
        metadata = state.get("run_metadata", {}) if isinstance(state.get("run_metadata"), dict) else {}

        gates = [dict(item) for item in metadata.get("guardian_gates", []) if isinstance(item, dict)] if isinstance(metadata.get("guardian_gates"), list) else []
        incidents = [dict(item) for item in metadata.get("incident_records", []) if isinstance(item, dict)] if isinstance(metadata.get("incident_records"), list) else []
        hardware_alerts = [dict(item) for item in metadata.get("hardware_alerts", []) if isinstance(item, dict)] if isinstance(metadata.get("hardware_alerts"), list) else []
        tool_records = [dict(item) for item in metadata.get("tool_call_records", []) if isinstance(item, dict)] if isinstance(metadata.get("tool_call_records"), list) else []
        corrective_actions = [dict(item) for item in metadata.get("corrective_actions", []) if isinstance(item, dict)] if isinstance(metadata.get("corrective_actions"), list) else []
        contracts = [dict(item) for item in metadata.get("guardian_contracts", []) if isinstance(item, dict)] if isinstance(metadata.get("guardian_contracts"), list) else []
        current_spec = state.get("current_experiment_spec", {}) if isinstance(state.get("current_experiment_spec"), dict) else {}
        constraints = current_spec.get("constraints", {}) if isinstance(current_spec.get("constraints"), dict) else {}
        objective = state.get("current_experiment_objective", {}) if isinstance(state.get("current_experiment_objective"), dict) else {}

        def safe_float(value: object, default: float | None = None) -> float | None:
            try:
                if value in (None, ""):
                    return default
                return float(value)
            except (TypeError, ValueError):
                return default

        def first_number(*values: object, default: float | None = None) -> float | None:
            for value in values:
                resolved = safe_float(value, None)
                if resolved is not None:
                    return resolved
            return default

        def first_int(*values: object, default: int = 0) -> int:
            resolved = first_number(*values, default=float(default))
            try:
                return int(resolved if resolved is not None else default)
            except (TypeError, ValueError):
                return default

        def tool_name(item: dict[str, object]) -> str:
            return str(item.get("tool") or item.get("name") or item.get("requested_tool") or "").lower()

        def resolved_by(gate):
            audit = gate.get("audit_log")
            if isinstance(audit, dict) and audit.get("lifecycle") == "resolved":
                ref = audit.get("resolved_by")
                if isinstance(ref, str) and ref.strip():
                    return ref
            return ""

        # A rechecked decision remains visible on the timeline. Its historical
        # risk must not become a current block or dominate the current risk map.
        active_gates = [gate for gate in gates if not resolved_by(gate)]
        risk_classes = ["hardware", "vision", "robot", "equipment", "data", "optimization", "operator"]
        risk_map: dict[str, dict[str, object]] = {
            key: {"risk_class": key, "score": 0.0, "stage": "", "decision": "allow", "reason_code": "OK", "gate_id": ""}
            for key in risk_classes
        }
        for gate in active_gates:
            vector = gate.get("risk_vector") if isinstance(gate.get("risk_vector"), dict) else {}
            for key in risk_classes:
                try:
                    score = float(vector.get(key, 0.0) or 0.0)
                except (TypeError, ValueError):
                    score = 0.0
                if score >= float(risk_map[key]["score"] or 0.0):
                    risk_map[key] = {
                        "risk_class": key,
                        "score": round(score, 4),
                        "stage": str(gate.get("stage") or ""),
                        "phase": str(gate.get("phase") or ""),
                        "decision": str(gate.get("decision") or "allow"),
                        "reason_code": str(gate.get("reason_code") or "OK"),
                        "gate_id": str(gate.get("gate_id") or ""),
                    }
        max_score = max((float(item.get("score", 0.0) or 0.0) for item in risk_map.values()), default=0.0)
        dominant_risks = [key for key, item in risk_map.items() if float(item.get("score", 0.0) or 0.0) >= max(0.5, max_score)] if max_score else []

        def gate_row(gate: dict[str, object]) -> dict[str, object]:
            return {
                "gate_id": gate.get("gate_id", ""),
                "resolved_by": resolved_by(gate),
                "stage": gate.get("stage", ""),
                "phase": gate.get("phase", ""),
                "tool": gate.get("tool", ""),
                "action": gate.get("action", ""),
                "decision": gate.get("decision", ""),
                "reason_code": gate.get("reason_code", ""),
                "risk_score": gate.get("risk_score", 0.0),
                "created_at": gate.get("created_at", ""),
            }

        gate_timeline = [gate_row(gate) for gate in gates[-80:]]
        blocked_gate_rows = [gate_row(row) for row in active_gates if str(row.get("decision") or "") in {"block", "safe_stop", "require_human_approval"}]
        blocked_tool_rows = [
            {
                "call_id": item.get("call_id", ""),
                "stage": item.get("stage", ""),
                "tool": item.get("tool", ""),
                "status": item.get("status", ""),
                "failure_code": item.get("failure_code", ""),
                "guardian_decision": item.get("guardian_decision", ""),
                "guardian_reason_code": item.get("guardian_reason_code", ""),
                "created_at": item.get("created_at", ""),
            }
            for item in tool_records[-80:]
            if str(item.get("status") or "") in {"blocked", "approval_required", "failed"}
        ]
        from utils.hardware_alert_lifecycle import is_active as hardware_alert_is_active
        blocked_hardware_rows = [
            {
                "alert_id": item.get("alert_id", ""),
                "stage": item.get("stage") or item.get("workspace") or "",
                "device_class": item.get("device_class", ""),
                "component": item.get("component", ""),
                "status": item.get("status", ""),
                "failure_code": item.get("failure_code", ""),
                "severity": item.get("severity", ""),
            }
            for item in hardware_alerts[-80:]
            if hardware_alert_is_active(item)
        ]

        severity_counts: dict[str, int] = {}
        class_counts: dict[str, int] = {}
        for incident in incidents:
            severity = str(incident.get("severity") or "unknown")
            risk_class = str(incident.get("risk_class") or incident.get("class") or "unknown")
            severity_counts[severity] = severity_counts.get(severity, 0) + 1
            class_counts[risk_class] = class_counts.get(risk_class, 0) + 1

        approvals = services._approval_events_for_run(requested_run_id or active_run_id) if (requested_run_id or active_run_id) else {"approvals": [], "pending": [], "resolved": []}
        metadata_queue = [dict(item) for item in metadata.get("guardian_approval_queue", []) if isinstance(item, dict)] if isinstance(metadata.get("guardian_approval_queue"), list) else []
        pending_ids = {str(item.get("approval_id") or "") for item in approvals.get("pending", []) if isinstance(item, dict)}
        merged_pending = [dict(item) for item in approvals.get("pending", []) if isinstance(item, dict)]
        for item in metadata_queue:
            approval_id = str(item.get("approval_id") or "")
            if approval_id and approval_id not in pending_ids and str(item.get("status") or "pending") == "pending":
                merged_pending.append(item)
                pending_ids.add(approval_id)

        latest_gate = gates[-1] if gates else {}
        latest_contract = contracts[-1] if contracts else metadata.get("latest_guardian_gate", {}).get("guardian_contract", {}) if isinstance(metadata.get("latest_guardian_gate"), dict) else {}
        latest_decision = metadata.get("latest_guardian_gate_decision") if isinstance(metadata.get("latest_guardian_gate_decision"), dict) else latest_gate.get("guardian_decision", {}) if isinstance(latest_gate.get("guardian_decision"), dict) else {}
        handoff_packets = [dict(item) for item in metadata.get("handoff_packets", []) if isinstance(item, dict)] if isinstance(metadata.get("handoff_packets"), list) else []

        tool_counts: dict[str, int] = {}
        for item in tool_records:
            status = str(item.get("status") or "unknown")
            tool_counts[status] = tool_counts.get(status, 0) + 1

        budget_config = metadata.get("safety_budget") if isinstance(metadata.get("safety_budget"), dict) else {}
        if not budget_config:
            budget_config = metadata.get("risk_budget") if isinstance(metadata.get("risk_budget"), dict) else {}
        loop_count = first_int(state.get("loop_count"), default=0)
        cycle_plan = metadata.get("planning_cycle_contract")
        max_loop_count = first_int(
            budget_config.get("max_loop_count"),
            budget_config.get("max_loops"),
            cycle_plan.get("total_cycles") if isinstance(cycle_plan, dict) else None,
            objective.get("max_loop_count"),
            objective.get("max_loops"),
            default=0,
        )
        expected_print_time = first_number(
            current_spec.get("expected_print_time_min"),
            current_spec.get("print_time_min"),
            budget_config.get("expected_print_time_min"),
            default=0.0,
        )
        max_print_time = first_number(
            budget_config.get("max_print_time_min"),
            constraints.get("max_print_time_min"),
            current_spec.get("max_print_time_min"),
            default=0.0,
        )
        expected_load = first_number(
            current_spec.get("target_load_n"),
            current_spec.get("expected_load_n"),
            current_spec.get("load_n"),
            objective.get("target_load_n"),
            default=0.0,
        )
        load_range = constraints.get("allowed_load_range_n") or constraints.get("load_range_n") or []
        range_max_load = load_range[-1] if isinstance(load_range, list) and load_range else None
        max_load = first_number(
            budget_config.get("max_load_n"),
            constraints.get("max_load_n"),
            constraints.get("max_force_n"),
            range_max_load,
            default=0.0,
        )
        # Count emitted jobs and accepted starts before truncating the Live display.
        # Reservation counts are schedules, not implicit limits on equipment.
        usage = metadata.get("guardian_observed")
        if not isinstance(usage, dict) or not all(type(usage.get(k)) is int and usage[k] >= 0
                                                  for k in ("physical_prints", "robot_live_rollouts")):
            usage = observed_usage(state)
        max_robot_rollouts = first_int(budget_config.get("max_robot_live_rollouts"), budget_config.get("max_robot_rollouts"))
        max_physical_prints = first_int(budget_config.get("max_physical_prints"), budget_config.get("max_print_jobs"))

        def budget_item(resource: str, used: float | int | None, limit: float | int | None, unit: str) -> dict[str, object]:
            used_value = float(used or 0.0)
            limit_value = float(limit or 0.0)
            ratio = (used_value / limit_value) if limit_value > 0 else 0.0
            finished = state.get("stage") == "complete" and resource in ("loop_count", "physical_prints", "robot_live_rollouts")
            status_value = "exceeded" if ratio > 1.0 else "near_limit" if ratio >= 0.85 and not finished else "within_budget"
            return {
                "resource": resource,
                "used": round(used_value, 4),
                "limit": round(limit_value, 4),
                "unit": unit,
                "used_ratio": round(ratio, 4),
                "status": status_value,
            }

        limits = [
            ("loop_count", loop_count, max_loop_count, "cycles"),
            ("print_time", expected_print_time, max_print_time, "min"),
            ("load", expected_load, max_load, "N"),
            ("robot_live_rollouts", usage["robot_live_rollouts"], max_robot_rollouts, "calls"),
            ("physical_prints", usage["physical_prints"], max_physical_prints, "jobs"),
        ]
        safety_budget_items = [budget_item(*entry) for entry in limits if entry[2] > 0]
        safety_budget_status = "exceeded" if any(item["status"] == "exceeded" for item in safety_budget_items) else "near_limit" if any(item["status"] == "near_limit" for item in safety_budget_items) else "within_budget"
        safety_budget = {
            "schema": "guardian_safety_budget.v1",
            "status": safety_budget_status,
            "items": safety_budget_items,
            "observed": {k: usage[k] for k in ("physical_prints", "robot_live_rollouts")},
            "source": "run_metadata.safety_budget|current_experiment_spec.constraints|runtime_counts",
        }

        device_health = state.get("device_health", {}) if isinstance(state.get("device_health"), dict) else {}
        observation = metadata.get("guardian_health_observation")
        # Guardian samples before counting completion. Keep that sample in the final
        # report, but never carry it into a subsequent Design cycle.
        if not isinstance(observation, dict) or not (
            observation.get("loop_id") == loop_count
            or (state.get("stage") == "complete" and observation.get("completed_cycle") == loop_count)
        ):
            observation = {}
        observed = observation.get("states") if isinstance(observation.get("states"), dict) else {}
        heartbeat_rows: list[dict[str, object]] = []
        for device_id, bridge_state in sorted({**observed, **device_health}.items()):
            device_key = str(device_id)
            latest_alert = next(
                (
                    item
                    for item in reversed(hardware_alerts)
                    if hardware_alert_is_active(item)
                    and str(item.get("device_class") or item.get("device_id") or item.get("workspace") or "").lower() == device_key.lower()
                ),
                {},
            )
            latest_tool = next(
                (
                    item
                    for item in reversed(tool_records)
                    if device_key.lower() in str(item.get("tool") or item.get("stage") or "").lower()
                    or (device_key.lower() == "robot" and "lerobot" in tool_name(item))
                    or (device_key.lower() == "printer" and "printer" in tool_name(item))
                    or (device_key.lower() == "utm" and ("utm" in tool_name(item) or "pyautogui" in tool_name(item)))
                ),
                {},
            )
            measured_at = ""
            if isinstance(bridge_state, dict):
                measured_at = bridge_state.get("observed_at") or ""
                status_text = ("failed" if bridge_state.get("ok") is False or bridge_state.get("failure_code")
                               else str(bridge_state.get("state") or bridge_state.get("status") or "unknown"))
            else:
                status_text = str(bridge_state or "unknown")
            if device_id in observed and (device_id not in device_health or status_text.lower() in {"ready", "ok", "healthy"}):
                status_text = observed[device_id]
                measured_at = observation.get("observed_at") or ""
            elif observation and device_id not in observed and status_text.lower() in {"ready", "ok", "healthy"}:
                status_text, measured_at = "unknown", ""
            alert_blocks = isinstance(latest_alert, dict) and bool(latest_alert.get("blocks_workflow"))
            heartbeat_status = (
                "blocked"
                if alert_blocks or any(token in status_text.lower() for token in ("block", "critical", "failed", "error", "unhealthy"))
                else "ready"
                if status_text.lower() in {"ready", "ok", "healthy"}
                else "review"
            )
            heartbeat_rows.append(
                {
                    "device_id": device_key,
                    "bridge_state": status_text,
                    "heartbeat_status": heartbeat_status,
                    "last_heartbeat": str(measured_at),
                    "last_command": str(latest_tool.get("tool") or latest_alert.get("tool") or latest_alert.get("component") or "runtime snapshot") if isinstance(latest_tool, dict) else "runtime snapshot",
                    "last_alert_id": str(latest_alert.get("alert_id") or "") if isinstance(latest_alert, dict) else "",
                }
            )
        if not heartbeat_rows:
            heartbeat_rows.append(
                {
                    "device_id": "runtime",
                    "bridge_state": "unknown",
                    "heartbeat_status": "review",
                    "last_heartbeat": "",
                    "last_command": "runtime snapshot",
                    "last_alert_id": "",
                }
            )

        safe_stop_gates = [gate for gate in active_gates if str(gate.get("decision") or "") in {"safe_stop", "safe_stop_verified"}]
        safe_stop_requested = bool(state.get("safe_stop_requested") or any(str(gate.get("decision") or "") == "safe_stop" for gate in safe_stop_gates))
        explicit_safe_stop_verified = metadata.get("safe_stop_verified") is True or metadata.get("safe_stop_confirmed") is True
        latest_verified = bool(safe_stop_gates and safe_stop_gates[-1].get("decision") == "safe_stop_verified")
        safe_stop_verified = safe_stop_requested and (explicit_safe_stop_verified or latest_verified)
        safe_stop_verification = {
            "schema": "guardian_safe_stop_verification.v1",
            "requested": safe_stop_requested,
            "verified": safe_stop_verified,
            "status": "verified" if safe_stop_requested and safe_stop_verified else "requested_unverified" if safe_stop_requested else "not_requested",
            "latest_gate": gate_row(safe_stop_gates[-1]) if safe_stop_gates else {},
            "controller_running": snapshot.get("is_running"),
            "verification_basis": ("explicit_metadata" if explicit_safe_stop_verified else "guardian_gate") if safe_stop_verified else "none",
        }

        latest_contract_artifacts = latest_contract.get("artifact_refs", []) if isinstance(latest_contract, dict) and isinstance(latest_contract.get("artifact_refs"), list) else []
        latest_contract_provenance = latest_contract.get("provenance_refs", []) if isinstance(latest_contract, dict) and isinstance(latest_contract.get("provenance_refs"), list) else []
        evidence_checks = {
            "guardian_gate_present": bool(latest_gate),
            "contract_present": bool(latest_contract),
            "artifact_refs_present": bool(latest_contract_artifacts),
            "provenance_refs_present": bool(latest_contract_provenance),
            "tool_or_incident_evidence_present": bool(tool_records or incidents or hardware_alerts),
        }
        evidence_score = sum(1 for value in evidence_checks.values() if value) / max(1, len(evidence_checks))
        evidence_completeness = {
            "schema": "guardian_evidence_completeness.v1",
            "score": round(evidence_score, 4),
            "status": "complete" if evidence_score >= 0.8 else "partial" if evidence_score >= 0.4 else "missing",
            "checks": evidence_checks,
            "artifact_ref_count": len(latest_contract_artifacts),
            "provenance_ref_count": len(latest_contract_provenance),
        }

        open_incidents = [item for item in incidents if str(item.get("status") or "open").lower() not in {"resolved", "closed", "dismissed"}]
        status = "safe_stop" if any(row.get("decision") == "safe_stop" for row in blocked_gate_rows) else "blocked" if blocked_gate_rows or blocked_tool_rows or blocked_hardware_rows else "approval_required" if merged_pending else "warning" if open_incidents or max_score >= 0.35 else "allow"
        if status == "allow" and observation.get("status") in {"unknown", "fail"}:
            status = "warning"
        return {
            "ok": not historical,
            "schema": "guardian_status_report.v1",
            "run_id": requested_run_id or active_run_id,
            "experiment_id": state.get("experiment_id", ""),
            "stage": state.get("stage", ""),
            "status": "unavailable" if historical else status,
            "summary": {
                "risk_score": round(max_score, 4),
                "dominant_risks": dominant_risks,
                "gate_count": len(gates),
                "incident_count": len(incidents),
                "pending_approval_count": len(merged_pending),
                "blocked_action_count": len(blocked_gate_rows) + len(blocked_tool_rows) + len(blocked_hardware_rows),
                "tool_call_record_count": len(tool_records),
                "safety_budget_status": safety_budget_status,
                "safe_stop_status": safe_stop_verification["status"],
                "evidence_completeness_status": evidence_completeness["status"],
            },
            "safety_budget": safety_budget,
            "evidence_completeness": evidence_completeness,
            "graph_wide_risk_map": list(risk_map.values()),
            "gate_timeline": gate_timeline,
            "blocked_actions": {
                "gates": blocked_gate_rows[-40:],
                "tool_calls": blocked_tool_rows[-40:],
                "hardware_alerts": blocked_hardware_rows[-40:],
            },
            "approval_queue": {
                "pending": merged_pending[-50:],
                "resolved": [dict(item) for item in approvals.get("resolved", []) if isinstance(item, dict)][-50:],
                "approvals": [dict(item) for item in approvals.get("approvals", []) if isinstance(item, dict)][-80:],
            },
            "incident_ledger": {
                "records": incidents[-80:],
                "severity_counts": severity_counts,
                "class_counts": class_counts,
            },
            "policy_version_panel": {
                "guardian_gate_schema": "guardian_gate_result.v1",
                "contract_schema": "guardian_contract.v1",
                "decision_schema": "guardian_decision.v1",
                "incident_schema": "incident_record.v1",
                "tool_call_schema": "tool_call_record.v1",
                "source_doc": "system/runtime/guardian_graphwide_safety.md",
            },
            "device_data_integrity": {
                "device_health": state.get("device_health", {}),
                "last_observation": observation,
                "live_device_heartbeat": heartbeat_rows,
                "hardware_alert_count": len(hardware_alerts),
                "tool_call_counts": tool_counts,
                "latest_contract_ok_for_next_stage": latest_contract.get("ok_for_next_stage") if isinstance(latest_contract, dict) else None,
                "latest_contract_ok_for_bo": latest_contract.get("ok_for_bo") if isinstance(latest_contract, dict) else None,
                "data_related_incident_count": sum(1 for item in incidents if str(item.get("risk_class") or item.get("class") or "").lower() in {"data", "data_integrity"}),
            },
            "safe_stop_verification": safe_stop_verification,
            "handoff_packet": {
                "latest_guardian_gate": gate_row(latest_gate) if latest_gate else {},
                "latest_guardian_decision": latest_decision if isinstance(latest_decision, dict) else {},
                "latest_guardian_contract": latest_contract if isinstance(latest_contract, dict) else {},
                "latest_handoff_packet": handoff_packets[-1] if handoff_packets else {},
                "corrective_actions": corrective_actions[-40:],
            },
        }

    return _guardian_status_payload
