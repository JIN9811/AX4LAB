"""Compile a model's named seed, repeatable trial and result review into the native review contract."""
import re
from collections import Counter, defaultdict
from copy import deepcopy
from itertools import pairwise
from typing import Literal

from pydantic import Field

from agents.core.orchestrator.experiment_route import Step
from agents.core.orchestrator.feedback_replan import (
    FORMAT as PREVIOUS_FORMAT, OPERATION as PREVIOUS_OPERATION, Feedback, NewRoute, feedback_delta,
)
from agents.core.orchestrator.handoff_edits import _STAGE_SIGNALS
from agents.core.orchestrator.indexed_repair import Cited
from graphs.planning_ports import evidence_ports
from orchestrator.approval_binding import fingerprint


OPERATION = "repair_experiment_feedback"
FORMAT = "feedback_segments.v2"
UNCONDITIONAL = "unconditional"


class NamedTable(Cited):
    order: list[str | NewRoute] = Field(min_length=1, max_length=32)
    fallback: str = Field(min_length=1, max_length=160)
    phase: str | None = Field(default=None, min_length=1, max_length=160)
    drop: list[str] = Field(default_factory=list, max_length=32)


class Segments(Cited):
    kind: Literal["revise"]
    seed: list[str | Step] = Field(max_length=28)
    trial: list[str | Step] = Field(min_length=1, max_length=28)
    after_result: list[str | Step] = Field(min_length=3, max_length=28)
    consumer: str = Field(min_length=1, max_length=80)
    observation: str = Field(min_length=1, max_length=160)
    sources: dict[str, NamedTable] = Field(max_length=24)


def _required_sources(prior, findings):
    return sorted({f["source"] for f in [*prior.get("findings", []), *findings]
                   if isinstance(f, dict) and f.get("source") in prior["source_tables"]
                   and (f.get("witness") is not None or f.get("code") in
                        {"guard_decision_missing", "phase_signals_missing", "phase_signal_masked"})
                   and (f["source"] == prior["roles"]["guard"] or
                        any(r["when"] for r in prior["source_tables"][f["source"]]))})


def rejected_intent(prior, raw):
    """Describe the rejected author's visit references without repairing any invalid reference."""
    old = prior["previous"]["steps"]
    walk = [old[ref]["stage"] if isinstance(ref,int) and ref < len(old) else ref
            for ref in raw["walk"]["steps"]]
    cycle = raw["cycle"]
    # Keep invalid references visible: assigning a nearby named visit would change the rejected author's intent.
    def describe(index):
        if index >= len(walk):
            return {"missing_visit":index}
        visit = walk[index]
        return visit.get("stage") if isinstance(visit,dict) else visit

    return {"walk":walk,"follow_walk":raw["walk"]["follow_walk"],
            "continuation":[describe(i) for i in cycle["visits"]],
            "consumer":describe(cycle["consumer"]),"observation":cycle["observation"],
            "source_decisions":deepcopy(raw["sources"])}


def _seed_operations(packet):
    basis = packet["previous"].get("design_basis") or {}
    if basis.get("initial_observations") not in ("new", "none"):
        return {}
    result = {}
    for stage, owner in packet["owners"].items():
        phases = {p["operation"]:p["requires"] for p in owner.get("phase_contracts",{}).values()
                  if p.get("operation") in owner.get("operations",[]) and isinstance(p.get("requires"),list)}
        if len({frozenset(v) for v in phases.values()}) > 1:
            result[stage] = phases
    return result


