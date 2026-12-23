"""Objective access: AX4LAB web interface."""

from __future__ import annotations




LIVE_AGENT_DEFINITIONS: list[dict[str, str]] = [
    {"agent_id": "objective", "label": "Objective", "stage": "idle", "module_id": "objective"},
    {"agent_id": "orchestrator", "label": "Orchestrator", "stage": "orchestrator", "module_id": "orchestrator"},
    {"agent_id": "specimen", "label": "Specimen Agent", "stage": "specimen", "module_id": "specimen"},
    {"agent_id": "vision", "label": "Vision Agent", "stage": "vision", "module_id": "vision"},
    {"agent_id": "manipulation", "label": "Manipulation Agent", "stage": "manipulation", "module_id": "manipulation"},
    {"agent_id": "equipment", "label": "Lab Equipment Agent", "stage": "equipment", "module_id": "equipment"},
    {"agent_id": "analysis", "label": "Analysis Agent", "stage": "analysis", "module_id": "analysis"},
    {"agent_id": "knowledge", "label": "Knowledge Agent", "stage": "knowledge", "module_id": "knowledge"},
    {"agent_id": "bo", "label": "BO Agent", "stage": "bo", "module_id": "bo"},
    {"agent_id": "guardian", "label": "Guardian Agent", "stage": "guardian", "module_id": "guardian"},
]


LIVE_AGENT_REPORT_PROFILES: dict[str, dict[str, object]] = {
    "objective": {
        "title": "Objective Intake / Experiment Contract",
        "summary": "Tracks operator intent, required specimen constraints, missing values, and the trigger condition for starting the workflow.",
        "focus_rows": [
            {"label": "Intent", "value": "experiment objective, target metric, and material domain"},
            {"label": "Required inputs", "value": "specimen size, material, print mode, evaluation target, safety gates"},
            {"label": "Start gate", "value": "workflow starts only after explicit execution intent or a configured test-mode command"},
        ],
        "checklist": ["Confirm missing parameters", "Keep examples visible", "Preserve operator trigger wording"],
    },
    "orchestrator": {
        "title": "Orchestration Plan / Handoff Control",
        "summary": "Coordinates stage order, missing-input questions, handoff messages, and safe workflow continuation.",
        "focus_rows": [
            {"label": "Route", "value": "Objective -> Design -> Specimen -> Vision -> Manipulation -> Equipment -> Analysis -> Knowledge -> BO -> Guardian"},
            {"label": "Decision gate", "value": "ask for missing required values instead of fabricating live parameters"},
            {"label": "Context", "value": "session memory, selected chat target, selected trace, and active graph stage"},
        ],
        "checklist": ["Validate required inputs", "Emit system handoff messages", "Stop on unresolved approval"],
    },
}
