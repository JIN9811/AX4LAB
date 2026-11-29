"""Counterexamples for review-only routing across a registered owner's repeated phases."""
from collections import defaultdict
from itertools import pairwise

from graphs.schema import GraphConfig, GraphEdge


def _native_table(source, rows, published):
    defaults, edges = [], []
    for row in rows:
        when = row.get("when")
        if when is not None and (when not in published or ":" not in when):
            raise ValueError("An authored condition lacks a published field/value contract.")
        default = row.get("default_route", when is None)
        if default:
            defaults.append(row["target"])
        meta = {"runtime_edge":"logical_transition","default_transition":default}
        if when is not None:
            field, value = when.split(":",1)
            meta.update(condition_key=field,condition_value=value)
        edges.append(GraphEdge(source=source,target=row["target"],condition=when or "default",metadata=meta))
    if len(defaults) != 1:
        raise ValueError("The source has no unique authored default.")
    # No runtime, handlers or registry instance is created. This is the native condition/fallback evaluator.
    return GraphConfig(id="phase_review",name="Phase review",entry_node=source,nodes=[],edges=edges,
                       transitions={source:defaults[0]})


def _coexisting(left,right):
    frame = {}
    for predicate in (left,right):
        field,value = predicate.split(":",1)
        node = frame
        parts = field.split(".")
        for part in parts[:-1]:
            if not isinstance(node.setdefault(part,{}),dict):
                return None
            node = node[part]
        if parts[-1] in node and node[parts[-1]] != value:
            return None
        node[parts[-1]] = value
    return frame


def _finding(code,source,message,**witness):
    return {"code":code,"source":source,"message":message,"witness":witness}


def _visit_matches(h,walk,rows):
    i = h.get("source_visit")
    return (type(i) is int and 0 <= i < len(walk)-1 and type(h.get("target_visit")) is int
            and h["target_visit"] == i+1 and walk[i:i+2] == [h["source"],h.get("target")]
            and isinstance(h.get("evidence"),list) and h["evidence"]
            and all(type(ref) is int and 0 <= ref < 24 for ref in h["evidence"])
            and len(h["evidence"]) <= 24
            and any(r.get("when") == h["when"] and r["target"] == h.get("target") for r in rows))


