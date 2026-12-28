"""Protect current measurements and count the exact native request before delivery."""
import json
from copy import deepcopy

import pytest

from agents.equipment import decision
from agents.harness.owner_decision import OwnerDecision
from backends.llm_backend import LLMImageInput
from test_equipment_decision import inputs, state
from test_owner_native_decisions import route
from tests.integration.native_loop_wire import _equipment_packet


def operator(offered, step):
    props = offered["request_operator"]["properties"]
    return "request_operator", {
        "proposal_id": props["proposal_id"]["enum"][0],
        "reason": "No new evidence of physical release.",
        "evidence_refs": ["task:configured"],
    }


@pytest.mark.parametrize("labels", [[], ["시험 화면"], ["before", "after 복귀"]])
async def test_exact_declared_input_matches_sent_wire(tmp_path, monkeypatch, labels):
    s = state()
    ctx, posts = route("equipment", tmp_path, monkeypatch, operator, state=s)
    context, proposals = inputs()
    images = [LLMImageInput(data=b"synthetic", label=label, mime_type="image/png") for label in labels]
    model = OwnerDecision(ctx, "equipment", "equipment_workflow_decision", state=s)
    limit = model.user_prompt_budget(proposals, refs=context["evidence_refs"], exact=True, images=images)
    result = await decision.decide_equipment(s, ctx, phase="select", context=context, proposals=proposals, images=images)
    assert result["status"] == "accepted"
    sent, = posts
    budget = sent["metadata"]["harness_budget"]
    projection = result["prompt_projection"]
    assert projection["user_limit_bytes"] == limit
    assert limit - projection["user_prompt_bytes"] == (
        budget["context_window_tokens"] - budget["reserved_output_tokens"] - budget["overhead_tokens"]
        - budget["prompt_utf8_bytes"] - budget.get("reserved_image_tokens", 0)
    )
    assert not projection["reference_excluded"]


@pytest.mark.parametrize("overflow", ["none", "reference", "measurement"])
async def test_drop_only_optional_reference_and_only_if_required(tmp_path, monkeypatch, overflow):
    s = state()
    ctx, posts = route("equipment", tmp_path, monkeypatch, operator, state=s)
    context, proposals = inputs()
    evidence = {"error": "missing proof" * (3000 if overflow == "measurement" else 1),
                "force_limit_N": 123.00001, "partial": True, "stop_confirmed": False}
    context["execution"] = {"instrument": evidence}
    original = deepcopy(context)
    citation = "wiki:equipment-role"
    pack = {"authority": "reference_only", "items": [{"citation_id": citation,
             "content": "설명용 자료 " * (3000 if overflow == "reference" else 1)}]}
    ref = {"pack": pack, "delivery": {"stage": "retrieved", "citation_ids": [citation]}}
    monkeypatch.setattr(decision, "build_reference_context", lambda *a, **kw: ref)
    result = await decision.decide_equipment(s, ctx, phase="terminal_review", context=context,
                                              proposals={"request_operator": proposals["request_operator"]})
    assert context == original and result["evidence"]["reference_only"] == pack
    assert result["evidence"]["execution"]["instrument"] == evidence
    receipt = result["knowledge_delivery"]
    if overflow == "measurement":
        assert not posts and result["status"] == "review_required"
        assert result["error"].startswith("ContextBudgetExceeded")
        assert receipt["stage"] != "delivered"
        assert result["prompt_projection"]["user_prompt_bytes"] > result["prompt_projection"]["user_limit_bytes"]
        return
    sent, = posts
    packet = _equipment_packet(sent["messages"][1]["content"])
    assert packet["execution"]["instrument"] == evidence
    assert result["request"]["tool"] == "request_operator"
    if overflow == "reference":
        assert result["prompt_projection"]["reference_excluded"]
        assert packet["reference_only"]["items"] == []
        assert packet["reference_only"]["status"] == "excluded"
        assert receipt["stage"] == "excluded" and receipt["reason"] == "presentation_budget_exhausted"
        assert citation not in json.dumps(sent)
    else:
        assert packet["reference_only"] == pack
        assert receipt["stage"] in {"delivered", "unknown"} and receipt["delivered_citation_ids"] == [citation]


