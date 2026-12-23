"""Review-only edits selected by the planning agent for its own incomplete handoffs."""
from collections import defaultdict
from copy import deepcopy
from itertools import pairwise

from agents.core.orchestrator.canvas_connections import _replaceable_default, canvas_packet
from agents.core.orchestrator.indexed_repair import normalize_indexed_repair, validate_indexed_goals


FORMAT = "canvas_handoffs.v2"
# These owner fields publish stage-valued outcomes. The old compact owner packet
# carries no destination binding for arbitrary categorical observation fields.
_STAGE_SIGNALS = {"next_stage", "utm_clear_next_stage"}
_MISSING = ("observation", "contradiction", "measurement_limit")


def _family(signal):
    return signal.partition(":")[0] if signal else None


def _protected(row, roles):
    return row["target"] in (roles["guard"], roles["failure"])


def _choices(p, src, dst):
    rows = p["current_outbound"][src]
    needed = p["desired_walk_targets"][src]
    roles = p["roles"]
    replaceable = _replaceable_default(rows, needed, roles)
    choices = [{"action":"replace_default","old_target":replaceable}] if replaceable else []
    used = {r["when"] for r in rows}
    signals = p["owners"].get(src, {}).get("predicates", [])
    for when in signals:
        family, _, outcome = when.partition(":")
        if family not in _STAGE_SIGNALS or outcome != dst or when in used:
            continue
        # A competing protective signal on a different field can coexist with this one.
        guards = [i for i,r in enumerate(rows) if _protected(r, roles) and r["when"] and _family(r["when"]) != family]
        slots = list(range(max(guards, default=-1) + 1, len(rows) + 1))
        obsolete = [r["when"] for r in rows if not r["default_route"] and _family(r["when"]) == family
                    and r["target"] not in needed and r["target"] not in roles.values()
                    and r["when"].partition(":")[2] == r["target"]]
        for old in [None, *obsolete]:
            if old is None and len(rows) >= 32:
                continue
            explicit = {"old_when":old} if old else {}
            choices.append({"action":"replace_condition" if old else "insert_condition",
                            "when":when, **explicit, "priorities":slots})
            if guards:
                failure = [r for r in rows if r["target"] == roles["failure"] and r["when"]]
                can_hold = len(failure) == 1 and all(r["when"] for r in rows)
                choices.append({"action":"prioritize_protected_then_insert","when":when, **explicit,
                                "hold_options":[False,True] if can_hold else [False]})
    return choices


def _gaps(p):
    gaps = {}
    for i, (first, second) in enumerate(pairwise(p["itinerary"])):
        src, dst = first["stage"], second["stage"]
        if src in p["current_outbound"] and all(r["target"] != dst for r in p["current_outbound"][src]):
            gaps[f"visit_{i}"] = {"source":src, "target":dst, "source_visit":i, "target_visit":i+1,
                                 "choices":_choices(p,src,dst)}
    if not 0 < len(gaps) <= 31:
        raise ValueError("Expected a bounded set of missing adjacent visits.")
    return gaps


def handoff_packet(original, result, sources):
    p = canvas_packet(original,result,sources)
    p.update(repair_format=FORMAT,handoffs=_gaps(p))
    p["instruction"] = (
        "Your primary proposal already chose each adjacent visit. The operator asked to connect them. "
        "Author one explicit edit for EVERY handoff. Read its exact source/target visit purpose, owner phase, "
        "evidence and operator answer. Choose the supported mechanism and cite the most relevant operator_evidence IDs. "
        "A priority inserts before that original row (zero-based; the last slot appends). Evaluated conditions can "
        "coexist: first match wins, then the default if none matches. Replace an obsolete default/condition only when "
        "the operator's evidence supersedes it; do not keep a shortcut that bypasses a prerequisite. Prioritizing "
        "protected outcomes deliberately puts existing guard/failure conditions first, then your new condition, then "
        "other outcomes. hold_on_missing=true explicitly uses a retained failure outcome as the fallback. "
        "When the answer and registered evidence suffice, revise. Only clarify a specific missing scientific observation, "
        "measurement limit or contradiction tied to one visit. Do not ask for permission to connect your own endpoints. "
        "Capability registration is not evidence a device ran. This proposal cannot execute."
    )
    return p


