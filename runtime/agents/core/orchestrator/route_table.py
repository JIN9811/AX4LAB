"""Translate an agent's explicit, ordered decisions into native canvas actions."""
from pydantic import BaseModel, ConfigDict, Field

from graphs.agent_edits import AddNode, Connect, Description, GraphEditProgram, Identifier


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Case(_Record):
    when: str = Field(min_length=1, max_length=160)
    target: Identifier
    reason: Description


class _Fallback(_Record):
    target: Identifier
    reason: Description
    when: str | None = Field(default=None, min_length=1, max_length=160)
    position: int | None = Field(default=None, ge=0, le=31)


class _Choices(_Record):
    fallback: _Fallback
    cases: list[_Case] = Field(max_length=31)
    case_order: list[str] | None = Field(default=None, max_length=31)


class _Extra(_Record):
    stage: Identifier
    purpose: Description


class _Table(_Record):
    title: str = Field(min_length=1, max_length=120)
    extra_stages: list[_Extra] = Field(default_factory=list, max_length=16)
    outbound: dict[Identifier, _Choices] = Field(min_length=1, max_length=32)


def table_response_schema(original, inputs):
    """Only names and predicates from the current owners enter the response vocabulary."""
    schema = _Table.model_json_schema()
    definitions = schema.pop("$defs")
    roles = inputs["roles"]
    stages = set(inputs["capabilities"]) | set(roles.values())
    terminals = {roles["success"], roles.get("failure")}
    sources = sorted(stages - terminals)
    targets = {"type": "string", "enum": sorted(stages - {roles["entry"]})}
    empty_state_targets = {}
    for example in (inputs.get("behavioral_intent") or {}).get("examples", ()):
        # The native evaluator uses the declared fallback when no published observation is present.
        if (example.get("evidence_kind") != "procedure_handoff" and example.get("signals") == []
                and example.get("expected") in targets["enum"]):
            empty_state_targets.setdefault(example["source"], set()).add(example["expected"])
    properties = {}
    for source in sources:
        signals = sorted(set(inputs["capabilities"].get(source, {}).get("predicates", ())))
        fallback = dict(definitions["_Fallback"]["properties"], target=targets)
        expected = empty_state_targets.get(source, set())
        if len(expected) == 1:
            fallback["target"] = {"const": next(iter(expected))}
        fallback["when"] = ({"anyOf": [{"type": "string", "enum": signals}, {"type": "null"}]}
                            if signals else {"type": "null"})
        case = dict(definitions["_Case"]["properties"], target=targets, when={"type": "string", "enum": signals})
        cases = ({"type": "array", "maxItems": min(31, len(signals)),
                  "items": {**definitions["_Case"], "properties": case}} if signals else {"const": []})
        properties[source] = {**definitions["_Choices"], "properties": {
            "fallback": {**definitions["_Fallback"], "properties": fallback}, "cases": cases}}
    extra = sorted(stages - set(roles.values()))
    if extra:
        definitions["_Extra"]["properties"]["stage"] = {"type": "string", "enum": extra}
    else:
        schema["properties"]["extra_stages"] = {"const": []}
    # The menu describes what each owner can report. Its destinations are still the author's choice.
    schema["properties"]["outbound"] = {"type": "object", "additionalProperties": False,
        "properties": properties, "required": [roles["entry"], roles["guard"]]}
    original["$defs"]["_Extra"] = definitions["_Extra"]
    original["$defs"]["AgentRouteTable"] = schema
    for unused in ("AddNode", "Connect", "GraphEditProgram"):
        original["$defs"].pop(unused, None)
    original["properties"]["graph_edit"] = {"anyOf": [{"$ref": "#/$defs/AgentRouteTable"}, {"type": "null"}]}
    return original


