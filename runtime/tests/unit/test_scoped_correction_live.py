"""Replay the original R4 model responses on the normal isolated Live route."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from orchestrator.approval_binding import fingerprint
from tests.unit.test_authored_study_measurement import authored
from tests.unit.test_inverse_live import CONFIRM, REQUESTS, pending, reopen
from tests.unit.test_operator_guided_build import recorded_operator
from tests.unit.test_primary_planning_backend import planning_clients

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


@pytest.mark.parametrize("outcome", ["truncated", "omitted", "retained", "broken_connection", "invalid_primary"])
async def test_correct_only_scoped_walk_on_normal_route(monkeypatch, tmp_path, planning_clients, outcome):
    data = json.loads((Path(__file__).parent / "fixtures/r4_scoped_repair.json").read_bytes())
    assert sha256(data["primary"].encode()).hexdigest() == data["primary_sha256"]
    assert sha256(data["correction"].encode()).hexdigest() == data["correction_sha256"]
    primary = json.loads(data["primary"])
    keeper = primary["changes"][2]
    assert keeper["op"] == "itinerary" and len(keeper["steps"]) == 15
    draft_walk = None
    if outcome == "invalid_primary":
        # The actor may replace a walk that fails its own native step identity check.
        primary["changes"][2] = {"op":"itinerary", "steps":[0, 9999, 12]}

    def reply(packet, count):
        nonlocal draft_walk
        op = packet["operation"]
        if op == "classify_chat_request":
            intent = "infer_experiment_route" if count == 1 else ("confirm_pending" if packet["message"] == CONFIRM else "revise_route_draft")
            return {"intent":intent,"pending_id":packet["pending_id"],"reason":"Recorded review request."}
        if op == "infer_experiment_graph":
            return authored()
        if op == "revise_experiment_graph":
            assert packet["request"] == data["request"] and packet["previous"]["graph_edit"] == authored()["graph_edit"]
            return primary if outcome == "invalid_primary" else data["primary"]
        assert op == "repair_experiment_graph_revision" and count == 5
        assert packet["repair"]["proposed_delta"] == primary
        draft_walk=packet["repair"].get("itinerary_scope")
        if outcome == "truncated":
            return data["correction"]
        answer=json.loads(data["correction"])
        if outcome == "omitted":
            del answer["groups"][1]
        elif outcome == "invalid_primary":
            answer["groups"][1]["changes"]=[keeper]
        else:
            answer["groups"][1]["changes"]=[{"op":"retain_itinerary"}]
            if outcome == "broken_connection":
                answer["outbound"]["bo"]["routes"][0]["target"]="design"
        return answer

    async with recorded_operator(monkeypatch,tmp_path,planning_clients,"vllm",scripted_reply=reply) as live:
        first=pending((await live.post(REQUESTS["gyroid"])).json())
        before=first["request"]["draft"]
        original=(await live.editor(before["digest"])).json()
        assert original["compilation_status"] == "compiled"
        changed=(await live.post(data["request"],expected=first["pending_id"])).json()
        assert len(live.packets) == 5
        if outcome not in ("retained", "invalid_primary"):
            # A malformed correction cannot supersede the incumbent compiled, review-only program.
            assert not changed["ok"]
            assert live.controller._planning_pending_request() == first
            reopen(monkeypatch,live.controller,live.session)
            assert (await live.editor(before["digest"])).json() == original
            return
        if outcome == "invalid_primary":
            assert draft_walk is None
            after = pending(changed)["request"]["draft"]
            assert after["inverse_design"]["proposed_itinerary"] == keeper["steps"]
            assert not after["authored_graph"]["execution_enabled"]
            return
        assert draft_walk == {"policy":"retain_primary_itinerary", "step_count":15, "edit_index":2,
                              "itinerary_digest":fingerprint(keeper)}
        after=pending(changed)["request"]["draft"]
        assert after["parent_digest"] == before["digest"]
        trace=after["inverse_design"]["operator_edit"]
        assert trace["correction"]["initial_provider_text"] == data["primary"]
        assert trace["correction"]["itinerary_scope"] == draft_walk
        assert json.loads(trace["provider_text"])["groups"][1]["changes"] == [{"op":"retain_itinerary"}]
        assert after["inverse_design"]["proposed_itinerary"] == keeper["steps"]
        assert next(op for op in trace["operations"] if op["op"]=="itinerary") == keeper
        assert after["inverse_design"]["program"] != before["inverse_design"]["program"]
        view=(await live.editor(after["digest"])).json()
        assert view["compilation_status"] == "compiled" and not view["authored_graph"]["execution_enabled"]
        assert view["operator_revision"]["correction"]["itinerary_scope"] == draft_walk
        assert view["scientific_review"]["status"] == "held"
        reopen(monkeypatch,live.controller,live.session)
        assert (await live.editor(after["digest"])).json()==view
        assert not (await live.post(CONFIRM,expected=pending(changed)["pending_id"])).json()["ok"]


async def test_unlocked_archived_reply_still_decodes_as_original_two_step_submission():
    from agents.core.orchestrator.operator_revision import canonical_edits, correction_edits_document
    data = json.loads((Path(__file__).parent / "fixtures/r4_scoped_repair.json").read_bytes())
    raw = json.loads(data["correction"])
    archive = {"format":"source_keyed.v1", "initial_provider_text":data["primary"]}
    effective = correction_edits_document(raw, archive)
    assert effective == raw
    old_edits = canonical_edits(effective, grouped=True, repair_format=archive["format"])["changes"]
    old_walk = next(op for op in old_edits if op["op"] == "itinerary")
    assert [s["stage"] for s in old_walk["steps"]] == ["bo","guardian"]
