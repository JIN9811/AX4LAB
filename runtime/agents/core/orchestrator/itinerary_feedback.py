"""Review adjacent itinerary visits against the current author's own graph edits."""
from collections import defaultdict


def _stage(value):
    return value if isinstance(value, str) and value.strip() else None


def _authored_targets(actions):
    targets = defaultdict(set)
    for action in actions:
        if not isinstance(action, dict):
            return None
        if action.get("op") != "connect":
            continue
        source, target = _stage(action.get("source")), _stage(action.get("target"))
        if source is None or target is None:
            return None
        targets[source].add(target)
    return targets


def _replacement_targets(change):
    rows = change.get("routes")
    if not isinstance(rows, list) or len(rows) > 32:
        return None
    targets = set()
    for row in rows:
        target = _stage(row.get("target")) if isinstance(row, dict) else None
        if target is None:
            return None
        targets.add(target)
    return targets


def itinerary_feedback(original_packet: dict, rejected: dict) -> list[dict]:
    """Report missing direct connections without choosing a replacement or resolving competing writes."""
    previous = original_packet.get("previous")
    changes = rejected.get("changes")
    if (not isinstance(previous, dict) or rejected.get("kind") != "revise"
            or not isinstance(changes, list) or len(changes) > 24):
        return []
    graph = previous.get("graph_edit")
    original_steps = previous.get("steps")
    if not isinstance(graph, dict) or not isinstance(graph.get("actions"), list) or not isinstance(original_steps, list):
        return []
    targets = _authored_targets(graph["actions"])
    if targets is None:
        return []
    steps = original_steps
    path = "/previous/steps"
    edited_steps = False
    replacements = defaultdict(list)
    for index, change in enumerate(changes):
        if not isinstance(change, dict):
            return []
        if change.get("op") == "itinerary":
            if edited_steps:
                return []  # No single ordered itinerary was proposed.
            edited_steps = True
            path, steps = f"/changes/{index}/steps", change.get("steps")
        elif change.get("op") == "outbound":
            source = _stage(change.get("source"))
            if source is None:
                return []  # An unbound source could refer to any of the visited stages.
            replacements[source].append(_replacement_targets(change))
    if not (edited_steps or replacements) or not isinstance(steps, list) or len(steps) > 32:
        return []

    findings = []
    source = None
    used_indexes = set()
    for index, step in enumerate(steps):
        if type(step) is int:
            original_index = step
            step = original_steps[original_index] if 0 <= original_index < len(original_steps) and original_index not in used_indexes else None
            used_indexes.add(original_index)
        target = _stage(step.get("stage")) if isinstance(step, dict) else None
        at = f"{path}/{index}"
        if target is None:
            findings.append({"code":"unresolved_itinerary_step", "path":at,
                             "message":"This visit must use an explicit stage or a valid, unused index into the original itinerary."})
        elif source is not None and (edited_steps or source in replacements):
            tables = replacements.get(source, [])
            prior = targets.get(source, set())
            if len(tables) > 1:
                # A duplicate replacement has no effective winner, even if its last table looks usable.
                if target not in prior and all(table is not None and target not in table for table in tables):
                    findings.append({"code":"ambiguous_itinerary_connection", "path":at,
                                     "message":f"The original and all proposed tables lack the consecutive visit {source} -> {target}. The source has conflicting replacements; no table was selected."})
            else:
                effective = tables[0] if tables else prior
                if effective is not None and target not in effective:
                    findings.append({"code":"missing_itinerary_connection", "path":at,
                                     "message":f"The authored source table does not support the consecutive itinerary visits {source} -> {target}."})
        source = target
    return findings