def branch_review_findings(preview, *, owner_capabilities, roles, handoffs):
    """Report concrete native selections. Empty results certify only the tested routing counterexamples."""
    if (not isinstance(preview,dict) or preview.get("schema_version") != "agent_route_preview.v1"
            or preview.get("execution_enabled") is not False):
        return [_finding("phase_review_unverified","","No compiled review-only graph was supplied.")]
    grouped, scoped = defaultdict(list), defaultdict(list)
    walk, edges = preview.get("itinerary"), preview.get("edges")
    if (not isinstance(walk,list) or len(walk)>32 or not isinstance(edges,list) or len(edges)>96
            or not isinstance(handoffs,list) or len(handoffs)>31):
        return [_finding("phase_review_unverified","","The plan exceeds the review contract or lacks its itinerary.")]
    for row in edges:
        if not isinstance(row,dict) or not isinstance(row.get("source"),str) or not isinstance(row.get("target"),str):
            return [_finding("phase_review_unverified","","A compiled edge lacks an identifiable source or target.")]
        grouped[row["source"]].append(row)
    for h in handoffs:
        if isinstance(h,dict) and h.get("when") and isinstance(h.get("source"),str):
            scoped[h["source"]].append(h)
    protected = {roles["failure"],roles["guard"]}
    findings = []
    guard = roles["guard"]
    guard_rows = grouped.get(guard,[])
    active = {n.get("id") for n in preview.get("nodes",[]) if isinstance(n,dict) and n.get("role") == "capability"}
    if any(r["target"] in active and r["target"] not in roles.values()
           and r.get("default_route",r.get("when") is None) for r in guard_rows):
        published = owner_capabilities.get(guard,{}).get("predicates",[])
        try:
            guard_table = _native_table(guard,guard_rows,published)
        except ValueError as exc:
            findings.append(_finding("guard_review_unverified",guard,str(exc)))
        else:
            # An arbitrary guard role cannot inherit the runtime Guardian's decision boundary.
            native_guard = guard == "guardian" and {"guardian_decision:continue", "guardian_decision:stop",
                                                     "guardian_decision:error"}.issubset(published)
            select = guard_table.next_stage if native_guard else guard_table.configured_next_stage
            selected = select(guard, guardian_decision="", state_metadata={})
            if selected in active and selected not in roles.values() and selected in owner_capabilities:
                fields = sorted({r["when"].split(":",1)[0] for r in guard_rows if r.get("when")})
                findings.append(_finding("guard_decision_missing",guard,
                    f"The review graph selects {selected} when the decision is absent.",
                    signal_inputs={},absent_fields=fields,selected_target=selected))
    for source,rows in grouped.items():
        if source in roles.values() or walk.count(source)<2:
            continue
        destinations = {dst for src,dst in pairwise(walk) if src == source}
        if len(destinations) <= 1 and len({row["target"] for row in rows}) <= 1:
            if not any(_visit_matches(h,walk,rows) for h in scoped[source]):
                if scoped[source]:
                    findings.append(_finding("phase_review_unverified",source,
                        "The cited handoff does not match this itinerary occurrence and condition."))
                continue
        owner = owner_capabilities.get(source,{})
        phases = owner.get("phase_contracts",{})
        published = owner.get("predicates",[])
        conditional = [r for r in rows if isinstance(r.get("when"),str)]
        fields = {r["when"].partition(":")[0] for r in conditional}
        registered_fields = {when.partition(":")[0] for when in published if isinstance(when,str) and ":" in when}
        if len(registered_fields | fields)<2:
            continue
        if not isinstance(phases,dict) or len(phases)<2:
            if scoped[source]:
                findings.append(_finding("phase_review_unverified",source,
                                         "The owner has no registered contracts distinguishing the reviewed phases."))
            continue
        try:
            table = _native_table(source,rows,published)
        except ValueError as exc:
            findings.append(_finding("phase_review_unverified",source,str(exc)))
            continue
        selected = table.next_stage(source,state_metadata={})
        if selected not in protected:
            findings.append(_finding("phase_signals_missing",source,
                f"No registered phase signal is present; the authored fallback selects {selected}.",
                signal_inputs={},absent_fields=sorted(registered_fields | fields),selected_target=selected))
        elif not conditional:
            findings.append(_finding("phase_review_unverified",source,
                "The fallback is protective, but none of this repeated owner's phase signals is tested.",
                signal_inputs={},absent_fields=sorted(registered_fields),selected_target=selected))
        normal = [r for r in conditional if r["target"] not in protected]
        guards = [r for r in conditional if r["target"] in protected]
        witnesses = set()
        for expected,against,h in [
            *((g,normal,None) for g in guards),
            *(({"when":v["when"],"target":v.get("target")},normal,v) for v in scoped[source]),
        ]:
            if h is not None and not _visit_matches(h,walk,rows):
                if "scope" not in witnesses:
                    findings.append(_finding("phase_review_unverified",source,
                        "The cited handoff does not match this itinerary occurrence and condition."))
                    witnesses.add("scope")
                continue
            for other in against:
                if other["target"] == expected["target"] or other["when"].split(":",1)[0] == expected["when"].split(":",1)[0]:
                    continue
                frame = _coexisting(expected["when"],other["when"])
                if frame is None:
                    continue
                selected = table.next_stage(source,state_metadata=frame)
                if selected in protected or selected == expected["target"]:
                    continue
                if h is None:
                    key = ("guard",expected["when"])
                    if key not in witnesses:
                        findings.append(_finding("phase_guard_shadowed",source,
                            f"With both reported outcomes present, {selected} wins over the protective branch.",
                            signal_inputs=frame,selected_target=selected,protective_target=expected["target"],
                            protective_when=expected["when"],competing_when=other["when"]))
                        witnesses.add(key)
                else:
                    key = ("visit",h["source_visit"])
                    if key not in witnesses:
                        findings.append(_finding("phase_handoff_shadowed",source,
                            f"With both reported outcomes present, {selected} wins; the reviewed handoff to "
                            f"{h['target']} cannot be verified for visit {h['source_visit']}.",
                            signal_inputs=frame,selected_target=selected,handoff_target=h["target"],
                            handoff_when=h["when"],competing_when=other["when"],source_visit=h["source_visit"],
                            target_visit=h["target_visit"],evidence=list(h["evidence"])))
                        witnesses.add(key)
                break
    if len(findings)>12:
        return [*findings[:11],_finding("phase_review_unverified","","Additional routing witnesses exceed the review limit.",
                                        omitted=len(findings)-11)]
    return findings
