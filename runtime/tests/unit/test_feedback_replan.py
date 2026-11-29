from copy import deepcopy

import pytest

from agents.core.orchestrator.feedback_replan import feedback_delta, feedback_packet, feedback_schema
from orchestrator.approval_binding import fingerprint


def source():
    roles={"entry":"start","guard":"review","success":"finish","failure":"quarantine"}
    owners={k:{"predicates":[],"operations":[],"evidence_inputs":[],"evidence_outputs":[]} for k in
            ["rank","design","spectrum","score","log","review"]}
    owners["rank"]["evidence_inputs"]=["spectral_value"]
    owners["score"]["evidence_outputs"]=["spectral_score.v1"]
    owners["review"]["predicates"]=["decision:repeat","decision:finish","decision:hold"]
    steps=["start","rank","review","design","spectrum","score","log","review","finish"]
    rows=[("start","rank",None,True),("rank","review",None,True),("review","design","decision:repeat",True),
          ("review","finish","decision:finish",False),("review","quarantine","decision:hold",False),
          ("design","spectrum",None,True),("spectrum","score",None,True),("score","log",None,True),("log","review",None,True)]
    actions=[{"op":"add_node","stage":k,"purpose":"Process calibrated spectra"} for k in owners if k!="review"]
    actions.extend({"op":"connect","source":src,"target":dst,"when":cond,"default_route":default,"reason":"Reviewed outcome"}
                   for src,dst,cond,default in rows)
    previous={"kind":"plan","steps":[{"stage":s,"purpose":"Review "+s} for s in steps],"graph_edit":{"actions":actions},
              "design_basis":{"sampling_mode":"adaptive","initial_observations":"new","handoffs":[]}}
    request="Use initial spectra. Rank after an observed score. Hold on unknown decisions."
    return {"operation":"revise_experiment_graph","base":{"effective_digest":fingerprint(previous),
            "parent_digest":"1"*64,"inputs_digest":"2"*64,"request_digest":fingerprint(request)},
            "roles":roles,"owners":owners,"previous":previous,"request":request,
            "evidence_bindings":{"spectral_score.v1":["spectral_value"]},"findings":[],
            "answer_to":{"kind":"proposal","text":"Revise the spectrum campaign."}}


def answer():
    return {"kind":"revise","walk":{"steps":[0,3,4,5,6,1,2,8],"follow_walk":["start","log"],
                                   "evidence":[0,1],"reason":"Collect seed spectra first"},
            "cycle":{"visits":[3,4,5,6,1,2,3],"observation":"spectral_score.v1","consumer":5,
                     "evidence":[1],"reason":"Rank the measured score"},
            "sources":{"review":{"order":[2,0,1],"drop":[],"fallback":0,"evidence":[2],"reason":"Hold unknown outcomes"}}}


def test_seed_walk_and_evidence_bound_continuation_use_only_authored_edges():
    original=source()
    original_copy=deepcopy(original)
    p=feedback_packet(original)
    assert p["format"]=="feedback_cycle.v1" and p["operation"]=="replan_experiment_feedback"
    assert "reference_graph" not in p and original==original_copy
    assert len(feedback_schema(p)["anyOf"])==2
    raw=answer()
    snapshot=deepcopy(raw)
    d=feedback_delta(p,raw)
    assert raw==snapshot
    assert d["changes"][0]=={"op":"itinerary","steps":raw["walk"]["steps"]}
    tables={v["source"]:v["routes"] for v in d["changes"] if v["op"]=="outbound"}
    assert set(tables)=={"start","log","review"}
    assert tables["start"][0]["target"]=="design" and tables["log"][0]["target"]=="rank"
    assert [(r["target"],r["default_route"]) for r in tables["review"]]==[("quarantine",True),("design",False),("finish",False)]
    assert d["cycle"]["stages"]==["score","log","rank","review","design","spectrum","score"]
    assert d["cycle"]["consumer"]==5 and {i for g in d["goals"] for i in g["changes"]}==set(range(len(d["changes"])))
    assert not feedback_delta(p,{"kind":"clarify","question":"Which calibrated endpoint?"})["changes"]


