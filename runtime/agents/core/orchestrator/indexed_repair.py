"""Review-only graph corrections grounded in exact positions in the operator's answer."""
from copy import deepcopy
import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from agents.core.orchestrator.experiment_route import ExperimentProtocol, Step
from agents.core.orchestrator.operator_revision import (
    Branch, Edit, Handoffs, Index, InsertVisits, Node, Protocol, Revision, SamplingBasis, SourceGoalLink, Summary,
    bind_itinerary_indices,
)
from agents.core.orchestrator.source_repair import _check_routes, _scope, source_repair_schema
from graphs.agent_edits import Identifier


_MAX_SPANS = 24
_MAX_QUOTE = 160
_PUNCTUATION = re.compile(r"[.!?。！？،，、,;；؟]+|[\r\n]+")


def operator_spans(request: str) -> list[dict]:
    """Index exact Unicode code-point intervals; no tokenization or intent classification is involved."""
    if not isinstance(request, str) or not request.strip() or len(request) > _MAX_SPANS * _MAX_QUOTE:
        raise ValueError("The operator answer is empty or exceeds the bounded evidence inventory.")

    rows = []

    def add_interval(start, end):
        while start < end and request[start].isspace():
            start += 1
        while end > start and request[end - 1].isspace():
            end -= 1
        while start < end:
            stop = min(start + _MAX_QUOTE, end)
            piece = request[start:stop]
            quote = piece.strip()
            if quote:
                first = start + len(piece) - len(piece.lstrip())
                rows.append({"id": len(rows), "start": first, "end": first + len(quote), "quote": quote})
            start = stop

    start = 0
    for match in _PUNCTUATION.finditer(request):
        lo, hi = match.span()
        if (match.group() in (".", ",") and lo > 0 and hi < len(request)
                and request[lo-1].isdigit() and request[hi].isdigit()):
            continue
        # End-of-line characters are separators, not evidence.
        add_interval(start, lo if match.group()[0] in "\r\n" else hi)
        start = hi
    add_interval(start, len(request))
    if len(rows) > _MAX_SPANS:
        # Dense punctuation must not cause the tail of the operator's answer to disappear.
        rows.clear()
        for start in range(0, len(request), _MAX_QUOTE):
            add_interval(start, min(start + _MAX_QUOTE, len(request)))
    return rows


class Cited(Edit):
    evidence: list[Annotated[int, Field(ge=0, lt=_MAX_SPANS)]] = Field(min_length=1, max_length=_MAX_SPANS)
    reason: str = Field(min_length=1, max_length=160)


class CountProtocol(Protocol):
    field: Literal["replicates"]
    value: int | None = ExperimentProtocol.model_fields["replicates"]


class OtherProtocol(Protocol):
    field: Literal["question", "factors", "comparison", "endpoints", "sampling", "limitations"]


class IndexedGroup(Cited):
    changes: list[Node | InsertVisits | Handoffs | CountProtocol | OtherProtocol | SamplingBasis | Summary] = Field(min_length=1, max_length=24)


class IndexedWalk(Cited):
    steps: list[Index | Step] = Field(min_length=1, max_length=32)


class IndexedSource(Cited):
    routes: list[Branch] = Field(max_length=32)


class IndexedRepair(Edit):
    kind: Literal["revise", "clarify"]
    groups: list[IndexedGroup] = Field(max_length=24)
    itinerary: IndexedWalk | None = None
    outbound: dict[Identifier, IndexedSource]
    question: str | None = Field(default=None, min_length=1, max_length=300)


def indexed_repair_schema(original: dict) -> dict:
    """Reuse published source-specific predicate and target rules from the existing provider grammar."""
    owner_schema = source_repair_schema(original)
    schema = IndexedRepair.model_json_schema()
    defs = schema["$defs"]
    bind_itinerary_indices(defs["IndexedWalk"], original.get("previous", {}).get("steps"))
    del defs["Branch"]
    defs["OperatorEvidenceId"] = {"type": "integer", "enum": [s["id"] for s in operator_spans(original["request"])]}
    for name in ("IndexedGroup", "IndexedWalk", "IndexedSource"):
        defs[name]["properties"]["evidence"]["items"] = {"$ref": "#/$defs/OperatorEvidenceId"}
    source = defs.pop("IndexedSource")
    outbound = owner_schema["properties"]["outbound"]
    schema["properties"]["outbound"] = outbound
    published = owner_schema["$defs"]
    defs["RegisteredTarget"] = published["RegisteredTarget"]
    for ref in outbound["properties"].values():
        name = ref["$ref"].rsplit("/", 1)[-1]
        if name in defs:
            continue
        routes = published[name]["properties"]["routes"]
        rule = routes["items"]["$ref"].rsplit("/", 1)[-1]
        defs[rule] = published[rule]
        block = deepcopy(source)
        block["properties"]["routes"] = routes
        defs[name] = block
    return schema


