"""Author and verify a first-pass experiment and its evidence-dependent continuation for review."""
from collections import defaultdict
from copy import deepcopy
from itertools import pairwise
from typing import Annotated, Literal

from pydantic import Field

from agents.core.orchestrator.experiment_route import Step
from agents.core.orchestrator.handoff_edits import _STAGE_SIGNALS
from agents.core.orchestrator.indexed_repair import Cited, normalize_indexed_repair, operator_spans
from agents.core.orchestrator.operator_revision import Edit, Index, Revision
from graphs.agent_edits import AddNode, Connect
from graphs.planning_ports import evidence_ports
from graphs.review_branch_evidence import _coexisting, _native_table
from orchestrator.approval_binding import fingerprint


FORMAT = "feedback_cycle.v1"
OPERATION = "replan_experiment_feedback"


class Walk(Cited):
    steps: list[Index | Step] = Field(min_length=3,max_length=32)
    follow_walk: list[str] = Field(max_length=24)


class Cycle(Cited):
    visits: list[Index] = Field(min_length=3,max_length=32)
    consumer: Index
    observation: str = Field(min_length=1,max_length=160)


class NewRoute(Edit):
    target: str
    when: str | None


class Phase(Edit):
    visit: Index
    when: str


class Table(Cited):
    order: list[Index | NewRoute] = Field(min_length=1,max_length=32)
    drop: list[Index] = Field(max_length=32)
    fallback: Index
    phase: Phase | None = None


class Feedback(Edit):
    kind: Literal["revise"]
    walk: Walk
    cycle: Cycle
    sources: dict[str,Table] = Field(max_length=24)


def feedback_packet(original):
    prior, base = original["previous"],original["base"]
    if (original.get("operation") != "revise_experiment_graph" or prior.get("kind") != "plan"
            or base.get("effective_digest") != fingerprint(prior) or base.get("request_digest") != fingerprint(original["request"])):
        raise ValueError("Feedback must refer to the exact current operator request and reviewed plan.")
    roles = original["roles"]
    active = set(roles.values())
    tables = defaultdict(list)
    for raw in prior["graph_edit"]["actions"]:
        if raw["op"] == "add_node":
            active.add(AddNode.model_validate(raw).stage)
        else:
            edge = Connect.model_validate(raw)
            tables[edge.source].append({"target":edge.target,"when":edge.when,"default_route":edge.is_default,"reason":edge.reason})
    return {"operation":OPERATION,"format":FORMAT,"base":deepcopy(base),"request":original["request"],
            "answer_to":deepcopy(original.get("answer_to")),"operator_evidence":operator_spans(original["request"]),
            "previous":{k:deepcopy(prior[k]) for k in ("steps","protocol","design_basis") if k in prior},
            "roles":deepcopy(roles),"source_tables":dict(tables),"active_targets":sorted(active-{roles["entry"]}),
            "owners":{k:deepcopy(v) for k,v in original["owners"].items() if k in active},
            "evidence_bindings":deepcopy(original.get("evidence_bindings",{})),
            **{k:deepcopy(original[k]) for k in ("findings","knowledge_evidence","observation_data","objective","constraints")
               if k in original},
            "instruction":"You are revising your experiment, not repeating an installed workflow. Decide the first "
                "start-to-stop walk and a separate continuation beginning and ending at one observed result. "
                "Walk steps are zero-based prior visit indices or explicit new visits. Cycle.visits and consumer "
                "index the NEW walk: name the produced observation and the visit that consumes it. For each "
                "explicit follow_walk source the single outgoing destination is read from your two walks. "
                "For other source edits, order is an ordered list of old row indices or new {target,when} rows. "
                "Name every discarded old row in drop. fallback indexes the NEW order; when:null is unconditional. "
                "For a repeated multi-phase choice specify phase:{visit,when} for the operator-relevant visit. "
                "Independent signal fields may coexist; first match wins. Protect failure first. If the active "
                "stage field can report its own owner as a recheck, explicitly route that outcome too. Verify "
                "both the fresh result and the pending recheck against older positive observations; hold when "
                "nothing is confirmed. Keep unchanged sources implicit. "
                "Cite operator_evidence IDs. Existing study summaries are not measurement rows. "
                "Clarify a missing scientific fact when needed. This plan cannot authorize, schedule or run anything."}


