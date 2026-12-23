"""Bind a correction to the structurally valid itinerary in the same author's rejected proposal."""
from copy import deepcopy

from pydantic import ValidationError

from agents.core.orchestrator.experiment_route import Step
from agents.core.orchestrator.operator_revision import Itinerary, Node
from orchestrator.approval_binding import fingerprint


_POLICY = "retain_primary_itinerary"
_EDGE_FINDINGS = {"missing_itinerary_connection","ambiguous_itinerary_connection"}


def _binding(index, change):
    return {"policy":_POLICY, "edit_index":index, "itinerary_digest":fingerprint(change),
            "step_count":len(change["steps"])}


def repair_walk_scope(original, document, findings):
    """An absent binding leaves the existing full correction contract in effect."""
    changes = document.get("changes") if isinstance(document,dict) and document.get("kind") == "revise" else None
    if not isinstance(changes,list) or not 1 <= len(changes) <= 24 or not isinstance(findings,list):
        return None
    indices = [i for i,c in enumerate(changes) if isinstance(c,dict) and c.get("op") == "itinerary"]
    if len(indices) != 1:
        return None
    index = indices[0]
    path = f"/changes/{index}"
    for issue in findings:
        if not isinstance(issue,dict):
            return None
        location = issue.get("path","")
        if (not isinstance(location,str) or (issue.get("code") not in _EDGE_FINDINGS and
                (location == path or location.startswith(path+"/") or issue.get("code") == "unresolved_itinerary_step"))):
            return None
    try:
        walk = Itinerary.model_validate(changes[index])
        previous, roles, owners = original["previous"], original["roles"], original["owners"]
        entry,guard,success,failure = (roles[k] for k in ("entry","guard","success","failure"))
        fixed = {entry,guard,success,failure}
        active = {a["stage"] for a in previous["graph_edit"]["actions"] if a.get("op") == "add_node"}
        active &= owners.keys()
        for change in changes:
            if isinstance(change,dict) and change.get("op") == "node" and change.get("stage") in owners:
                try:
                    active.add(Node.model_validate(change).stage)
                except ValidationError:
                    continue
        active -= fixed
        seen, visits = set(), []
        for ref in walk.steps:
            if isinstance(ref,int):
                if ref in seen or ref >= len(previous["steps"]):
                    return None
                seen.add(ref)
                step = Step.model_validate(previous["steps"][ref])
            else:
                step = ref
            if step.stage not in active | fixed or not step.purpose.strip():
                return None
            if step.operation is not None and step.operation not in owners.get(step.stage,{}).get("operations",[]):
                return None
            visits.append(step.stage)
        if (len(fixed) != 4 or visits[0] != entry or visits[-1] != success or guard not in visits
                or entry in visits[1:] or {success,failure}.intersection(visits[:-1]) or not active.intersection(visits)):
            return None
    except (AttributeError,IndexError,KeyError,TypeError,ValidationError):
        return None
    return _binding(index,changes[index])


def constrain_walk_schema(schema,repair_format,lock):
    if lock is None:
        return schema
    revised = deepcopy(schema)
    defs = revised["$defs"]
    if repair_format == "source_keyed.v1":
        defs["Itinerary"] = {"type":"object","additionalProperties":False,"required":["op"],
                             "properties":{"op":{"type":"string","const":"retain_itinerary"}}}
    elif repair_format == "source_indexed.v2":
        walk = defs["IndexedWalk"]
        del walk["properties"]["steps"]
        walk["properties"]["retain"] = {"type":"boolean","const":True}
        walk["required"] = ["retain" if field == "steps" else field for field in walk["required"]]
    else:
        raise ValueError("Unsupported retained itinerary correction format.")
    return revised


def expand_walk_reference(raw,repair_format,lock,primary_document):
    """Resolve an explicit marker before existing scope/goal validation. Never apply an unanswered question."""
    if lock is None:
        return raw
    if (not isinstance(lock,dict) or type(lock.get("edit_index")) is not int or type(lock.get("step_count")) is not int
            or not isinstance(primary_document,dict) or primary_document.get("kind") != "revise"):
        raise ValueError("Invalid retained itinerary binding.")
    index = lock["edit_index"]
    changes = primary_document.get("changes")
    if not isinstance(changes,list) or not 0 <= index < len(changes) <= 24:
        raise ValueError("The retained itinerary is absent from the primary proposal.")
    primary = changes[index]
    if (not isinstance(primary,dict) or primary.get("op") != "itinerary" or not isinstance(primary.get("steps"),list)
            or not 1 <= len(primary["steps"]) <= 32 or _binding(index,primary) != lock):
        raise ValueError("The retained itinerary differs from the sealed primary proposal.")
    if repair_format not in ("source_keyed.v1","source_indexed.v2") or not isinstance(raw,dict):
        raise ValueError("Unsupported retained itinerary response.")
    if raw.get("kind") == "clarify":
        if raw.get("groups") or raw.get("outbound") or raw.get("itinerary") is not None:
            raise ValueError("A clarification cannot submit or retain edits.")
        return raw
    if (raw.get("kind") != "revise" or raw.get("question") is not None
            or not isinstance(raw.get("groups"),list) or len(raw["groups"]) > 24):
        raise ValueError("A retained plan requires a completed revision without an open question.")
    result = deepcopy(raw)
    count = 0
    for group in result["groups"]:
        if (not isinstance(group,dict) or not isinstance(group.get("changes"),list)
                or not 1 <= len(group["changes"]) <= 24):
            raise ValueError("A correction group requires typed edits.")
        for i,edit in enumerate(group["changes"]):
            if isinstance(edit,dict) and edit.get("op") in ("itinerary","retain_itinerary"):
                if repair_format != "source_keyed.v1" or edit != {"op":"retain_itinerary"}:
                    raise ValueError("A retained itinerary cannot be rewritten.")
                group["changes"][i] = deepcopy(primary)
                count += 1
    if repair_format == "source_indexed.v2":
        marker = result.get("itinerary")
        if not isinstance(marker,dict) or set(marker) != {"retain","evidence","reason"} or marker["retain"] is not True:
            raise ValueError("Retain the original indexed itinerary with its operator evidence.")
        del marker["retain"]
        marker["steps"] = deepcopy(primary["steps"])
        count += 1
    elif "itinerary" in result:
        raise ValueError("A keyed correction cannot supply a second itinerary field.")
    if count != 1:
        raise ValueError("A completed correction must explicitly retain the primary itinerary exactly once.")
    return result