@pytest.mark.parametrize("changed", [False, True])
def test_identical_review_avoids_resending_display_paths_and_printer_preparation(changed):
    root = "/" + "upstream/" * 100
    published = root + "frame.png"
    identity = {"run_id": "R", "session_id": "session", "specimen_id": "sample", "loop_id": "0"}
    placement = {"artifact": {**identity, "schema": "utm_completion_run_artifact.v1",
                     "path": published, "status": "stored", "url": root + "image",
                     "relative_path": root + "relative", "raw_source_path": root + "raw.png",
                     "source_path": root + "source.png", "detected": True, "confidence": 0.291},
                 "evidence": {**identity, "evidence_path": published, "detected": True}}
    envelope = {"phase": "terminal_review", "run_id": "R", "loop_id": 0,
        "experiment_spec": {"candidate_id": "C", "printer_model": "x",
            "constraints": {"printer_model": "x", "nozzle_diameter_mm": 0.4,
                            "utm_fixture_limit_mm": [40.0, 40.0, 60.0], "force_limit_N": 0.91},
            "design_report_ref": {"schema": "design_report.v1", "selected_candidate_id": "C"}},
        "incoming_handoff": {"records": {"utm_verifications": {"evidence": {"verification_1": placement}}}},
        "execution": {"measured": None, "warnings": ["stop unknown"], "gate": {"status": "blocked"}}}
    prior = (decision._selection_inputs(envelope), "selected")
    if changed:
        placement["evidence"]["detected"] = False
    before = deepcopy(envelope)
    view = decision._prompt_context(envelope, native=True, selected_checkpoint=prior)
    assert before == envelope
    shown = view["incoming_handoff"]["records"]["utm_verifications"]["evidence"]["verification_1"]
    assert shown["artifact"]["path"] == published and shown["artifact"]["confidence"] == 0.291
    assert shown["evidence"]["detected"] is not changed
    assert view["execution"] == before["execution"]
    constraints = view["experiment_spec"]["constraints"]
    assert constraints["force_limit_N"] == 0.91 and constraints["utm_fixture_limit_mm"] == [40.0, 40.0, 60.0]
    assert ("nozzle_diameter_mm" in constraints) is changed
    assert ("source_path" in shown["artifact"]) is changed
    assert ("design_report_ref" in view["experiment_spec"]) is changed


def test_review_preserves_mismatched_camera_refs_and_selection_identity():
    old = {"run_id": "old", "session_id": "s", "specimen_id": "A", "loop_id": "0"}
    placed = {"artifact": {**old, "schema": "utm_completion_run_artifact.v1",
                   "status": "stored", "path": "stored", "source_path": "other"},
              "evidence": {**old, "evidence_path": "new"}}
    records = {"utm_verifications": {"evidence": {"verification_1": placed}}}
    spec = {"candidate_id": "c1", "design_report_ref": {"schema": "design_report.v1", "selected_candidate_id": "c2"}}
    envelope = {"phase": "terminal_review", "run_id": "new", "loop_id": 0,
                "experiment_spec": spec, "incoming_handoff": {"records": records}}
    prior = (decision._selection_inputs(envelope), "selected")
    result = decision._prompt_context(envelope, native=True, selected_checkpoint=prior)
    assert result["incoming_handoff"]["records"] == records
    assert result["experiment_spec"] == spec


@pytest.mark.parametrize("changed", [False, True])
def test_repeated_objective_constraints_keep_overrides_limits_and_absences(changed):
    common = {f"fixture_dimension_{i}_mm": 39.9 for i in range(28)}
    current = {**common, "cell_size_mm": 7.6, "fixture_load_N": 501, "spec_only": None,
               "stop": False, "empty": None}
    limits = {**common, "cell_size_mm": 7.1, "fixture_load_N": 500, "objective_only": 0,
              "stop": 0, "empty": ""}
    packet = {"phase": "terminal_review", "run_id": "T", "loop_id": 1,
              "experiment_spec": {"constraints": current}, "experiment_objective": {"constraints": limits},
              "execution": {"result": "verified_complete", "measured": 19.9, "error": None}}
    prior = (decision._selection_inputs(packet), "selected")
    if changed:
        packet["experiment_spec"]["constraints"]["fixture_load_N"] = 502
    original = deepcopy(packet)
    view = decision._prompt_context(packet, native=True, selected_checkpoint=prior)
    assert packet == original and view["execution"] == packet["execution"]
    assert view["experiment_spec"]["constraints"] == current
    if changed:
        assert view["experiment_objective"] == packet["experiment_objective"]
        assert "objective_constraints_encoding" not in view
        return
    assert "objective_constraints_encoding" in view
    delta = view["experiment_objective"]["constraints"]
    assert all(k not in delta for k in common)
    assert set(delta) == {"cell_size_mm", "fixture_load_N", "stop", "empty", "objective_only"}
    restored = {k: v for k, v in current.items() if k not in view["spec_only_constraints"]}
    restored.update(delta)
    assert decision._json(restored) == decision._json(limits)
    assert len(decision._json(view)) < len(decision._json(packet))


@pytest.mark.parametrize("authority", ["reference_only", "measurement"])
async def test_secondary_reference_pack_respects_authority_and_keeps_archived_evidence(tmp_path, monkeypatch, authority):
    s = state()
    ctx, posts = route("equipment", tmp_path, monkeypatch, operator, state=s)
    context, proposals = inputs()
    source = {"authority": authority, "notes": [{"body": "manual " * 6000}], "citations": []}
    context["source_knowledge"] = deepcopy(source)
    context["execution"] = {"equipment": {"stop_confirmed": False, "max_load_N": 812.75}}
    result = await decision.decide_equipment(s, ctx, phase="select", context=context, proposals=proposals)
    assert result["evidence"]["source_knowledge"] == context["source_knowledge"] == source
    if authority == "measurement":
        assert not posts and result["error"].startswith("ContextBudgetExceeded")
        return
    sent, = posts
    packet = _equipment_packet(sent["messages"][1]["content"])
    assert packet["execution"] == context["execution"]
    assert packet["source_knowledge"]["status"] == "excluded"
    assert result["prompt_projection"]["source_knowledge_excluded"]
