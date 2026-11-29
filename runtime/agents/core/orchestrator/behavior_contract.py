"""Independently interpret operator language as observable examples for a proposed program."""
from copy import deepcopy
from hashlib import sha256
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agents.core.orchestrator.experiment_route import InverseRouteResponseSchema, read_route_reply
from orchestrator.approval_binding import fingerprint


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    quote: str = Field(min_length=1, max_length=320)
    condition_quote: str | None = Field(default=None, min_length=1, max_length=240)
    action_quote: str | None = Field(default=None, min_length=1, max_length=240)
    source: str = Field(min_length=1, max_length=80)
    observed: str = Field(min_length=1, max_length=160)
    simultaneous: str | None = Field(default=None, min_length=1, max_length=160)
    expected: str = Field(min_length=1, max_length=80)


    @property
    def signals(self):
        if self.observed in {"no_report", "procedure_handoff"}:
            if self.simultaneous is not None:
                raise ValueError("A procedural handoff or absent report cannot carry a simultaneous observation.")
            return []
        return [self.observed] if self.simultaneous is None else [self.observed, self.simultaneous]


class GroundingError(ValueError):
    """The provider returned a complete reply, but its examples cannot be grounded."""


class Interpretation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["examples", "branch_edit", "protocol_only", "clarify", "reconstruct_study"]
    study_id: str | None = None
    language: Literal["ko", "en"] | None = None
    examples: list[Example] = Field(max_length=12)
    explanation: str = Field(min_length=1, max_length=400)