@pytest.mark.parametrize("variant",["old_order","absent_source","skip_guard","open_cycle","wrong_output","foreign_consumer",
    "implicit_drop","protected_drop","unknown_default","unknown_stage","mutated_prior","bad_evidence"])
def test_unbound_walk_or_unsubstantiated_result_never_admitted(variant):
    s=source()
    d=answer()
    if variant=="old_order": d["walk"]["steps"]=[0,1,2,3,4,5,6,7,8]
    if variant=="absent_source": d["walk"]["follow_walk"].remove("log")
    if variant=="skip_guard": d["cycle"]["visits"].remove(6)
    if variant=="open_cycle": d["cycle"]["visits"].pop()
    if variant=="wrong_output": d["cycle"]["observation"]="unmeasured"
    if variant=="foreign_consumer": d["cycle"]["consumer"]=4
    if variant=="implicit_drop": d["sources"]["review"]["order"]=[2,0]
    if variant=="protected_drop": d["sources"]["review"].update(order=[0,1],drop=[2])
    if variant=="unknown_default": d["sources"]["review"]["fallback"]=1
    if variant=="unknown_stage": d["walk"]["steps"][2]={"stage":"other","purpose":"Bypass"}
    if variant=="mutated_prior": s["previous"]["steps"][0]["purpose"]="foreign"
    if variant=="bad_evidence": d["cycle"]["evidence"]=[12]
    with pytest.raises(ValueError):
        feedback_delta(feedback_packet(s),d)


def phased_source():
    s=source()
    owner=s["owners"]["spectrum"]
    owner.update(operations=["scan","blank"],predicates=["focus:usable","focus:unsafe","next_stage:log","next_stage:spectrum"],
                 phase_contracts={"scan":{"operation":"scan","requires":["sample"],"produces":["image"]},
                                  "blank":{"operation":"blank","requires":["empty"],"produces":["background"]}})
    actions=s["previous"]["graph_edit"]["actions"]
    next(r for r in actions if r.get("source")=="spectrum")["when"]="focus:usable"
    actions.append({"op":"connect","source":"spectrum","target":"quarantine","when":"focus:unsafe",
                    "default_route":False,"reason":"Stop on invalid detector state"})
    s["base"]["effective_digest"]=fingerprint(s["previous"])
    d=answer()
    d["walk"].update(steps=[0,3,4,5,{"stage":"spectrum","operation":"blank","purpose":"Verify new background"},6,1,2,8],
                     follow_walk=["start","score","log"])
    d["cycle"].update(visits=[3,4,5,6,7,1,2,3],consumer=6)
    d["sources"]["spectrum"]={"phase":{"visit":4,"when":"next_stage:log"},
        "order":[1,{"target":"spectrum","when":"next_stage:spectrum"},{"target":"log","when":"next_stage:log"},0],
        "fallback":0,"drop":[],"evidence":[2],"reason":"Use current blank or wait"}
    return feedback_packet(s),d


def test_published_recheck_and_fresh_phase_win_over_stale_positive_without_overriding_protection():
    p,d=phased_source()
    out=feedback_delta(p,d)
    assert out["handoffs"][0]["when"]=="next_stage:log"
    for order in ([1,{"target":"log","when":"next_stage:log"},0],
                  [1,{"target":"log","when":"next_stage:log"},0,{"target":"spectrum","when":"next_stage:spectrum"}],
                  [{"target":"spectrum","when":"next_stage:spectrum"},1,{"target":"log","when":"next_stage:log"},0]):
        bad=deepcopy(d)
        bad["sources"]["spectrum"].update(order=order,fallback=order.index(1))
        with pytest.raises(ValueError):
            feedback_delta(p,bad)
