"""Bind a model-authored, bounded scientific plan amendment to one original provider response."""
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from agents.core.orchestrator.experiment_route import (
    ExperimentRouteProposal, InferredRoute, InverseRouteResponseSchema, inverse_route_response_schema,
    normalize_authored_document, read_route_reply, validate_owned_operations,
)
from agents.core.orchestrator.route_table import (
    RequiredFallbackConflict, RouteDecisionConflict, completion_contract, replace_execution_plan, replace_routes,
)
from graphs.planning_ports import evidence_ports, observation_dependency
from backends.llm_backend import LLMResponse
from orchestrator.approval_binding import fingerprint


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    op: str = Field(min_length=1, max_length=40)
    index: int | None = Field(default=None, ge=0, le=96)
    value: JsonValue = None


class Amendment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["amend", "clarify"]
    changes: list[Change] = Field(max_length=16)
    question: str | None = Field(default=None, min_length=1, max_length=300)

    @model_validator(mode="after")
    def coherent(self):
        if self.kind == "clarify" and (self.changes or not self.question):
            raise ValueError("A clarification requires a question and no edits.")
        if self.kind == "amend" and not self.changes:
            raise ValueError("A repair requires explicit edits.")
        return self


@dataclass(frozen=True)
class Target:
    path: tuple[str, ...]
    mode: str
    schema: dict


def _feedback_guard(inputs, plan, findings):
    if not any(f["code"] in {"guard_outcome_missing", "guard_terminal_outcome"} for f in findings):
        return None
    roles = inputs["roles"]
    guard = roles["guard"]
    suffix = [s["stage"] for s in plan["steps"]]
    if suffix[-2:] != [guard, roles["success"]] or suffix.count(guard) != 1:
        return None
    signals = inputs["capabilities"].get(guard, {}).get("predicates", [])
    decisions = {s.rpartition(":")[2]: s for s in signals}
    if (len(signals) != 3 or set(decisions) != {"stop", "error", "continue"}
            or len({s.rpartition(":")[0] for s in signals}) != 1 or not roles.get("failure")):
        return None
    if any(e.get("source") == guard for e in (inputs.get("behavioral_intent") or {}).get("examples", ())):
        return None
    return decisions