def intent_request(request, scope, retained):
    caps = scope["capabilities"]
    signals = {name: sorted(cap.get("predicates", ())) for name, cap in caps.items()}
    packet = {
        "operation": "interpret_experiment_behavior", "operator_text": request,
        "conversation": scope["planning_brief"], "roles": scope["roles"],
        "editing_existing_program": scope.get("editing_existing_program", False),
        "owners": {s: {k: v for k, v in cap.items() if k in ("operations", "predicates", "phase_contracts")}
                   for s, cap in caps.items()},
        "retained_examples": retained,
        "retrieved_study_ids": sorted(scope.get("studies", {})),
        "response_form": {"kind": "branch_edit | examples | protocol_only | clarify",
                          "examples": [{"quote": "exact operator text", "source": "registered source",
                                        "observed": "one exact source predicate, or no_report for explicit absence",
                                        "simultaneous": "second independent predicate, otherwise null",
                                        "expected": "immediate destination"}],
                          "explanation": "short reason or focused question"},
        "instruction": (
            "Build requirements from the operator's goal, answers and current capabilities. If the operator "
            "only refers to an earlier experiment, ask for the missing scientific or operational requirement. "
            "Quantities, materials, design bounds, budgets, adaptive sampling and general readiness requirements "
            "belong to the scientific design. They are not source-to-destination control examples. Choose "
            "protocol_only if the operator has not named both a specific circumstance and what to do instead. "
            "A request to wait for device readiness is an admission constraint, not an edge to a made-up stage. "
            "The graph author also receives the complete operator text and can infer the steps from data needs. "
            "Interpret the operator's words independently of any candidate graph. Work backwards from the "
            "requested outcome. Translate meaningful control requirements into small observable examples: "
            "source stage, its observed predicate, any simultaneous second observation, and the expected "
            "immediate destination. A request emitted by a stage IS an observation: select the exact published "
            "predicate that describes it. Use no_report only for a described absence of evidence, never for a "
            "positive request to inspect, repeat or continue. Quote the supporting operator text exactly. Cover distinct positive, "
            "missing, adverse, retry and simultaneous cases where the operator distinguishes them. If a "
            "requirement needs identity, timing or memory that these observable signals cannot represent, "
            "ask a specific question instead of treating a signal name as proof. Do not enumerate unused "
            "capabilities or assume every positive result goes to the normal next stage. Retained examples "
            "stay binding. Replace one only when the operator explicitly revises that same situation; quote "
            "this turn in that example. For a purely scientific/protocol request with no additional routing "
            "requirement use protocol_only. If a material choice cannot be resolved use clarify, no examples, "
            "and put a focused question in explanation. When editing_existing_program is true and the operator "
            "requests ONLY a change in signal-based connections between existing stages, choose branch_edit "
            "even if the experiment itself is adaptive. Quote the complete clause containing both condition "
            "and action from the current turn. For other behavioral requests choose examples. "
            "Do not interpret a request to change measurements, timing, quantities or the procedure as branch_edit. "
            "Reply in the operator's language."
        ),
    }
    schema = Interpretation.model_json_schema()
    props = schema["$defs"]["Example"]["properties"]
    targets = set(caps) | set(scope["roles"].values())
    props["source"]["enum"] = sorted(targets - {scope["roles"]["success"], scope["roles"]["failure"]})
    props["expected"]["enum"] = sorted(targets)
    all_signals = sorted({item for items in signals.values() for item in items})
    props["observed"] = {"enum": [*all_signals, "no_report"]}
    props["simultaneous"] = {"enum": [None, *all_signals]}
    # Constrain both arms at decode time. A prose-only branch change is not a program requirement.
    common = schema["properties"]
    includes = ["examples", "branch_edit"] if packet["editing_existing_program"] else ["examples"]
    row = {"$ref": "#/$defs/Example"}
    def form(kinds, examples):
        return {"type": "object", "properties": {"kind": {"enum": kinds}, "examples": examples,
                "explanation": common["explanation"]}, "required": ["kind", "examples", "explanation"],
                "additionalProperties": False}
    schema = {"$defs": schema["$defs"], "anyOf": [
        form(includes, {"type":"array", "minItems":1, "maxItems":12, "prefixItems":[row], "items":row}),
        form(["protocol_only", "clarify"], {"const":[]}),
    ]}
    if scope.get("source_policy") == "operator_and_current_capabilities":
        if scope.get("conversation_language") in ("ko", "en"):
            packet["conversation_language"] = scope["conversation_language"]
            packet["instruction"] += (" For a number, unit or other language-neutral reply, continue in "
                                      "conversation_language unless the operator explicitly requests a language change.")
        packet["response_form"]["example_evidence"] = (
            "Each example needs a verbatim condition_quote and a separate verbatim action_quote inside quote. "
            "The condition phrase must name an observed event and the action phrase the operator's response "
            "to that event. Never reinterpret parts of a measurement specification as these two phrases. "
            "When those phrases do not exist, use protocol_only, passing the entire request to the graph author.")
        for key in ("condition_quote", "action_quote"):
            props[key] = {"type":"string", "minLength":1, "maxLength":240}
            schema["$defs"]["Example"]["required"].append(key)
        packet["response_form"]["clarification_language"] = ("Return one kind string, examples (an empty array for "
            "clarify or protocol_only), and a 1–400 character explanation. For clarify include language (ko or en) "
            "and put the specific question directly in explanation.")
        schema["anyOf"][-1] = form(["protocol_only"], {"const":[]})
        question = form(["clarify"], {"const":[]})
        question["properties"]["language"] = {"enum":["ko","en"]}
        question["required"].append("language")
        schema["anyOf"].append(question)
    # Mirror the admission invariant in constrained decoding; missing evidence never authorizes a retry.
    example = schema["$defs"]["Example"]
    absent = deepcopy(example)
    absent["properties"]["observed"] = {"enum": ["no_report"]}
    absent["properties"]["simultaneous"] = {"enum": [None]}
    absent["properties"]["expected"] = {"enum": sorted({scope["roles"]["guard"], scope["roles"]["failure"]})}
    variants = [absent]
    if scope.get("source_policy") == "operator_and_current_capabilities":
        handoff = deepcopy(example)
        handoff["properties"]["observed"] = {"enum": ["procedure_handoff"]}
        handoff["properties"]["source"] = {"enum": sorted(targets - {scope["roles"][r] for r in ("guard", "success", "failure")})}
        handoff["properties"]["simultaneous"] = {"enum": [None]}
        variants.append(handoff)
        packet["response_form"]["examples"][0]["observed"] = (
            "procedure_handoff for a normal next step; a registered predicate for a reported outcome; "
            "no_report only for explicitly absent evidence")
        packet["response_form"]["procedure_handoff"] = "A requested ordinary next step after completing this step."
        packet["instruction"] += (
            " For a normal procedure such as 'after finishing A, do B', use observed=procedure_handoff, "
            "source=A and expected=B. This describes the itinerary and ordinary connection, not a sensor report. "
            "Do not turn a successful completion into no_report or a failure destination. If the operator "
            "explicitly wants a particular outcome signal, keep using that owner's registered predicate.")

    if all_signals:
        reported = deepcopy(example)
        reported["properties"]["observed"] = {"enum": all_signals}
        variants.append(reported)
    schema["$defs"]["Example"] = {"anyOf": variants}
    packet["instruction"] += (
        " no_report permits only the registered guard or failure destination. An unclear image is not "
        "a published retry report. Use an explicit reported predicate when supported; otherwise retain "
        "the full requirement for the plan author or ask which observation establishes it.")
    if packet["editing_existing_program"]:
        from agents.core.orchestrator.operating_notes import read_notes
        notes = read_notes(request)
        if notes:
            # A representative walk can traverse a conditional edge. Only an owner's
            # own note can establish a new expectation about that owner's output.
            source_notes = {owner: text for owner, text in notes.items() if owner != "walk"}
            packet["operator_request_digest"] = fingerprint(request)
            packet["operator_source_notes"] = source_notes
            packet["operator_text"] = "\n".join(f"[{owner}] {text}" for owner, text in source_notes.items())
            if not source_notes:
                packet["representative_walk_only"] = notes["walk"]
                schema["anyOf"] = [arm for arm in schema["anyOf"] if arm["properties"]["examples"] == {"const":[]}]
                packet["instruction"] += (" The operator is editing the example sequence only. Keep all existing "
                                          "route checks. Use protocol_only to send the requested visit edit to "
                                          "the graph author, or clarify if the visit is ambiguous.")
            packet["instruction"] += (
                " The operator names full tables in square brackets. The planning author will write and cite each. "
                "Ground the specific changes that supersede previously retained examples, especially a changed "
                "normal handoff. Keep unrelated examples. Do not enumerate the entire operating sheet again here. "
                "A representative walk does not establish any ordinary handoff. Ground a new example only in "
                "the corresponding operator_source_notes entry. For a changed normal destination use "
                "procedure_handoff. For a walk alone retain the current examples using protocol_only. Quote one exact clause "
                "containing both the situation and the requested action. Keep the response concise.")
    return packet, InverseRouteResponseSchema(schema)