def segment_packet(feedback_packet, *, rejected):
    prior = feedback_packet
    if (prior.get("operation") != PREVIOUS_OPERATION or prior.get("format") != PREVIOUS_FORMAT
            or rejected.get("packet_digest") != fingerprint(prior)):
        raise ValueError("The correction requires the exact rejected feedback proposal.")
    raw = rejected["document"]
    Feedback.model_validate(raw)
    text_sha = rejected["provider_text_sha256"]
    json_sha = fingerprint(raw)
    receipt, findings = rejected["delivery"], rejected["findings"]
    if (not re.fullmatch("[0-9a-f]{64}", text_sha) or rejected.get("provider_json_digest",json_sha) != json_sha
            or not receipt.get("response_id") or not isinstance(findings,list) or not 1 <= len(findings) <= 32):
        raise ValueError("A correction needs a terminal, source-identified rejected response and diagnostics.")
    packet = deepcopy(prior)
    packet.update(operation=OPERATION, format=FORMAT, required_sources=_required_sources(prior, findings),
                  seed_phase_operations=_seed_operations(prior))
    packet["rejected"] = {
        "packet_digest": rejected["packet_digest"], "provider_text_sha256":text_sha,
        "provider_json_digest":json_sha, "delivery_digest":fingerprint(receipt),
        "proposal":rejected_intent(prior, raw),
        "delivery":{k:receipt[k] for k in ("provider","model","response_id") if k in receipt},
        "findings":deepcopy(findings), "document":deepcopy(raw),
    }
    packet["instruction"] = (
        "Repair your rejected draft for review. Write the ordered stages ONCE in three segments: seed is "
        "optional one-time preparation, trial is the repeated acquisition, after_result starts at the "
        "owner publishing your named observation, includes its distinct consumer, and ends in review. "
        "The first path is entry + seed + trial + after_result + stop; continuing goes from that review "
        "back to trial. A bare stage reuses its prior visit; use {stage,purpose,operation} for new or "
        "different operations. In seed, owners with distinct seed_phase_operations require an explicit "
        "operation whose listed inputs are available. A result-dependent operation cannot run before "
        "its first result. "
        "Adjacent named stages set linear handoffs. For every diagnosed or changed conditional owner "
        "give its priority outcome names, fallback outcome and evidence. Unlisted existing outcomes "
        "stay in their previous relative order after your priorities. Use {when,target} to redirect "
        "a named outcome and list any intentionally removed old outcomes in drop. "
        "A registered stage-valued outcome names its own destination. For repeated distinct phase decisions "
        "give phase: the current result's winning signal. Seed is one-time work and may be empty. "
        "Trial includes all work needed for each newly chosen condition, including preparation of any "
        "required artifact. A published same-field self-recheck must win "
        "against older positive signals too. Protective outcomes take precedence; no signal must hold "
        "or stop. Include the current operator evidence IDs and your reasons. If a scientific fact is "
        "missing, ask one question. No execution is authorized."
    )
    return packet


def _enum(values):
    return {"type":"string", "enum":list(values)}


def _choice_keys(rows, owner):
    return list(dict.fromkeys([*(r["when"] or UNCONDITIONAL for r in rows), *owner.get("predicates", [])]))


def segment_schema(packet):
    root = Segments.model_json_schema()
    defs = root.pop("$defs")
    stages = [s for s in packet["active_targets"] if s not in
              {packet["roles"]["entry"], packet["roles"]["success"], packet["roles"]["failure"]}]
    stage_ref = {"$ref":"#/$defs/Stage"}
    defs["Stage"] = _enum(stages)
    defs["Step"]["properties"]["stage"] = stage_ref
    for name in ("seed","trial","after_result"):
        root["properties"][name]["items"] = {"anyOf":[stage_ref, {"$ref":"#/$defs/Step"}]}
    if packet["seed_phase_operations"]:
        ordinary = [s for s in stages if s not in packet["seed_phase_operations"]]
        options = [_enum(ordinary)] if ordinary else []
        for substage, ops in packet["seed_phase_operations"].items():
            explicit = deepcopy(defs["Step"])
            explicit["properties"].update(stage={"const":substage},operation=_enum(ops))
            explicit["required"] = ["stage","operation","purpose"]
            options.append(explicit)
        if ordinary:
            plain = deepcopy(defs["Step"])
            plain["properties"]["stage"] = _enum(ordinary)
            options.append(plain)
        root["properties"]["seed"]["items"] = {"anyOf":options}
    root["properties"]["consumer"] = stage_ref
    evidence = {"type":"integer","enum":[e["id"] for e in packet["operator_evidence"]]}
    root["properties"]["evidence"]["items"] = evidence
    artifacts = sorted({a for own in packet["owners"].values() for a in evidence_ports(own,"output")})
    if artifacts:
        root["properties"]["observation"] = _enum(artifacts)
    new = defs.pop("NewRoute")
    table = defs.pop("NamedTable")
    defs["Target"] = _enum(packet["active_targets"])
    sources = {}
    for i, (stage, rows) in enumerate(packet["source_tables"].items()):
        owner = packet["owners"].get(stage, {})
        preds = owner.get("predicates", [])
        shape, explicit = deepcopy(table), deepcopy(new)
        key = f"Outcomes{i}"
        ref = {"$ref":f"#/$defs/{key}"}
        defs[key] = _enum(_choice_keys(rows,owner))
        props = shape["properties"]
        explicit["properties"]["target"] = {"$ref":"#/$defs/Target"}
        explicit["properties"]["when"] = {"anyOf":[_enum(preds),{"type":"null"}]} if preds else {"type":"null"}
        props["order"]["items"] = {"anyOf":[ref,explicit]}
        props["fallback"] = {"anyOf":[ref,{"const":UNCONDITIONAL}]} if not any(r["when"] is None for r in rows) else ref
        props["phase"] = {"anyOf":[ref,{"type":"null"}]}
        props["drop"]["items"] = _enum(r["when"] or UNCONDITIONAL for r in rows)
        props["evidence"]["items"] = evidence
        name = f"Table{i}"
        defs[name] = shape
        sources[stage] = {"$ref":f"#/$defs/{name}"}
    root["properties"]["sources"] = {"type":"object","properties":sources,"additionalProperties":False,
                                    "required":packet["required_sources"]}
    clarify = {"type":"object","additionalProperties":False,"required":["kind","question"],
               "properties":{"kind":{"const":"clarify"},"question":{"type":"string","minLength":1,"maxLength":300}}}
    return {"$defs":defs,"anyOf":[root,clarify] if artifacts else [clarify]}


