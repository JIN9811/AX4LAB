"""Complete an answered feedback choice without asking the same review question again."""
from copy import deepcopy

from agents.core.orchestrator.review_method import decision_keys


FORMAT = "decision_completion.v1"
PROBLEMS = ("missing_evidence", "conflicting_evidence", "unavailable_choice")


class DecisionHold(ValueError):
    def __init__(self, decision, problem, source_refs, reason):
        super().__init__(reason)
        self.detail = {"decision": decision, "problem": problem, "source_refs": source_refs, "reason": reason}


def hold_sources(packet):
    sources = {"review_boundary": "review_boundary"}
    for row in packet["operator_evidence"]:
        sources[f"current:{row['id']}"] = f"operator_evidence[{row['id']}]"
    for index in range(len(packet["retained_context"]["operator_answers"])):
        sources[f"prior:{index}"] = f"retained_context.operator_answers[{index}]"
    for owner in sorted(packet["phase_choices"]):
        sources[f"registered:{owner}"] = f"decisions.{owner}"
    return sources


def completion_view(view, packet):
    decision = packet["completion"]["decision"]
    if decision not in decision_keys(packet):
        raise ValueError("This answered choice is no longer in the current review.")
    return {**view, "view":FORMAT, "task":"complete_review_decisions", "answered_decision":decision,
            "hold_sources":hold_sources(packet), "instruction":
            "Author the requested review now. The question is a previous provider message; the operator has answered it. "
            "Use the current and retained operator answers to choose the boundary and every current phase decision. "
            "Keep the measured method and previously authored seed/trial/after_result. Current and historical study "
            "evidence describe this review; no measured data or permission to execute is implied. "
            "Return kind=revise, boundary, phase_decisions, evidence, reason. In each owner select priority, protect, "
            "phase, waiting and on_missing from its published alternatives, followed by current evidence IDs and your "
            "reason. When signals coexist, make explicit which takes priority. Retained operator decisions inform the "
            "selection; the numeric evidence IDs in a revision refer only to the current operator message. "
            "If a materially missing fact, conflict or unavailable registered outcome prevents any safe review proposal, "
            "return kind=hold, decision, problem, source_refs and a specific declarative reason supported by those "
            "sources. Repeating the earlier question or asking permission to write the proposal is not a hold. "
            "Use the operator's language. No execution."}


def _ordered_fields(schema, fields):
    schema["properties"] = {field: schema["properties"][field] for field in fields}
    schema["required"] = [field for field in fields if field in schema["required"]]


def completion_schema(packet, existing):
    alternatives = []
    for branch in existing["anyOf"]:
        if branch["properties"]["kind"].get("const") != "revise":
            continue
        revise = deepcopy(branch)
        _ordered_fields(revise, ("kind", "boundary", "phase_decisions", "evidence", "reason"))
        for phase in revise["properties"]["phase_decisions"]["properties"].values():
            _ordered_fields(phase, ("priority", "protect", "phase", "waiting", "on_missing", "evidence", "reason"))
        alternatives.append(revise)
    fields = {"kind":{"const":"hold"}, "decision":{"type":"string","enum":decision_keys(packet)},
              "problem":{"type":"string","enum":list(PROBLEMS)},
              "source_refs":{"type":"array","minItems":1,"maxItems":4,
                             "items":{"type":"string","enum":list(hold_sources(packet))}},
              "reason":{"type":"string","minLength":12,"maxLength":220}}
    alternatives.append({"type":"object","additionalProperties":False,"properties":fields,"required":list(fields)})
    return {"anyOf":alternatives}


def completion_reply(packet, raw):
    if not isinstance(raw, dict) or raw.get("kind") not in ("revise", "hold"):
        raise ValueError("An answered feedback decision requires a review proposal or an evidence-backed hold.")
    if raw["kind"] == "revise":
        return raw
    if set(raw) != {"kind", "decision", "problem", "source_refs", "reason"}:
        raise ValueError("The feedback hold is incomplete.")
    key, problem, refs, reason = (raw[name] for name in ("decision", "problem", "source_refs", "reason"))
    if (key not in decision_keys(packet) or problem not in PROBLEMS or not isinstance(refs,list)
            or not 1 <= len(refs) <= 4 or not all(isinstance(ref,str) and ref in hold_sources(packet) for ref in refs)
            or len(set(refs)) != len(refs) or not isinstance(reason,str) or not 12 <= len(reason.strip()) <= 220
            or any(char in reason for char in "\r\n?？")):
        raise ValueError("The hold must identify an available decision and cite a specific unresolved fact.")
    operator_refs = [ref for ref in refs if ref.startswith(("current:", "prior:"))]
    if problem == "conflicting_evidence" and len(operator_refs) < 2:
        raise ValueError("A reported conflict must cite two distinct operator sources.")
    if problem == "unavailable_choice":
        owner_ref = "review_boundary" if key == "boundary" else "registered:" + key.split(".")[1]
        if owner_ref not in refs:
            raise ValueError("An unavailable outcome must cite the affected registered decision.")
    raise DecisionHold(key, problem, refs, reason)