def _enum(values,kind="string"):
    return {"type":kind,"enum":list(values)}


def feedback_schema(p):
    root = Feedback.model_json_schema()
    defs = root.pop("$defs")
    spans = _enum((s["id"] for s in p["operator_evidence"]),"integer")
    for name in ("Walk","Cycle","Table"):
        defs[name]["properties"]["evidence"]["items"] = spans
    stages = [p["roles"]["entry"],*p["active_targets"]]
    defs["Step"]["properties"]["stage"] = _enum(stages)
    only = [s for s,rr in p["source_tables"].items() if s!=p["roles"]["guard"] and len(rr)==1 and rr[0]["when"] is None]
    follows = defs["Walk"]["properties"]["follow_walk"]
    if only:
        follows["items"] = _enum(only)
    else:
        follows["maxItems"] = 0
    observations = sorted({k for own in p["owners"].values() for k in evidence_ports(own,"output")})
    if observations:
        defs["Cycle"]["properties"]["observation"] = _enum(observations)
    table = defs.pop("Table")
    new_row = defs.pop("NewRoute")
    by_source = {}
    for i,(src,rows) in enumerate(p["source_tables"].items()):
        form = deepcopy(table)
        row = deepcopy(new_row)
        row["properties"]["target"] = {"$ref":"#/$defs/Target"}
        preds = p["owners"].get(src,{}).get("predicates",[])
        row["properties"]["when"] = {"anyOf":[_enum(preds),{"type":"null"}]} if preds else {"type":"null"}
        allowed = _enum(range(len(rows)),"integer")
        form["properties"]["order"]["items"] = {"anyOf":[allowed,row]}
        form["properties"]["drop"]["items"] = allowed
        name = f"Source{i}"
        defs[name]=form
        by_source[src]={"$ref":f"#/$defs/{name}"}
    defs["Target"]=_enum(p["active_targets"])
    root["properties"]["sources"]={"type":"object","properties":by_source,"additionalProperties":False}
    clarify={"type":"object","additionalProperties":False,"required":["kind","question"],
             "properties":{"kind":{"const":"clarify"},"question":{"type":"string","minLength":1,"maxLength":300}}}
    return {"$defs":defs,"anyOf":[root,clarify] if observations else [clarify]}


def _walk(p, authored):
    old=p["previous"]["steps"]
    indices=[v for v in authored.steps if isinstance(v,int)]
    if len(set(indices))!=len(indices) or any(v>=len(old) for v in indices):
        raise ValueError("A visit must reference one existing prior index or an explicit new stage occurrence.")
    visits=[Step.model_validate(old[v]) if isinstance(v,int) else v for v in authored.steps]
    stages=[v.stage for v in visits]
    r=p["roles"]
    if (stages[0]!=r["entry"] or stages[-1]!=r["success"] or r["guard"] not in stages or r["entry"] in stages[1:]
            or {r["success"],r["failure"]}.intersection(stages[:-1]) or not set(stages)<=set(p["active_targets"])|{r["entry"]}):
        raise ValueError("The representative walk must preserve entry, registered owners, guard and final stop.")
    for v in visits:
        if v.operation and v.operation not in p["owners"].get(v.stage,{}).get("operations",[]):
            raise ValueError("An authored visit uses an unavailable operation.")
    return visits


def _ports(owner,visit,direction):
    phases = [ph for ph in owner.get("phase_contracts",{}).values() if visit.operation and ph["operation"]==visit.operation]
    if phases:
        field="produces" if direction=="output" else "requires"
        return {name for ph in phases for name in ph[field]}
    return evidence_ports(owner,direction)


