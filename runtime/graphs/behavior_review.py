"""Exercise operator-grounded examples against the registered runtime's own branch selection."""
from collections import defaultdict

from graphs.review_branch_evidence import _coexisting, _native_table


def exercise_examples(graph, capabilities, examples):
    rows = defaultdict(list)
    for edge in graph["edges"]:
        rows[edge["source"]].append(edge)
    outcomes = []
    tables = {}
    for example in examples:
        source, signals = example["source"], example["signals"]
        if example.get("evidence_kind") == "procedure_handoff":
            target = example["expected"]
            itinerary = graph.get("itinerary", [])
            ordinary = [edge["target"] for edge in rows[source]
                        if not edge.get("when") and edge.get("default_route", True)]
            # This checks a normal connection in the authored program, not a device signal or receipt.
            adjacent = any(s == source and t == target for s, t in zip(itinerary,itinerary[1:]))
            outcomes.append({**example, "selected":ordinary[0] if len(ordinary)==1 else None,
                             "passed":adjacent and ordinary == [target], "check":"authored_itinerary_and_default"})
            continue
        selected, reason = None, None
        published = capabilities.get(source, {}).get("predicates", ())
        try:
            if any(signal not in published for signal in signals):
                raise ValueError("An observed field is no longer published by its owner.")
            if source not in tables:
                tables[source] = _native_table(source, rows[source], published)
            state = _coexisting(signals[0], signals[-1]) if signals else {}
            if state is None:
                raise ValueError("The two observations cannot coexist.")
            selected = tables[source].next_stage(source, guardian_decision=state.get("guardian_decision", ""),
                                                 state_metadata=state)
        except ValueError as exc:
            reason = str(exc)
        outcomes.append({**example, "selected": selected, "passed": selected == example["expected"] and reason is None,
                         **({"reason": reason} if reason else {})})
    return outcomes


def behavior_findings(outcomes):
    return [{"code": "operator_behavior_mismatch", "source": r["source"], "witness": r,
             "detail": f"{r['source']}: {r['signals']} selected {r['selected']!r}; expected {r['expected']!r} "
                       f"for the operator requirement «{r['quote']}».",
             "evidence": ["operator_text", "owner.predicates", "graph_edit"]}
            for r in outcomes if not r["passed"]]