class IndexedGoal(SourceGoalLink):
    evidence_id: int = Field(ge=0, lt=_MAX_SPANS)
    start: int = Field(ge=0)
    end: int = Field(gt=0)


def validate_indexed_goals(request, changes, goals):
    """Recheck every stored reference against the exact answer, including repeated wording at different offsets."""
    spans = operator_spans(request)
    if not isinstance(changes, list) or len(changes) > 24 or not isinstance(goals, list) or len(goals) > _MAX_SPANS:
        raise ValueError("The correction exceeds the edit or attribution limits.")
    used, covered, result = set(), set(), []
    for item in goals:
        goal = IndexedGoal.model_validate(item.model_dump() if isinstance(item, BaseModel) else item)
        if goal.evidence_id >= len(spans) or goal.evidence_id in used:
            raise ValueError("The correction references an absent or repeated operator evidence ID.")
        span = spans[goal.evidence_id]
        if (goal.start, goal.end, goal.quote) != (span["start"], span["end"], span["quote"]):
            raise ValueError("An evidence quotation or its offsets do not match this operator answer.")
        if not goal.reason.strip() or len(set(goal.changes)) != len(goal.changes) or max(goal.changes) >= len(changes):
            raise ValueError("Invalid reason or edit indices in a retained operator attribution.")
        used.add(goal.evidence_id)
        covered.update(goal.changes)
        result.append(goal.model_dump())
    if covered != set(range(len(changes))):
        raise ValueError("Every authored edit must have at least one operator evidence reference.")
    return result


def normalize_indexed_repair(document: dict, *, original_packet: dict) -> dict:
    """Resolve only references authored by the model; unmentioned fields and ordering remain untouched."""
    parsed = IndexedRepair.model_validate(document)
    scope = _scope(original_packet)
    request = original_packet["request"]
    spans = operator_spans(request)
    changes, attributions = [], {}

    def append(cited, edits):
        end = len(changes) + len(edits)
        if end > 24:
            raise ValueError("The correction exceeds the total edit limit.")
        if (not cited.reason.strip() or max(cited.evidence) >= len(spans)
                or len(cited.evidence) != len(set(cited.evidence))):
            raise ValueError("Every authored change needs a reason and distinct current evidence IDs.")
        for index in cited.evidence:
            reasons, indices = attributions.setdefault(index, ([], []))
            if cited.reason not in reasons:
                reasons.append(cited.reason)
            indices.extend(range(len(changes), end))
        changes.extend(edits)

    for group, raw in zip(parsed.groups, document["groups"], strict=True):
        append(group, raw["changes"])
    if parsed.itinerary is not None:
        prior_steps = original_packet.get("previous", {}).get("steps")
        existing = [step for step in parsed.itinerary.steps if isinstance(step, int)]
        if len(existing) != len(set(existing)) or (isinstance(prior_steps, list) and any(i >= len(prior_steps) for i in existing)):
            raise ValueError("The itinerary must reference distinct positions in the sealed prior plan.")
        for step in parsed.itinerary.steps:
            if isinstance(step, Step):
                operations = original_packet["owners"].get(step.stage, {}).get("operations", [])
                if ((step.stage not in scope[0] and step.stage not in scope[1])
                        or (step.operation and step.operation not in operations)):
                    raise ValueError("An itinerary occurrence references an unpublished stage or operation.")
        append(parsed.itinerary, [{"op": "itinerary", "steps": document["itinerary"]["steps"]}])
    for source, block in parsed.outbound.items():
        _check_routes(source, block, scope)
        append(block, [{"op": "outbound", "source": source, "routes": document["outbound"][source]["routes"]}])
    goals = [{"evidence_id": i, "quote": spans[i]["quote"], "start": spans[i]["start"], "end": spans[i]["end"],
              "changes": indices, "reason": "\n".join(reasons)} for i, (reasons, indices) in attributions.items()]
    canonical = {"kind": parsed.kind, "changes": changes,
                 **({"question": parsed.question} if "question" in document else {})}
    Revision.model_validate(canonical)
    if parsed.kind == "clarify" and not parsed.question.strip():
        raise ValueError("A clarification requires a focused question.")
    return {**canonical, "goals": validate_indexed_goals(request, changes, goals)}
