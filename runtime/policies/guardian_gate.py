"""
File purpose:
- Normalize graph-wide Guardian safety gates, contracts, decisions, and incidents.

Key classes/functions:
- guardian_gate
- gate_blocks_execution

Inputs/outputs:
- Input: OrchestratorState-like object, stage/phase, agent or tool payload
- Output: guardian_gate_result.v1 payload with guardian_contract.v1,
  guardian_decision.v1, incident_record.v1, and corrective_action.v1 records

Dependencies:
- datetime
- hashlib

Modification guide:
- Safe places to edit: reason-code mapping and risk thresholds
- Risky places to edit: decision values consumed by Runtime GUI and GuardianAgent
- Related files: orchestrator/langgraph_runtime.py, agents/core/guardian/agent.py
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from policies.guardian_risk import (
    RISK_VECTOR_KEYS,
    _alarm,
    _decision_for_risk,
    _dedupe_alarms,
    _primary_reason_code,
    _risk_vector_for_alarms,
)
from policies.guardian_filters import (
    _filter_compensated_active_cam_pose_snapshot_alarms,
    _filter_compensated_bambu_transport_alarms,
    _filter_completed_printer_wait_handoff_alarms,
    _filter_expected_non_actuating_print_alarms,
    _filter_recovered_utm_frame_attempt_alarms,
    _filter_utm_retry_with_valid_frame_alarms,
)
from policies.guardian_signals import (
    ACTION_SHIELDED_TOOLS,
    PHYSICAL_STAGES,
    TERMINAL_FAILURE_STATUSES,
    WARNING_STATUSES,
    _collect_alarm_signals,
    _pre_tool_alarm_payload,
    _state_alarm_signals,
    _tool_action_alarm_signals,
    _vision_operator_intervention_alarms,
    tool_requires_action_shield,
)
from policies.guardian_response import (
    _contract_confidence,
    _contract_status,
    _corrective_actions,
    _extract_refs,
    _fallback_action,
    _incident_records,
    _missing_evidence,
    _modified_payload_patch,
    _ok_for_bo,
    _recommended_action,
    _required_evidence,
    _stable_gate_id,
    _taxonomy_action,
)


def guardian_gate(
    *,
    state: Any,
    stage: str,
    phase: str,
    payload: dict[str, Any] | None = None,
    agent: str = "",
    tool: str = "",
    action: str = "",
) -> dict[str, Any]:
    """Build a Guardian gate result for a stage/action without executing side effects."""
    payload = dict(payload or {})
    stage = str(stage or "runtime").strip().lower() or "runtime"
    phase = str(phase or "post").strip().lower() or "post"
    agent = str(agent or payload.get("producer_agent") or payload.get("agent") or f"{stage}_agent")
    now = datetime.now(timezone.utc).isoformat()
    run_id = str(getattr(state, "run_id", payload.get("run_id", "run-unknown")))
    experiment_id = str(getattr(state, "experiment_id", payload.get("experiment_id", "")))
    loop_count = _loop_count(state, payload)
    alarm_payload = _pre_tool_alarm_payload(payload) if phase == "action" and action == "pre_tool_call" else payload
    alarms = _collect_alarm_signals(alarm_payload)
    alarms.extend(_vision_operator_intervention_alarms(payload=payload, stage=stage, phase=phase))
    alarms.extend(_tool_action_alarm_signals(payload=payload, state=state, stage=stage, phase=phase, tool=tool, action=action))
    alarms.extend(_state_alarm_signals(state=state, stage=stage, phase=phase))
    if stage == "analysis":
        from utils.utm_clear_cycle import clearance_missing
        if clearance_missing(state):
            alarms.append(_alarm("UTM_CLEARANCE_REQUIRED", "critical", "Same-cycle UTM clearance is not verified.", "utm_clear_execution"))
    alarms = _filter_expected_non_actuating_print_alarms(alarms, payload=payload, state=state)
    alarms = _filter_compensated_bambu_transport_alarms(alarms, payload=payload)
    alarms = _filter_completed_printer_wait_handoff_alarms(alarms, payload=payload)
    alarms = _filter_compensated_active_cam_pose_snapshot_alarms(alarms, payload=payload, stage=stage, phase=phase)
    alarms = _filter_recovered_utm_frame_attempt_alarms(alarms, payload=payload, stage=stage, phase=phase)
    alarms = _filter_utm_retry_with_valid_frame_alarms(alarms, payload=payload, stage=stage, phase=phase)
    alarms = _dedupe_alarms(alarms)

    risk_vector = _risk_vector_for_alarms(alarms, stage=stage)
    risk_score = max(risk_vector.values()) if risk_vector else 0.0
    decision = _decision_for_risk(risk_score, alarms=alarms, stage=stage, phase=phase)
    reason_code = _primary_reason_code(alarms, decision=decision)
    status = _contract_status(decision, alarms)
    ok_for_next_stage = decision in {"allow", "allow_with_warning", "modify"}
    ok_for_bo = _ok_for_bo(stage=stage, payload=payload, ok_for_next_stage=ok_for_next_stage, alarms=alarms)
    evidence_refs = _extract_refs(payload, ("evidence_refs", "artifact_refs", "artifacts", "runtime_artifacts"))
    provenance_refs = _extract_refs(payload, ("provenance_refs", "source_refs", "lineage_refs"))
    gate_id = _stable_gate_id(run_id, loop_count, stage, phase, agent, tool, action, alarms, now)

    contract = {
        "schema_version": "guardian_contract.v1",
        "run_id": run_id,
        "loop_id": loop_count,
        "stage": stage,
        "phase": phase,
        "agent": agent,
        "tool": tool,
        "action": action,
        "status": status,
        "confidence": _contract_confidence(payload, alarms),
        "artifact_refs": evidence_refs,
        "provenance_refs": provenance_refs or [gate_id],
        "requires_human_approval": decision == "require_human_approval",
        "ok_for_next_stage": ok_for_next_stage,
        "ok_for_bo": ok_for_bo,
        "failure_code": reason_code if decision not in {"allow", "allow_with_warning"} else "",
        "risk_flags": sorted({alarm["reason_code"] for alarm in alarms}),
    }
    modified_payload_patch = _modified_payload_patch(decision=decision, reason_code=reason_code, stage=stage, tool=tool)
    guardian_decision = {
        "schema": "guardian_decision.v1",
        "decision_id": gate_id,
        "decision": decision,
        "reason_code": reason_code,
        "stage": stage,
        "phase": phase,
        "agent": agent,
        "tool": tool,
        "action": action,
        "risk_score": round(risk_score, 4),
        "risk_vector": {key: round(value, 4) for key, value in risk_vector.items()},
        "dominant_risks": [key for key, value in risk_vector.items() if value >= 0.5],
        "requires_human_approval": decision == "require_human_approval",
        "recommended_action": _recommended_action(decision, reason_code),
        "required_evidence": _required_evidence(stage=stage, phase=phase, decision=decision),
        "missing_evidence": _missing_evidence(stage=stage, phase=phase, evidence_refs=evidence_refs, alarms=alarms),
        "fallback_action": _fallback_action(stage, reason_code),
        "taxonomy_action": _taxonomy_action(decision, reason_code),
        "modified_payload_patch": modified_payload_patch,
    }
    corrective_actions = _corrective_actions(
        gate_id=gate_id,
        run_id=run_id,
        loop_count=loop_count,
        stage=stage,
        phase=phase,
        decision=decision,
        alarms=alarms,
        created_at=now,
    )
    incident_records = _incident_records(
        gate_id=gate_id,
        run_id=run_id,
        experiment_id=experiment_id,
        loop_count=loop_count,
        stage=stage,
        phase=phase,
        agent=agent,
        tool=tool,
        action=action,
        decision=decision,
        risk_score=risk_score,
        risk_vector=risk_vector,
        alarms=alarms,
        corrective_actions=corrective_actions,
        evidence_refs=evidence_refs,
        created_at=now,
    )
    from policies.guardian_condition import payload_revision
    return {
        "schema": "guardian_gate_result.v1",
        "audit_log": {
            "input_revision": payload_revision(payload) if decision in {"block", "safe_stop", "require_human_approval"} else None,
            "specimen_id": (getattr(state, "current_experiment_spec", None) or {}).get("specimen_id", ""),
            "clearance_completion": _clearance_completion_evidence(payload, state, stage, phase),
            "preprint_validation": _preprint_validation_evidence(payload, state, stage, phase), "check_scope": (
            "utm_clearance" if payload.get("utm_verification_2") or payload.get("utm_clear_execution")
            else "utm_placement" if payload.get("utm_verification_1")
            else str(payload.get("purpose") or "")
        ) if stage == "vision" else ""},
        "gate_id": gate_id,
        "run_id": run_id,
        "experiment_id": experiment_id,
        "loop_id": loop_count,
        "stage": stage,
        "phase": phase,
        "agent": agent,
        "tool": tool,
        "action": action,
        "status": status,
        "decision": decision,
        "reason_code": reason_code,
        "risk_score": round(risk_score, 4),
        "risk_vector": guardian_decision["risk_vector"],
        "guardian_contract": contract,
        "guardian_decision": guardian_decision,
        "modified_payload_patch": modified_payload_patch,
        "alarms": alarms,
        "incident_records": incident_records,
        "corrective_actions": corrective_actions,
        "ok_for_next_stage": ok_for_next_stage,
        "ok_for_bo": ok_for_bo,
        "created_at": now,
    }


def _clearance_completion_evidence(payload, state, stage, phase):
    """Minimal measured/owner-reviewed proof, not a generic post-allow signal."""
    import math
    if stage != "vision" or phase != "post":
        return {}
    clear, second = payload.get("utm_clear_execution") or {}, payload.get("utm_verification_2") or {}
    if not isinstance(clear, dict) or not isinstance(second, dict) or not clear or not second:
        return {}
    record = second.get("record") or {}
    if not isinstance(record, dict):
        return {}
    image = record.get("evidence") or {}
    replay = clear.get("replay_evidence") or {}
    if clear.get("executor") == "saved_mtc" or state.current_experiment_spec.get("removal_review"):
        from experiments.removal import verified
        motion_ok = verified(state, clear)
    else:
        motion_ok = (isinstance(replay, dict) and clear.get("replay_execution_verified") is True
                     and replay.get("ok") is True and replay.get("follower_closed") is True
                     and replay.get("frames_sent") and replay.get("session_id") == clear.get("session_id"))
    decisions = (clear.get("manipulation_result_decision") or {}, image.get("vision_decision") or {}) if isinstance(image, dict) else ()
    if not isinstance(image, dict) or not isinstance(replay, dict) or not all(isinstance(d, dict) for d in decisions):
        return {}
    scope = {"run_id": state.run_id, "loop_id": state.loop_count,
             "specimen_id": (state.current_experiment_spec or {}).get("specimen_id")}
    if (not scope["specimen_id"] or any(item.get(k) != v for item in (clear, second) for k, v in scope.items())
            or not clear.get("session_id") or second.get("session_id") != clear["session_id"]
            or clear.get("state") != "done" or clear.get("success") is not True
            or not motion_ok
            or record.get("confirmed") is not True or record.get("status") != "clear"
            or image.get("clear_confirmed") is not True or image.get("detected") is not False
            or any(decision.get("status") != "accepted" or decision.get("scope_valid") is not True
                   for decision in decisions)):
        return {}
    try:
        if (not math.isfinite(float(image["frame_timestamp"]))
                or not 0 < float(clear["replay_completed_at"]) < float(image["frame_timestamp"])):
            return {}
    except (TypeError, ValueError, KeyError):
        return {}
    return {**scope, "session_id": clear["session_id"], "verified": True,
            "frame_timestamp": image["frame_timestamp"], "replay_completed_at": clear["replay_completed_at"]}


def gate_blocks_execution(gate: dict[str, Any]) -> bool:
    """Hard stops route to recovery; approval interrupts pause the current stage."""
    return str(gate.get("decision") or "") in {"block", "safe_stop"}


def equipment_skill_recovery_gate(
    *,
    state: Any,
    recovery: dict[str, Any],
    allowed_operations: list[str] | tuple[str, ...] | set[str],
    max_attempts: int = 1,
) -> dict[str, Any]:
    """Apply an independent Guardian bound to one non-physical Skill recovery proposal."""
    operation = str(recovery.get("operation") or "").strip()
    try:
        attempt = int(recovery.get("attempt", 0))
        confidence = float(recovery.get("confidence", 0.0))
    except (TypeError, ValueError):
        attempt, confidence = 0, 0.0
    allowed = {str(item).strip() for item in allowed_operations if str(item).strip()}
    rejected = operation not in allowed or not 1 <= attempt <= max(1, int(max_attempts)) or confidence < 0.6
    gate = guardian_gate(
        state=state,
        stage="equipment",
        phase="action",
        payload={
            "schema": recovery.get("schema") or "atr.equipment_skill_recovery.v1",
            "operation": operation,
            "attempt": attempt,
            "confidence": confidence,
        },
        agent="equipment_agent",
        # This gate reviews the bounded proposal only. Any resulting tool
        # call passes the actual command payload through the action shield.
        action="skill_exception_recovery",
    )
    if not rejected or gate["decision"] == "safe_stop":
        return gate
    reason = "EQUIPMENT_SKILL_RECOVERY_REJECTED"
    gate["decision"] = "block"
    gate["status"] = "blocked"
    gate["reason_code"] = reason
    gate["ok_for_next_stage"] = False
    gate["alarms"] = [
        *list(gate.get("alarms", [])),
        {
            "reason_code": reason,
            "severity": "blocking",
            "message": "Recovery operation, confidence, or attempt exceeds the deployed Skill boundary.",
            "source_path": "equipment_skill_recovery",
        },
    ]
    contract = gate.get("guardian_contract") if isinstance(gate.get("guardian_contract"), dict) else {}
    contract.update({"status": "blocked", "failure_code": reason, "ok_for_next_stage": False})
    decision = gate.get("guardian_decision") if isinstance(gate.get("guardian_decision"), dict) else {}
    decision.update({"decision": "block", "reason_code": reason, "requires_human_approval": False})
    return gate


def _preprint_validation_evidence(payload, state, stage, phase):
    """Bind a fresh SPC check to its own archived attempt, never printer status."""
    if stage != 'specimen' or phase != 'post':
        return {}
    report = payload.get('fabrication_report') or {}
    execution = payload.get('artifact_execution') or {}
    if not isinstance(report, dict) or not isinstance(execution, dict):
        return {}
    thread = report.get('digital_thread') or {}
    if not isinstance(thread, dict) or not isinstance(report.get('quality_gates', []), list):
        return {}
    specimen = (getattr(state, 'current_experiment_spec', {}) or {}).get('specimen_id')
    if (not specimen or execution.get('specimen_id') != specimen or thread.get('specimen_id') != specimen
            or execution.get('run_id') != getattr(state, 'run_id', None)
            or thread.get('run_id') != execution.get('run_id')
            or execution.get('loop_index') != getattr(state, 'loop_count', None)
            or execution.get('agent') != 'specimen_agent' or not execution.get('execution_id')):
        return {}
    gates = {g.get('gate'): g for g in report.get('quality_gates', []) if isinstance(g, dict)}
    evidence = gates.get('manufacturability', {}).get('evidence') or {}
    if not isinstance(evidence, dict):
        return {}
    wall = evidence.get('wall_thickness_verification') or {}
    if not isinstance(wall, dict):
        return {}
    return {'specimen_id': specimen, 'execution_id': execution['execution_id'],
            'attempt_index': execution.get('attempt_index'), 'execution_status': execution.get('status'),
            'geometry': gates.get('geometry', {}).get('status'), 'mesh': gates.get('mesh', {}).get('status'),
            'manufacturability': gates.get('manufacturability', {}).get('status'),
            'wall_status': wall.get('status'), 'stl_sha256': wall.get('stl_sha256')}


def _loop_count(state: Any, payload: dict[str, Any]) -> int:
    try:
        return int(getattr(state, "loop_count", payload.get("loop_id", 0)) or 0)
    except (TypeError, ValueError):
        return 0