def api_behavior_format(decoder):
    """Project the existing intent grammar into the strict object accepted by the API adapter."""
    schema = decoder.schema
    example = schema.get("$defs", {}).get("Example", {})
    variants = example.get("anyOf", [example])
    if not all({"condition_quote", "action_quote"}.issubset(item.get("required", ())) for item in variants):
        return None
    kinds = [kind for form in schema["anyOf"] for kind in form["properties"]["kind"]["enum"]]
    rows = []
    for variant in variants:
        properties = variant["properties"]
        fields = {key: {"type": "string"} for key in ("quote", "condition_quote", "action_quote")}
        for key in ("source", "observed", "expected"):
            fields[key] = {"type": "string", "enum": properties[key]["enum"]}
        fields["simultaneous"] = {"type": ["string", "null"], "enum": properties["simultaneous"]["enum"]}
        rows.append({"type":"object", "properties":fields, "required":list(fields), "additionalProperties":False})
    row = {"anyOf": rows}
    root = {"kind":{"type":"string","enum":kinds}, "language":{"type":"string","enum":["en","ko"]},
            "examples":{"type":"array","items":row,"maxItems":12},
            "explanation":{"type":"string","minLength":1,"maxLength":400}}
    return {"type":"json_schema","json_schema":{"name":"experiment_behavior","strict":True,
            "schema":{"type":"object","properties":root,"required":list(root),"additionalProperties":False}}}


def _disjoint_quotes(text, first, second):
    return (text.find(first) + len(first) <= text.rfind(second)
            or text.find(second) + len(second) <= text.rfind(first))