def _cycle(p,visits,cycle):
    seq=cycle.visits
    if (max(seq)>=len(visits) or seq[0]!=seq[-1] or seq[0] in seq[1:-1] or cycle.consumer not in seq[1:-1]
            or len(set(seq))<3):
        raise ValueError("The continuation must close at its observed visit and identify a distinct downstream consumer.")
    stages=[visits[i].stage for i in seq]
    roles=p["roles"]
    if (roles["guard"] not in stages or {roles["entry"],roles["failure"],roles["success"]}.intersection(stages)
            or roles["guard"] not in stages[seq.index(cycle.consumer)+1:-1]):
        raise ValueError("The continuing decision must return through review after consuming the observation.")
    producer,consumer=visits[seq[0]],visits[cycle.consumer]
    names={cycle.observation,*p["evidence_bindings"].get(cycle.observation,[])}
    if (cycle.observation not in _ports(p["owners"].get(producer.stage,{}),producer,"output")
            or not names.intersection(_ports(p["owners"].get(consumer.stage,{}),consumer,"input"))):
        raise ValueError("The selected result and consumer have no matching registered evidence contract.")
    if (p["previous"].get("design_basis") or {}).get("initial_observations") in ("new","none"):
        for v in visits[:seq[0]]:
            if v.stage==consumer.stage and (not v.operation or v.operation==consumer.operation or
                    names.intersection(_ports(p["owners"][v.stage],v,"input"))):
                raise ValueError("This result-dependent consumer was visited before the first new observation.")
    return stages


def _explicit(src,edit,p):
    prior=p["source_tables"][src]
    retained=[i for i in edit.order if isinstance(i,int)]
    old=[*retained,*edit.drop]
    if sorted(old)!=list(range(len(prior))) or edit.fallback>=len(edit.order):
        raise ValueError("Account for each prior row exactly once and select an actual fallback in the new order.")
    protected=set(p["roles"].values())-{p["roles"]["entry"]}
    for i in edit.drop:
        row=prior[i]
        if row["target"] in protected and (row["when"] or row["target"]==p["roles"]["failure"]):
            raise ValueError("The proposed removal would discard a protected result.")
    rows=[]
    for i,item in enumerate(edit.order):
        r=deepcopy(prior[item]) if isinstance(item,int) else {**item.model_dump(),"reason":edit.reason}
        r["default_route"]=i==edit.fallback
        if r["when"] is None and not r["default_route"]:
            raise ValueError("An unconditional row must be the fallback.")
        when=r["when"]
        if when:
            if when not in p["owners"].get(src,{}).get("predicates",[]):
                raise ValueError("The proposed selector is not registered by this owner.")
            family,_,value=when.partition(":")
            if family in _STAGE_SIGNALS and value!=r["target"]:
                raise ValueError("A stage-valued selector cannot send its result to a different stage.")
        if r["target"] not in p["active_targets"]:
            raise ValueError("The proposed destination is outside this graph.")
        rows.append(r)
    if len({r["when"] for r in rows})!=len(rows):
        raise ValueError("Two rows compete for the same outcome.")
    return rows


def _returns_to_guard(start,tables,r):
    done=set()
    def check(stage,path):
        if stage in (r["guard"],r["failure"]) or stage in done:
            return True
        if stage in path or stage not in tables:
            return False
        if not all(check(row["target"],path|{stage}) for row in tables[stage]):
            return False
        done.add(stage)
        return True
    return check(start,set())


def _phase_checks(p,visits,tables,edits):
    roles=p["roles"]
    protected={roles["guard"],roles["failure"]}
    for src,rows in tables.items():
        owner=p["owners"].get(src,{})
        checks=[r for r in rows if r["when"]]
        choices={b.stage for a,b in pairwise(visits) if a.stage==src}
        multi=(len(owner.get("phase_contracts",{}))>=2 and len(choices)>=2 and
               len({w.partition(":")[0] for w in owner.get("predicates",[])})>=2)
        phase=edits[src].phase if src in edits else None
        if src!=roles["guard"] and not multi and not phase:
            continue
        table=_native_table(src,rows,owner.get("predicates",[]))
        if table.next_stage(src,guardian_decision="",state_metadata={}) not in protected|{roles["success"]}:
            raise ValueError(f"The proposed {src} fallback advances without a decision or phase outcome.")
        if not multi and not phase:
            continue
        if not phase or phase.visit>=len(visits)-1 or visits[phase.visit].stage!=src:
            raise ValueError(f"Identify the exact reviewed occurrence and winning signal for {src}.")
        dst=visits[phase.visit+1].stage
        if not any(r["target"]==dst and r["when"]==phase.when for r in checks):
            raise ValueError("The selected phase signal does not reach the proposed occurrence's destination.")
        outcomes = [(phase.when,dst)]
        family = phase.when.partition(":")[0]
        recheck = f"{family}:{src}"
        if family in _STAGE_SIGNALS and recheck != phase.when and recheck in owner.get("predicates",[]):
            if not any(r["when"]==recheck and r["target"]==src for r in checks):
                raise ValueError("The source can request its own recheck. Explicitly author that pending outcome.")
            outcomes.append((recheck,src))
        for signal,expected in outcomes:
            for row in checks:
                if row["when"].partition(":")[0]==family:
                    continue
                frame=_coexisting(signal,row["when"])
                if frame is None:
                    continue
                winner=table.next_stage(src,state_metadata=frame)
                if ((row["target"] in protected and winner not in protected) or
                        (row["target"] not in protected and winner!=expected)):
                    raise ValueError(f"The authored priority at {src} selects {winner} with {frame}; "
                                     "its current phase outcome or a protective check is masked.")


