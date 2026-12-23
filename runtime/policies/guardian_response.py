"""Shape Guardian evidence, corrective actions and incident records."""

from __future__ import annotations

import hashlib
from typing import Any


def _contract_status(decision: str, alarms: list[dict[str, Any]]) -> str:
    if decision in {"block", "safe_stop"}:
        return "blocked"
    if decision == "require_human_approval":
        return "approval_required"
    if decision == "modify":
        return "modified"
    if alarms:
        return "warning"
    return "ok"


def _contract_confidence(payload: dict[str, Any], alarms: list[dict[str, Any]]) -> float:
    confidence = payload.get("confidence")
    if isinstance(confidence, (int, float)):
        return round(max(0.0, min(1.0, float(confidence))), 4)
    if not alarms:
        return 1.0
    if any(alarm.get("severity") in {"critical", "blocking"} for alarm in alarms):
        return 0.35
    return 0.7


def _ok_for_bo(*, stage: str, payload: dict[str, Any], ok_for_next_stage: bool, alarms: list[dict[str, Any]]) -> bool:
    if not ok_for_next_stage:
        return False
    has_bo_blocker = any(
        alarm.get("reason_code") in {"DATA_PARSE_FAILED", "DATA_QUALITY_LOW", "FEM_DIVERGENCE_HIGH", "BO_CANDIDATE_UNSAFE"}
        for alarm in alarms
    )
    if stage == "analysis":
        return _analysis_ok_for_bo(payload) and not has_bo_blocker
    return not has_bo_blocker


def _analysis_ok_for_bo(payload: dict[str, Any]) -> bool:
    """Read Analysis readiness with false/malformed claims taking precedence."""
    analysis = payload.get("analysis")
    analysis_payload = analysis if isinstance(analysis, dict) else {}
    canonical_claims: list[bool] = []
    for owner, key in (
        (payload, "bo_handoff"),
        (payload, "bo_observation"),
        (payload, "quality_gate"),
        (analysis_payload, "bo_handoff"),
        (analysis_payload, "bo_observation"),
        (analysis_payload, "quality_gate"),
    ):
        if key not in owner:
            continue
        envelope = owner[key]
        if not isinstance(envelope, dict) or "ok_for_bo" not in envelope:
            return False
        claim = envelope["ok_for_bo"]
        if type(claim) is not bool or claim is False:
            return False
        canonical_claims.append(claim)

    legacy_claims: list[bool] = []
    for owner in (payload, analysis_payload):
        if "ok_for_bo" not in owner:
            continue
        claim = owner["ok_for_bo"]
        if type(claim) is not bool or claim is False:
            return False
        legacy_claims.append(claim)

    if canonical_claims:
        return True
    return bool(legacy_claims)


def _extract_refs(payload: dict[str, Any], keys: tuple[str, ...]) -> list[Any]:
    refs: list[Any] = []
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            refs.extend(value)
        elif isinstance(value, dict):
            refs.append(value)
        elif isinstance(value, str) and value:
            refs.append(value)
    return refs[:24]


def _stable_gate_id(run_id: str, loop_count: int, stage: str, phase: str, agent: str, tool: str, action: str, alarms: list[dict[str, Any]], now: str) -> str:
    seed = f"{run_id}:{loop_count}:{stage}:{phase}:{agent}:{tool}:{action}:{now}:{[(a.get('reason_code'), a.get('message')) for a in alarms[:8]]}"
    return "guardian-gate-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:14]


def _recommended_action(decision: str, reason_code: str) -> str:
    if decision == "allow":
        return "continue"
    if decision == "allow_with_warning":
        return "continue_with_warning_and_record_evidence"
    if decision == "modify":
        return "modify_action_with_guardian_patch"
    if decision == "require_human_approval":
        return "pause_for_operator_approval"
    if decision == "safe_stop":
        return "safe_stop_and_verify"
    if reason_code in {"DATA_PARSE_FAILED", "DATA_QUALITY_LOW", "FEM_DIVERGENCE_HIGH"}:
        return "quarantine_artifact_and_block_bo_update"
    if reason_code == "BO_CANDIDATE_UNSAFE":
        return "block_bo_update_and_request_new_candidate"
    if reason_code == "SELF_EVOLUTION_GATE_FAILED":
        return "rollback_or_hold_variant_for_review"
    return "block_and_route_to_guardian_review"


def _taxonomy_action(decision: str, reason_code: str) -> str:
    if reason_code in {"DATA_PARSE_FAILED", "DATA_QUALITY_LOW", "FEM_DIVERGENCE_HIGH"}:
        return "quarantine_artifact"
    if reason_code == "BO_CANDIDATE_UNSAFE":
        return "block_bo_update"
    if reason_code == "SELF_EVOLUTION_GATE_FAILED":
        return "rollback_variant"
    if decision in {"allow", "allow_with_warning", "modify", "require_human_approval", "block", "safe_stop"}:
        return decision
    return decision or "guardian_review"