def admit_interpretation(reply, packet):
    document, receipt = read_route_reply(reply)
    parsed = Interpretation.model_validate(document)
    if (parsed.kind in ("examples", "branch_edit")) != bool(parsed.examples):
        raise ValueError("A behavioral interpretation requires grounded examples or an explicit disposition.")
    if parsed.kind == "branch_edit" and not packet["editing_existing_program"]:
        raise ValueError("A branch edit needs an existing reviewed program.")
    if parsed.kind == "reconstruct_study" or parsed.study_id is not None:
        raise ValueError("Historical study selection is outside independent route authoring.")
    if parsed.kind == "clarify" and "clarification_language" in packet["response_form"] and parsed.language is None:
        raise ValueError("The operator question requires its display language.")
    brief = packet["conversation"]
    texts = [packet["operator_text"], brief["initial_request"]]
    for item in brief.get("clarifications", ()):
        texts.extend(item[k] for k in ("requested_change", "answer") if k in item)
    roles = packet["roles"]
    stages = set(packet["owners"]) | set(roles.values())
    retained = packet["retained_examples"]
    merged = {(r["source"], r.get("evidence_kind"), tuple(sorted(r["signals"]))): r for r in retained}
    seen = set()
    for row in parsed.examples:
        if ("operator_source_notes" in packet
                and row.quote not in packet["operator_source_notes"].get(row.source, "")):
            raise GroundingError("A new routing example must cite its source owner's current instruction.")
        if not row.quote.strip() or not any(row.quote in t for t in texts):
            raise GroundingError("A behavior example lacks its verbatim operator evidence.")
        if "example_evidence" in packet["response_form"]:
            condition, action = row.condition_quote, row.action_quote
            if (not condition or not action or condition not in row.quote or action not in row.quote
                    or condition in action or action in condition
                    or not _disjoint_quotes(row.quote, condition, action)):
                raise GroundingError("Quote both the stated event and its distinct requested response, or classify this as protocol.")
        if row.source not in stages - {roles["success"], roles["failure"]} or row.expected not in stages:
            raise GroundingError("A behavior example references an unknown or terminal source or an unknown target.")
        published = packet["owners"].get(row.source, {}).get("predicates", ())
        fields = [s.partition(":")[0] for s in row.signals]
        if len(fields) != len(set(fields)) or any(s not in published or ":" not in s for s in row.signals):
            raise GroundingError("The simultaneous observations must be distinct registered fields of the source owner.")
        handoff = row.observed == "procedure_handoff"
        if handoff and ("procedure_handoff" not in packet["response_form"] or row.source == roles["guard"]):
            raise GroundingError("This source requires an explicit published outcome.")
        key = row.source, "procedure_handoff" if handoff else None, tuple(sorted(row.signals))
        if key in seen:
            original_quote = merged[key]["quote"]
            raise GroundingError(
                f"The model described one situation twice for {row.source}: {original_quote!r} and {row.quote!r} "
                f"both select {row.observed!r}. Compare this owner's published phase contracts and outcomes "
                f"({', '.join(published)[:480]}). Choose distinct signals only if the two operator conditions "
                "establish different phases; otherwise ask which phase applies.")
        seen.add(key)
        previous = merged.get(key)
        if parsed.kind == "branch_edit" and row.quote not in packet["operator_text"]:
            raise ValueError("A scoped branch revision must be grounded in the current request.")
        if previous and row.expected != previous["expected"] and row.quote not in packet["operator_text"]:
            raise ValueError("A changed expectation requires a quote from the current turn.")
        merged[key] = {"quote": row.quote, "source": row.source, "signals": row.signals, "expected": row.expected}
        if handoff:
            merged[key]["evidence_kind"] = "procedure_handoff"
    if len(merged) > 24:
        raise ValueError("The accumulated behavioral examples exceed the review limit.")
    examples = list(merged.values())
    for example in examples:
        if (example.get("evidence_kind") != "procedure_handoff" and not example["signals"]
                and example["expected"] not in {roles["guard"], roles["failure"]}):
            raise GroundingError(
                "Absent evidence can only hold for review or fail. A retry needs an explicit published "
                "retry outcome; a budget or completion condition belongs to protocol unless the owner "
                "publishes a corresponding outcome. Do not infer either from a missing report.")

    # An ordinary handoff can require both itinerary and edge edits.
    procedural_edit = any(key[1] == "procedure_handoff" for key in seen)
    kind = "examples" if parsed.kind == "branch_edit" and procedural_edit else parsed.kind
    return {"version": 1, "kind": kind, "language": parsed.language, "study_id": parsed.study_id, "explanation": parsed.explanation, "examples": examples,
            "packet_digest": fingerprint(packet), "provider_json_digest": fingerprint(document),
            "provider_text_sha256": sha256(reply.text.encode()).hexdigest(), "delivery": receipt,
            "examples_digest": fingerprint(examples),
            "edit_case_indices": [i for i, key in enumerate(merged) if key in seen] if kind == "branch_edit" else []}