def _visit_references(packet, named):
    old, roles = packet["previous"]["steps"], packet["roles"]
    positions = defaultdict(list)
    for i, step in enumerate(old):
        positions[step["stage"]].append(i)
    counts = Counter(s for s in named if isinstance(s,str))
    result = []
    for position, item in enumerate(named):
        if isinstance(item,Step):
            result.append(item.model_dump(exclude_none=True))
            continue
        matches = positions[item]
        # A named final review has a structural anchor even if this owner handled earlier reviews.
        if position == len(named)-2 and item == roles["guard"]:
            matches = [i for i in matches if i+1 < len(old) and old[i+1]["stage"] == roles["success"]]
        elif counts[item] != len(matches):
            raise ValueError(f"Name the specific purpose and operation of the changed visit to {item}.")
        if not matches:
            raise ValueError(f"The named visit to {item} needs an explicit purpose.")
        idx = matches[0]
        result.append(idx)
        positions[item].remove(idx)
        counts[item] -= 1
    return result


def _native_table(stage, table, packet, stages):
    old = packet["source_tables"][stage]
    prior = {r["when"] or UNCONDITIONAL:i for i,r in enumerate(old)}
    if len(prior) != len(old):
        raise ValueError("The prior owner table has ambiguous selectors.")
    predicates = packet["owners"].get(stage,{}).get("predicates",[])
    order, keys, targets = [], [], []
    for choice in table.order:
        if isinstance(choice,str):
            key = choice
            if key in prior:
                target = old[prior[key]]["target"]
            elif key in predicates and key.partition(":")[0] in _STAGE_SIGNALS:
                target = key.partition(":")[2]
            else:
                raise ValueError("An added categorical outcome needs an explicit target.")
        else:
            key, target = choice.when or UNCONDITIONAL, choice.target
        if key in keys:
            raise ValueError("The authored source contains a duplicate outcome.")
        idx = prior.get(key)
        order.append(idx if idx is not None and old[idx]["target"] == target else
                     {"when":None if key == UNCONDITIONAL else key,"target":target})
        keys.append(key)
        targets.append(target)
    if len(set(table.drop)) != len(table.drop) or any(key not in prior or key in keys for key in table.drop):
        raise ValueError("The drop list must name only distinct removed routes.")
    for key, idx in prior.items():
        if key not in keys and key not in table.drop:
            keys.append(key)
            targets.append(old[idx]["target"])
            order.append(idx)
    if table.fallback not in keys:
        raise ValueError("The fallback must name an authored or explicitly retained outcome.")
    # A typed change of destination accounts for the displaced row; omission never does.
    drop = [prior[k] for k in table.drop] + [prior[k] for k,o in zip(keys,order)
                                             if k in prior and isinstance(o,dict)]
    result = {"order":order,"drop":drop,"fallback":keys.index(table.fallback),
              "evidence":table.evidence,"reason":table.reason}
    if table.phase:
        choices = [i for i,(src,dst) in enumerate(pairwise(stages)) if src == stage
                   and table.phase in keys and dst == targets[keys.index(table.phase)]]
        if len(choices) != 1:
            raise ValueError("The phase must identify exactly one reviewed transition by its registered outcome.")
        result["phase"] = {"visit":choices[0],"when":table.phase}
    return result