def expand_table(document, steps, inputs, *, review_incomplete=False):
    """No successor is inferred from the itinerary, a historical graph or an unused capability."""
    if not isinstance(steps, list):
        raise ValueError("A route table requires an authored itinerary.")
    table = _Table.model_validate(document)
    roles = inputs["roles"]
    fixed = set(roles.values())
    terminals = {roles["success"], roles.get("failure")}
    capabilities = inputs["capabilities"]
    purposes = {}
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("stage"), str):
            raise ValueError("Each authored visit needs a stage.")
        if step["stage"] not in fixed:
            purposes.setdefault(step["stage"], step.get("purpose"))
    for extra in table.extra_stages:
        if extra.stage in fixed or extra.stage in purposes:
            raise ValueError("Additional stages are only for explicitly named off-itinerary capabilities.")
        purposes[extra.stage] = extra.purpose
    if not set(purposes) <= set(capabilities):
        raise ValueError("A selected stage has no registered capability.")
    selected = set(purposes) | fixed
    required = (set(purposes) | {roles["entry"], roles["guard"]}) - terminals
    if set(table.outbound) - required or (not review_incomplete and set(table.outbound) != required):
        raise ValueError("Declare exactly one set of outgoing decisions per selected nonterminal stage. "
                         f"Missing: {sorted(required-set(table.outbound))}. Extra: {sorted(set(table.outbound)-required)}.")
    actions = [AddNode(op="add_node",stage=stage,purpose=purpose) for stage,purpose in purposes.items()]
    for source, group in table.outbound.items():
        fallback = group.fallback
        if fallback.when is not None and group.cases and fallback.position is None:
            raise ValueError(f"Declare where the conditional fallback for {source} is evaluated among its cases.")
        position = len(group.cases) if fallback.position is None else fallback.position
        if position > len(group.cases):
            raise ValueError(f"Fallback position for {source} exceeds its number of cases.")
        cases = group.cases
        if group.case_order is not None:
            by_signal = {branch.when: branch for branch in cases}
            if len(group.case_order) != len(cases) or len(set(group.case_order)) != len(cases) or set(group.case_order) != set(by_signal):
                raise ValueError(f"Case priority for {source} must name every authored case exactly once.")
            cases = [by_signal[signal] for signal in group.case_order]
        choices = [(branch,False) for branch in cases]
        choices.insert(position,(fallback,True))
        published = capabilities.get(source,{}).get("predicates",())
        seen = set()
        for branch, default in choices:
            if branch.target not in selected or branch.target == roles["entry"]:
                raise ValueError(f"Unselected or unavailable target for {source}: {branch.target}")
            if branch.when is not None and (branch.when not in published or branch.when in seen):
                raise ValueError(f"Unpublished or repeated condition for {source}: {branch.when}")
            seen.add(branch.when)
            actions.append(Connect(op="connect",source=source,target=branch.target,when=branch.when,
                                   default_route=default,reason=branch.reason))
    return GraphEditProgram(title=table.title,actions=actions).model_dump(exclude_none=True)


class RouteDecisionConflict(ValueError):
    """The local repair grammar cannot express the reviewed signal obligations."""


class RequiredFallbackConflict(RouteDecisionConflict):
    """Changing the itinerary is not permission to override an explicit empty-state decision."""


class AuthoredPlanConflict(ValueError):
    """A received plan is intact but has a locally reproducible structural defect."""

    def __init__(self, findings):
        self.findings = findings
        super().__init__("; ".join(findings))


def _cover_visits(choice, visits, signals):
    """Choose the fallback freely while explicitly declaring every hop in the author's own itinerary."""
    props = choice["properties"]
    fallback = props["fallback"]
    target_rule = fallback["properties"]["target"]
    allowed = set(target_rule.get("enum", [target_rule.get("const")]))
    required = list(dict.fromkeys(visits))
    groups = [[target] for target in required if target in allowed]
    if other := sorted(allowed - set(required)):
        groups.append(other)
    variants = []
    for group in groups:
        remaining = [target for target in required if target not in group]
        if len(remaining) > len(signals):
            continue
        target = {"const": group[0]} if len(group) == 1 else {"type": "string", "enum": group}
        default = {**fallback, "properties": {**fallback["properties"], "target": target}}
        cases = props["cases"]
        if remaining:
            item = cases["items"]
            prefix = [{**item, "properties": {**item["properties"], "target": {"const": dst}}} for dst in remaining]
            cases = {**cases, "minItems": len(prefix), "prefixItems": prefix}
        fields = {"fallback": default, "cases": cases}
        if len(signals) > 1:
            fields["case_order"] = {"type": "array", "items": {"type": "string", "enum": sorted(signals)}, "maxItems": 31}
        variants.append({**choice, "properties": fields})
    if not variants:
        if "const" in target_rule:
            raise RequiredFallbackConflict("The required empty-state route leaves too few signals for the planned visits.")
        raise RouteDecisionConflict("The selected owner cannot distinguish the requested visits with its published signals.")
    return variants[0] if len(variants) == 1 else {"anyOf": variants}