def _object(fields):
    return {"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}


def _enum(values, kind="string"):
    return {"type":kind,"enum":list(values)}


def _form(choice):
    fields = {k:_enum([v]) for k,v in choice.items() if k not in ("priorities","hold_options")}
    if "priorities" in choice:
        fields["priority"] = _enum(choice["priorities"],"integer")
    if "hold_options" in choice:
        fields["hold_on_missing"] = _enum(choice["hold_options"],"boolean")
    fields.update(evidence={"$ref":"#/$defs/Evidence"},reason={"$ref":"#/$defs/Reason"})
    return _object(fields)


def handoff_schema(p):
    gaps = p["handoffs"]
    forms = []
    ids = [r["id"] for r in p["operator_evidence"]]
    if all(row["choices"] for row in gaps.values()):
        slots = {k:{"anyOf":[_form(o) for o in row["choices"]]} for k,row in gaps.items()}
        forms.append(_object({"kind":_enum(["revise"]),"handoffs":_object(slots)}))
    forms.append(_object({"kind":_enum(["clarify"]),"visit":_enum(gaps),"missing":_enum(_MISSING),
                          "question":{"type":"string","minLength":1,"maxLength":300}}))
    return {"$defs":{"Evidence":{"type":"array","minItems":1,"maxItems":len(ids),"items":_enum(ids,"integer")},
                     "Reason":{"type":"string","minLength":1,"maxLength":160}}, "anyOf":forms}


def _selected(option, raw):
    fields = dict(option)
    if "priorities" in fields:
        index = raw.get("priority")
        if type(index) is not int or index not in fields.pop("priorities"):
            return False
        fields["priority"] = index
    if "hold_options" in fields:
        flag = raw.get("hold_on_missing")
        if type(flag) is not bool or flag not in fields.pop("hold_options"):
            return False
        fields["hold_on_missing"] = flag
    return fields == {k:v for k,v in raw.items() if k not in ("reason","evidence")}


def _table(rows, selections, roles):
    old = deepcopy(rows)
    before, retired, seen, used_signals = {}, set(), set(), set()
    promoted = None
    for take in selections:
        key = (take["action"],take["target"],take.get("when"),take.get("priority"),
               take.get("old_target"),take.get("old_when"),take.get("hold_on_missing"))
        if key in seen:
            # Both visits explicitly selected the same transition. Keep each rationale on its visit receipt.
            continue
        seen.add(key)
        added = {"target":take["target"],"when":take.get("when"),"default_route":False,"reason":take["reason"]}
        action = take["action"]
        if action == "replace_default":
            index = next(i for i,r in enumerate(rows) if r["default_route"] and r["target"] == take["old_target"])
            if index in retired:
                raise ValueError("The same default cannot be replaced twice.")
            retired.add(index)
            old[index] = {**added,"default_route":True}
            continue
        if "old_when" in take:
            index = next(i for i,r in enumerate(rows) if r["when"] == take["old_when"])
            if index in retired:
                raise ValueError("The same prior condition cannot be replaced twice.")
            retired.add(index)
            old[index] = None
        if take["when"] in used_signals:
            raise ValueError("A predicate cannot have competing handoff edits.")
        used_signals.add(take["when"])
        if action == "prioritize_protected_then_insert":
            if promoted is not None:
                raise ValueError("A source cannot have two independent priority promotions.")
            promoted = (added,take["hold_on_missing"])
        else:
            position = take["priority"]
            if position in before:
                raise ValueError("Two distinct inserts specify the same priority.")
            before[position] = added
    if promoted:
        if len(seen) != 1:
            raise ValueError("A priority promotion cannot overlap another edit to the source.")
        new, hold = promoted
        kept = [r for r in old if r is not None]
        protected = [r for r in kept if _protected(r,roles)]
        others = [r for r in kept if not _protected(r,roles)]
        table = [*protected,new,*others]
        if hold:
            for r in table:
                r["default_route"] = r["target"] == roles["failure"] and r in protected
        return table
    table = []
    for index, row in enumerate([*old,None]):
        if index in before:
            table.append(before[index])
        if row is not None:
            table.append(row)
    return table


def handoff_delta(p, raw):
    if p.get("repair_format") != FORMAT or p.get("handoffs") != _gaps(p) or not isinstance(raw,dict):
        raise ValueError("The handoff inventory does not match the scoped proposal.")
    if raw.get("kind") == "clarify":
        if (set(raw) != {"kind","question","visit","missing"} or not isinstance(raw["visit"],str)
                or raw["visit"] not in p["handoffs"] or raw["missing"] not in _MISSING):
            raise ValueError("A scientific clarification must identify its visit and missing information.")
        return {**normalize_indexed_repair({"kind":"clarify","question":raw["question"],"groups":[],"outbound":{}},
                                            original_packet=p),"handoffs":[]}
    if (set(raw) != {"kind","handoffs"} or raw.get("kind") != "revise" or not isinstance(raw["handoffs"],dict)
            or set(raw["handoffs"]) != set(p["handoffs"])):
        raise ValueError("Every missing handoff requires an explicitly authored choice.")
    details, by_source, attribution = [], defaultdict(list), {}
    spans = p["operator_evidence"]
    for name, gap in p["handoffs"].items():
        raw_edit = raw["handoffs"][name]
        if not isinstance(raw_edit,dict) or not any(_selected(o,raw_edit) for o in gap["choices"]):
            raise ValueError(f"The chosen edit is not admissible for {name}.")
        reason, refs = raw_edit.get("reason"),raw_edit.get("evidence")
        if (not isinstance(reason,str) or not reason.strip() or len(reason)>160 or not isinstance(refs,list) or not refs
                or any(type(i) is not int or not 0 <= i < len(spans) for i in refs) or len(set(refs)) != len(refs)):
            raise ValueError("Every handoff requires a bounded rationale and distinct evidence references.")
        item = {k:v for k,v in gap.items() if k != "choices"} | deepcopy(raw_edit)
        details.append(item)
        source = item["source"]
        by_source[source].append(item)
        for i in refs:
            reasons, sources = attribution.setdefault(i,([],[]))
            if reason not in reasons:
                reasons.append(reason)
            if source not in sources:
                sources.append(source)
    blocks = {}
    for source, selections in by_source.items():
        rows = _table(p["current_outbound"][source],selections,p["roles"])
        if (sum(r["default_route"] for r in rows) != 1 or len({r["when"] for r in rows}) != len(rows)
                or not set(p["desired_walk_targets"][source]) <= {r["target"] for r in rows}):
            raise ValueError("The combined edits leave an ambiguous table or a disconnected visit.")
        blocks[source] = {"evidence":selections[0]["evidence"],"reason":selections[0]["reason"],"routes":rows}
    canonical = normalize_indexed_repair({"kind":"revise","groups":[],"outbound":blocks},original_packet=p)
    indices = {c["source"]:i for i,c in enumerate(canonical["changes"])}
    goals = [{"quote":spans[i]["quote"], "evidence_id":i, "start":spans[i]["start"], "end":spans[i]["end"],
              "reason":"\n".join(reasons), "changes":[indices[s] for s in sources]}
             for i,(reasons,sources) in attribution.items()]
    canonical["goals"] = validate_indexed_goals(p["request"],canonical["changes"],goals)
    return {**canonical,"handoffs":details}
