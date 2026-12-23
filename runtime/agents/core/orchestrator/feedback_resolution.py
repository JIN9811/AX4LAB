"""Resolve a held agent-authored feedback plan using a separately cited operator turn."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import re
from typing import Literal

from pydantic import Field

from agents.core.orchestrator import feedback_replan, feedback_segments
from agents.core.orchestrator.feedback_segments import Segments, UNCONDITIONAL
from agents.core.orchestrator.handoff_edits import _STAGE_SIGNALS
from agents.core.orchestrator.indexed_repair import Cited, operator_spans
from agents.core.orchestrator.operator_revision import read_operator_document
from orchestrator.approval_binding import fingerprint


OPERATION = "resolve_feedback_decisions"
FORMAT = "feedback_resolution.v1"


class PhaseDecision(Cited):
    priority: str
    protect: list[str] = Field(max_length=32)
    phase: str
    waiting: str
    on_missing: str


class Resolution(Cited):
    kind: Literal["revise"]
    boundary: Literal["shared_review_once", "separate"]
    phase_decisions: dict[str,PhaseDecision] = Field(max_length=24)


def _stage(visit):
    return visit if isinstance(visit,str) else visit["stage"]


def _held_rows(packet, candidate, source):
    original = packet["source_tables"][source]
    previous = {r["when"] or UNCONDITIONAL:r["target"] for r in original}
    if len(previous) != len(original):
        raise ValueError("Ambiguous source outcome in the retained plan.")
    decision = candidate["sources"].get(source,{})
    dropped = decision.get("drop",[])
    if (len(set(dropped)) != len(dropped) or not set(dropped) <= previous.keys()
            or any(previous[k] in packet["roles"].values() for k in dropped)):
        raise ValueError("The retained plan has unresolved or protected removals.")
    rows = {}
    choices = packet["owners"].get(source,{}).get("predicates",[])
    for row in decision.get("order",[]):
        if isinstance(row,dict):
            key, target = row["when"] or UNCONDITIONAL, row["target"]
        else:
            key = row
            target = previous.get(key)
            field,_,outcome = key.partition(":")
            if target is None and field in _STAGE_SIGNALS and key in choices:
                target = outcome
        if (not target or target not in packet["active_targets"] or key in rows or key in dropped
                or (key != UNCONDITIONAL and key not in choices)):
            raise ValueError("The held owner table has an unsupported, conflicting or duplicate row.")
        if key.partition(":")[0] in _STAGE_SIGNALS and key.partition(":")[2] != target:
            raise ValueError("The retained phase contradicts its owner-published destination.")
        if key in previous and previous[key] in packet["roles"].values() and previous[key] != target:
            raise ValueError("The retained revision cannot redirect a protective row.")
        rows[key] = target
    for key,target in previous.items():
        if key not in dropped:
            rows.setdefault(key,target)
    return rows


def _choice_context(packet, doc):
    roles = packet["roles"]
    trial,after = doc["trial"],doc["after_result"]
    stages = [_stage(v) for v in [*doc["seed"],*trial,*after]]
    counts = Counter(stages)
    result = {}
    for source,owner in packet["owners"].items():
        published = owner.get("predicates",[])
        families = sorted({k.partition(":")[0] for k in published if ":" in k})
        if source == roles["guard"] or counts[source] < 2 or len(families)<2 or len(owner.get("phase_contracts",{}))<2:
            continue
        successors = {dst for src,dst in zip(stages,stages[1:]) if src == source}
        if len(successors)<2:
            continue
        rows = _held_rows(packet,doc,source)
        choices = dict(rows)
        for predicate in published:
            field,_,value = predicate.partition(":")
            if field in _STAGE_SIGNALS and value in packet["active_targets"]:
                choices.setdefault(predicate,value)
        protected = {roles["guard"],roles["failure"]}
        bound = doc["sources"].get(source,{}).get("phase")
        # The model's final acquisition handoff identifies a specific destination even when its claimed
        # priority was invalid. An internal repeated owner needs its own authored phase binding.
        expected = choices.get(bound) if bound else None
        if expected is None and _stage(trial[-1]) == source:
            expected = _stage(after[0])
        if expected not in successors:
            raise ValueError("The held plan does not identify a phase-specific destination for this repeated owner.")
        result[source] = {"families":families,"published":choices,"retained":rows,
                          "protective":[k for k,target in rows.items() if k!=UNCONDITIONAL and target in protected],
                          "phase_target":expected,"stop_targets":sorted(protected)}
    return result


def resolution_packet(fresh_feedback_packet, *, previous_request, previous_packet, previous_response, previous_delivery):
    fresh,previous = fresh_feedback_packet,previous_packet
    if (fresh.get("operation")!=feedback_replan.OPERATION or fresh.get("format")!=feedback_replan.FORMAT
            or previous.get("operation")!=feedback_segments.OPERATION or previous.get("format")!=feedback_segments.FORMAT
            or fresh["request"] == previous_request or previous_request!=previous["request"]
            or fresh["base"]["request_digest"]!=fingerprint(fresh["request"])
            or previous["base"]["request_digest"]!=fingerprint(previous_request)
            or fresh.get("operator_evidence")!=operator_spans(fresh["request"])
            or any(fresh["base"].get(k)!=previous["base"].get(k) for k in ("parent_digest","effective_digest"))
            or any(fresh[k]!=previous[k] for k in ("previous","source_tables","roles","owners","active_targets","evidence_bindings"))
            or not previous_delivery.get("response_id") or len(previous_response.encode("utf-8"))>65536):
        raise ValueError("Resolution requires a new operator turn against the identical review, equipment scope and recorded proposal.")
    document = read_operator_document(previous_response)
    Segments.model_validate(document)
    try:
        feedback_segments.segment_delta(previous,document)
    except ValueError as exc:
        held_reason = str(exc)[:320]
    else:
        raise ValueError("The retained feedback proposal is already admitted.")
    source = previous["rejected"]
    retained = {"request":previous_request,"packet_digest":fingerprint(previous),
                "provider_text_sha256":sha256(previous_response.encode("utf-8")).hexdigest(),
                "provider_json_digest":fingerprint(document),"delivery_digest":fingerprint(previous_delivery),
                "delivery":{k:previous_delivery[k] for k in ("model","provider","response_id") if k in previous_delivery},
                "previous_rejection":{k:deepcopy(source[k]) for k in
                                      ("packet_digest","provider_text_sha256","provider_json_digest","delivery")},
                "document":document,"held_reason":held_reason}
    return {**{k:deepcopy(fresh[k]) for k in ("base","request","answer_to","operator_evidence","previous","source_tables",
                                             "roles","owners","active_targets","evidence_bindings")},
            "operation":OPERATION,"format":FORMAT,"retained":retained,
            "phase_choices":_choice_context(previous,document),
            "required_sources":list(previous["required_sources"]),
            "seed_phase_operations":deepcopy(previous["seed_phase_operations"]),
            "instruction":"Answer the new operator message by resolving only the held scientific plan's named decisions. "
                "Keep its seed, trial, observation, consumer and result review. Select shared_review_once only when the "
                "last result review is identical to the first trial review and the same decision authorizes the next "
                "trial. The initial review still occurs. For each repeated owner select which registered field takes "
                "priority when fields coexist, which protective outcomes precede it, its current positive phase signal, "
                "its pending or recheck signal, and the protected destination when no outcome exists. Older ordinary "
                "rows retain their order. Cite only the NEW operator_evidence. Clarify incompatible or unknown choices. "
                "This is a review proposal only."}


def _phase_options(stage,ctx):
    options = {}
    for signal, target in ctx["published"].items():
        field,separator,_ = signal.partition(":")
        if not separator or target!=ctx["phase_target"]:
            continue
        recheck = f"{field}:{stage}"
        waiting = ([recheck] if field in _STAGE_SIGNALS and ctx["published"].get(recheck)==stage else
                   [k for k,v in ctx["published"].items() if k.partition(":")[0]==field
                    and k!=signal and v in {stage,*ctx["stop_targets"]}])
        if waiting:
            options[signal] = waiting
    return options


def resolution_schema(packet):
    schema = Resolution.model_json_schema()
    defs = schema.pop("$defs")
    evidence = {"type":"integer","enum":[s["id"] for s in packet["operator_evidence"]]}
    schema["properties"]["evidence"]["items"] = evidence
    choices = {}
    revisable = True
    for stage, context in packet["phase_choices"].items():
        form = deepcopy(defs["PhaseDecision"])
        props = form["properties"]
        options = _phase_options(stage,context)
        if not options:
            revisable = False
            break
        families = sorted({k.partition(":")[0] for k in options})
        for name,keys in (("priority",families),("phase",options),
                          ("waiting",sorted({k for group in options.values() for k in group})),
                          ("on_missing",context["stop_targets"])):
            props[name] = {"type":"string","enum":list(keys)}
        props["phase"]["description"] = "Published positive outcome reaching the retained visit destination."
        props["waiting"]["description"] = "Pending outcome from the same field, using its registered recheck when available."
        props["protect"].update(minItems=len(context["protective"]),maxItems=len(context["protective"]))
        if context["protective"]:
            props["protect"]["items"] = {"type":"string","enum":context["protective"]}
        else:
            props["protect"]["maxItems"] = 0
        props["evidence"]["items"] = evidence
        choices[stage] = form
    schema["properties"]["phase_decisions"] = {"type":"object","additionalProperties":False,
                                              "properties":choices,"required":list(choices)}
    clarify = {"type":"object","additionalProperties":False,"required":["kind","question"],
               "properties":{"kind":{"const":"clarify"},"question":{"type":"string","minLength":1,"maxLength":300}}}
    return {"anyOf":[schema,clarify] if revisable else [clarify]}


def _table(source, choice, context, old):
    rows = dict(context["retained"])
    published = context["published"]
    protected = context["stop_targets"]
    if (choice.priority not in context["families"] or choice.priority != choice.phase.partition(":")[0]
            or choice.priority != choice.waiting.partition(":")[0]
            or choice.waiting not in _phase_options(source,context).get(choice.phase,[])
            or choice.on_missing not in protected or len(choice.protect) != len(set(choice.protect))
            or set(choice.protect) != set(context["protective"])):
        raise ValueError("The cited priority, observed phase, waiting outcome, fallback and protection must match owner contracts.")
    for key in (choice.waiting,choice.phase):
        rows.setdefault(key,published[key])
    ordered = list(dict.fromkeys([*choice.protect,choice.waiting,choice.phase,
                                  *(k for k in rows if k.partition(":")[0]==choice.priority),*rows]))
    matching = [k for k in ordered if rows[k]==choice.on_missing]
    if UNCONDITIONAL in rows or len(matching)!=1:
        rows[UNCONDITIONAL] = choice.on_missing
        if UNCONDITIONAL not in ordered:
            ordered.append(UNCONDITIONAL)
        fallback = UNCONDITIONAL
    else:
        fallback = matching[0]
    return {"order":[{"when":None if k==UNCONDITIONAL else k,"target":rows[k]} for k in ordered],
            "fallback":fallback,"phase":choice.phase,"drop":deepcopy(old.get("drop",[])),
            "evidence":choice.evidence,"reason":choice.reason}


def resolution_delta(packet, raw):
    if packet.get("format")!=FORMAT or packet.get("operation")!=OPERATION:
        raise ValueError("Unknown feedback decision scope.")
    segment = {**packet,"format":feedback_segments.FORMAT,"operation":feedback_segments.OPERATION}
    if isinstance(raw,dict) and raw.get("kind")=="clarify":
        return feedback_segments.segment_delta(segment,raw)
    decisions = Resolution.model_validate(raw)
    retained = packet["retained"]
    if fingerprint(retained["document"])!=retained["provider_json_digest"]:
        raise ValueError("The prior model-authored plan has changed.")
    document = deepcopy(retained["document"])
    contexts = _choice_context(segment,document)
    if contexts!=packet["phase_choices"] or set(contexts)!=decisions.phase_decisions.keys():
        raise ValueError("Resolve each currently bound repeated owner exactly once.")
    document.update(evidence=decisions.evidence,reason=decisions.reason)
    for source,table in document["sources"].items():
        # The prior plan stays bound to its original turn. Reuse in this turn needs new citations.
        table.update(evidence=decisions.evidence,reason=decisions.reason)
    for source,choice in decisions.phase_decisions.items():
        document["sources"][source] = _table(source,choice,contexts[source],document["sources"].get(source,{}))
    return feedback_segments.segment_delta(segment,document,shared_review=decisions.boundary=="shared_review_once")


_QUESTION = r"^[^\r\n?？]{1,119}[?？]$"


def _boundary_facts(packet, plan):
    authored = Segments.model_validate(plan)
    roles = packet["roles"]
    named = [roles["entry"], *authored.seed, *authored.trial, *authored.after_result, roles["success"]]
    refs = feedback_segments._visit_references(packet, named)

    def from_plan(index):
        ref = refs[index]
        return packet["previous"]["steps"][ref] if isinstance(ref, int) else ref

    left = from_plan(len(named)-2)
    right = from_plan(1+len(authored.seed))
    facts = {f"same_{field}": left.get(field)==right.get(field) for field in ("stage","operation","purpose")}
    return {"after_result_end":deepcopy(left), "trial_start":deepcopy(right), **facts,
            "same_review":all(facts.values()) and left["stage"]==roles["guard"]}


def clarification_view(packet, *, question):
    """Send only the held proposal and current choices; authorization and validation retain the complete packet."""
    if (packet.get("format")!=FORMAT or packet.get("operation")!=OPERATION or not isinstance(question,str)
            or not question.strip() or len(question)>300):
        raise ValueError("A clarification answer requires the exact held feedback scope and earlier question.")
    retained = packet["retained"]
    plan = retained["document"]
    if (fingerprint(plan)!=retained["provider_json_digest"] or packet["base"]["request_digest"]!=fingerprint(packet["request"])
            or operator_spans(packet["request"])!=packet["operator_evidence"]):
        raise ValueError("The selected plan or its current operator evidence changed.")
    contexts = _choice_context(packet,plan)
    if contexts != packet["phase_choices"]:
        raise ValueError("The owner's registered choices changed after the clarification.")
    decisions = {}
    for stage, ctx in contexts.items():
        phases = []
        # These are alternative choices, so their order must survive canonical JSON persistence.
        for positive, waiting in sorted(_phase_options(stage,ctx).items()):
            phases.append({"field":positive.partition(":")[0], "positive":positive,
                           "positive_target":ctx["published"][positive],
                           "waiting":[{"when":k,"target":ctx["published"][k]} for k in sorted(waiting)]})
        named = plan["sources"].get(stage,{})
        selected = []
        for row in named.get("order",[]):
            key = row if isinstance(row,str) else row["when"] or UNCONDITIONAL
            selected.append({"when":key,"target":ctx["retained"][key]})
        owner = packet["owners"][stage]
        decisions[stage] = {
            "phase_options":phases, "previously_selected_outcomes":selected,
            "previous_rationale":named.get("reason"),
            "protect":[{"when":s,"target":ctx["retained"][s]} for s in sorted(ctx["protective"])],
            "on_missing":[{"target":s,"role":role} for role,s in sorted(packet["roles"].items()) if s in ctx["stop_targets"]],
            "registered_phases":[{k:deepcopy(ph[k]) for k in ("operation","purpose","requires","produces") if k in ph}
                                 for _,ph in sorted(owner.get("phase_contracts",{}).items())],
        }
    view = {"operation":OPERATION,"format":FORMAT,"view":"clarification_answer.v1",
            "validation_packet_digest":fingerprint(packet),"request":packet["request"],
            "operator_evidence":deepcopy(packet["operator_evidence"]),"question":question,
            "retained_plan":{k:deepcopy(plan[k]) for k in ("seed","trial","after_result","observation","consumer")},
            "review_boundary":_boundary_facts(packet,plan),"decisions":decisions,
            "instruction":"The operator has now answered your earlier question. The retained_plan lists the actual "
                "visits in order; check it if the earlier question assumed another order. Preserve these segments. "
                "Choose shared_review_once or separate for the boundary. Sharing keeps the first trial review and "
                "uses one identical decision when continuing. At each owner choose the registered field that wins "
                "when signals coexist, protective outcomes, current positive signal, same-field waiting signal, and "
                "destination without a signal. Previously selected outcomes show earlier choices, not instructions. "
                "Reply with kind=revise, boundary, phase_decisions (one entry per owner: priority, protect, phase, "
                "waiting, on_missing, evidence, reason), evidence and reason. Cite IDs only from operator_evidence; "
                "bracketed numbers inside retained purposes belong to the earlier turn. Use the operator's language. "
                "If a decision remains genuinely unspecified, ask one short, complete question ending in ? about that "
                "choice, with kind=clarify and question. No recap or dispatch."}
    if "retained_context" in packet:
        from agents.core.orchestrator.review_method import decision_keys
        view.update(view="clarification_answer.v2", retained_context=deepcopy(packet["retained_context"]),
                    decision_scope=decision_keys(packet))
        view["instruction"] += (
            " retained_context.protocol is this exact reviewed revision's measurement contract, not a measurement result. "
            "The study reference describes the historical specimen domain and its omissions; it supplies no new trial observations. "
            "The prior operator_answers are decisions for this same scope. Apply them together with the current message; "
            "a request to preserve an existing method or simply update the review changes no endpoint. "
            "Resolve only decision_scope using the owner choices. When the messages settle those choices, return revise. "
            "Never ask for settled metrics, data to display, or permission to update this review. "
            "Only if a listed decision has a material unanswered conflict, return kind=clarify, "
            "the exact decision key in decision, and one specific question.")
    if "completion" in packet:
        from agents.core.orchestrator.decision_completion import completion_view
        view = completion_view(view,packet)
        if "phase_repair" in packet:
            from agents.core.orchestrator.feedback_phase import repair_view
            return repair_view(view,packet)
        if packet.get("phase_family_version") == 1:
            view["instruction"] += " Select the positive signal and waiting outcome belonging to the same published field."
        return view
    return view


def clarification_schema(packet):
    schema = resolution_schema(packet)
    if "completion" in packet:
        from agents.core.orchestrator.decision_completion import completion_schema
        schema = completion_schema(packet,schema)
        from agents.core.orchestrator.feedback_phase import family_schema, repair_schema
        if "phase_repair" in packet:
            return repair_schema(packet,schema)
        return family_schema(packet,schema) if packet.get("phase_family_version") == 1 else schema
    question = schema["anyOf"][-1]["properties"]["question"]
    question.update(minLength=2,maxLength=120,pattern=_QUESTION)
    if "retained_context" in packet:
        from agents.core.orchestrator.review_method import decision_keys
        branch = schema["anyOf"][-1]
        branch["required"].append("decision")
        branch["properties"]["decision"] = {"type":"string","enum":decision_keys(packet)}
    return schema


def validate_clarification_reply(document, *, packet=None):
    """Require a complete new question; historical provider questions remain verbatim."""
    if packet is not None and "completion" in packet:
        from agents.core.orchestrator.decision_completion import completion_reply
        result = completion_reply(packet,document)
        if "phase_repair" in packet:
            from agents.core.orchestrator.feedback_phase import apply_repair
            return apply_repair(packet,result)
        return result
    if not isinstance(document,dict) or document.get("kind") not in ("revise","clarify"):
        raise ValueError("An answer must revise the review or ask a question.")
    if document["kind"]=="clarify":
        question = document.get("question")
        if packet is not None and "retained_context" in packet:
            from agents.core.orchestrator.review_method import decision_keys
            if set(document) != {"kind","question","decision"} or document.get("decision") not in decision_keys(packet):
                raise ValueError("A clarification must name a current unresolved feedback decision.")
            document = {"kind":"clarify", "question":question}
        if (set(document)!={"kind","question"} or not isinstance(question,str) or
                re.fullmatch(_QUESTION,question) is None or not question[:-1].strip()):
            raise ValueError("Ask one complete clarification question in at most 120 characters.")
    return document