def feedback_delta(p,raw):
    if p.get("format")!=FORMAT or p.get("operation")!=OPERATION:
        raise ValueError("Unknown feedback scope.")
    if isinstance(raw,dict) and raw.get("kind")=="clarify":
        if set(raw)!={"kind","question"}:
            raise ValueError("A clarification cannot change the proposal.")
        clarified=Revision.model_validate({**raw,"changes":[]})
        if not clarified.question.strip():
            raise ValueError("The clarification requires a scientific question.")
        return {**raw,"changes":[],"goals":[],"cycle":None,"handoffs":[]}
    doc=Feedback.model_validate(raw)
    visits=_walk(p,doc.walk)
    stages=[v.stage for v in visits]
    loop=_cycle(p,visits,doc.cycle)
    needs=defaultdict(set)
    for src,dst in [*pairwise(stages),*pairwise(loop)]:
        needs[src].add(dst)
    tables=dict(p["source_tables"])
    changes,refs={},{}
    follow=doc.walk.follow_walk
    if len(set(follow))!=len(follow) or set(follow).intersection(doc.sources):
        raise ValueError("Each edited source must use one authoring form.")
    for src in follow:
        old=tables.get(src,[])
        if (len(old)!=1 or old[0]["when"] is not None or old[0]["target"]==p["roles"]["failure"]
                or src==p["roles"]["guard"] or len(needs[src])!=1):
            raise ValueError("A linear source requires one explicit walk destination and no competing outcome.")
        dst,=needs[src]
        changes[src]=[deepcopy(old[0]) if old[0]["target"]==dst else
                      {"target":dst,"when":None,"default_route":True,"reason":doc.walk.reason}]
        refs[src]=doc.walk
    phase_handoffs=[]
    for src,edit in doc.sources.items():
        if src not in tables:
            raise ValueError("The operator's revision references an inactive owner.")
        changes[src]=_explicit(src,edit,p)
        refs[src]=edit
    tables.update(changes)
    for src,targets in needs.items():
        if not targets<={r["target"] for r in tables.get(src,[])}:
            raise ValueError(f"The source table at {src} does not connect the representative or continuing walk.")
    for src in changes:
        if (any(r["target"]==p["roles"]["guard"] and not r["when"] for r in p["source_tables"][src])
                and not _returns_to_guard(src,tables,p["roles"])):
            raise ValueError("A replaced review handoff can now escape the required guard.")
    _phase_checks(p,visits,tables,doc.sources)
    for src,edit in doc.sources.items():
        if edit.phase:
            i=edit.phase.visit
            phase_handoffs.append({"source":src,"target":stages[i+1],"source_visit":i,"target_visit":i+1,
                                   "when":edit.phase.when,"evidence":edit.evidence,"reason":edit.reason})
    # Existing edit admission owns operand validation and resolves only genuine operator evidence.
    walk={"steps":raw["walk"]["steps"],"reason":doc.walk.reason,"evidence":doc.walk.evidence}
    blocks={src:{"routes":rows,"reason":refs[src].reason,"evidence":refs[src].evidence} for src,rows in changes.items()}
    result=normalize_indexed_repair({"kind":"revise","groups":[],"itinerary":walk,"outbound":blocks},original_packet=p)
    evidence=doc.cycle.evidence
    if (not doc.cycle.reason.strip() or len(set(evidence))!=len(evidence)
            or max(evidence)>=len(p["operator_evidence"])):
        raise ValueError("The continuation requires genuine attribution to the operator.")
    return {**result,"cycle":{**doc.cycle.model_dump(),"stages":loop},"handoffs":phase_handoffs}
