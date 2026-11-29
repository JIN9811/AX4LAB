"""A bounded, review-only completion of connections in the agent's own proposed walk."""
from copy import deepcopy
from itertools import pairwise

from agents.core.orchestrator.experiment_route import InferredRoute
from agents.core.orchestrator.indexed_repair import indexed_repair_schema, normalize_indexed_repair, operator_spans
from agents.core.orchestrator.source_repair import _scope
from graphs.agent_edits import AddNode, Connect
from orchestrator.approval_binding import fingerprint


FORMAT = "canvas_connections.v1"


def missing_sources(candidate: InferredRoute) -> list[str]:
    if not isinstance(candidate, InferredRoute) or candidate.kind != "plan" or not candidate.graph_edit:
        raise ValueError("Canvas completion requires a structured plan and an authored graph.")
    pairs = {(a.source, a.target) for a in candidate.graph_edit.actions if isinstance(a, Connect)}
    return list(dict.fromkeys(src for src, dst in pairwise(s.stage for s in candidate.steps) if (src, dst) not in pairs))


def _declared_names(names):
    if not isinstance(names, list) or any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError("The owner contract requires a list of registered names.")
    return list(names)


def _canvas_owner(info):
    owner = {k: deepcopy(info[k]) for k in ("predicates", "evidence_inputs", "evidence_outputs") if k in info}
    if "operations" in info:
        owner["operations"] = _declared_names(info["operations"])
    phases = info.get("phase_contracts", {})
    if not isinstance(phases, dict):
        raise ValueError("The registered phase contract is malformed.")
    if phases:
        projected = {}
        for name, phase in phases.items():
            if (not isinstance(name, str) or not name.strip() or not isinstance(phase, dict)
                    or phase.get("operation") not in owner.get("operations", ())):
                raise ValueError("The declared phase must refer to this owner's registered operation.")
            projected[name] = {"operation": phase["operation"], "requires": _declared_names(phase.get("requires")),
                               "produces": _declared_names(phase.get("produces"))}
        owner["phase_contracts"] = projected
    return owner


def canvas_packet(original, result, sources):
    plan = result.candidate
    if not sources or list(sources) != missing_sources(plan) or len(sources) > 24:
        raise ValueError("The deficient sources do not match the current bounded walk.")
    prior_digest = result.correction["initial_packet_digest"] if result.correction else result.packet_digest
    if (fingerprint(original) != prior_digest or original.get("request") != result.request
            or original.get("answer_to") != result.answer_to
            or original.get("base", {}).get("effective_digest") != result.base_digest
            or original["base"].get("parent_digest") != result.parent_digest
            or original["base"].get("inputs_digest") != result.inputs_digest):
        raise ValueError("The preceding response is outside the reviewed request or plan.")
    registered, targets = _scope(original)
    roles = original["roles"]
    nodes = {a.stage for a in plan.graph_edit.actions if isinstance(a, AddNode)} | set(roles.values())
    if not set(sources) <= registered.keys() or not {s.stage for s in plan.steps} <= nodes:
        raise ValueError("The walk refers to a missing node or unpublished connection source.")
    owners = {name: (_canvas_owner(info) if name in sources else {})
              for name, info in original["owners"].items() if name in nodes}
    outbound = {stage: [] for stage in sources}
    for action in plan.graph_edit.actions:
        if isinstance(action, Connect) and action.source in outbound:
            outbound[action.source].append({"target": action.target, "when": action.when,
                                            "default_route": action.is_default, "reason": action.reason})
    itinerary = [s.model_dump(exclude_none=True) for s in plan.steps]
    packet = {
        "operation": "repair_experiment_graph_revision", "repair_format": FORMAT,
        "request": result.request, "operator_evidence": operator_spans(result.request),
        **({"answer_to": deepcopy(result.answer_to)} if result.answer_to else {}),
        "roles": deepcopy(roles), "owners": owners, "active_targets": sorted(nodes.intersection(targets)),
        "itinerary": itinerary,
        "required_sources": list(sources), "current_outbound": outbound,
        "prior": {"initial_packet_digest": fingerprint(original), "preceding_packet_digest": result.packet_digest,
                  "receipt_id": result.receipt["response_id"], "provider_text_sha256": result.provider_text_sha256,
                  "provider_json_digest": result.provider_json_digest, "parent_digest": result.parent_digest,
                  "effective_digest": fingerprint(plan.model_dump(exclude_none=True))},
        "instruction": "Complete the missing connections in your own ordered itinerary. For each required source author "
            "its entire outbound table in evaluation order. Choose registered targets, published source-specific "
            "conditions, one default, brief reasons and evidence IDs from the operator. Cover every next visit "
            "in the itinerary, including repeated visits. Preserve prior conditional and safety branches. To "
            "replace an obsolete unconditional default, explicitly name its old target in replaces_default. "
            "If there is no justified complete table, return clarify and ask one question. No tools or execution. "
            "All visits to one owner share one ordered decision table. Different visits or phases can observe "
            "different signals. Published predicates can coexist; the first matching condition wins. Order the "
            "registered predicates to respect the operator's prerequisites in each phase. A listed operation or "
            "phase is a capability, not proof it ran or a device is ready. Ask if scientific evidence is missing.",
    }
    packet["desired_walk_targets"] = _required_targets(packet)
    return packet


