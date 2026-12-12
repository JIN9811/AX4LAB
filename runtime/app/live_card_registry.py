"""Presentation-only capabilities. No selector, import or command comes from a profile."""
from typing import NamedTuple

from app.live_slot_registry import RENDERERS


class Card(NamedTuple):
    id: str
    title: str
    kind: str
    span: int
    fixed: bool = False


# Native cards retain their module's renderer and event handlers. Locked cards
# are included for orientation in the editor but never accept overrides.
PAGES = {
    "orchestrator": (
        Card("contract", "Experiment Contract", "evidence", 4),
        Card("decisions", "Decision Register (Today)", "decision", 8, True),
        Card("route", "Orchestration Plan / Handoff Route", "graph", 7),
        Card("audit", "Next Action / Audit", "decision", 5, True),
        Card("response", "Response Evidence", "evidence", 12),
    ),
    "design": (
        Card("contract", "Experiment Contract", "evidence", 3),
        Card("specimens", "Generated Specimens", "image", 9),
        Card("design_space", "Design Space", "chart", 4),
        Card("candidate_comparison", "Candidate Comparison", "table", 4),
        Card("constraints", "Constraint Check", "metric", 4),
        Card("handoff", "Active Handoff", "evidence", 12),
    ),
    "specimen": (
        Card("printing", "Now printing", "image", 3),
        Card("progress", "Printing Progress", "metric", 9),
        Card("print_monitor", "Print Monitoring", "stream", 4),
        Card("printer_status", "Printer Status", "metric", 4),
        Card("print_connection", "Print Connection", "form", 4, True),
        Card("stages", "Agentic Progress", "timeline", 12),
    ),
    "vision": (
        Card("observation", "Live Observation", "stream", 4, True),
        Card("active_cam", "Active Cam Ejection", "image", 4, True),
        Card("verification", "UTM Verification", "image", 4, True),
        Card("camera", "Camera / Runtime", "metric", 4),
        Card("handoff", "Handoff Signal", "evidence", 4),
        Card("stages", "Agentic Progress", "timeline", 4),
    ),
    "manipulation": (
        Card("robot_pose", "Live Robot Pose", "scene3d", 6),
        Card("tracking", "Policy Tracking", "chart", 6),
        Card("grasp", "Motion & Grasp", "metric", 12),
        Card("completion", "Completion & Handoff", "evidence", 12),
        Card("metrics", "Run Metrics", "metric", 4),
        Card("execution", "Runtime Execution", "evidence", 4),
        Card("interlocks", "Interlocks", "decision", 4, True),
    ),
    "equipment": (
        Card("bridge", "Bridge / Runtime", "form", 4, True),
        Card("program", "Active Program / Skill", "evidence", 4),
        Card("recovery", "Recovery Boundary", "decision", 4, True),
        Card("stages", "Agentic Progress", "timeline", 12),
        Card("method", "Method Values", "metric", 4),
        Card("transitions", "Screen Transitions", "timeline", 4),
        Card("raw", "Raw Data / Next Specimen", "evidence", 4),
        Card("execution_evidence", "Execution Evidence", "image", 8),
        Card("handoff", "Handoff", "evidence", 4),
    ),
    "analysis": (
        Card("objective", "Objective", "evidence", 12),
        Card("measured_response", "Measured Response", "chart", 12),
        Card("metrics", "Key Metrics", "metric", 12),
        Card("stages", "Agentic Progress", "timeline", 12),
        Card("handoff", "Data Quality & BO Handoff", "evidence", 12),
    ),
    "knowledge": (
        Card("activity", "Recorded Knowledge Activity", "chart", 8),
        Card("library", "Reference Library", "table", 4),
        Card("supply", "Agent Knowledge Supply", "table", 12),
        Card("outcomes", "Recorded Knowledge Outcomes", "metric", 4),
        Card("learned_patterns", "Learned Patterns", "evidence", 4),
    ),
    "bo": (
        Card("objective", "Objective Equation", "evidence", 12),
        Card("posterior", "Live Posterior", "chart", 6),
        Card("initial_design", "Initial Design / LHS", "chart", 6),
        Card("next", "Next Experiment", "evidence", 4),
        Card("optimization", "Optimization Status", "metric", 4),
        Card("selection", "Selection Evidence", "table", 4),
        Card("stages", "Agentic Progress", "timeline", 12),
    ),
    "guardian": (
        Card("decision", "Current Decision", "decision", 12, True),
        Card("gates", "Gate Checks", "table", 6, True),
        Card("verification", "Device & Stop Verification", "decision", 6, True),
        Card("approvals", "Approval Queue", "decision", 6, True),
        Card("incidents", "Incident History", "table", 6, True),
    ),
}


def cards_for(owner, slots):
    """Only installed slots, in owner-declared order, plus native report cards."""
    registered = RENDERERS.get(owner, set())
    native = PAGES.get(owner, ())
    cards = {card.id: card for card in native}
    ordered = []
    for slot in slots:
        key = slot["id"]
        if key not in registered:
            continue
        card = cards.get(key, Card(key, key.replace("_", " ").title(), "custom", slot["span"]))
        ordered.append({**card._asdict(), **slot})
    pending = iter(ordered)
    rows = [next(pending, None) if card.id in registered else card._asdict() for card in native]
    rows.extend(pending)
    result = []
    for row in rows:
        if not row:
            continue
        width = row["span"]
        fixed = row["fixed"]
        minimum = 4 if row["kind"] in {"chart", "graph", "scene3d", "table", "stream"} else 3
        result.append({"version": 1, "inputs": [], "subscriptions": [], "actions": [], **row,
                       "min_span": width if fixed else min(width, minimum),
                       "max_span": width if fixed else 12,
                       "refresh": "stream" if row.get("subscriptions") else "report",
                       "replay": "recorded only"})
    if native and owner != "orchestrator":
        result.append({"version": 1, "id": "runtime_support", "title": "Runtime Support",
                       "kind": "evidence", "fixed": True, "span": 12, "min_span": 12,
                       "max_span": 12, "inputs": [], "actions": [], "subscriptions": [],
                       "refresh": "report", "replay": "recorded only"})
    return result