def segment_delta(packet, raw, *, shared_review=False):
    if packet.get("format") != FORMAT or packet.get("operation") != OPERATION:
        raise ValueError("Unknown semantic correction scope.")
    prior = {**packet,"operation":PREVIOUS_OPERATION,"format":PREVIOUS_FORMAT}
    if isinstance(raw,dict) and raw.get("kind") == "clarify":
        return feedback_delta(prior,raw)
    authored = Segments.model_validate(raw)
    for visit in authored.seed:
        stage = visit if isinstance(visit,str) else visit.stage
        ops = packet["seed_phase_operations"].get(stage)
        if ops and (isinstance(visit,str) or visit.operation not in ops):
            raise ValueError(f"The pre-observation seed visit to {stage} needs an explicit registered phase operation.")
    if not set(packet["required_sources"]) <= authored.sources.keys() <= packet["source_tables"].keys():
        raise ValueError("Address each diagnosed owner using its registered phase or guard outcomes.")
    r = packet["roles"]
    core = [*authored.seed,*authored.trial,*authored.after_result]
    named = [r["entry"],*core,r["success"]]
    stages = [s if isinstance(s,str) else s.stage for s in named]
    if len(stages)>32 or stages[-2] != r["guard"] or set(stages[1:-1]).intersection({r["entry"],r["success"],r["failure"]}):
        raise ValueError("The result segment must end at review before terminal stop.")
    steps = _visit_references(packet,named)
    start = 1 + len(authored.seed)
    observed = start + len(authored.trial)
    after = list(range(observed,len(stages)-1))
    consumers = [i for i in after[1:-1] if stages[i] == authored.consumer]
    if len(consumers) != 1:
        raise ValueError("Choose one distinct consumer of the new observation before review.")
    repeat = start
    if shared_review:
        def visit(index):
            ref = steps[index]
            return Step.model_validate(packet["previous"]["steps"][ref] if isinstance(ref,int) else ref)

        if (stages[start] != r["guard"] or visit(start) != visit(after[-1]) or start+1 >= observed
                or stages[start+1] in r.values()):
            raise ValueError("A shared boundary requires the same named review, purpose and operation before fresh work.")
        repeat += 1
    cycle = [*after,*range(repeat,observed),observed]
    needs = defaultdict(set)
    for sequence in (stages,[stages[i] for i in cycle]):
        for src,dst in pairwise(sequence):
            needs[src].add(dst)
    follows = []
    for src, destinations in needs.items():
        rows = packet["source_tables"].get(src,[])
        if (src not in authored.sources and len(rows)==1 and rows[0]["when"] is None
                and destinations != {rows[0]["target"]} and len(destinations)==1):
            follows.append(src)
    citations = {"evidence":authored.evidence,"reason":authored.reason}
    native = {"kind":"revise","walk":{"steps":steps,"follow_walk":follows,**citations},
              "cycle":{"visits":cycle,"consumer":consumers[0],"observation":authored.observation,**citations},
              "sources":{s:_native_table(s,edit,packet,stages) for s,edit in authored.sources.items()}}
    result = feedback_delta(prior,native)
    if shared_review:
        from graphs.review_branch_evidence import _coexisting, _native_table as native_router

        guard = r["guard"]
        rows = next((c["routes"] for c in result["changes"] if c.get("source")==guard),packet["source_tables"][guard])
        router = native_router(guard,rows,packet["owners"][guard].get("predicates", []))
        target = stages[repeat]
        if router.next_stage(guard,guardian_decision="",state_metadata={}) == target:
            raise ValueError("An empty decision cannot continue the shared review.")
        for row in rows:
            when = row.get("when")
            if when and row["target"] == target:
                frame = _coexisting(when,when)
                if frame is not None and router.next_stage(guard,guardian_decision=frame.get("guardian_decision",""),
                                                          state_metadata=frame) == target:
                    return result
        raise ValueError("The shared review lacks an authored decision that reaches the next trial.")
    return result
