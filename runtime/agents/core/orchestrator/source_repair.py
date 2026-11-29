"""Source-keyed branch edits for an operator's review-only correction."""
from copy import deepcopy
import re

from pydantic import Field

from agents.core.orchestrator.experiment_route import _enum, _optional_enum
from agents.core.orchestrator.operator_revision import (
    Branch, ChangeGroup, Edit, GroupedRevision, Handoffs, InsertVisits, Itinerary, Node,
    Protocol, SamplingBasis, SourceAttributedRevision, Summary, resolve_operator_goals,
)
from graphs.agent_edits import Identifier


class NonBranchGroup(ChangeGroup):
    changes: list[Node | InsertVisits | Itinerary | Handoffs | Protocol | SamplingBasis | Summary] = Field(min_length=1, max_length=24)


class SourceBlock(Edit):
    quote: str = Field(min_length=1, max_length=160)
    reason: str = Field(min_length=1, max_length=160)
    routes: list[Branch] = Field(max_length=32)


class SourceRepair(GroupedRevision):
    groups: list[NonBranchGroup] = Field(max_length=24)
    outbound: dict[Identifier, SourceBlock]


def _scope(packet):
    owners, roles = packet.get("owners"), packet.get("roles")
    required = ("entry", "guard", "success", "failure")
    if not isinstance(owners, dict) or not isinstance(roles, dict) or any(
        not isinstance(roles.get(k), str) or not roles[k].strip() for k in required
    ):
        raise ValueError("The source repair requires registered owners and the original structural roles.")
    stages = set(owners).union(roles[k] for k in required)
    terminals = {roles["success"], roles["failure"]}
    scopes = {}
    for source in sorted(stages - terminals):
        owner = owners.get(source, {})
        signals = owner.get("predicates", []) if isinstance(owner, dict) else None
        if not isinstance(signals, list) or any(not isinstance(s, str) or not s.strip() for s in signals):
            raise ValueError("A source's published condition list is malformed.")
        scopes[source] = tuple(sorted(set(signals)))
    return scopes, sorted(stages - {roles["entry"]})


def source_repair_schema(original_packet: dict) -> dict:
    """Constrain each optional source to its own published conditions without suggesting successors."""
    scopes, targets = _scope(original_packet)
    schema = SourceRepair.model_json_schema()
    defs = schema["$defs"]
    source = defs.pop("SourceBlock")
    branch = defs.pop("Branch")
    defs["RegisteredTarget"] = _enum(targets)
    by_signals, by_source = {}, {}
    for name, signals in scopes.items():
        if signals not in by_signals:
            # Owners with identical operand domains can share the same grammar.
            index = len(by_signals)
            branch_key, source_key = f"PublishedBranch{index}", f"SourceRoutes{index}"
            rule = deepcopy(branch)
            rule["properties"].update(target={"$ref": "#/$defs/RegisteredTarget"}, when=_optional_enum(signals))
            defs[branch_key] = rule
            block = deepcopy(source)
            block["properties"]["routes"]["items"] = {"$ref": f"#/$defs/{branch_key}"}
            defs[source_key] = block
            by_signals[signals] = {"$ref": f"#/$defs/{source_key}"}
        by_source[name] = by_signals[signals]
    schema["properties"]["outbound"] = {"type": "object", "properties": by_source, "additionalProperties": False}
    schema["properties"] = {k: schema["properties"][k] for k in ("kind", "groups", "outbound", "question")}
    return schema


def _check_routes(source, block, scope):
    if scope is not None and source not in scope[0]:
        raise ValueError("A correction references an unpublished or terminal outbound source.")
    edges, has_default = set(), False
    for route in block.routes:
        if scope is not None and (route.target not in scope[1] or
                (route.when is not None and route.when not in scope[0][source])):
            raise ValueError("The target or condition is outside the published source scope.")
        key = route.target, route.when
        if key in edges or (has_default and route.default_route):
            raise ValueError("A source cannot repeat a connection or declare two default routes.")
        edges.add(key)
        has_default = has_default or route.default_route


def normalize_source_repair(document: dict, *, original_packet: dict | None = None) -> dict:
    """Preserve authored order, operands and reasons while producing the existing typed edit contract."""
    parsed = SourceRepair.model_validate(document)
    scope = _scope(original_packet) if original_packet is not None else None
    changes, attributions = [], {}

    def append(quote, reason, edits):
        end = len(changes) + len(edits)
        if end > 24:
            raise ValueError("The correction exceeds the total edit limit.")
        if not quote.strip() or not reason.strip():
            raise ValueError("Every correction requires a meaningful operator quotation and rationale.")
        reasons, indices = attributions.setdefault(quote, ([], []))
        if reason not in reasons:
            reasons.append(reason)
        indices.extend(range(len(changes), end))
        changes.extend(edits)

    for group in document["groups"]:
        append(group["quote"], group["reason"], group["changes"])
    for source, raw in document["outbound"].items():
        _check_routes(source, parsed.outbound[source], scope)
        append(raw["quote"], raw["reason"], [{"op": "outbound", "source": source, "routes": raw["routes"]}])
    goals = [{"quote": quote, "changes": indices, "reason": "\n".join(reasons)}
             for quote, (reasons, indices) in attributions.items()]
    canonical = {"kind": parsed.kind, "changes": changes, "goals": goals,
                 **({"question": document["question"]} if "question" in document else {})}
    SourceAttributedRevision.model_validate(canonical)
    if parsed.kind == "clarify" and not parsed.question.strip():
        raise ValueError("A clarification requires a focused question.")
    if original_packet is not None:
        resolve_operator_goals(original_packet["request"], changes, goals, source_keyed=True)
    return canonical


_NON_PROSE = re.compile(
    r"[`{}\\]|</?[A-Za-z][^>]*>|\$\(|&&|\|\||://|\]\(|\b[A-Za-z_][\w.]*\(\s*['\"]"
)


def held_operator_question(document: dict, *, original_packet: dict, normalizer=normalize_source_repair) -> str | None:
    """Expose only the author's question when the same answer also proposed otherwise well-formed edits."""
    if (not isinstance(document, dict) or document.get("kind") != "revise"
            or not (document.get("groups") or document.get("outbound") or document.get("itinerary"))
            or not isinstance(original_packet, dict) or not isinstance(original_packet.get("request"), str)):
        return None
    question = document.get("question")
    if (not isinstance(question, str) or not 1 <= len(question) <= 300 or not question.isprintable()
            or not any(c.isalpha() for c in question) or _NON_PROSE.search(question)):
        return None
    # Check the discarded edits in their original scope. No normalized operation escapes this boundary.
    try:
        normalizer({k: v for k, v in document.items() if k != "question"}, original_packet=original_packet)
    except ValueError:
        return None
    return question
