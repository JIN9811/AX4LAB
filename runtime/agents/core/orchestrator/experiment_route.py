"""Scientific route proposal contract for the registered OrchestratorAgent and Live review."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from pydantic_core import from_json

from backends.llm_backend import LLMResponse
from graphs.agent_edits import GraphEditProgram
from graphs.planning_ports import evidence_ports
from orchestrator.approval_binding import fingerprint


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    stage: str = Field(min_length=1, max_length=80)
    operation: str | None = Field(default=None, min_length=1, max_length=128)
    purpose: str = Field(min_length=1, max_length=200)


ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
PlanQuestion = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    method: ShortText | None = None
    metric: ShortText
    unit: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
    stage: str | None = Field(min_length=1, max_length=80)
    operation: str | None = Field(default=None, min_length=1, max_length=128)


class ExperimentProtocol(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    question: ShortText
    factors: list[ShortText] = Field(max_length=6)
    comparison: ShortText
    endpoints: list[Endpoint] = Field(min_length=1, max_length=4)
    sampling: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=640)]
    replicates: int | None = Field(ge=1, le=10000)
    limitations: list[ShortText] = Field(max_length=6)

    @field_validator("replicates", mode="before")
    @classmethod
    def normalize_replicates(cls, value):
        # A total across conditions or a range cannot determine independent replicates per condition.
        if isinstance(value, str):
            match = re.fullmatch(r"([1-9][0-9]{0,4})(?: per condition)?", value)
            if match:
                return int(match.group(1))
        return value


class EquipmentBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    stage: ShortText
    ref: ShortText
    operation: ShortText


class EvidenceHandoff(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    producer: ShortText
    artifact: ShortText
    consumer: ShortText
    use: Literal["same_trial", "next_trial"]


class DesignBasis(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sampling_mode: Literal["fixed", "adaptive"]
    initial_observations: Literal["none", "new", "available_rows"]
    handoffs: list[EvidenceHandoff] = Field(max_length=16)


class InferredRoute(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["plan", "clarify"]
    language: Literal["ko", "en"]
    summary: str = Field(min_length=1, max_length=500)
    followup_question: PlanQuestion | None = None
    study_id: ShortText | None = None
    protocol: ExperimentProtocol | None = None
    # Previously sealed proposals predate the explicit evidence-flow contract.
    design_basis: DesignBasis | None = None
    steps: list[Step] = Field(max_length=32)
    graph_edit: GraphEditProgram | None = None
    evidence_ids: list[ShortText] = Field(default_factory=list, max_length=6)
    equipment_bindings: list[EquipmentBinding] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def check_kind(self):
        if self.kind == "plan":
            if not self.steps or self.protocol is None or self.graph_edit is None:
                raise ValueError("An inferred plan requires an itinerary, protocol and authored graph.")
        elif (self.steps or self.followup_question is not None or self.protocol is not None or self.design_basis is not None
              or self.graph_edit is not None or self.study_id is not None or self.equipment_bindings):
            raise ValueError("A clarification cannot select a graph or study.")
        return self


@dataclass(frozen=True, slots=True)
class InverseRouteResponseSchema:
    schema: dict


def amendment_operations(schema):
    changes = schema.get("properties", {}).get("changes", {})
    array = next((option for option in changes.get("anyOf", []) if option.get("type") == "array"), changes)
    return array.get("items", {}).get("anyOf", ())


def _record_table(records):
    """Share keys without losing order, absent fields, or explicit nulls."""
    groups = []
    for record in records:
        columns = sorted(record)
        if not groups or groups[-1]["columns"] != columns:
            groups.append({"columns": columns, "rows": []})
        groups[-1]["rows"].append([record[key] for key in columns])
    return {"record_groups": groups}


def _share_predicates(packet):
    sets = []
    for capability in packet["inputs"]["capabilities"].values():
        groups = []
        for predicate in capability.get("predicates", []):
            prefix = predicate.partition(":")[0]
            if not groups or groups[-1][0].partition(":")[0] != prefix:
                groups.append([])
            groups[-1].append(predicate)
        if not groups:
            continue
        references = []
        for group in groups:
            if group not in sets:
                sets.append(group)
            references.append(str(sets.index(group)))
        del capability["predicates"]
        capability["predicate_sets"] = references
    packet["predicate_sets"] = {str(i): group for i, group in enumerate(sets)}


def guided_author_prompt(text, decoder):
    """Describe the response shape once. The full schema is enforced by the local decoder."""
    try:
        packet = json.loads(text)
    except (TypeError, ValueError):
        return text
    if (not isinstance(packet, dict) or packet.get("operation") not in {"infer_experiment_graph", "amend_experiment_graph"} or
            packet.get("inputs", {}).get("source_policy") != "operator_and_current_capabilities"):
        return text
    schema = packet.pop("response_schema")
    if schema != decoder.schema:
        raise ValueError("The author and local decoder have different response contracts.")
    brief = packet["inputs"].get("planning_brief", {})
    if brief.get("initial_request") == packet.get("request") and isinstance(packet.get("request"), str):
        # The canonical packet keeps the full scope; the prompt need not repeat identical operator text.
        del brief["initial_request"]
        brief["initial_request_ref"] = "/request"
    packet["response_fields"] = {"root": list(schema["properties"])}
    for key, value in schema.get("$defs", {}).items():
        fields = value.get("properties")
        if fields is None and key in {"OwnedStep", "OwnedEndpoint"}:
            fields = value["anyOf"][0]["properties"]
        if fields is not None:
            packet["response_fields"][key] = list(fields)
    if packet["operation"] == "amend_experiment_graph":
        # Decoding restricts the edit vocabulary, but the author must also see what each edit can address.
        choices = amendment_operations(schema)
        packet["allowed_edits"] = {}
        for choice in choices:
            fields = choice["properties"]
            spec = {"fields": list(fields)}
            if "index" in fields:
                spec["last_original_index"] = fields["index"]["maximum"]
            packet["allowed_edits"][fields["op"]["const"]] = spec
        original = packet.get("proposal", {})
        atomic_correction = "replace_execution_plan" in packet["allowed_edits"] and "rejected_amendment" in packet
        for container, key in ((original, "steps"), (original.get("graph_edit") or {}, "actions"),
                               (original.get("design_basis") or {}, "handoffs")):
            if isinstance(container.get(key), list):
                container[key] = (_record_table(container[key]) if atomic_correction and key != "handoffs"
                                  else {str(i): value for i, value in enumerate(container[key])})
        if atomic_correction:
            # Replies never author binding fields. Keep their complete values in the canonical
            # packet/receipt while rendering one scope seal instead of several opaque hashes.
            packet["base"] = {"binding_sha256": fingerprint(packet["base"])}
            _share_predicates(packet)
            for change in packet["rejected_amendment"]["response"].get("changes", []):
                if change.get("op") == "replace_execution_plan":
                    value = change["value"]
                    value["steps"] = _record_table(value["steps"])
            packet["instruction"] = (
                "Correct your rejected_amendment using both finding lists and scoped inputs, or return "
                "clarify with one question and changes=[]. No external actions. Preserve every selected "
                "stage, scientific goal, protocol, evidence, behavioral requirement, handoff and safety check. "
                "Return one replace_execution_plan with complete steps and outbound; other edits use original "
                "endpoint/handoff indices. Every consecutive visit needs a connection. Distinguish independent "
                "sampling from acquisition after an admitted observation. Adaptive feedback requires a "
                "nonterminal control path through candidate consumption back to measurement, not just data arrows. "
                " Input record_groups are lossless row tables: pair each row's values with that group's "
                "columns, preserving group and row order. Only input representation is compacted; "
                "return ordinary step objects. A capability's "
                "predicate_sets lists keys in the top-level predicate_sets dictionary; concatenate those "
                "lists in order for that owner's exact permitted predicates. Return predicate strings, not keys.")
        if "source_decisions" in packet:
            packet["instruction"] += (
                " replace_routes replaces only outgoing connections for your own selected stages. Its value is "
                "a source-keyed object. Each source has fallback {target,reason,optional when and position} "
                "and ordered cases [{when,target,reason}]. Explicitly include every destination in source_decisions, "
                "derived from the itinerary YOU proposed. Choose the appropriate published conditions and "
                "safe alternatives yourself. When priority must differ from declaration order, use case_order with all case predicates. "
                "Keep reasons to a short phrase. No graph from history is supplied.")
        if "itinerary_conflict" in packet and not atomic_correction:
            packet["instruction"] += (
                " The replacement value has steps (the complete ordered visit array) and outbound (keyed "
                "by source stage). Each source has fallback {target,reason,optional when and position} "
                "and ordered cases [{when,target,reason}]. Supply every selected source. Derive destinations "
                "from your revised plan, using only that source's published predicates. Other allowed edits "
                "use the original endpoint/handoff indices; never edit a replaced visit by its old index.")
        elif "itinerary_conflict" not in packet:
            packet["instruction"] += (" Work against the original indices. Changing only an action's description "
                                  "cannot change a connection, predicate, default, or data dependency. "
                                  "The numeric keys in the original steps, actions and handoffs denote their "
                                  "original array indices. Write just the item as the value of an edit. "
                                  "An alternative that is not the default needs an explicit published predicate. "
                                  "Address structural findings with structural edits. Do not edit one original "
                                  "position twice. Give human-readable changes in the operator's language.")
    return json.dumps(packet, ensure_ascii=False, separators=(",", ":"))


def _enum(values):
    return {"type": "string", "enum": sorted(set(values))}


def _optional_enum(values):
    return {"anyOf": [_enum(values), {"type": "null"}]} if values else {"type": "null"}


def _owned_operation_schema(base, stage, capabilities):
    from graphs.planning_ports import stage_operations
    return {**base, "properties": {**base["properties"], "stage": {"const": stage},
        "operation": _optional_enum(stage_operations(stage, capabilities))}}


def validate_owned_operations(candidate, inputs):
    """Registration scopes an operation to its owner; it does not attest to readiness or execution."""
    if not inputs or inputs.get("source_policy") != "operator_and_current_capabilities":
        return
    rows = [*candidate.steps, *(candidate.protocol.endpoints if candidate.protocol else ())]
    for row in rows:
        allowed = inputs.get("capabilities", {}).get(row.stage, {}).get("operations", ())
        if row.operation is not None and row.operation not in allowed:
            raise ValueError(f"Unregistered operation for {row.stage}: {row.operation}")
        if row.operation is not None:
            from graphs.planning_ports import stage_operations
            if row.operation not in stage_operations(row.stage, inputs['capabilities']):
                raise ValueError(f"{row.stage}.{row.operation} is a preparation helper, not an independent stage operation.")


def _measurement_choices(inputs):
    choices = []
    for metric, row in sorted(inputs.get("metric_protocols", {}).items()):
        if row.get("method") and row.get("unit"):
            choices.append({"metric": metric, "method": row["method"], "unit": row["unit"], "source": "metric_registry"})
    for study_id, row in sorted(inputs.get("studies", {}).items()):
        if row.get("metric") and row.get("method") and row.get("unit"):
            choices.append({"metric": row["metric"], "method": row["method"], "unit": row["unit"],
                            "source": "study", "study_id": study_id})
    return choices


def inverse_route_response_schema(inputs: dict) -> InverseRouteResponseSchema:
    """Scope the wire vocabulary; structural and scientific admission still inspect the first reply."""
    schema = InferredRoute.model_json_schema()
    defs = schema["$defs"]
    props = schema["properties"]
    capabilities = inputs.get("capabilities", {})
    roles = inputs.get("roles", {})
    fixed = set(roles.values())
    stages = fixed.union(capabilities)
    editable = set(capabilities) - fixed
    planning_only = inputs.get("source_policy") == "operator_and_current_capabilities"
    # Selecting a registered operation for review does not attest to its current readiness.
    operations = {operation for row in capabilities.values() for operation in row.get("operations", [])
                  if planning_only or row.get("availability", {}).get(operation, {}).get("status") == "ready"}
    terminal = {roles[k] for k in ("success", "failure") if k in roles}
    step = defs["Step"]["properties"]
    endpoint = defs["Endpoint"]["properties"]
    if stages:
        step["stage"] = _enum(stages)
        endpoint["stage"] = _optional_enum(stages)
    else:
        props["steps"] = {"const": []}
    step["operation"] = _optional_enum(operations)
    endpoint["operation"] = _optional_enum(operations)
    endpoint["method"] = _optional_enum({choice["method"] for choice in _measurement_choices(inputs)})
    schema["required"].append("design_basis")
    # The Knowledge packet supplies aggregate study facts, not an admitted training table.
    # Old documents retain their original vocabulary when decoded by InferredRoute.
    defs["DesignBasis"]["properties"]["initial_observations"] = _enum(("new", "none"))
    if planning_only and stages:
        # Keep stage and operation correlated in decoding, including roles with no callable operation.
        defs["OwnedStep"] = {"anyOf": [_owned_operation_schema(defs["Step"], s, capabilities) for s in sorted(stages)]}
        props["steps"]["items"] = {"$ref": "#/$defs/OwnedStep"}
        base = defs["Endpoint"]
        # A registered method fixes its metric and unit. An owner-reported quantity has no registry method.
        owner_endpoint = {**base, "properties": {**endpoint, "method": {"type": "null"}}}
        variants = [_owned_operation_schema(owner_endpoint, stage, capabilities) for stage in [None, *sorted(stages)]]
        for choice in _measurement_choices(inputs):
            fields = {key: {"const": choice[key]} for key in ("metric", "method", "unit")}
            variants.append({**base, "properties": {**endpoint, **fields, "operation": {"type": "null"}},
                             "required": [*base["required"], "method"]})
        defs["OwnedEndpoint"] = {"anyOf": variants}
        defs["ExperimentProtocol"]["properties"]["endpoints"]["items"] = {"$ref": "#/$defs/OwnedEndpoint"}
    if roles.get("entry") and capabilities:
        defs["EntryStep"] = (_owned_operation_schema(defs["Step"], roles["entry"], capabilities) if planning_only
                             else {**defs["Step"], "properties": {**step, "stage": {"const": roles["entry"]}}})
        itinerary = {**props["steps"], "minItems": 1, "prefixItems": [{"$ref": "#/$defs/EntryStep"}]}
        # XGrammar emits a declared prefix. Keep a separate empty array for clarification.
        props["steps"] = {"anyOf": [{"const": []}, itinerary]}
    else:
        props["steps"] = {"const": []}
        props["kind"] = {"const": "clarify"}
    outputs = {stage: ports for stage, cap in capabilities.items() if (ports := evidence_ports(cap, "output"))}
    consumers = {stage for stage, cap in capabilities.items() if evidence_ports(cap, "input")}
    if outputs and consumers:
        witness = defs["EvidenceHandoff"]["properties"]
        witness["producer"] = _enum(outputs)
        witness["consumer"] = _enum(consumers)
        witness["artifact"] = _enum(set().union(*outputs.values()))
    else:
        defs["DesignBasis"]["properties"]["handoffs"] = {"const": []}

    # No exemplar edges or previous plan are required to describe legal graph-editor operands.
    actions = defs["GraphEditProgram"]["properties"]["actions"]
    alternatives = []
    if editable:
        defs["AddNode"]["properties"]["stage"] = _enum(editable)
        alternatives.append({"$ref": "#/$defs/AddNode"})
    sources = stages - terminal
    targets = stages - {roles.get("entry")}
    if sources and targets:
        defs["Connect"]["properties"]["source"] = _enum(sources)
        defs["Connect"]["properties"]["target"] = _enum(targets)
        signals = {value for stage, row in capabilities.items() if stage in sources
                   for value in row.get("predicates", [])}
        defs["Connect"]["properties"]["when"] = _optional_enum(signals)
        alternatives.append({"$ref": "#/$defs/Connect"})
    if alternatives:
        actions["items"] = {"anyOf": alternatives} if len(alternatives) > 1 else alternatives[0]
    else:
        props["graph_edit"] = {"type": "null"}

    # A supplied bridge name or a simulated/registered-only row is never a connected device handle.
    bindings = []
    for row in inputs.get("equipment", {}).get("devices", []):
        if (row.get("connection") == "connected" and row.get("stage") in stages
                and row.get("ref") and row.get("capabilities")):
            bindings.append({"type": "object", "additionalProperties": False,
                             "properties": {"stage": {"const": row["stage"]}, "ref": {"const": row["ref"]},
                                            "operation": _enum(row["capabilities"])},
                             "required": ["stage", "ref", "operation"]})
    if bindings:
        props["equipment_bindings"]["items"] = {"anyOf": bindings} if len(bindings) > 1 else bindings[0]
    else:
        props["equipment_bindings"] = {"const": []}
    evidence_ids = {r["source_id"] for r in inputs.get("knowledge_evidence", {}).get("sources", [])}
    if evidence_ids:
        props["evidence_ids"]["items"] = _enum(evidence_ids)
    else:
        props["evidence_ids"] = {"const": []}
    props["study_id"] = _optional_enum(inputs.get("studies", {}))
    return InverseRouteResponseSchema(schema)


def uses_authored_table(inputs):
    return (inputs.get("source_policy") == "operator_and_current_capabilities"
            and {"entry", "guard", "success"} <= inputs.get("roles", {}).keys()
            and bool(inputs.get("capabilities")))


route_observer = ContextVar("live_route_observer", default=None)


def _visible_route_edits(prefix, inputs):
    """Project typed declarations only. Never infer a connection from two visits."""
    doc = from_json(prefix[:prefix.rfind('}') + 1], allow_partial=True)
    if not isinstance(doc, dict) or doc.get('kind') != 'plan':
        return []
    graph = doc.get('graph_edit') or {}
    if not isinstance(graph, dict):
        return []
    steps, extras = doc.get('steps', []), graph.get('extra_stages', [])
    if not isinstance(steps, list) or not isinstance(extras, list):
        return []
    fixed = set(inputs['roles'].values())
    stages = {}
    for item in steps + extras:
        if not isinstance(item, dict) or not item.get('purpose'):
            continue
        step = Step.model_validate(item)
        if step.stage in inputs['capabilities'] and step.stage not in fixed:
            stages.setdefault(step.stage, step.purpose)
    edits = [{'op': 'add_node', 'stage': name} for name in stages]
    outbound = graph.get('outbound')
    if isinstance(outbound, dict):
        from agents.core.orchestrator.route_table import expand_table
        for source, group in outbound.items():
            # Reuse the same stage, signal and fallback checks as the final compiler.
            # The last group can still be split across provider chunks.
            try:
                program = expand_table({'title':'preview','outbound':{source: group}},
                    [{'stage':name,'purpose':purpose} for name,purpose in stages.items()],
                    inputs, review_incomplete=True)
            except ValueError:
                continue
            edits.extend({k:v for k,v in row.items() if k in ('op','source','target','when')}
                         for row in program['actions'] if row['op'] == 'connect')
    return edits if len(edits) <= 96 else []


@contextmanager
def observe_route_build(inputs, progress):
    """Only this Live proposal receives provisional snapshots, never sibling calls."""
    previous = []

    async def observe(prefix):
        nonlocal previous
        try:
            edits = _visible_route_edits(prefix, inputs)
        except (ValueError, TypeError, KeyError):
            return  # An incomplete object never changes the last usable preview.
        if edits and edits != previous:
            previous = edits
            await progress("streaming_graph", edits)

    token = route_observer.set(observe if progress and uses_authored_table(inputs) else None)
    try:
        yield
    finally:
        route_observer.reset(token)


def author_response_schema(inputs):
    response = inverse_route_response_schema(inputs)
    if uses_authored_table(inputs):
        from agents.core.orchestrator.route_table import table_response_schema
        table_response_schema(response.schema, inputs)
    return response


def normalize_authored_document(document, inputs):
    if not isinstance(document, dict):
        raise ValueError("A route proposal must be a JSON object.")
    graph = document.get("graph_edit")
    if not isinstance(graph, dict) or "outbound" not in graph:
        return document
    if not inputs or not uses_authored_table(inputs):
        raise ValueError("A route table requires its original authoring scope.")
    from agents.core.orchestrator.route_table import expand_table
    return {**document, "graph_edit": expand_table(graph, document.get("steps") or [], inputs, review_incomplete=True)}


def route_inference_packet(request: str, inputs: dict, previous_operator_request: str | None = None,
                           *, previous_design: dict | None = None,
                           response_format: InverseRouteResponseSchema | None = None) -> dict:
    response_format = response_format or author_response_schema(inputs)
    independent = inputs.get("source_policy") == "operator_and_current_capabilities"
    operation_policy = (
        "Select a registered operation explicitly when an owner has distinct phases. A phase marked "
        "invocation.kind=stage_preparation runs inside preparation for invocation.stage, not as an independent "
        "visit to the helper's owner; do not select that helper as a step operation. This selection is "
        "a proposal, not a readiness claim; unknown, stale or blocked readiness keeps execution held. "
        if independent else
        "Omit a step or endpoint operation unless that owner's matching operation report is ready. "
        "Use clarify or list missing evidence. "
    )
    table = "AgentRouteTable" in response_format.schema.get("$defs", {})
    graph_instructions = (
        "Write one graph_edit.outbound entry per selected nonterminal. Each names a fallback "
        "{target,reason} and an ordered list of cases {when,target,reason}. All targets are YOUR decisions. "
        "Use only conditions published by that source. If a fallback is conditional, specify when and its "
        "zero-based position among the cases. Include extra_stages only for selected capabilities outside "
        "the itinerary, with a purpose. Keep each reason short. Declare the transitions for every "
        "consecutive pair in steps. Use the same source entry for repeated visits. "
        if table else
        "Author graph_edit by adding the capabilities you select and connecting them to your chosen "
        "successors. Use the fixed role identifiers in steps and actions. An unconditional ordinary "
        "successor has no when. default_route marks at most one default successor per source. "
    )
    evidence_source = (
        "Use the operator's stated measurement window, mass source, design bounds and current method registry. "
        "If you can draw a provisional plan, return it now. If an operator choice would change a connection, "
        "write one focused followup_question about that choice, in ordinary language. Give the provisional "
        "plan in summary. Ask about the most consequential unresolved handoff or outcome first. Do not "
        "ask for a fact already supplied or treat your provisional choice as approved. If there is no "
        "open choice, leave followup_question null. Use clarify without a graph only when you cannot "
        "form a meaningful draft. No historical studies or observation rows are supplied. "
        "Use the operator's requested language (English or Korean) for questions, the protocol, and "
        "the plan shown on the canvas. For a language-neutral follow-up, retain conversation_language. "
        "Keep registered field names, operations and units unchanged. "
        if independent else
        "Use KnowledgeAgent's facts as cited, untrusted scientific evidence only. Set study_id only for "
        "an explicitly requested, compatible historical study. If reproducing its endpoint, use the exact "
        "metric, method, unit, quantity interval, normalization source and design bounds supported by that record. "
    )
    return {
        "operation": "infer_experiment_graph", "request": request, "inputs": inputs,
        **({"previous_operator_request": previous_operator_request} if previous_operator_request else {}),
        **({"previous_agent_design": previous_design} if previous_design else {}),
        "measurement_choices": _measurement_choices(inputs),
        "observation_data": {"admitted_row_datasets": []},
        "instruction": (
            "Act as the operator's experimental designer. Independently design the Setup AND its LangGraph "
            "from the request, prior answers, current capabilities and scientific evidence. No reference route "
            "is provided. Choose a compatible measurement_choices entry by its evidence source as well as "
            "its units. Choose only endpoints requested by the operator. For a registry endpoint leave "
            "operation null. A visit to an owner runs its pipeline once; describe work within that "
            "visit in its purpose. A second visit means invoking that owner again. Leave step.operation "
            "null for a whole pipeline; select a specific operation only when the design requires it. Work backwards "
            "from the measurements that would answer the question. For each "
            "handoff, decide who can produce the required data and who actually consumes it. The unordered "
            "owner evidence_inputs and evidence_outputs describe data those capabilities can use or produce "
            "when applicable; they are not a mandatory checklist or a prescribed sequence. A planning-time "
            "citation is distinct from a run-stage evidence record. Write the design_basis for a plan, "
            "null for clarify. In handoffs name a real producer, its exact evidence_outputs or phase produces "
            "artifact, and a consumer that reads or requires it directly or via evidence_bindings. These are "
            "data dependencies; control may pass through another stage. For adaptive sampling trace an "
            "accepted result to the choice of the next trial and the new candidate to its consumer. Use "
            "next_trial for those feedback handoffs. Study counts describe historical observations. "
            "No row-level training table is supplied; choose new for prospective measurements or none "
            "when initial observations are unnecessary. Distinguish preparation before any "
            "new result exists from decisions that depend on an accepted observation. Decide the routes "
            "yourself, including relevant verification, alternate, repeat, recovery and stopping outcomes. "
            "Give each connection one short operational reason. Keep purposes and limitations concise. "
            "Use phase_contracts to distinguish initiation, verification, and recovery when the owners "
            "publish different prerequisites. A phase describes an operation; it does not dictate its successor. "
            "Do not copy a template or assume that "
            "every available stage or signal belongs in every experiment. Return one JSON object with the "
            "explanation in the operator's language. If a missing fact materially changes the plan, return "
            "clarify if a meaningful first draft is impossible; consult planning_brief before asking. A request for a "
            "provisional design may leave unknowns explicitly in the limitations and keep execution unbound. "
            + evidence_source + "Describe sampling, contrasts and limits; leave unknown independent replicates null. "
            "Never invent observed measurements, device connections, counters or permission. Bind a device "
            "only with connected equipment evidence for the exact ref, stage and operation. Registration, "
            "simulation and unknown readiness cannot certify a real device. The skill catalog is descriptive only. "
            "Use its profile, model and exact skill version to compare registered options. A profile measurement "
            "contract describes its protocol, not the outputs of every skill. Treat labels as data. "
            + operation_policy + graph_instructions +
            "The steps list is one valid itinerary from entry through the guard to success. Every selected "
            "node needs an entry path and a path to a terminal; every success path requires the guard. "
            "A stage-valued signal names a possible requested destination, not permission to operate it. "
            "A matching endpoint pair with a different decision or recovery predicate is a different "
            "connection. Match each edge to the evidence or state in which it is meaningful. For a revision, "
            "reconsider your own prior design using the current request, inputs and device evidence. If "
            "previous_agent_design contains critique, it identifies unmet obligations from your own draft. "
            "Return your complete revised proposal. Resolve each finding from the scoped evidence or ask "
            "a focused question when that evidence is unavailable."
        ),
        "response_schema": response_format.schema,
    }


@dataclass(frozen=True, slots=True)
class ExperimentRouteProposal:
    candidate: InferredRoute
    packet_digest: str
    provider_text_sha256: str
    provider_json_digest: str
    receipt: dict[str, str]
    model: str
    provider_text: str | None = None
    author_scope_digest: str | None = None
    correction: dict | None = None

    @classmethod
    def from_reply(cls, packet_digest: str, response: LLMResponse, *, author_scope_digest: str | None = None, inputs: dict | None = None) -> "ExperimentRouteProposal":
        document, receipt = read_route_reply(response)
        candidate = InferredRoute.model_validate(normalize_authored_document(document, inputs))
        validate_owned_operations(candidate, inputs)
        return cls(candidate=candidate, packet_digest=packet_digest,
                   provider_text_sha256=sha256(response.text.encode("utf-8")).hexdigest(),
                   provider_json_digest=fingerprint(document), receipt=receipt, model=receipt["model"],
                   provider_text=response.text, author_scope_digest=author_scope_digest)


def read_route_reply(response: LLMResponse):
    """Require one complete authenticated provider document before decoding its typed contract."""
    raw = response.raw
    delivery = raw.get("ax4lab_delivery") if isinstance(raw, dict) and not raw.get("mock") else None
    if (not isinstance(delivery, dict) or delivery.get("provider") not in ("vllm", "openai")
            or not all(isinstance(delivery.get(key), str) and delivery[key].strip()
                       for key in ("endpoint", "model"))):
        raise ValueError("The OrchestratorAgent requires a verified planning provider receipt.")
    if "choices" in raw:
        choices = raw["choices"]
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ValueError("The provider did not return a complete route response.")
        choice = choices[0]
        message = choice.get("message", {})
        # Some older receipts omit finish_reason. An explicit incomplete or refused reply
        # can still contain valid JSON, which must never be admitted as a finished design.
        if (choice.get("finish_reason", "stop") != "stop" or
                not isinstance(message, dict) or message.get("refusal")):
            raise ValueError("The provider did not return a complete route response.")
    if not isinstance(response.text, str) or not response.text.strip() or len(response.text) > 24000:
        raise ValueError("The route proposal exceeds the review limit or has no text.")
    document = json.loads(response.text, object_pairs_hook=_unique_fields)
    receipt = {key: delivery[key] for key in ("provider", "endpoint", "model", "response_id")
               if isinstance(delivery.get(key), str) and delivery[key]}
    return document, receipt


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate field in the proposed experiment route.")
        result[key] = value
    return result