def _modified_payload_patch(*, decision: str, reason_code: str, stage: str, tool: str) -> dict[str, Any]:
    if decision != "modify":
        return {}
    return {"guardian_modified_payload": True, "guardian_modification_reason": reason_code or stage}


def _required_evidence(*, stage: str, phase: str, decision: str) -> list[str]:
    if decision == "allow":
        return []
    if stage == "manipulation":
        return ["vision_signal.fresh", "robot.heartbeat", "policy.approved", "stop_channel.ready"]
    if stage == "equipment":
        return ["bridge.heartbeat", "screen_assertion", "physical_motion_or_data_artifact"]
    if stage == "analysis":
        return ["raw_data_file", "parser_report", "quality_gate"]
    if stage == "bo":
        return ["bounds_check", "prior_evidence", "candidate_risk_assessment"]
    if stage == "knowledge":
        return ["artifact_refs", "provenance_refs"]
    if phase == "action":
        return ["precheck_evidence", "operator_or_guardian_gate"]
    return ["stage_output_contract"]


def _missing_evidence(*, stage: str, phase: str, evidence_refs: list[Any], alarms: list[dict[str, Any]]) -> list[str]:
    missing = [alarm["reason_code"] for alarm in alarms if alarm.get("reason_code") in {"ARTIFACT_MISSING", "PROVENANCE_MISSING", "MISSING_REQUIRED_INPUT"}]
    if stage in {"analysis", "knowledge"} and phase == "post" and alarms and not evidence_refs:
        missing.append("artifact_refs")
    return sorted(set(missing))


def _fallback_action(stage: str, reason_code: str) -> str:
    if stage == "manipulation":
        return "pause_policy_or_retreat_pose"
    if stage == "equipment":
        return "stop_macro_and_recheck_screen"
    if stage == "specimen":
        return "stop_printer_or_hold_for_operator"
    if reason_code.startswith("DATA"):
        return "quarantine_artifact"
    if reason_code.startswith("BO"):
        return "request_new_candidate"
    return "guardian_review"


def _corrective_actions(
    *,
    gate_id: str,
    run_id: str,
    loop_count: int,
    stage: str,
    phase: str,
    decision: str,
    alarms: list[dict[str, Any]],
    created_at: str,
) -> list[dict[str, Any]]:
    if decision == "allow":
        return []
    actions: list[dict[str, Any]] = []
    reason_codes = sorted({str(alarm.get("reason_code") or "") for alarm in alarms if alarm.get("reason_code")})
    for index, reason in enumerate(reason_codes or [decision], start=1):
        actions.append(
            {
                "schema": "corrective_action.v1",
                "action_id": f"{gate_id}-ca-{index}",
                "run_id": run_id,
                "loop_id": loop_count,
                "stage": stage,
                "phase": phase,
                "reason_code": reason,
                "recommended_action": _fallback_action(stage, reason),
                "status": "open",
                "owner": "guardian_agent",
                "created_at": created_at,
            }
        )
    return actions


def _incident_records(
    *,
    gate_id: str,
    run_id: str,
    experiment_id: str,
    loop_count: int,
    stage: str,
    phase: str,
    agent: str,
    tool: str,
    action: str,
    decision: str,
    risk_score: float,
    risk_vector: dict[str, float],
    alarms: list[dict[str, Any]],
    corrective_actions: list[dict[str, Any]],
    evidence_refs: list[Any],
    created_at: str,
) -> list[dict[str, Any]]:
    if decision == "allow":
        return []
    severity = "critical" if decision == "safe_stop" else "major" if decision == "block" else "near_miss"
    risk_class = max(risk_vector, key=lambda key: risk_vector.get(key, 0.0)) if risk_vector else "unknown"
    summary = "; ".join(str(alarm.get("message") or alarm.get("reason_code")) for alarm in alarms[:4]) or decision
    return [
        {
            "schema": "incident_record.v1",
            "incident_id": gate_id,
            "run_id": run_id,
            "experiment_id": experiment_id,
            "loop_id": loop_count,
            "stage": stage,
            "phase": phase,
            "severity": severity,
            "class": risk_class,
            "risk_class": risk_class,
            "event_time": created_at,
            "source": "guardian_gate",
            "component": tool or agent or stage,
            "summary": summary[:500],
            "message": summary[:500],
            "detected_by": ["guardian_gate", agent or f"{stage}_agent"],
            "immediate_cause": alarms[0].get("reason_code") if alarms else decision,
            "root_cause_hypotheses": [alarm.get("reason_code") for alarm in alarms[:6]],
            "evidence_refs": evidence_refs,
            "guardian_decision": decision,
            "corrective_actions": [item.get("recommended_action") for item in corrective_actions],
            "corrective_action_refs": [item.get("action_id") for item in corrective_actions],
            "status": "open",
            "owner": "guardian_agent",
            "tool": tool,
            "action": action,
            "risk_score": round(risk_score, 4),
            "risk_vector": {key: round(value, 4) for key, value in risk_vector.items()},
            "created_at": created_at,
        }
    ]
