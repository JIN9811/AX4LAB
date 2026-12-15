"""An independently authored campaign can reuse a method and still fail its branch review."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from app import gyroid_study, route_authoring
from tests.unit.test_inverse_live import CONFIRM, REQUESTS, live_route, pending, reopen
from tests.unit.test_gyroid_study_review import METRIC, ROOT, STUDY_ID, ordinary, protocol, stages

FIXTURE = Path(__file__).parent / "fixtures" / "study_method_review_r3.json"


def authored():
    # Effective provider-authored graph from the sealed R3 review; no delivery or user identity is replayed.
    return json.loads(FIXTURE.read_bytes())


def setup_scope():
    plan = authored()
    owners = {
        "design": {"operations":["design_candidate"], "evidence_outputs":["experiment_spec"]},
        "specimen": {"operations":["specimen_fabrication"], "evidence_inputs":["experiment_spec"],
                     "evidence_outputs":["specimen_result"]},
        "equipment": {"operations":["utm_compression_cycle"], "evidence_outputs":["utm_csv_path"]},
        "analysis": {"operations":["utm_measurement_analysis"], "evidence_inputs":["experiment_spec","utm_csv_path"]},
    }
    return plan, owners


def review(plan, owners, setup=None, context=None):
    ref = gyroid_study.references(ROOT)[STUDY_ID]
    order = [{"stage":s["stage"], "owner":s["stage"]+"_agent"} for s in plan["steps"]]
    return route_authoring.review_protocol(
        route_authoring.ExperimentProtocol.model_validate(plan["protocol"]), order, context or ordinary(),
        study_reference=ref, authored=True,
        study_scope={"capabilities":owners,"handoffs":plan["design_basis"]["handoffs"],"setup":setup or {}})


def test_same_endpoint_distinguishes_named_replay_from_new_plan_with_bootstrap():
    plan, owners = setup_scope()
    reviewed, holds = review(plan, owners)
    ep, = reviewed["endpoints"]
    assert ep["binding"] == "registered_study_measurement" and ep["requires"] == ["slicer_plate_mass","compression_curve"]
    assert ep["parameters"]["compression_window_mm"] == [0,15] and ep["parameters"]["strain_interval"] == [0,0.5]
    assert ep["parameters"]["mass_source"] == "slicer" and ep["evidence_status"] == "planned"
    assert ep["reference_material"] == "not_reported" and not any("ordered" in h for h in holds)
    named = stages()
    named.insert(0,{"stage":"bo","owner":"bo_agent"})
    with pytest.raises(ValueError, match="ordered"):
        route_authoring.review_protocol(protocol(),named,ordinary(),study_reference=gyroid_study.references(ROOT)[STUDY_ID])


@pytest.mark.parametrize("field,value", [
    ("mass_source","cas"), ("mass_source","modeled"), ("mass_unit","kg"), ("strain_interval",[0.1,0.5]),
    ("compression_window_mm",[0,10]), ("gauge_length_mm",40), ("normalization","discharged_energy / CAS mass"),
])
def test_known_source_or_window_conflict_rejects_method(field,value):
    plan, owners = setup_scope()
    with pytest.raises(ValueError):
        review(plan, owners, {field:value})


@pytest.mark.parametrize("change",["source","producer","handoff","order","unit","method","objective_mass","reference_digest"])
def test_unproven_owner_port_and_wrong_active_protocol_reject(change):
    plan,owners=setup_scope()
    context=ordinary()
    if change=="source":
        owners["specimen"]["evidence_outputs"]=[]
    elif change=="producer":
        owners["equipment"]["operations"]=["bounded_equipment_workflow"]
    elif change=="handoff":
        plan["design_basis"]["handoffs"]=[h for h in plan["design_basis"]["handoffs"] if h["artifact"]!="utm_csv_path"]
    elif change=="order":
        steps=plan["steps"]
        eq=next(i for i,s in enumerate(steps) if s["stage"]=="equipment")
        an=next(i for i,s in enumerate(steps) if s["stage"]=="analysis")
        steps[eq],steps[an]=steps[an],steps[eq]
    elif change=="unit":
        plan["protocol"]["endpoints"][0]["unit"]="J/kg"
    elif change=="method":
        plan["protocol"]["endpoints"][0]["method"]="loading_work_per_source_mass.v1"
    elif change=="objective_mass":
        context["objective"]={"metrics":[{"metric":METRIC,"unit":"J/g","protocol":{
            "method":"slicer_mass_loading_work_50pct.v1","mass_source":"cas"}}]}
    else:
        ref=gyroid_study.references(ROOT)[STUDY_ID]
        ref["history"]["historical_observation"]["compression_window_mm"][1]=9
        with pytest.raises(ValueError):
            gyroid_study.bind_endpoint(deepcopy(plan["protocol"]["endpoints"][0]),stages(),ref,{},
                study_scope={"capabilities":owners,"handoffs":plan["design_basis"]["handoffs"],"setup":{}})
        return
    with pytest.raises(ValueError):
        review(plan,owners,context=context)


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_recorded_r3_plan_post_and_current_ide_keep_receipt_free_control_hold(monkeypatch,tmp_path):
    """Replay R3's effective scientific document as input over a new isolated normal Live conversation."""
    plan=authored()
    followup = "안전한 과학적 근거가 없을 때 상태를 보류하도록 이 초안을 수정해 줘."
    seen = []
    def reply(packet):
        if packet["operation"] == "revise_experiment_graph":
            seen.append(packet)
            return {"kind":"clarify", "changes":[], "goals":[], "question":"어떤 독립 센서 신호를 사용할까요?"}
        return plan
    async with live_route(monkeypatch,tmp_path,reply,scoped_edit=followup) as live:
        p=pending(await live.post(REQUESTS["gyroid"]))
        draft=p["request"]["draft"]
        assert draft["inverse_design"]["response_digest"] == "c542de944d735c52cd6ed33a3262ca5de64976e14708159e7c043627552200ab"
        view=await live.editor(draft["digest"])
        assert view.status_code==200
        body=view.json()
        assert body["compilation_status"]=="compiled" and body["authored_graph"]["execution_enabled"] is False
        science=body["scientific_review"]
        assert science["status"]=="held"
        metric,=science["endpoints"]
        # Current-capability authoring cannot acquire an archived study binding from a provider ID.
        assert not draft.get("study_reference") and "binding" not in metric
        assert metric["method"] == plan["protocol"]["endpoints"][0]["method"]
        assert "No current planning input supports this study ID." in science["findings"]
        assert not any("ordered Design" in item for item in science["findings"])
        counter=next(row for row in science["branch_findings"] if row["code"]=="phase_signals_missing" and row["source"]=="vision")
        assert counter["source"]=="vision" and counter["witness"]["selected_target"]=="equipment"
        assert not (await live.post(CONFIRM,p))["ok"]
        assert not live.controller._state.run_metadata.get("runtime_approvals")
        reopen(monkeypatch,live.controller,live.session)
        assert (await live.editor(draft["digest"])).json()==body
        reply_body = await live.post(followup, p)
        assert not reply_body["ok"] and not seen
        assert live.controller._planning_pending_request() == p
        assert not live.controller._state.run_metadata.get("runtime_approvals")

    # Repeat as a new, editable plan, without claiming an unavailable study.
    study = plan.pop("study_id")
    assert plan.pop("evidence_ids") == [study]
    async with live_route(monkeypatch,tmp_path / "fresh",reply,scoped_edit=followup) as live:
        p = pending(await live.post(REQUESTS["gyroid"]))
        draft = p["request"]["draft"]
        assert "study_reference" not in draft
        reply_body = await live.post(followup, p)
        assert reply_body["ok"] and len(seen) == 1, reply_body.get("message")
        prompt, = seen
        assert prompt["base"]["parent_digest"] == draft["digest"]
        assert any(row.get("witness") == counter["witness"] and row["source"] == "vision" for row in prompt["findings"])
        assert prompt["previous"]["graph_edit"] == plan["graph_edit"] and "source_graph" not in prompt
        assert pending(reply_body)["request"]["draft"] == draft
