"""Keep the active experiment's explicit questions and answers bound to its review."""
import json


def update_brief(message, prior):
    if not prior:
        return {"initial_request": message, "clarifications": []}
    parent = prior.get("inverse_design") or {}
    previous = prior.get("planning_brief") or {}
    initial = previous.get("initial_request") or parent.get("operator_request") or message
    pairs = list(previous.get("clarifications") or [])
    if prior.get("kind") == "clarify":
        pairs.append({"question": prior["summary"], "answer": message})
    brief = {"initial_request": initial, "clarifications": pairs}
    # Preserve quantities/units verbatim. Do not silently truncate an accepted answer.
    if len(pairs) > 8 or len(json.dumps(brief, ensure_ascii=False).encode()) > 12000:
        raise ValueError("Consolidate the experiment requirements into a new route review.")
    return brief


def equipment_bindings(candidate, equipment):
    rows = {row["ref"]: row for row in equipment["devices"]}
    stages = {s.stage for s in candidate.steps}
    verified, seen = [], set()
    for item in candidate.equipment_bindings:
        key = (item.stage, item.ref, item.operation)
        row = rows.get(item.ref)
        if (key in seen or item.stage not in stages or row is None or row["connection"] != "connected"
                or row.get("stage") != item.stage or item.operation not in row["capabilities"]):
            raise ValueError("The proposed device operation has no matching current stage and connection evidence.")
        verified.append(item.model_dump())
        seen.add(key)
    return verified