def completion_contract(plan, inputs, *, preserve_itinerary=True, protect=()):
    """Require decisions for the stages selected in the author's own original program."""
    steps = [step["stage"] for step in plan["steps"]]
    visits = {}
    for source, target in zip(steps, steps[1:]):
        destinations = visits.setdefault(source, [])
        if target not in destinations:
            destinations.append(target)
    roles = inputs["roles"]
    selected = {a["stage"] for a in plan["graph_edit"]["actions"] if a["op"] == "add_node"}
    owners = {name: row for name, row in inputs["capabilities"].items() if name in selected or name in roles.values()}
    scoped = {"roles": roles, "capabilities": owners, "behavioral_intent": inputs.get("behavioral_intent")}
    schema = table_response_schema({"$defs": {}, "properties": {}}, scoped)
    outbound = schema["$defs"]["AgentRouteTable"]["properties"]["outbound"]
    if preserve_itinerary:
        for source, choice in outbound["properties"].items():
            signals = set(owners.get(source, {}).get("predicates", ()))
            if source in protect:
                fallback = choice["properties"]["fallback"]["properties"]
                target = fallback["target"]
                allowed = {roles["failure"], roles["guard"]}
                if "const" in target and target["const"] not in allowed:
                    raise RequiredFallbackConflict("The requested empty-state route conflicts with the phase guard.")
                if "enum" in target:
                    fallback["target"] = {"type": "string", "enum": sorted(allowed.intersection(target["enum"]))}
            outbound["properties"][source] = _cover_visits(choice, visits.get(source, []), signals)
    outbound["required"] = sorted(outbound["properties"])
    return outbound, visits


def replace_execution_plan(plan, value, inputs):
    """Replace inconsistent visits and decisions atomically, without choosing either for the author."""
    if not isinstance(value, dict) or set(value) != {"steps", "outbound"} or not isinstance(value["steps"], list):
        raise ValueError("An execution-plan correction requires explicit visits and source decisions.")
    stages = {step["stage"] for step in plan["steps"]}
    if any(not isinstance(step, dict) for step in value["steps"]) or {step.get("stage") for step in value["steps"]} != stages:
        raise ValueError("A correction must retain the selected stage scope; only visit order and repetition may change.")
    revised = {**plan, "steps": value["steps"]}
    findings = []
    for index, step in enumerate(value["steps"]):
        owner = inputs["capabilities"].get(step["stage"], {})
        phases = {p["operation"] for p in owner.get("phase_contracts", {}).values()}
        operations = sorted(set(owner.get("operations", ())))
        if len(phases) > 1 and step.get("operation") not in operations:
            findings.append(f"steps[{index}]={step['stage']} needs an explicit operation from {operations}; prose is not an operation binding.")
    try:
        graph = replace_routes(revised, value["outbound"], inputs)
    except ValueError as exc:
        findings.append(str(exc))
    if findings:
        raise AuthoredPlanConflict(findings)
    return value["steps"], graph


def replace_routes(plan, outbound, inputs):
    visited = {step["stage"] for step in plan["steps"]}
    graph = plan["graph_edit"]
    extras = [{"stage": action["stage"], "purpose": action["purpose"]} for action in graph["actions"]
              if action["op"] == "add_node" and action["stage"] not in visited]
    program = expand_table({"title": graph["title"], "outbound": outbound, "extra_stages": extras}, plan["steps"], inputs)
    edges = {(a["source"], a["target"]) for a in program["actions"] if a["op"] == "connect"}
    itinerary = [step["stage"] for step in plan["steps"]]
    missing = [f"steps[{i}]={source} → steps[{i+1}]={target}"
               for i, (source, target) in enumerate(zip(itinerary, itinerary[1:])) if (source, target) not in edges]
    if missing:
        raise ValueError("The amendment omits authored itinerary connections: " + "; ".join(missing))
    return program
