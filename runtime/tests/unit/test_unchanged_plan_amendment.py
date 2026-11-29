"""Equivalent proposals never get accepted as applied amendments."""
import json

import pytest

from agents.core.orchestrator.route_amendment import amendment_request, apply_amendment
from app.route_editor import scientific_review_display
from tests.unit.test_inverse_live import CONFIRM, REQUESTS, live_route, pending, reopen
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_sparse_route_edits import amend, case


@pytest.mark.parametrize("method", ["same_value", "cancelled_pair"])
def test_effective_typed_document_must_change(method):
    initial, scope, packet = case()
    # Explicitly null is equivalent to the omitted optional operation on the first proposal.
    step = {**json.loads(initial.provider_text)["steps"][0], "operation": None}
    changes = ([{"op":"replace_step", "index":0, "value":step}] if method == "same_value" else [
        {"op":"remove_step", "index":0}, {"op":"insert_step", "index":0, "value":step}])
    with pytest.raises(ValueError, match="unchanged"):
        apply_amendment(initial, scope, amend(packet, changes))
    assert initial.candidate.steps[0].operation is None


def test_unresolved_initial_sampling_can_be_repaired_in_the_seed_domain_or_in_the_itinerary():
    initial, scope, _ = case()
    findings = [{"code":"initial_sampling_unresolved","detail":"No eligible observations before selection.","evidence":["design_basis"]}]
    packet, _ = amendment_request("compare coupons", scope, initial, findings)
    ops = {branch["properties"]["op"]["const"] for branch in packet["response_schema"]["properties"]["changes"]["items"]["anyOf"]}
    assert {"set_initial_observations","set_sampling","replace_step","insert_action"} <= ops
    assert "set_study_id" not in ops
    sampling = [{"op":"set_initial_observations","value":"new"},
                {"op":"set_sampling","value":"Measure the initial coupons prospectively."}]
    assert apply_amendment(initial, scope, amend(packet,sampling)).design_basis.initial_observations == "new"


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_live_exposes_an_unchanged_amendment_keeps_the_original_receipt_and_stays_held(monkeypatch,tmp_path):
    initial = fixed_plan()
    initial["design_basis"]["initial_observations"] = "available_rows"
    def author(packet):
        if packet["operation"] == "infer_experiment_graph":
            return initial
        return {"kind":"amend","changes":[{"op":"set_summary","value":initial["summary"]}]}

    async with live_route(monkeypatch, tmp_path, author) as live:
        request = pending(await live.post(REQUESTS["fixed"]))["request"]
        draft = request["draft"]
        review = draft["inverse_design"]["structured_review"]
        assert review["status"] == "held" and review["amendment_outcome"] == "invalid"
        assert review["amendment"]["applied"] is False
        assert "merged_response_digest" not in review["amendment"]
        assert draft["inverse_design"].get("response_composition") is None
        assert json.loads(review["initial"]["provider_text"]) == initial
        assert any("기존 초안과 같습니다" in msg for msg in draft["protocol_holds"])
        visible = scientific_review_display(draft)["scientific_review"]
        assert any("기존 초안과 같습니다" in msg for msg in visible["findings"])
        assert visible["amendment"] == {"outcome":"invalid","operations":[]}
        restored = reopen(monkeypatch, live.controller, live.session)
        saved = restored._planning_pending_request()
        assert saved["request"]["draft"] == draft and "reviewed_digest" not in saved["request"]
        assert not (await live.post(CONFIRM, saved))["ok"]
        assert len(live.packets) == 2 and not restored._state.run_metadata.get("runtime_approvals")
