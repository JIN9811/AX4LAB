"""Repeated reviews should not require re-entry or a second device decision."""
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from app import workcell_review as wc
from tests.unit.test_planning_setup_api import controller as controller, goal_block, model


def _view():
    route = {"station":"printer_left", "printer":"left", "task":{"task_id":"left-to-scale"}}
    return dict(routes=[route], removal={"task_id":"dispose"}, cas_scale={"id":"CAS"},
                size=[50]*3, revision="1"*64, existing_specimen=True, issues=[])


@pytest.mark.asyncio
async def test_only_route_does_not_need_a_second_model_or_preview(monkeypatch):
    owner = NS(_state=NS(active_goal="one specimen"))
    view = _view()
    preview = AsyncMock(return_value=view)
    monkeypatch.setattr(wc, "preview", preview)
    monkeypatch.setattr(wc, "OwnerDecision", Mock(side_effect=AssertionError("nothing to choose")))
    cmd = wc.Proposal(pending_id="one", revision=view["revision"], specimens=1)
    choice = await wc.propose(owner, cmd)
    assert choice == dict(first_station="printer_left", parallel_printers=1)
    preview.assert_awaited_once()
    with pytest.raises(ValueError):
        await wc.propose(owner, cmd.model_copy(update={"specimens": 2}))
    with pytest.raises(ValueError):
        await wc.propose(owner, cmd.model_copy(update={"revision": "2"*64}))
    assert not hasattr(owner, "_workcell_review")


@pytest.mark.asyncio
async def test_multiple_stations_still_use_orchestrator(monkeypatch):
    view = _view()
    view["existing_specimen"] = False
    view["routes"].append(dict(printer="other", station="printer_right"))
    owner = NS(_state=NS(active_goal="compare"), _complete_live_planning_prompt=AsyncMock(
        return_value=(NS(text='{"parallel_printers":1,"first_station":"printer_right"}'), "ok")))
    monkeypatch.setattr(wc, "preview", AsyncMock(return_value=view))
    verifier = Mock(native=False)
    monkeypatch.setattr(wc, "OwnerDecision", Mock(return_value=verifier))
    cmd = wc.Proposal(pending_id="one", revision=view["revision"], specimens=1)
    assert (await wc.propose(owner, cmd))["first_station"] == "printer_right"
    owner._complete_live_planning_prompt.assert_awaited_once()
    verifier.verify.assert_called_once()


@pytest.mark.asyncio
async def test_unchanged_setup_reply_is_successful_without_new_edit(controller, monkeypatch):
    block = goal_block(controller)
    model(controller, "change_setup")
    saved = deepcopy(controller._setup_store().snapshot())
    decision = {"status":"unchanged", "reason":"이미 적용된 조건입니다."}
    monkeypatch.setattr("app.control.dialogue.propose_from_chat", AsyncMock(return_value=decision))
    result = await controller.planning_message(message="같은 목표로 유지", session_id=controller._planning_session_id,
        setup_context=dict(block_id=block["block_id"],revision=block["revision"]))
    assert result["ok"] and result["decision"] == decision
    assert controller._planning_messages[-1]["ok"] is True
    assert controller._planning_messages[-1]["content"] == decision["reason"]
    assert controller._setup_store().snapshot() == saved


def test_review_display_uses_the_exact_values_already_checked(monkeypatch):
    from app import planning_research_review as pr, planning_schedule
    from orchestrator.approval_binding import fingerprint
    graph = NS(id="g", version="v", entry_node="start", stage_dispatch={}, transitions={}, edges=[])
    c = NS(_active_graph_config=lambda:graph, _setup_store=lambda:NS(revision=lambda:1),
           _planning_start_readiness=lambda **kw:{"constraints":kw["constraints"]})
    monkeypatch.setattr(pr, "graph_config_digest", lambda graph:"g")
    monkeypatch.setattr(pr, "_catalog_search", lambda *args:None)
    monkeypatch.setattr("app.scientific_review.measurement_plan", lambda *args:None)
    printer = Mock(return_value={"profile_id":"selected"})
    trial = Mock(return_value={"speed_mm_min":50})
    schedule = Mock(return_value={"specimens":1})
    for module, checked in ((pr.planning_printer,printer),(pr.planning_trial,trial),(planning_schedule,schedule)):
        monkeypatch.setattr(module, "requested", checked)
    result = pr.research_review(c, {"goal":"one"}, {}, include_route=True)
    for field, key, checked in (("requested_printer","printer_request_sha256",printer),
                                ("requested_trial","trial_request_sha256",trial),
                                ("requested_schedule","schedule_sha256",schedule)):
        assert fingerprint(result[field]) == result["identity"][key]
        checked.assert_called_once()


def test_schedule_options_match_station_capacity_and_collection():
    stages = ["design", "specimen", "vision", "manipulation", "equipment", "analysis", "guardian", "bo"]
    view = dict(_view(), existing_specimen=False, stages=stages)
    view["routes"].append(dict(printer="right", station="printer_right"))
    options = wc.schedule_options(view, {"initial_design_size": 4})
    assert options == dict(max_specimens=100, max_parallel=2, initial_design_size=4)
    assert wc.schedule(view, 8, 2, True)["width"] == options["max_parallel"]
    view["routes"][1]["printer"] = "left"
    assert wc.schedule_options(view, {})["max_parallel"] == 1
    with pytest.raises(ValueError, match="Independent"):
        wc.schedule(view, 8, 2, True)
    view["routes"][1]["printer"] = "right"
    view["stages"].remove("equipment")
    assert wc.schedule_options(view, {}) == dict(max_specimens=1, max_parallel=1, missing_stages=["equipment"])
    view["stages"].append("equipment")
    view.pop("removal")
    assert wc.schedule_options(view, {}) == dict(max_specimens=1, max_parallel=1)
