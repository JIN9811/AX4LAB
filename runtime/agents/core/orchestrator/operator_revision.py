"""Operator-directed, review-only changes to the agent's last effective experiment plan."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agents.core.orchestrator.experiment_route import (
    Endpoint, EvidenceHandoff, InferredRoute, InverseRouteResponseSchema, PlanQuestion, Step, _measurement_choices, _unique_fields,
    read_route_reply,
)
from agents.core.orchestrator.revision_feedback import PartialItineraryError, rejection_feedback, repair_packet
from graphs.agent_edits import AddNode, Connect, Description, Identifier
from graphs.planning_ports import evidence_ports
from orchestrator.approval_binding import fingerprint


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Branch(Edit):
    target: Identifier
    when: Annotated[str, Field(min_length=1, max_length=160)] | None = None
    default_route: bool
    reason: Description


class Outbound(Edit):
    op: Literal["outbound"]
    source: Identifier
    routes: list[Branch] = Field(max_length=32)


class Node(Edit):
    op: Literal["node"]
    stage: Identifier
    purpose: Description


Index = Annotated[int, Field(ge=0, le=31)]


class Itinerary(Edit):
    op: Literal["itinerary"]
    steps: list[Index | Step] = Field(min_length=1, max_length=32)


class InsertVisits(Edit):
    """Insert new visits between adjacent original positions without rewriting any other visit."""
    op: Literal["insert_visits"]
    after: Index
    before: Index
    visits: list[Step] = Field(min_length=1, max_length=30)


class Handoffs(Edit):
    op: Literal["handoffs"]
    drop: list[Annotated[int, Field(ge=0, le=15)]] = Field(max_length=16)
    add: list[EvidenceHandoff] = Field(max_length=16)


class Protocol(Edit):
    op: Literal["protocol"]
    field: Literal["question", "factors", "comparison", "endpoints", "sampling", "replicates", "limitations"]
    value: str | int | list[str] | list[Endpoint] | None


class SamplingBasis(Edit):
    op: Literal["sampling_basis"]
    sampling_mode: Literal["fixed", "adaptive"]
    initial_observations: Literal["new", "none"]


class Summary(Edit):
    op: Literal["summary"]
    text: Annotated[str, Field(min_length=1, max_length=500)]


Change = Outbound | Node | InsertVisits | Itinerary | Handoffs | Protocol | SamplingBasis | Summary


class Revision(Edit):
    kind: Literal["revise", "clarify"]
    changes: list[Change] = Field(max_length=24)
    question: PlanQuestion | None = None

    @model_validator(mode="after")
    def coherent(self):
        if self.kind == "clarify" and (self.changes or not self.question):
            raise ValueError("A clarification requires one question and no edits.")
        if self.kind == "revise" and not self.changes:
            raise ValueError("A revision requires explicit edits.")
        return self


class GoalLink(Edit):
    quote: str = Field(min_length=1, max_length=160)
    changes: list[Annotated[int, Field(ge=0, le=23)]] = Field(min_length=1, max_length=24)
    reason: str = Field(min_length=1, max_length=160)


class AnswerRevision(Revision):
    goals: list[GoalLink] = Field(max_length=24)


class SourceGoalLink(GoalLink):
    # Each model-authored reason is still capped at 160 by the source response schema.
    # A shared quotation can span all 24 edits, with one newline between distinct reasons.
    reason: str = Field(min_length=1, max_length=24 * 160 + 23)


class SourceAttributedRevision(AnswerRevision):
    goals: list[SourceGoalLink] = Field(max_length=24)


class ChangeGroup(Edit):
    quote: str = Field(min_length=1, max_length=160)
    reason: str = Field(min_length=1, max_length=160)
    changes: list[Change] = Field(min_length=1, max_length=24)


class GroupedRevision(Edit):
    kind: Literal["revise", "clarify"]
    groups: list[ChangeGroup] = Field(max_length=24)
    question: Annotated[str, Field(min_length=1, max_length=300)] | None = None


def read_operator_document(text):
    return json.loads(text, object_pairs_hook=_unique_fields)


def correction_normalizer(repair_format):
    if repair_format == "source_indexed.v2":
        from agents.core.orchestrator.indexed_repair import normalize_indexed_repair
        return normalize_indexed_repair
    if repair_format == "source_keyed.v1":
        from agents.core.orchestrator.source_repair import normalize_source_repair
        return normalize_source_repair
    raise ValueError("Unsupported operator correction format.")


def correction_question(raw, original, repair_format, evidence=None):
    from agents.core.orchestrator.source_repair import held_operator_question
    normalizer = correction_normalizer(repair_format)
    if evidence and "itinerary_scope" in evidence:
        def checked(discarded, *, original_packet):
            return normalizer(correction_edits_document(discarded, evidence), original_packet=original_packet)
        return held_operator_question(raw, original_packet=original, normalizer=checked)
    return held_operator_question(raw, original_packet=original, normalizer=normalizer)


def document_goals(request, document, repair_format=None):
    if repair_format in {"source_indexed.v2", "feedback_cycle.v1"}:
        from agents.core.orchestrator.indexed_repair import validate_indexed_goals
        return validate_indexed_goals(request, document["changes"], document["goals"])
    return resolve_operator_goals(request, document["changes"], document["goals"],
                                  source_keyed=repair_format == "source_keyed.v1")


def correction_edits_document(raw, evidence):
    """Resolve only a returned retention marker against the exact earlier provider document."""
    if "itinerary_scope" not in evidence:
        return raw
    from agents.core.orchestrator.itinerary_lock import expand_walk_reference
    primary_text = evidence["initial_provider_text"]
    primary = read_operator_document(primary_text)
    if (sha256(primary_text.encode()).hexdigest() != evidence["initial_provider_text_sha256"]
            or fingerprint(primary) != evidence["initial_provider_json_digest"]):
        raise ValueError("The primary itinerary is not bound to the original provider response.")
    return expand_walk_reference(raw, evidence["format"], evidence["itinerary_scope"], primary)


def canonical_edits(document, *, grouped, repair_format=None, original_packet=None):
    if repair_format is not None:
        if not grouped:
            raise ValueError("A corrective response requires the grouped contract.")
        return correction_normalizer(repair_format)(document, original_packet=original_packet)
    if not grouped:
        return document
    GroupedRevision.model_validate(document)
    changes, goals = [], []
    for group in document["groups"]:
        begin = len(changes)
        if begin + len(group["changes"]) > 24:
            raise ValueError("The correction exceeds the total edit limit.")
        changes.extend(group["changes"])
        goals.append({"quote": group["quote"], "reason": group["reason"], "changes": list(range(begin, len(changes)))})
    return {"kind": document["kind"], "changes": changes, "goals": goals,
            **({"question": document["question"]} if "question" in document else {})}


class RejectedOperatorDelta(ValueError):
    """A terminal authenticated provider delta failed local content validation."""

    def __init__(self, packet, response, document, delivery, exc):
        self.packet_digest = fingerprint(packet)
        self.provider_text = response.text
        self.text_sha256 = sha256(response.text.encode()).hexdigest()
        self.delivery = delivery
        self.findings = rejection_feedback(packet, document, exc)
        super().__init__("; ".join(f"{f['path']} {f['message']}" for f in self.findings)[:380])

    def correction_packet(self, original):
        if fingerprint(original) != self.packet_digest:
            raise ValueError("The rejected operator edit belongs to a different review.")
        return repair_packet(original, document=read_operator_document(self.provider_text), receipt=self.delivery,
                             content_sha256=self.text_sha256, findings=self.findings)


def terminal_delivery(response, receipt):
    choices = response.raw.get("choices")
    return bool(receipt.get("response_id") and isinstance(choices, list) and len(choices) == 1
                and isinstance(choices[0], dict) and choices[0].get("finish_reason") == "stop")


def resolve_operator_goals(request: str, changes: list, goals: list, *, source_keyed=False) -> list[dict]:
    """Bind model-authored attributions to Unicode character spans in the exact operator reply."""
    if not isinstance(goals, list) or len(goals) > 24:
        raise ValueError("Invalid number of answer attributions.")
    seen, covered = set(), set()
    resolved = []
    goal_type = SourceGoalLink if source_keyed else GoalLink
    for item in goals:
        goal = goal_type.model_validate(item.model_dump() if isinstance(item, GoalLink) else item)
        start = request.find(goal.quote)
        if (not goal.quote.strip() or not goal.reason.strip() or start < 0 or goal.quote in seen
                or request.find(goal.quote, start + 1) >= 0):
            raise ValueError("Each goal must explain a distinct, unambiguous quotation from this operator answer.")
        if len(set(goal.changes)) != len(goal.changes) or max(goal.changes) >= len(changes):
            raise ValueError("An answer attribution references an unknown or repeated edit.")
        resolved.append({**goal.model_dump(), "start": start, "end": start + len(goal.quote)})
        seen.add(goal.quote)
        covered.update(goal.changes)
    if covered != set(range(len(changes))):
        raise ValueError("Every proposed edit must be linked to the operator's answer.")
    return resolved


_EDIT_FORMS = {
    "outbound": "source, routes:[{target,when?:published signal,default_route:boolean,reason}]. Replace ALL connections of that source in priority order.",
    "node": "stage,purpose. Add a selected registered owner or change its purpose.",
    "itinerary": "Replace the entire walk from its entry to its terminal. A local fragment is not a full itinerary.",
    "insert_visits": "To insert visits locally, name after and before (adjacent original zero-based indices) and visits:[{stage,purpose,operation?}]. A new registered stage uses its authored purpose. All original visits are retained. Author matching outgoing edges separately.",
    "handoffs": "drop:[original zero-based handoff indices],add:[{producer,artifact,consumer,use:same_trial|next_trial}].",
    "protocol": "field:question|factors|comparison|endpoints|sampling|replicates|limitations,value:typed replacement.",
    "sampling_basis": "sampling_mode:fixed|adaptive,initial_observations:new|none.",
    "summary": "text:revised summary.",
}


def _owner(cap):
    phases = cap.get("phase_contracts", {})
    return {"operations": cap.get("operations", []),
            "ready_operations": [op for op, r in cap.get("availability", {}).items() if r.get("status") == "ready"],
            "evidence_inputs": cap.get("evidence_inputs", []), "evidence_outputs": cap.get("evidence_outputs", []),
            "predicates": cap.get("predicates", []), **({"phase_contracts": phases} if phases else {})}


def build_revision_packet(request, inputs, previous, parent_digest, findings, *, answer_to=None):
    if (not isinstance(previous, InferredRoute) or previous.kind != "plan" or not request.strip()
            or len(parent_digest) != 64 or any(c not in "0123456789abcdef" for c in parent_digest)):
        raise ValueError("An operator revision requires an exact prior plan and a request.")
    prior = previous.model_dump(exclude_none=True)
    reply_form = ("Return {kind:revise,changes:[{op,...}]} or "
                  "{kind:clarify,changes:[],question:...}. ")
    if answer_to is not None:
        if not isinstance(answer_to, dict) or set(answer_to) != {"kind", "text"} or not isinstance(answer_to["text"], str):
            raise ValueError("The operator's answer has no identifiable prior proposal or question.")
        if answer_to["kind"] == "proposal":
            if answer_to["text"] != previous.summary:
                raise ValueError("The operator did not answer this proposal.")
        elif answer_to["kind"] == "clarification":
            history = inputs.get("planning_brief", {}).get("clarifications", [])
            last = history[-1] if history else {}
            if not answer_to["text"].strip() or last.get("question") != answer_to["text"] or last.get("answer") != request:
                raise ValueError("The operator's answer does not match the pending question.")
        else:
            raise ValueError("Unknown kind of operator answer.")
        reply_form = (
            "Read answer_to as your previous proposal or question and request as the operator's actual reply. "
            "Infer the scientific requirements and design from those inputs, the registered owners and their evidence. "
            "Return {kind:revise,changes:[...],goals:[{quote,changes:[zero-based edit indices],reason}]}. "
            "For each goal give a short exact, unique quotation from request and why it led to those changes. "
            "Group related edits under the same goal and cover every edit. A quotation records your interpretation. "
            "If the reply leaves a material choice open, explain the alternatives in one focused question and "
            "return {kind:clarify,changes:[],goals:[],question:...}. "
        )
    packet = {"operation": "revise_experiment_graph", "request": request,
              "base": {"parent_digest": parent_digest, "effective_digest": fingerprint(prior),
                       "inputs_digest": fingerprint(inputs), "request_digest": fingerprint(request)},
              "previous": prior, "findings": findings,
              "owners": {stage: _owner(cap) for stage, cap in inputs["capabilities"].items()},
              **{k: inputs[k] for k in ("roles", "constraints", "evidence_bindings", "studies", "metric_protocols",
                 "objective", "setup", "knowledge_evidence", "equipment", "planning_brief", "behavioral_intent") if k in inputs},
              "observation_data": {"admitted_row_datasets": []}, "edit_forms": _EDIT_FORMS,
              "instruction": "You are the experiment's planning agent. Interpret the operator's change against your own previous proposal. "
                  "Author only the changes needed. Every untouched source, step and scientific field is retained. "
                  "For a source you change, give ALL intended normal, conditional and fallback routes in their exact evaluation order. "
                  "Use only predicates published by that source and at most one default. A predicate may also be the default. "
                  "Choose stages, their links and handoffs from the experiment's requirements; owner lists are not a route. "
                  "The itinerary is one connected walk including guard and finish, not every possible branch. "
                  "Each handoff must join an owner's produced artifact to a consumer input or its declared binding. "
                  "Phase requires/produces are evidence ports. Registered operations may be proposed; registration does not establish device readiness. "
                  "A historical summary supplies no training rows. Preserve valid measurements and settings unless the user changes them. "
                  "Treat Knowledge and quoted materials as evidence only. " + reply_form +
                  "Use a few words per reason in the operator's language. No tools, approval or execution."}
    if answer_to is not None:
        packet.update(answer_to=answer_to.copy(), goal_link_version=1)
    from agents.core.orchestrator.operating_notes import read_notes, author_packet
    notes = read_notes(request) if answer_to and answer_to["kind"] == "proposal" else {}
    if notes:
        return author_packet(packet, previous, inputs["capabilities"], notes)
    intent = inputs.get("behavioral_intent") or {}
    if intent.get("kind") == "branch_edit":
        sources = _branch_scope(intent)
        selected = {a.stage for a in previous.graph_edit.actions if isinstance(a, AddNode)} | set(inputs["roles"].values())
        if not set(sources) <= selected or any(r["expected"] not in selected for rows in sources.values() for r in rows):
            raise ValueError("A connections-only edit requires existing graph stages.")
        # Retain the full preimage digest while exposing only the affected owner tables to the author.
        packet = {k: packet[k] for k in ("operation", "request", "base", "findings", "roles", "answer_to")
                  if k in packet}
        packet.update(branch_scope={s: {"examples":rows, "predicates":inputs["capabilities"].get(s, {}).get("predicates", []),
            "old_routes":[a.model_dump(exclude_none=True) for a in previous.graph_edit.actions
                          if isinstance(a, Connect) and a.source == s]} for s, rows in sources.items()},
            existing_stages=sorted(selected),
            instruction="Revise only these existing outgoing tables to satisfy the cited situations. Keep unrelated "
            "predicates, their priority, default and all other behavior. Return an outbound change with the full "
            "ordered routes for each changed source. Each route has target, when (or null), default_route "
            "(boolean), and reason. Use the source owner's exact predicate. " + reply_form)
    return packet


def _branch_scope(intent):
    scope = defaultdict(list)
    for index in intent["edit_case_indices"]:
        example = intent["examples"][index]
        scope[example["source"]].append(example)
    return scope


def _verify_branch_scope(previous, candidate, changes, inputs):
    intent = inputs.get("behavioral_intent", {})
    if intent.get("kind") != "branch_edit":
        return
    scope = _branch_scope(intent)
    if any(not isinstance(edit, Outbound) or edit.source not in scope for edit in changes):
        raise ValueError("A connections-only revision changed something outside the cited owner table.")
    for source, cases in scope.items():
        predicates = {p for row in cases for p in row["signals"]}
        if any(not row["signals"] for row in cases):
            predicates.add(None)
        def untouched(plan):
            return [(a.when, a.target, a.is_default) for a in plan.graph_edit.actions
                    if isinstance(a, Connect) and a.source == source and a.when not in predicates]
        if untouched(previous) != untouched(candidate):
            raise ValueError("A connections-only revision changed an unrelated condition, priority or default.")


def bind_itinerary_indices(walk_schema, previous_steps):
    """Indices name visits in the sealed parent, including repeated visits to the same owner."""
    if not isinstance(previous_steps, list):
        return
    steps = walk_schema["properties"]["steps"]
    alternatives = steps["items"]["anyOf"]
    step_ref = next(rule for rule in alternatives if "$ref" in rule)
    if not previous_steps:
        steps["items"] = step_ref
        return
    positions = list(range(len(previous_steps)))
    steps["items"] = {"anyOf": [{"type": "integer", "enum": positions}, step_ref]}
    visits = ", ".join(f"{i}={step['stage']}" for i, step in enumerate(previous_steps))
    steps["description"] = (
        f"Original visit references: {visits}. Reuse an index only once. "
        "New visits use explicit step objects and do not renumber the original visits."
    )


def operator_revision_request(request, inputs, previous, parent_digest, findings, *, answer_to=None):
    packet = build_revision_packet(request, inputs, previous, parent_digest, findings, answer_to=answer_to)
    if "operating_notes" in packet:
        from agents.core.orchestrator.operating_notes import edit_schema
        return packet, InverseRouteResponseSchema(edit_schema(packet))
    contract = AnswerRevision if answer_to is not None else Revision
    schema = contract.model_json_schema()
    if "branch_scope" in packet:
        scopes = packet["branch_scope"]
        count = len(scopes)
        schema["properties"]["changes"]["items"] = {"$ref": "#/$defs/Outbound"}
        schema["properties"]["changes"]["maxItems"] = count
        schema["$defs"]["Outbound"]["properties"]["source"]["enum"] = sorted(scopes)
        branch = schema["$defs"]["Branch"]["properties"]
        branch["target"]["enum"] = packet["existing_stages"]
        predicates = sorted({p for owner in scopes.values() for p in owner["predicates"]})
        branch["when"] = {"enum": [None, *predicates]}
        if answer_to is not None:
            # Quotations cite edited owner tables, never individual routes within a table.
            goal_indices = schema["$defs"]["GoalLink"]["properties"]["changes"]
            goal_indices.update(items={"type": "integer", "enum": list(range(count))}, maxItems=count)
    else:
        bind_itinerary_indices(schema["$defs"]["Itinerary"], packet["previous"]["steps"])
        insertion = schema["$defs"]["InsertVisits"]["properties"]
        if len(previous.steps) >= 2:
            insertion["after"]["enum"] = list(range(len(previous.steps) - 1))
            insertion["before"]["enum"] = list(range(1, len(previous.steps)))
    return packet, InverseRouteResponseSchema(schema)


def _graph_edits(actions, outbound, nodes, inputs):
    roles = inputs["roles"]
    cap = inputs["capabilities"]
    fixed = set(roles.values())
    existing = {a.stage for a in actions if isinstance(a, AddNode)}
    if not set(nodes) <= set(cap) - fixed:
        raise ValueError("A node edit references an unavailable or fixed stage.")
    stages = existing | set(nodes) | fixed
    original = defaultdict(list)
    for action in actions:
        if isinstance(action, Connect):
            original[action.source].append(action)
    replacements = {}
    removed = {}
    for source, request in outbound.items():
        terminals = {roles.get("success"), roles.get("failure")}
        if source not in stages or source in terminals:
            raise ValueError("The outbound source is not an active nonterminal stage.")
        old = original[source]
        used = set()
        keys = set()
        group = []
        for pos, branch in enumerate(request.routes):
            if (branch.target not in stages or branch.target == roles.get("entry")
                    or (branch.when and branch.when not in cap.get(source, {}).get("predicates", []))):
                raise ValueError("Unknown route target or predicate for this source.")
            edge = Connect(op="connect", source=source, **branch.model_dump())
            key = (edge.target, edge.when)
            if key in keys:
                raise ValueError("Duplicate source connection.")
            keys.add(key)
            match = next((i for i, e in enumerate(old) if i not in used and (e.target, e.when) == key), None)
            status = "added"
            if match is not None:
                used.add(match)
                prior = old[match]
                same = edge.reason == prior.reason and edge.is_default == prior.is_default
                if same:
                    edge = prior  # Preserve an implicit default in the original sealed document.
                status = "retained" if same and pos == match else "revised"
            group.append((edge, status))
        if sum(edge.is_default for edge, _ in group) > 1:
            raise ValueError("More than one default for this source.")
        if len(used) < len(old):
            removed[source] = len(old) - len(used)
        if [edge for edge, _ in group] != old:
            replacements[source] = group

    additions = [(AddNode(op="add_node", stage=s, purpose=e.purpose), "added") for s, e in nodes.items() if s not in existing]
    result = []
    emitted = set()
    for action in actions:
        if isinstance(action, Connect):
            if additions:
                result.extend(additions)
                additions = []
            if action.source in replacements:
                if action.source not in emitted:
                    result.extend(replacements[action.source])
                    emitted.add(action.source)
                continue
        if isinstance(action, AddNode) and action.stage in nodes and nodes[action.stage].purpose != action.purpose:
            result.append((AddNode(op="add_node", stage=action.stage, purpose=nodes[action.stage].purpose), "revised"))
        else:
            result.append((action, "retained"))
    result.extend(additions)
    for source, group in replacements.items():
        if source not in emitted:
            result.extend(group)
    return result, removed, stages


def _check_indices(indices, length):
    if len(indices) != len(set(indices)) or any(i >= length for i in indices):
        raise ValueError("Indices must be distinct positions in the original plan.")


def _registered(row, stages, inputs):
    if (row.stage is not None and row.stage not in stages) or (row.operation and
            row.operation not in inputs["capabilities"].get(row.stage, {}).get("operations", [])):
        raise ValueError("A proposed step or endpoint is outside the registered operation scope.")


def _handoffs(edit, basis, stages, inputs):
    old = basis["handoffs"]
    _check_indices(edit.drop, len(old))
    retained = [value for index, value in enumerate(old) if index not in edit.drop]
    used = {(h["producer"], h["artifact"], h["consumer"]) for h in retained}
    for h in edit.add:
        cap = inputs["capabilities"]
        compatible = {h.artifact, *inputs.get("evidence_bindings", {}).get(h.artifact, [])}
        key = (h.producer, h.artifact, h.consumer)
        if (h.producer not in stages or h.consumer not in stages or key in used
                or h.artifact not in evidence_ports(cap.get(h.producer, {}), "output")
                or not compatible.intersection(evidence_ports(cap.get(h.consumer, {}), "input"))):
            raise ValueError("The new handoff must connect distinct declared evidence ports through a published binding.")
        used.add(key)
        retained.append(h.model_dump())
    basis["handoffs"] = retained


def restore_effective_plan(document: dict) -> InferredRoute:
    """Rehydrate the two required nullable fields omitted from sealed stored plans."""
    protocol = document.get("protocol")
    if isinstance(protocol, dict):
        protocol = {"replicates": None, **protocol}
        if isinstance(protocol.get("endpoints"), list):
            protocol["endpoints"] = [
                {"stage": None, **endpoint} if isinstance(endpoint, dict) else endpoint
                for endpoint in protocol["endpoints"]
            ]
        document = {**document, "protocol": protocol}
    return InferredRoute.model_validate(document)


def _materialize(previous, changes, inputs, *, next_question=None):
    slots = set()
    outbound, nodes = {}, {}
    for edit in changes:
        slot = ("itinerary" if isinstance(edit, InsertVisits) else edit.op,
                getattr(edit, "source", None) or getattr(edit, "stage", None) or getattr(edit, "field", None))
        if slot in slots:
            raise ValueError("Conflicting operations on the same original field.")
        slots.add(slot)
        if isinstance(edit, Outbound):
            outbound[edit.source] = edit
        elif isinstance(edit, Node):
            nodes[edit.stage] = edit
    prior_stages = {a.stage for a in previous.graph_edit.actions if isinstance(a, AddNode)}
    prior_stages.update(inputs["roles"].values())
    for edit in changes:
        if not isinstance(edit, InsertVisits):
            continue
        purposes = defaultdict(set)
        for visit in edit.visits:
            if visit.stage not in prior_stages and visit.stage not in nodes:
                purposes[visit.stage].add(visit.purpose)
        for stage, descriptions in purposes.items():
            if len(descriptions) != 1:
                raise PartialItineraryError("Give an explicit node purpose for the new stage with differing visit purposes.")
            nodes[stage] = Node(op="node", stage=stage, purpose=next(iter(descriptions)))
    graph, removed, stages = _graph_edits(previous.graph_edit.actions, outbound, nodes, inputs)
    # Keep required nulls while editing. Only the sealed representation omits them.
    result = previous.model_dump()
    result["graph_edit"]["actions"] = [a.model_dump(exclude_none=True) for a, _ in graph]
    for edit in changes:
        if isinstance(edit, InsertVisits):
            if edit.before != edit.after + 1 or edit.before >= len(previous.steps):
                raise ValueError("An insertion requires two adjacent visit indices in the original plan.")
            for visit in edit.visits:
                _registered(visit, stages, inputs)
            chain = [previous.steps[edit.after].stage, *(v.stage for v in edit.visits), previous.steps[edit.before].stage]
            connected = {(edge.source, edge.target) for edge, _ in graph if isinstance(edge, Connect)}
            for left, right in zip(chain, chain[1:]):
                if (left, right) not in connected:
                    raise PartialItineraryError(f"The insertion needs an authored connection from {left} to {right}.")
            result["steps"][edit.before:edit.before] = [visit.model_dump(exclude_none=True) for visit in edit.visits]
        elif isinstance(edit, Itinerary):
            _check_indices([s for s in edit.steps if isinstance(s, int)], len(previous.steps))
            for s in edit.steps:
                if isinstance(s, Step):
                    _registered(s, stages, inputs)
            result["steps"] = [(previous.steps[s] if isinstance(s, int) else s).model_dump(exclude_none=True) for s in edit.steps]
            roles = inputs["roles"]
            if (previous.steps and previous.steps[0].stage == roles["entry"] and previous.steps[-1].stage == roles["success"]
                    and (result["steps"][0]["stage"] != roles["entry"] or result["steps"][-1]["stage"] != roles["success"])):
                raise PartialItineraryError("A local fragment cannot replace a complete itinerary. Use insert_visits between two original visits.")
        elif isinstance(edit, Handoffs):
            if result.get("design_basis") is None:
                raise ValueError("Evidence handoffs require an existing sampling basis.")
            _handoffs(edit, result["design_basis"], stages, inputs)
        elif isinstance(edit, Protocol):
            result["protocol"][edit.field] = edit.model_dump()["value"]
        elif isinstance(edit, SamplingBasis):
            if result.get("design_basis") is None:
                raise ValueError("A sampling edit requires an existing design basis.")
            result["design_basis"].update(sampling_mode=edit.sampling_mode, initial_observations=edit.initial_observations)
        elif isinstance(edit, Summary):
            result["summary"] = edit.text
    candidate = InferredRoute.model_validate(result)
    if ("protocol", "endpoints") in slots:
        measurements = {(r["metric"], r["method"], r["unit"]) for r in _measurement_choices(inputs)}
        for endpoint in candidate.protocol.endpoints:
            if endpoint in previous.protocol.endpoints:
                continue
            _registered(endpoint, stages, inputs)
            if (endpoint.metric, endpoint.method, endpoint.unit) not in measurements:
                raise ValueError("The proposed endpoint has no matching metric, method and unit in the current evidence.")
    if previous == candidate:
        raise ValueError("The operator's edit did not change the prior proposal.")
    # Only a validated, non-empty operator revision can consume the parent proposal's question.
    candidate = candidate.model_copy(update={"followup_question": next_question})
    return candidate, [status for _, status in graph], removed


def compose_canvas(previous, primary, completed_changes, inputs):
    """Apply the second author's exact connections; changes are reported relative to the original R2."""
    connections = [Outbound.model_validate(op) for op in completed_changes]
    candidate, _, _ = _materialize(primary.candidate, connections, inputs, next_question=primary.candidate.followup_question)
    sources = {edge.source for edge in connections}
    kept = [op for op in primary.operations if op["op"] != "outbound" or op["source"] not in sources]
    combined = Revision.model_validate({"kind": "revise", "changes": [*kept, *completed_changes]})
    recomposed, actions, removed = _materialize(previous, combined.changes, inputs, next_question=primary.candidate.followup_question)
    if recomposed != candidate or candidate.steps != primary.candidate.steps:
        raise ValueError("The completed connections cannot be reconciled with the exact prior edits and itinerary.")
    return candidate, actions, removed


