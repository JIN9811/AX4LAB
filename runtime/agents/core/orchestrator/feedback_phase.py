"""Qualify phase choices from the selected owner's registered positive and pending outcomes."""
from copy import deepcopy

from agents.core.orchestrator.feedback_resolution import Resolution, _phase_options
from orchestrator.approval_binding import fingerprint


def _schema(props):
    return {"type":"object", "additionalProperties":False, "properties":props, "required":list(props)}


def family_schema(packet, schema):
    for branch in schema["anyOf"]:
        if branch["properties"]["kind"].get("const") != "revise":
            continue
        owners = branch["properties"]["phase_decisions"]["properties"]
        for owner, field in list(owners.items()):
            variants = []
            for phase, waiting in sorted(_phase_options(owner,packet["phase_choices"][owner]).items()):
                props = deepcopy(field["properties"])
                props.update(priority={"const":phase.partition(":")[0]}, phase={"const":phase},
                             waiting={"type":"string","enum":sorted(waiting)})
                variants.append(_schema(props))
            owners[owner] = {"anyOf":variants}
    return schema


def invalid_waits(packet, raw):
    decision = Resolution.model_validate(raw)
    scope = packet["phase_choices"]
    indices = {row["id"] for row in packet["operator_evidence"]}
    if set(scope) != set(decision.phase_decisions) or not set(decision.evidence) <= indices:
        raise ValueError("The completed feedback proposal has unresolved changes outside the waiting signal.")
    deficits = {}
    for owner, choice in decision.phase_decisions.items():
        ctx = scope[owner]
        allowed = _phase_options(owner,ctx).get(choice.phase,[])
        if (not allowed or choice.priority != choice.phase.partition(":")[0]
                or choice.on_missing not in ctx["stop_targets"]
                or len(choice.protect) != len(set(choice.protect)) or set(choice.protect) != set(ctx["protective"])
                or not set(choice.evidence) <= indices):
            raise ValueError("More than the waiting association is unresolved; retain the original review.")
        if choice.waiting not in allowed:
            if choice.waiting not in ctx["published"]:
                raise ValueError("An unknown owner signal requires an explicit scoped review.")
            deficits[owner] = {"priority": choice.priority, "phase": choice.phase, "waiting": choice.waiting,
                               "allowed_waiting": sorted(allowed)}
    if not deficits:
        raise ValueError("No isolated waiting-signal family error was found.")
    return deficits


def repair_view(view, packet):
    saved = packet["phase_repair"]
    return {"operation":"repair_feedback_phase", "format":view["format"], "view":"phase_family_repair.v1",
            "request":view["request"], "operator_evidence":view["operator_evidence"],
            "retained_context":view["retained_context"], "validation_packet_digest":fingerprint(packet),
            "prior":{k:saved[k] for k in ("packet_digest","provider_text_sha256","provider_json_digest","delivery")},
            "previous_decision":deepcopy(saved["proposal"]), "invalid_choices":deepcopy(saved["invalid_choices"]),
            "hold_sources":view["hold_sources"], "decision_scope":list(view["decision_scope"]),
            "instruction":"Your completed review selected a legitimate positive phase, but paired it with an incompatible "
                "waiting outcome. For each indicated owner choose a waiting outcome published for that exact positive "
                "selection. Preserve the existing priority, positive, boundary, controls and evidence. Return kind=revise, "
                "phase_decisions (exactly those owners, each with priority, phase, waiting) and a brief reason. "
                "If the associations cannot express the operator's intent, return kind=hold, decision, problem, "
                "source_refs, reason. No new experiment, acquisition, approval or execution."}


def repair_schema(packet, ordinary):
    owners = {owner:_schema({"priority":{"const":row["priority"]},"phase":{"const":row["phase"]},
                             "waiting":{"type":"string","enum":row["allowed_waiting"]}})
              for owner,row in packet["phase_repair"]["invalid_choices"].items()}
    return {"anyOf":[_schema({"kind":{"const":"revise"},"phase_decisions":_schema(owners),
                              "reason":{"type":"string","minLength":1,"maxLength":220}}),ordinary["anyOf"][-1]]}


def apply_repair(packet, raw):
    saved = packet["phase_repair"]
    prior = saved["proposal"]
    required = invalid_waits(packet,prior)
    if required != saved["invalid_choices"] or fingerprint(prior) != saved["provider_json_digest"]:
        raise ValueError("The recorded authored proposal no longer matches its scoped phase defect.")
    if (not isinstance(raw,dict) or set(raw) != {"kind","phase_decisions","reason"} or raw["kind"] != "revise"
            or not isinstance(raw["phase_decisions"],dict) or set(raw["phase_decisions"]) != set(required)
            or not isinstance(raw["reason"],str) or not 1 <= len(raw["reason"].strip()) <= 220):
        raise ValueError("The model must explicitly resolve exactly the recorded owner selections.")
    effective = deepcopy(prior)
    for owner, spec in required.items():
        choice = raw["phase_decisions"][owner]
        if (not isinstance(choice,dict) or set(choice) != {"priority","phase","waiting"}
                or any(choice[key] != spec[key] for key in ("priority","phase"))
                or choice["waiting"] not in spec["allowed_waiting"]):
            raise ValueError("The requested phase and wait must belong to the original owner's same phase selection.")
        effective["phase_decisions"][owner]["waiting"] = choice["waiting"]
    return effective
