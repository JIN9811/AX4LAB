from copy import deepcopy
from dataclasses import replace
import json

import pytest

from agents.core.orchestrator.experiment_route import ExperimentRouteProposal
from agents.core.orchestrator.route_amendment import AmendmentResponse, amendment_request, apply_amendment
from backends.llm_backend import LLMResponse
from orchestrator.approval_binding import fingerprint


def reply(body, model="gemma"):
    return LLMResponse(model=model, text=json.dumps(body), raw={
        "ax4lab_delivery": {"model": model, "endpoint": "local", "provider": "vllm", "response_id": model + "123"},
        "choices": [{"message": {}, "finish_reason": "stop"}],
    })


def case():
    inputs = {"roles": {"entry": "idle", "success": "complete"}, "capabilities": {"read": {}},
              "metric_protocols": {"peak": {"unit": "N", "method": "peak.v1"}}}
    plan = {"kind": "plan", "language": "en", "summary": "Compare new coupons.",
            "protocol": {"question": "Peak force?", "factors": ["size"], "comparison": "A vs B",
                         "endpoints": [{"metric": "peak", "unit": "N", "stage": "read"}], "sampling": "Reuse old rows.",
                         "replicates": None, "limitations": []},
            "design_basis": {"sampling_mode": "fixed", "initial_observations": "available_rows", "handoffs": []},
            "steps": [{"stage": "read", "purpose": "Record load"}, {"stage": "complete", "purpose": "Finish"}],
            "graph_edit": {"title": "Compare coupons", "actions": [{"op": "add_node", "stage": "read", "purpose": "Record load"}]}}
    initial = ExperimentRouteProposal.from_reply("sealed-request", reply(plan),
                                                 author_scope_digest=fingerprint({"request":"compare coupons","inputs":inputs}))
    findings = [{"code": k, "detail": k, "evidence": []} for k in ("initial_rows_unavailable", "invalid_graph")]
    pkt, _ = amendment_request("compare coupons", inputs, initial, findings)
    return initial, inputs, pkt


def amend(packet, changes):
    return AmendmentResponse.from_reply(packet, reply({"kind": "amend", "changes": changes}))


def corrected():
    return [
        {"op": "set_initial_observations", "value": "new"},
        {"op": "set_sampling", "value": "Measure initial coupons in this campaign."},
        {"op": "insert_step", "index": 0, "value": {"stage": "idle", "purpose": "Begin"}},
        {"op": "set_step_purpose", "index": 0, "value": "Record new measurements"},
    ]


def test_edits_target_original_positions_and_preserve_original_bytes():
    first, scope, packet = case()
    original = deepcopy(first.candidate.model_dump())
    amendment = amend(packet, corrected())
    result = apply_amendment(first, scope, amendment)
    assert [s.stage for s in result.steps] == ["idle", "read", "complete"]
    assert result.steps[1].purpose == "Record new measurements"
    assert result.design_basis.initial_observations == "new"
    assert result.graph_edit == first.candidate.graph_edit and result.protocol.endpoints == first.candidate.protocol.endpoints
    assert first.candidate.model_dump() == original
    assert amendment.provider_text_sha256 != first.provider_text_sha256


@pytest.mark.parametrize("bad", [
    [{"op": "set_initial_observations", "value": "available_rows"}],
    [{"op": "set_initial_observations", "value": "new"}],
    [{"op": "insert_step", "index": 8, "value": {"stage": "read", "purpose": "x"}}],
    [{"op": "insert_step", "index": 0, "value": {"stage": "foreign", "purpose": "x"}}],
    [{"op": "replace_step", "index": 0, "value": {"stage": "read", "purpose": "x"}},
     {"op": "set_step_purpose", "index": 0, "value": "y"}],
    [{"op": "set_summary", "value":"x"}, {"op": "set_summary", "value":"y"}],
    [{"op": "set_study_id", "value": "foreign"}],
    [{"op": "remove_step", "index": 0, "value": "unexpected"}],
])
def test_out_of_scope_or_ambiguous_edits_rejected(bad):
    first, scope, packet = case()
    with pytest.raises(ValueError):
        apply_amendment(first, scope, amend(packet, bad))


def test_seal_stale_provider_and_clarification():
    initial, inputs, packet = case()
    change = amend(packet, corrected())
    for stale, scope in [(replace(initial, packet_digest="other"),inputs), (initial,{**inputs,"objective":{"changed":True}})]:
        with pytest.raises(ValueError): apply_amendment(stale,scope,change)
    bad = replace(change, receipt={**change.receipt, "provider":"openai"})
    with pytest.raises(ValueError): apply_amendment(initial,inputs,bad)
    body = {"kind":"clarify","changes":[],"question":"Which metric was measured?"}
    clarification = apply_amendment(initial,inputs,AmendmentResponse.from_reply(packet,reply(body)))
    assert clarification.kind == "clarify" and not clarification.steps and clarification.graph_edit is None


def test_invalid_itinerary_does_not_hide_independent_graph_defect():
    first, inputs, _ = case()
    plan = json.loads(first.provider_text)
    bad_edge = {"op":"connect","source":"idle","target":"read","reason":"measure"}
    plan["graph_edit"]["actions"] += [bad_edge, bad_edge]
    first = ExperimentRouteProposal.from_reply("double-defect", reply(plan), author_scope_digest=first.author_scope_digest)
    packet, _ = amendment_request("compare coupons", inputs, first, [
        {"code":"invalid_graph", "detail":"Repeated connection.", "evidence":["graph_edit","steps"]}
    ])
    fixed = apply_amendment(first, inputs, amend(packet, [
        {"op":"remove_action","index":2},
        {"op":"insert_step","index":0,"value":{"stage":"idle","purpose":"Begin"}},
    ]))
    assert len(fixed.graph_edit.actions) == 2 and fixed.steps[0].stage == "idle"


def test_unchanged_sampling_text_cannot_cover_a_seed_change_and_mutable_findings_cannot_widen_scope():
    first, scope, packet = case()
    changes = corrected()
    changes[1]["value"] = first.candidate.protocol.sampling
    with pytest.raises(ValueError):
        apply_amendment(first, scope, amend(packet, changes))
    amendment = amend(packet, corrected())
    amendment.findings[0]["detail"] = "superseded"
    with pytest.raises(ValueError): apply_amendment(first, scope, amendment)


def test_foreign_inputs_or_goal_cannot_start_an_amendment_against_a_genuine_first_reply():
    initial, scope, packet = case()
    for request, changed_scope in [("another experiment",scope), ("compare coupons",{**scope, "budget":100})]:
        with pytest.raises(ValueError):
            amendment_request(request, changed_scope, initial, packet["findings"])
    with pytest.raises(ValueError):
        amendment_request("compare coupons", scope, replace(initial, author_scope_digest=None), packet["findings"])