def _guard_response(outbound, inputs, signals):
    roles = inputs["roles"]
    allowed = sorted(set(outbound["properties"]) - {roles["entry"], roles["guard"]})
    def branch(signal, destinations, *, fallback=False):
        fields = {"target":{"type":"string", "enum":destinations}, "when":{"const":signals[signal]},
                  "reason":{"type":"string", "minLength":1, "maxLength":280}}
        if fallback:
            fields["position"] = {"const":2}
        return {"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}
    # Nonterminal continuation remains the author's choice. Missing reports share the error fallback.
    cases = [branch("continue", allowed), branch("stop", [roles["success"]])]
    outbound["properties"][roles["guard"]] = {"type":"object","additionalProperties":False,
        "required":["fallback","cases"],"properties":{"fallback":branch("error",[roles["failure"]],fallback=True),
        "cases":{"type":"array","minItems":2,"maxItems":2,"prefixItems":cases,"items":False}}}


def _targets(inputs, plan, findings, *, table=False):
    route = inverse_route_response_schema(inputs).schema
    defs = route["$defs"]
    codes = {row["code"] for row in findings}
    result = {}

    def scalar(name, path, schema):
        result["set_" + name] = Target(path, "scalar", schema)

    def items(name, path, schema):
        for mode in ("insert", "replace", "remove"):
            result[f"{mode}_{name}"] = Target(path, mode, schema)

    protocol = defs["ExperimentProtocol"]["properties"]
    basis = defs["DesignBasis"]["properties"]
    if codes & {"initial_rows_unavailable", "initial_sampling_unresolved"}:
        scalar("initial_observations", ("design_basis", "initial_observations"), {"enum": ["none", "new"]})
        for field in ("sampling", "comparison", "limitations"):
            scalar(field, ("protocol", field), protocol[field])
        scalar("summary", ("summary",), route["properties"]["summary"])
        dependency = observation_dependency(inputs, plan)
        if (table and dependency and dependency["seed_operations"]
                and plan["steps"][dependency["seed_visit"]].get("operation") not in dependency["seed_operations"]):
            result["set_initial_operation"] = Target(("steps",), "seed", {"enum": dependency["seed_operations"]})
        result["set_step_purpose"] = Target(("steps",), "purpose", defs["Step"]["properties"]["purpose"])
        result["set_action_description"] = Target(("graph_edit", "actions"), "description", {"type":"string", "minLength":1,"maxLength":280})
    if codes & {"study_endpoint_mismatch", "measurement_method_unresolved"}:
        items("endpoint", ("protocol", "endpoints"), {"$ref": "#/$defs/" + ("OwnedEndpoint" if "OwnedEndpoint" in defs else "Endpoint")})
    if "design_basis_missing" in codes:
        scalar("design_basis", ("design_basis",), {"$ref": "#/$defs/DesignBasis"})
    flow_codes = {"duplicate_handoff", "handoff_port_mismatch", "handoff_unreachable", "adaptive_feedback_unproven",
                  "fixed_plan_next_trial", "acquisition_cycle_unproven", "admitted_observation_unproven",
                  "candidate_consumption_unproven"}
    if codes & flow_codes and plan.get("design_basis"):
        items("handoff", ("design_basis", "handoffs"), basis["handoffs"].get("items", {"$ref": "#/$defs/EvidenceHandoff"}))
    routing = {"invalid_graph", "guard_terminal_outcome", "guard_outcome_missing", "handoff_unreachable",
               "adaptive_feedback_unproven", "acquisition_cycle_unproven", "initial_sampling_unresolved",
               "phase_signals_missing", "phase_guard_shadowed", "phase_handoff_shadowed", "guard_decision_missing",
               "phase_review_unverified", "guard_review_unverified", "operator_behavior_mismatch"}
    if table and codes & routing:
        # Indexed descriptions reference the old action array and cannot be composed with its replacement.
        result.pop("set_action_description", None)
        protect = {f["source"] for f in findings if f.get("reviewed_amendment") and f["code"] == "phase_signals_missing"}
        try:
            outbound, _ = completion_contract(plan, inputs, protect=protect)
        except RouteDecisionConflict as exc:
            if protect or isinstance(exc, RequiredFallbackConflict):
                raise
            # The author's conflicting itinerary is not an invariant. Let that same author
            # revise visits and decisions together; keep owners, evidence and predicates fixed.
            outbound, _ = completion_contract(plan, inputs, preserve_itinerary=False)
            if observation_dependency(inputs, plan) and (decisions := _feedback_guard(inputs, plan, findings)):
                _guard_response(outbound, inputs, decisions)
            steps = dict(route["properties"]["steps"], minItems=3)
            result = {key: target for key, target in result.items() if target.path != ("steps",)}
            result["replace_execution_plan"] = Target(("steps",), "plan", {
                "type":"object", "additionalProperties":False, "required":["steps", "outbound"],
                "properties":{"steps":steps, "outbound":outbound}})
        else:
            if observation_dependency(inputs, plan) and (decisions := _feedback_guard(inputs, plan, findings)):
                _guard_response(outbound, inputs, decisions)
            result["replace_routes"] = Target(("graph_edit",), "routes", outbound)
    elif codes & routing:
        items("step", ("steps",), {"$ref": "#/$defs/" + ("OwnedStep" if "OwnedStep" in defs else "Step")})
        items("action", ("graph_edit", "actions"), defs["GraphEditProgram"]["properties"]["actions"]["items"])
    if "unverified_citation" in codes:
        scalar("evidence_ids", ("evidence_ids",), route["properties"]["evidence_ids"])
    if "unverified_equipment" in codes:
        scalar("equipment_bindings", ("equipment_bindings",), route["properties"]["equipment_bindings"])
    return result, defs


def _get(document, path):
    value = document
    for key in path:
        value = value[key]
    return value


def _schema(targets, defs, original, dependency):
    choices = []
    for op, target in sorted(targets.items()):
        props = {"op": {"const": op}}
        if target.mode not in ("scalar", "routes", "plan"):
            count = len(_get(original, target.path))
            maximum = count if target.mode == "insert" else count - 1
            if maximum < 0:
                continue
            props["index"] = {"type": "integer", "minimum": 0, "maximum": maximum}
        if target.mode == "seed":
            props["index"] = {"type":"integer", "const":dependency["seed_visit"],
                              "maximum":dependency["seed_visit"]}
        if target.mode != "remove":
            props["value"] = target.schema
        choices.append({"type":"object","properties":props,"required":list(props),"additionalProperties":False})
    schema = Amendment.model_json_schema()
    schema.pop("$defs", None)
    schema["properties"]["changes"] = ({"type":"array","items":{"anyOf":choices},"maxItems":16}
                                       if choices else {"const":[]})
    replacement = next((op for op in ("replace_routes", "replace_execution_plan") if op in targets), None)
    if replacement:
        complete = next(choice for choice in choices if choice["properties"]["op"]["const"] == replacement)
        # A successful graph repair revises the actual missing connections. An empty list remains valid for a question.
        edits = dict(schema["properties"]["changes"], minItems=1, prefixItems=[complete])
        if "set_initial_operation" in targets:
            seed = next(choice for choice in choices if choice["properties"]["op"]["const"] == "set_initial_operation")
            edits.update(minItems=2, prefixItems=[complete, seed])
        schema["properties"]["changes"] = {"anyOf": [{"const": []}, edits]}
    # Include only definitions reachable from the allowed changes in this particular review.
    needed = {}
    def visit(item):
        if isinstance(item, dict):
            if "$ref" in item:
                name = item["$ref"].removeprefix("#/$defs/")
                if name not in needed:
                    needed[name] = defs[name]
                    visit(defs[name])
            for value in item.values():
                visit(value)
        elif isinstance(item, list):
            for value in item:
                visit(value)
    visit(schema)
    if needed:
        schema["$defs"] = needed
    return schema


def _original(initial, inputs):
    if not initial.provider_text or sha256(initial.provider_text.encode()).hexdigest() != initial.provider_text_sha256:
        raise ValueError("Original provider text seal mismatch.")
    raw = json.loads(initial.provider_text)
    plan = normalize_authored_document(raw, inputs)
    if fingerprint(raw) != initial.provider_json_digest or InferredRoute.model_validate(plan) != initial.candidate:
        raise ValueError("Original proposal does not match its provider document.")
    return plan


def _repair_constraints(plan, inputs, remaining):
    roles = inputs["roles"]
    caps = inputs["capabilities"]
    aliases = inputs.get("evidence_bindings", {})
    protected = {f["source"]: sorted({roles["failure"], roles["guard"]}) for f in remaining
                 if f["code"] == "phase_signals_missing"}
    links = []
    for index, link in enumerate((plan.get("design_basis") or {}).get("handoffs", [])):
        reads = evidence_ports(caps.get(link["consumer"], {}), "input")
        outputs = evidence_ports(caps.get(link["producer"], {}), "output")
        compatible = sorted(p for p in outputs if reads.intersection((p, *aliases.get(p, ()))))
        links.append({"index": index, "compatible": compatible})
    return {"protected_fallbacks": protected, "handoffs": links}


def amendment_request(request: str, inputs: dict, initial: ExperimentRouteProposal, findings: list[dict]):
    if initial.author_scope_digest != fingerprint({"request": request, "inputs": inputs}):
        raise ValueError("The original provider response was not authored for this exact request and scope.")
    plan = _original(initial, inputs)
    if not findings or initial.candidate.kind != "plan":
        raise ValueError("Only a specific incomplete proposal can be amended.")
    table = "outbound" in (json.loads(initial.provider_text).get("graph_edit") or {})
    targets, defs = _targets(inputs, plan, findings, table=table)
    dependency = observation_dependency(inputs, plan)
    schema = InverseRouteResponseSchema(_schema(targets, defs, plan, dependency))
    effective_digest = fingerprint(plan)
    transformed = ({"effective_plan_digest": effective_digest} if effective_digest != initial.provider_json_digest else {})
    packet = {"operation":"amend_experiment_graph", "request":request, "inputs":inputs,
              "base":{"provider_text_sha256":initial.provider_text_sha256,"provider_json_digest":initial.provider_json_digest,
                      **transformed, "packet_digest":initial.packet_digest,"inputs_digest":fingerprint(inputs),
                      "author_scope_digest":initial.author_scope_digest},
              "proposal":plan, "findings":findings, "response_schema":schema.schema,
              "instruction": (
                  "Amend your original experiment proposal using only the scoped evidence and findings. "
                  "Return kind=amend with the smallest sufficient, explicitly authored changes, or kind=clarify "
                  "with one question and changes=[] if blocked. Preserve the goal, study, fidelity, unrelated "
                  "artifacts, and existing safety checks. For unavailable initial observations, "
                  "correct both initial_observations and protocol.sampling. Align every overlapping claim about "
                  "training data in the summary, comparison, limitations and individual purposes. Historic context "
                  "is not a supplied training table. For an incomplete itinerary use the fixed roles and follow "
                  "the graph YOU authored. Use brief phrases in the operator's language. No external actions."
              )}
    if "replace_execution_plan" not in targets:
        packet["instruction"] += (
            " All indices refer to the ORIGINAL arrays. An insert occurs before that original position; "
            "the final boundary appends. A set_action_description edits only a purpose or connection reason.")
    if dependency:
        packet["observation_dependency"] = dependency
        packet["instruction"] += (
            " Distinguish the first independent sampling visit from the later numerical acquisition. "
            "Trace a nonterminal control path from measured_at to selector and back through the candidate's "
            "consumer to another measurement. A data arrow alone does not route control. Stop and error "
            "cannot carry the feedback loop. Preserve the declared handoffs when their ports already match.")
        if "set_initial_operation" in targets:
            packet["instruction"] += " Bind the first operation at its ORIGINAL index with set_initial_operation."
    if "replace_routes" in targets:
        _, packet["source_decisions"] = completion_contract(plan, inputs)
    remaining = [f for f in findings if f.get("reviewed_amendment")]
    if remaining:
        packet["contract_repair"] = _repair_constraints(plan, inputs, remaining)
        packet["instruction"] += (
            " Replace the previous amendment, using the ORIGINAL proposal and indices. Resolve both the "
            "original findings and the counterexamples marked reviewed_amendment. For protected_fallbacks "
            "use a listed fallback and explicit published signals for every normal destination. "
            "Keep valid evidence. Use only compatible artifacts for the indicated producer/consumer; "
            "remove a redundant invalid handoff if another link already supplies the evidence. "
            "Preserve the protocol, operations and trial scope.")
    if "replace_execution_plan" in targets:
        packet["itinerary_conflict"] = (
            "Your repeated visits require different successors that the selected owner cannot distinguish "
            "using its published signals. Revise your itinerary and decisions together or ask a question.")
        packet["instruction"] = (
            "Repair your own plan or return clarify with one question and changes=[] when its required "
            "behavior is not expressible. Preserve the goal, measurement protocol, evidence, behavioral "
            "requirements and safety checks. No external actions. Use brief reasons in the operator's language."
            " Distinguish initial sampling from acquisition that needs an admitted observation. Trace "
            "a nonterminal control path from measurement through selection and candidate consumption back "
            "to measurement; a data arrow alone is not control flow."
            " Use one replace_execution_plan containing the complete revised steps and outbound table. "
            "Retain every selected stage and all measurement, handoff and behavioral requirements. "
            "You may reorder or repeat visits, but cannot invent a signal or change the scientific goal. "
            "Explicitly name each operation where a stage has distinct initial and observation-based phases. "
            "An itinerary is a possible walk through the authored graph, not an unconditional execution script. "
            "Every consecutive visit must have an authored connection. Do not send edits indexed to old visits.")
    return packet, schema


@dataclass(frozen=True, slots=True)
class AmendmentResponse:
    edits: Amendment
    packet_digest: str
    base_sha256: str
    base_packet_digest: str
    effective_plan_digest: str
    inputs_digest: str
    author_scope_digest: str
    findings: tuple[dict, ...]
    findings_digest: str
    provider_text: str
    provider_text_sha256: str
    provider_json_digest: str
    receipt: dict[str, str]
    model: str
    correction: dict | None = None

    @classmethod
    def from_reply(cls, packet: dict, response: LLMResponse):
        if packet.get("operation") != "amend_experiment_graph":
            raise ValueError("Expected a scoped amendment request.")
        document, receipt = read_route_reply(response)
        edits = Amendment.model_validate(document)
        if "source_decisions" in packet and edits.kind == "amend":
            if edits.changes[0].op != "replace_routes" or sum(c.op == "replace_routes" for c in edits.changes) != 1:
                raise ValueError("A graph repair must provide one complete source decision table.")
        if "itinerary_conflict" in packet and edits.kind == "amend":
            if edits.changes[0].op != "replace_execution_plan" or sum(c.op == "replace_execution_plan" for c in edits.changes) != 1:
                raise ValueError("An inconsistent itinerary requires one atomic execution-plan correction.")
        base = packet["base"]
        if (base["inputs_digest"] != fingerprint(packet["inputs"])
                or base["author_scope_digest"] != fingerprint({"request":packet["request"], "inputs":packet["inputs"]})
                or base.get("effective_plan_digest", base["provider_json_digest"]) != fingerprint(packet["proposal"])):
            raise ValueError("Amendment request lost its original input binding.")
        return cls(edits, fingerprint(packet), base["provider_text_sha256"], base["packet_digest"], fingerprint(packet["proposal"]), base["inputs_digest"], base["author_scope_digest"],
                   tuple(deepcopy(packet["findings"])), fingerprint(packet["findings"]),
                   response.text, sha256(response.text.encode()).hexdigest(),
                   fingerprint(document), receipt, receipt["model"])


def _check_operand(change, target, original):
    expected = {"op"}
    if target.mode not in ("scalar", "routes", "plan"):
        expected.add("index")
        count = len(_get(original, target.path))
        if change.index is None or change.index >= count + (target.mode == "insert"):
            raise ValueError("Amendment index is outside the original proposal.")
    if target.mode != "remove":
        expected.add("value")
    if change.model_fields_set != expected:
        raise ValueError("Unexpected amendment operand.")
    constraints = target.schema
    if "enum" in constraints and change.value not in constraints["enum"]:
        raise ValueError("Amendment operand is unavailable in this scope.")


def apply_amendment(initial: ExperimentRouteProposal, inputs: dict, amendment: AmendmentResponse) -> InferredRoute:
    original = _original(initial, inputs)
    if (amendment.base_sha256 != initial.provider_text_sha256 or amendment.base_packet_digest != initial.packet_digest
            or amendment.effective_plan_digest != fingerprint(original)
            or amendment.inputs_digest != fingerprint(inputs) or not initial.author_scope_digest
            or initial.author_scope_digest != amendment.author_scope_digest
            or fingerprint(amendment.findings) != amendment.findings_digest
            or any(initial.receipt.get(key) != amendment.receipt.get(key) for key in ("provider", "endpoint", "model"))):
        raise ValueError("The amendment belongs to another proposal, scientific scope or provider.")
    document = json.loads(amendment.provider_text)
    if (sha256(amendment.provider_text.encode()).hexdigest() != amendment.provider_text_sha256
            or fingerprint(document) != amendment.provider_json_digest or Amendment.model_validate(document) != amendment.edits):
        raise ValueError("Amendment content seal mismatch.")
    body = amendment.edits
    if body.kind == "clarify":
        return InferredRoute(kind="clarify", language=initial.candidate.language, summary=body.question, steps=[])
    table = "outbound" in (json.loads(initial.provider_text).get("graph_edit") or {})
    if body.question and body.question != initial.candidate.followup_question:
        raise ValueError("An automatic amendment cannot replace the operator's pending question.")
    targets, _ = _targets(inputs, original, amendment.findings, table=table)
    result = deepcopy(original)
    if "set_initial_operation" in targets:
        dependency = observation_dependency(inputs, original)
        seeds = [c for c in body.changes if c.op == "set_initial_operation"]
        if len(seeds) != 1 or seeds[0].index != dependency["seed_visit"]:
            raise ValueError("Bind the independent sampling operation to its exact pre-measurement visit.")
    seed_edit = None
    changes = {}
    arrays = {}
    for change in body.changes:
        target = targets.get(change.op)
        if target is None:
            raise ValueError("Amendment field is outside the reported defect.")
        _check_operand(change, target, original)
        if target.mode == "seed":
            # Table repairs keep visit indices stable. A purpose edit on the same visit is independent.
            seed_edit = change
            continue
        path = target.path
        slot = (path, change.index, target.mode == "insert")
        if slot in changes:
            raise ValueError("Conflicting edits at the same original position.")
        changes[slot] = change
        if target.mode in ("routes", "plan"):
            if target.mode == "plan":
                result["steps"], result["graph_edit"] = replace_execution_plan(original, change.value, inputs)
                outbound = change.value["outbound"]
            else:
                result["graph_edit"] = replace_routes(original, change.value, inputs)
                outbound = change.value
            if observation_dependency(inputs, original) and (decisions := _feedback_guard(inputs, original, amendment.findings)):
                roles = inputs["roles"]
                guard_edges = [a for a in result["graph_edit"]["actions"] if a.get("source") == roles["guard"]]
                destinations = {a.get("when"): a["target"] for a in guard_edges}
                default = next(a for a in guard_edges if a["default_route"])
                if (destinations.get(decisions["stop"]) != roles["success"]
                        or destinations.get(decisions["error"]) != roles["failure"]
                        or destinations.get(decisions["continue"]) not in set(outbound) - {roles["guard"], roles["entry"]}
                        or default["target"] != roles["failure"]):
                    raise ValueError("Stop and error must terminate safely; continue must take a nonterminal feedback path.")
        elif target.mode == "scalar":
            _get(result, path[:-1])[path[-1]] = change.value
        else:
            arrays.setdefault(path, {})[slot[1:]] = (target.mode, change)
    if (any(c.op == "set_initial_observations" for c in body.changes)
            and result["protocol"]["sampling"] == original["protocol"]["sampling"]):
        raise ValueError("The declared seed source and sampling description must be revised together.")
    for path, edits in arrays.items():
        values = []
        for index, old in enumerate([*_get(original, path), None]):
            if (index, True) in edits:
                values.append(edits[index, True][1].value)
            if old is None:
                break
            if (index, False) not in edits:
                values.append(old)
                continue
            mode, change = edits[index, False]
            if mode == "replace":
                values.append(change.value)
            elif mode in ("purpose", "description"):
                field = "reason" if old.get("op") == "connect" else "purpose"
                values.append({**old, field: change.value})
        _get(result, path[:-1])[path[-1]] = values
    if seed_edit:
        result["steps"][seed_edit.index]["operation"] = seed_edit.value
    effective = InferredRoute.model_validate(result)
    validate_owned_operations(effective, inputs)
    # Compare typed proposals so omitted defaults or cancelling list edits do not count as a revision.
    if effective == initial.candidate:
        if effective.language == "ko":
            raise ValueError("수정 결과가 기존 초안과 같습니다. 남은 검토 항목을 확인하고 변경할 조건이나 단계를 지정해 주세요.")
        raise ValueError("The proposal is unchanged. Review the outstanding findings and specify a condition or step to change.")
    stages = set(inputs.get("capabilities", {})) | set(inputs.get("roles", {}).values())
    if any(step.stage not in stages for step in effective.steps):
        raise ValueError("An amended step references an unavailable stage.")
    return effective
