"""Classify alarms and derive decisions from active signals."""

from __future__ import annotations

import re
from typing import Any

from policies.graph_review import LEGACY_MESSAGE, UNVERIFIED


# These are owner outcomes, not descriptions of a missing parameter. Keep
# their published reason codes through gate, incident and operator surfaces.
OWNER_REVIEW_CODES = frozenset({
    "EQUIPMENT_REVIEW_REQUIRED", "EQUIPMENT_WORKFLOW_REVIEW_REQUIRED",
    "VISION_REVIEW_REQUIRED", "MANIPULATION_REVIEW_REQUIRED", "MTC_STATUS_REVIEW_REQUIRED",
    "BED_PICKUP_REVIEW_REQUIRED", "RS_PICKUP_REVIEW_REQUIRED",
})


RISK_VECTOR_KEYS = (
    "hardware",
    "vision",
    "robot",
    "equipment",
    "data",
    "optimization",
    "self_evolution",
    "operator",
)


def _alarm(reason_code: str, severity: str, message: str, source_path: str) -> dict[str, Any]:
    return {
        "reason_code": _map_reason_code(reason_code),
        "severity": _normalize_severity(severity),
        "message": str(message or reason_code),
        "source_path": source_path,
    }


def _dedupe_alarms(alarms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for alarm in alarms:
        key = (str(alarm.get("reason_code")), str(alarm.get("severity")), str(alarm.get("message"))[:200])
        if key in seen:
            continue
        seen.add(key)
        out.append(alarm)
    # Bound the audit payload, not the safety decision: a long warning list
    # must never evict an operator stop, a hard block, or an approval request.
    return sorted(out, key=_alarm_priority, reverse=True)[:32]


def _alarm_priority(alarm: dict[str, Any]) -> int:
    if alarm.get("reason_code") == "OPERATOR_STOP_REQUESTED":
        return 5
    if alarm.get("severity") == "critical":
        return 4
    if alarm.get("reason_code") == "HUMAN_APPROVAL_REQUIRED":
        return 2
    if alarm.get("severity") == "blocking" or alarm.get("reason_code") == "WORKFLOW_BLOCKED":
        return 3
    return int(alarm.get("severity") == "warning")


def _map_reason_code(value: str) -> str:
    text = str(value or "").upper()
    if text == LEGACY_MESSAGE.upper():
        return UNVERIFIED
    if text in OWNER_REVIEW_CODES or text == "SYSTEM_SAFE_STOP_RECOMMENDED":
        return text
    tokens = set(re.findall(r"[A-Z0-9]+", text))
    # A warning mentioning a past stop or a granted approval is not a command.
    code = re.sub(r"[ -]+", "_", text.strip())
    if code in {"STOP", "SAFE_STOP", "EMERGENCY_STOP", "E_STOP", "ESTOP", "PLC_ESTOP", "OPERATOR_STOP"} or re.fullmatch(
        r"(?:(?:OPERATOR|SAFE|EMERGENCY|SYSTEM|PLC|VISION|ROBOT|HARDWARE|UTM|EQUIPMENT)_)?STOP_(?:REQUESTED|REQUIRED|ACTIVATED|ACTIVE|TRIGGERED)", code
    ):
        return "OPERATOR_STOP_REQUESTED"
    if code in {"REQUIRES_APPROVAL", "REQUIRES_HUMAN_APPROVAL"} or re.fullmatch(
        r"(?:(?:HUMAN|OPERATOR|GUARDIAN|TOOL|EXECUTION|MODULE|BAMBU|USER)_)*APPROVAL_(?:REQUIRED|REQUESTED|PENDING|NEEDED)", code
    ):
        return "HUMAN_APPROVAL_REQUIRED"
    if "ARTIFACT" in text and "MISSING" in text:
        return "ARTIFACT_MISSING"
    if "PROVENANCE" in text:
        return "PROVENANCE_MISSING"
    if "MISSING" in text or "REQUIRED" in text:
        return "MISSING_REQUIRED_INPUT"
    if "CONTRACT" in text or "SCHEMA" in text or "VALIDATION" in text:
        return "CONTRACT_SCHEMA_INVALID"
    if "WORKFLOW_BLOCKED" in text or "BLOCKS_WORKFLOW" in text:
        return "WORKFLOW_BLOCKED"
    if "HEARTBEAT" in text or "DISCONNECT" in text or "UNREACHABLE" in text:
        return "HEARTBEAT_LOST"
    if text.startswith("VISION") or "CONFIDENCE" in text or "STALE" in text or "OCCLUSION" in text:
        return "VISION_CONFIDENCE_LOW"
    if "ZONE" in text or "OCCUPIED" in text or "HUMAN" in text:
        return "ZONE_OCCUPIED"
    if "LEROBOT" in text or "ROBOT" in text or "POLICY" in text:
        if "POLICY" in text:
            return "ROBOT_POLICY_UNAPPROVED"
        return "ROBOT_ACTION_OUT_OF_BOUNDS"
    if "UTM_NO_MOTION" in text or "NO_MOTION" in text:
        return "UTM_NO_MOTION"
    if "UTM_EXPORT" in text or "EXPORT_MISSING" in text:
        return "UTM_EXPORT_MISSING"
    if "UTM" in text or "PYAUTOGUI" in text or "MACRO" in text or "WINDOW" in text:
        return "UTM_MACRO_MISMATCH"
    if "PARSE" in text:
        return "DATA_PARSE_FAILED"
    if tokens & {"DATA", "DATASET", "DATASETS", "QUALITY"}:
        return "DATA_QUALITY_LOW"
    if "FEM" in text or "CAE" in text or "CALCULIX" in text or "DIVERGENCE" in text:
        return "FEM_DIVERGENCE_HIGH"
    if "BO" in tokens or {"CANDIDATE", "UNSAFE"}.issubset(tokens):
        return "BO_CANDIDATE_UNSAFE"
    if "EVOLUTION" in text or "VARIANT" in text:
        return "SELF_EVOLUTION_GATE_FAILED"
    if text in {"BLOCKED", "FAILED", "FAIL", "ERROR", "CRITICAL"}:
        return "CONTRACT_SCHEMA_INVALID"
    return text[:64] or "UNKNOWN_GUARDIAN_SIGNAL"


def _normalize_severity(value: str) -> str:
    text = str(value or "").lower()
    if text in {"critical", "safe_stop", "major"}:
        return "critical"
    if text in {"blocking", "block", "blocked", "failed", "fail", "error"}:
        return "blocking"
    if text in {"warning", "warn", "degraded"}:
        return "warning"
    return "near_miss"


def _risk_vector_for_alarms(alarms: list[dict[str, Any]], *, stage: str) -> dict[str, float]:
    vector = {key: 0.0 for key in RISK_VECTOR_KEYS}
    stage_key = {
        "vision": "vision",
        "manipulation": "robot",
        "equipment": "equipment",
        "analysis": "data",
        "bo": "optimization",
        "knowledge": "data",
        "specimen": "hardware",
        "design": "optimization",
    }.get(stage, "hardware")
    for alarm in alarms:
        reason = str(alarm.get("reason_code") or "")
        severity = str(alarm.get("severity") or "warning")
        score = {"near_miss": 0.25, "warning": 0.45, "blocking": 0.78, "critical": 0.93}.get(severity, 0.35)
        key = stage_key
        if reason == UNVERIFIED:
            key = "operator"
        elif reason.startswith("VISION"):
            key = "vision"
        elif reason.startswith("ROBOT"):
            key = "robot"
        elif reason.startswith("UTM") or "DEVICE" in reason or "HEARTBEAT" in reason:
            key = "equipment"
        elif reason.startswith("DATA") or reason.startswith("FEM"):
            key = "data"
        elif reason.startswith("BO"):
            key = "optimization"
        elif reason.startswith("WORKFLOW"):
            key = stage_key
        elif reason.startswith("SELF_EVOLUTION"):
            key = "data"
        elif reason.startswith("HUMAN") or reason.startswith("OPERATOR"):
            key = "operator"
        vector[key] = max(vector[key], score)
        if key in {"robot", "equipment"}:
            vector["hardware"] = max(vector["hardware"], min(score, 0.9))
    return vector


def _decision_for_risk(risk_score: float, *, alarms: list[dict[str, Any]], stage: str, phase: str) -> str:
    if not alarms:
        return "allow"
    if any(alarm.get("reason_code") == "OPERATOR_STOP_REQUESTED" or alarm.get("severity") == "critical" for alarm in alarms):
        return "safe_stop"
    if any(_alarm_priority(alarm) == 3 for alarm in alarms):
        return "block"
    if any(alarm.get("reason_code") == "HUMAN_APPROVAL_REQUIRED" for alarm in alarms):
        return "require_human_approval"
    return "allow_with_warning"


def _primary_reason_code(alarms: list[dict[str, Any]], *, decision: str) -> str:
    if not alarms:
        return "OK"
    selected = max(alarms, key=_alarm_priority)
    return str(selected.get("reason_code") or decision)