def _required_targets(packet):
    walk = (s["stage"] for s in packet["itinerary"])
    needed = {s: [] for s in packet["required_sources"]}
    for src, dst in pairwise(walk):
        if src in needed and dst not in needed[src]:
            needed[src].append(dst)
    return needed


def _replaceable_default(rows, needed, roles):
    defaults = [r for r in rows if r["default_route"]]
    if len(defaults) != 1:
        return None
    old = defaults[0]
    if old["when"] is None and old["target"] not in needed and old["target"] not in roles.values():
        return old["target"]
    return None


def canvas_schema(packet):
    base = indexed_repair_schema(packet)
    definitions = base["$defs"]
    defs = {"RegisteredTarget": {"type": "string", "enum": packet["active_targets"]},
            "OperatorEvidenceId": definitions["OperatorEvidenceId"]}
    source_rules = base["properties"]["outbound"]["properties"]
    properties = {}
    needed = _required_targets(packet)
    for index, src in enumerate(packet["required_sources"]):
        name = source_rules[src]["$ref"].rsplit("/",1)[-1]
        block = deepcopy(definitions[name])
        branch = block["properties"]["routes"]["items"]["$ref"].rsplit("/",1)[-1]
        defs[branch] = definitions[branch]
        old = _replaceable_default(packet["current_outbound"][src], needed[src], packet["roles"])
        if old is not None:
            block["properties"]["replaces_default"] = {"type": "string", "enum": [old]}
        if not packet["owners"].get(src, {}).get("predicates"):
            # With no published selector the only legal connection is a single unconditional default.
            unconditional = deepcopy(definitions[branch])
            unconditional["properties"]["default_route"] = {"type": "boolean", "const": True}
            key = "UnconditionalRoute"
            defs[key] = unconditional
            block["properties"]["routes"].update(minItems=1, maxItems=1, items={"$ref": f"#/$defs/{key}"})
            if old is not None:
                block["required"] = [*block["required"], "replaces_default"]
        key = f"CanvasSource{index}"
        defs[key] = block
        properties[src] = {"$ref": f"#/$defs/{key}"}
    outbound = {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}
    def shape(kind, name, field):
        return {"type": "object", "properties": {"kind": {"type": "string", "enum": [kind]}, name: field},
                "required": ["kind", name], "additionalProperties": False}
    return {"$defs": defs, "anyOf": [shape("revise", "outbound", outbound),
                                     shape("clarify", "question", {"type":"string", "minLength":1, "maxLength":300})]}


def canvas_delta(packet, raw):
    if not isinstance(raw, dict):
        raise ValueError("The completion must be a typed response.")
    if raw.get("kind") == "clarify" and set(raw) == {"kind","question"}:
        return normalize_indexed_repair({**raw,"groups":[],"outbound":{}}, original_packet=packet)
    if raw.get("kind") != "revise" or set(raw) != {"kind","outbound"} or not isinstance(raw["outbound"], dict):
        raise ValueError("Return either complete source tables or a clarification without edits.")
    if set(raw["outbound"]) != set(packet["required_sources"]):
        raise ValueError("Every deficient source must be explicitly authored, with no unrelated source edits.")
    blocks = {}
    for src, block in raw["outbound"].items():
        if not isinstance(block, dict):
            raise ValueError("A connection source must supply an explicitly authored table.")
        blocks[src] = {k: v for k, v in block.items() if k != "replaces_default"}
    canonical = normalize_indexed_repair({"kind":"revise","groups":[],"outbound":blocks}, original_packet=packet)
    needed = _required_targets(packet)
    for change in canonical["changes"]:
        source, rows = change["source"], change["routes"]
        old = packet["current_outbound"][source]
        signatures = {(r["target"], r.get("when")) for r in rows}
        targets = {r["target"] for r in rows}
        conditions = [r.get("when") for r in rows]
        if (not set(needed[source]) <= targets or not targets <= set(packet["active_targets"])
                or len(conditions) != len(set(conditions)) or sum(r["default_route"] for r in rows) != 1
                or any(r.get("when") is None and not r["default_route"] for r in rows)):
            raise ValueError("The table requires all authored next visits, distinct conditions and exactly one default.")
        removed = {(r["target"],r["when"]) for r in old} - signatures
        supplied = raw["outbound"][source]
        if "replaces_default" in supplied:
            replacement = _replaceable_default(old,needed[source],packet["roles"])
            if replacement is None or supplied["replaces_default"] != replacement or removed != {(replacement,None)}:
                raise ValueError("The declared default replacement does not identify the obsolete unguarded branch.")
        elif removed:
            raise ValueError("A previous branch was omitted without an admissible explicit default replacement.")
    return canonical