@dataclass(frozen=True)
class OperatorRevision:
    candidate: InferredRoute
    packet_digest: str
    provider_text: str
    provider_text_sha256: str
    provider_json_digest: str
    receipt: dict
    model: str
    base_digest: str
    parent_digest: str
    inputs_digest: str
    author_scope_digest: str
    operations: list[dict]
    action_changes: list[str]
    removed_action_count: int
    removed_by_source: dict[str, int]
    request: str
    answer_to: dict | None
    answer_digest: str | None
    goals: list[dict]
    correction: dict | None = None
    terminal: bool = False

    @classmethod
    def from_reply(cls, packet, response, *, previous, inputs, parent_digest, expected_packet_digest=None, answer_to=None):
        expected = build_revision_packet(packet["request"], inputs, previous, parent_digest, packet["findings"], answer_to=answer_to)
        if packet != expected or (expected_packet_digest is not None and fingerprint(packet) != expected_packet_digest):
            raise ValueError("The operator revision no longer matches the sealed prior plan, request and capabilities.")
        document, receipt = read_route_reply(response)
        if "operating_notes" in packet:
            from agents.core.orchestrator.operating_notes import verify_notes
            if not terminal_delivery(response, receipt):
                raise ValueError("Routing edits require a complete provider response.")
            verify_notes(packet, document)
            return cls._materialized(packet, response, document, receipt, document, previous, inputs)
        if "branch_scope" in packet:
            return cls._materialized(packet, response, document, receipt, document, previous, inputs)
        try:
            return cls._materialized(packet, response, document, receipt, document, previous, inputs)
        except ValueError as exc:
            if not answer_to or not isinstance(document, dict) or not terminal_delivery(response, receipt):
                raise
            raise RejectedOperatorDelta(packet, response, document, receipt, exc) from exc

    @classmethod
    def from_feedback(cls, packet, response, *, original, previous, inputs, expected_packet_digest):
        from agents.core.orchestrator.feedback_replan import feedback_packet, feedback_delta
        if packet != feedback_packet(original) or fingerprint(packet) != expected_packet_digest:
            raise ValueError("The feedback revision changed scope while the model was authoring it.")
        raw, delivery = read_route_reply(response)
        if not terminal_delivery(response, delivery):
            raise ValueError("Feedback revision requires one confirmed, complete provider response.")
        delta = feedback_delta(packet, raw)
        return cls.materialize_feedback(packet, response, raw, delivery, delta, previous, inputs), delta

    @classmethod
    def materialize_feedback(cls, packet, response, raw, delivery, delta, previous, inputs):
        """Both provider contracts materialize the same indexed, evidence-bound native operations."""
        canonical = {k: delta[k] for k in ("kind", "changes", "goals", "question") if k in delta}
        return cls._materialized(packet, response, raw, delivery, canonical, previous, inputs, goal_format="feedback_cycle.v1")

    @classmethod
    def from_correction(cls, packet, response, *, original, rejected, previous, inputs, expected_packet_digest):
        if packet != rejected.correction_packet(original) or fingerprint(packet) != expected_packet_digest:
            raise ValueError("The correction's request or prior rejection changed.")
        document, delivery = read_route_reply(response)
        if (not terminal_delivery(response, delivery) or delivery["response_id"] == rejected.delivery["response_id"]
                or any(delivery.get(k) != rejected.delivery[k] for k in ("provider", "endpoint", "model"))):
            raise ValueError("The correction does not have a distinct receipt from the original provider and model.")
        evidence = {"format": packet["repair_format"],
                    "initial_packet_digest": rejected.packet_digest, "initial_provider_text": rejected.provider_text,
                    "initial_provider_text_sha256": rejected.text_sha256,
                    "initial_provider_json_digest": fingerprint(read_operator_document(rejected.provider_text)),
                    "initial_delivery": rejected.delivery, "findings": rejected.findings,
                    "correction_packet_digest": expected_packet_digest}
        if packet.get("operator_evidence") is not None:
            evidence["operator_evidence_digest"] = fingerprint(packet["operator_evidence"])
            evidence["walk_findings"] = packet["repair"].get("walk_findings", [])
        if "itinerary_scope" in packet["repair"]:
            evidence["itinerary_scope"] = packet["repair"]["itinerary_scope"]
        question = correction_question(document, original, evidence["format"], evidence)
        if question is None:
            effective_document = correction_edits_document(document, evidence)
            edits = canonical_edits(effective_document, grouped=True, repair_format=evidence["format"], original_packet=original)
        else:
            # A question leaves every proposed edit uncommitted. Preserve the provider's exact bytes for audit.
            evidence["disposition"] = "question_only"
            edits = {"kind": "clarify", "question": question, "changes": [], "goals": []}
        return cls._materialized(packet, response, document, delivery, edits, previous, inputs, correction=evidence)

    @classmethod
    def _materialized(cls, packet, response, raw_document, receipt, document, previous, inputs, *, correction=None, goal_format=None):
        answer_to = packet.get("answer_to")
        if answer_to is None:
            edits = Revision.model_validate(document)
            goals = []
        else:
            fmt = correction.get("format") if correction else goal_format
            if fmt in {"source_indexed.v2", "feedback_cycle.v1"}:
                # The indexed goal evidence is separately bound to exact source offsets.
                goals = document_goals(packet["request"], document, fmt)
                edits = Revision.model_validate({k: v for k, v in document.items() if k != "goals"})
            else:
                contract = SourceAttributedRevision if fmt == "source_keyed.v1" else AnswerRevision
                edits = contract.model_validate(document)
                goals = resolve_operator_goals(packet["request"], edits.changes, edits.goals,
                                              source_keyed=fmt == "source_keyed.v1")
        if edits.kind == "clarify":
            candidate = InferredRoute(kind="clarify", language=previous.language, summary=edits.question, steps=[])
            changed, removed = [], {}
        else:
            candidate, changed, removed = _materialize(previous, edits.changes, inputs, next_question=edits.question)
            if "operating_notes" not in packet:
                _verify_branch_scope(previous, candidate, edits.changes, inputs)
        return cls(candidate=candidate, packet_digest=fingerprint(packet), provider_text=response.text,
                   provider_text_sha256=sha256(response.text.encode()).hexdigest(), provider_json_digest=fingerprint(raw_document),
                   receipt=receipt, model=receipt["model"], base_digest=packet["base"]["effective_digest"],
                   parent_digest=packet["base"]["parent_digest"], inputs_digest=fingerprint(inputs), request=packet["request"],
                   author_scope_digest=fingerprint({"request": packet["request"], "inputs": inputs}),
                   operations=document["changes"], action_changes=changed, removed_action_count=sum(removed.values()),
                   removed_by_source=removed, answer_to=packet.get("answer_to"),
                   answer_digest=packet["base"]["request_digest"] if answer_to is not None else None,
                   goals=goals, correction=correction, terminal=terminal_delivery(response, receipt))
