"""Each retained print owns one of the two explicitly reviewed routes."""

from copy import deepcopy

import pytest

from app import workcell_review as wc
from app.specimen_pipeline import pin
from agents.specimen.agent import SpecimenMakingAgent
from device_bridges.printer_fleet import dispatch, bridge
from device_bridges.printer_fleet.management import save_policy
from experiments import support_free as sf, removal
from tests.unit.test_support_free_pickup import setup


@pytest.fixture
def pair(tmp_path):
    devices = {
        name: dict(
            verified=True,
            station="printer_" + side,
            camera_key="wrist",
            capabilities=dict(model_family="x2d", build_volume_main_mm=[256, 256, 260]),
        )
        for name, side in (("bench", "left"), ("peer", "right"))
    }
    manager = bridge.PrinterDeviceBridgeManager.from_devices_config(
        {"printer": {"profiles": devices, "default_profile_id": "bench"}}, repo_root=tmp_path
    )
    for name in devices:
        profile = manager.config.profile(name)
        bridge.BambuConnectionMemory(profile.connection_memory_path).save_from_payload(
            dict(
                host=name + ".invalid",
                serial="S-" + name,
                lan_mode_confirmed=True,
                developer_mode_confirmed=True,
                auth=dict(username="bblp", access_code="offline"),
            )
        )
    save_policy(manager, "bench", "auto", list(devices))
    return manager


def offer(manager):
    state, view, cell = setup(manager)
    peer = dict(
        printer="peer",
        station="printer_right",
        camera="wrist",
        task=dict(
            task_id="printer-scale-utm-right", target="physical", mode="planning", revision=7
        ),
    )
    view["routes"].insert(0, peer)
    sf.offer(view, "bench", manager=manager)
    return state, view, cell


def authorize(manager, *, peer_first=False):
    state, view, cell = offer(manager)
    cell["schedule"] = wc.schedule(view, 3, 2, True)
    if peer_first:
        cell["schedule"]["routes"].reverse()
        cell["mtc_task"] = cell["schedule"]["routes"][0]["task"]
    cell[sf.KEY] = sf.review(view, cell, paired=True)
    opening = dict(printer_selection=dispatch.snapshot(manager), specimen_size_mm=[50.0] * 3)
    controls = SpecimenMakingAgent.reviewed_inputs(state, opening, workcell=cell)
    assert not controls.get("printer_profile_id")
    boundary = dict(key="run:planning-design:dual", workcell_review_required=True)
    state.run_metadata["orchestrator_planning_boundary"] = boundary
    sf.bind(state, boundary, cell)
    return state, cell


def test_single_printer_confirmation_never_authorizes_peer(pair):
    state, view, cell = offer(pair)
    assert [r["printer"] for r in view["routes"]] == ["bench", "peer"]
    single = wc.schedule(view, 3, 1, True)
    assert [r["printer"] for r in single["routes"]] == ["bench"]
    cell["schedule"] = single
    cell[sf.KEY] = sf.review(view, cell)
    assert sf.admitted(cell, "bench") and not sf.admitted(cell, "peer")
    cell["schedule"] = wc.schedule(view, 3, 2, True)
    with pytest.raises(ValueError):
        sf.review(view, cell)


@pytest.mark.parametrize("peer_first", [False, True])
def test_each_reviewed_printer_receives_only_its_route_and_finish(pair, peer_first):
    state, cell = authorize(pair, peer_first=peer_first)
    origin = deepcopy(state.current_experiment_spec)
    assert sf.admitted(cell, "bench") and sf.admitted(cell, "peer")
    for ordinal, route in enumerate(cell["schedule"]["routes"]):
        state.loop_count = ordinal
        s = state.current_experiment_spec = pin(origin, route)
        from agents.equipment.qm100t_cycle import planned_trial

        s["qm100t_trial"] = planned_trial(state, s, cell["qm100t_trial"])
        removal.issue(state, s["removal"])
        selected = SpecimenMakingAgent.reviewed_inputs(state, s)
        assert selected == s
        assert s["mtc_task"] == s["workcell_transfer_review"]["task"] == route["task"]
        receipt = bridge.printer_run_inputs(state)
        assert receipt == (state.run_id, route["printer"], {}, {"post_print_action": "lower_bed"})
        with bridge.printer_run_scope(state, receipt):
            assert sf.matches(s)
        assert not sf.matches(s)
    assert dispatch.snapshot(pair) == origin["printer_selection"]


@pytest.mark.parametrize(
    "fault", ["other_session", "fixed", "job", "override", "ejection", "seal", "missing_route"]
)
def test_changed_paired_printer_cannot_reuse_first_approval(pair, fault):
    state, cell = authorize(pair)
    s = state.current_experiment_spec = pin(
        state.current_experiment_spec, cell["schedule"]["routes"][1]
    )
    if fault == "other_session":
        s["printer_selection"]["revisions"]["peer"] = "changed"
    if fault == "fixed":
        s["printer_selection"]["policy"] = "fixed"
    if fault == "job":
        s["mtc_task"]["revision"] += 1
    if fault == "override":
        s["print"]["printer_profile_id"] = "bench"
    if fault == "ejection":
        s["ejection"] = {"enabled": True}
    if fault == "seal":
        state.run_metadata["orchestrator_planning_boundary"][sf.KEY]["body"]["schedule"][
            "limit"
        ] += 1
    if fault == "missing_route":
        s.pop("fabrication_route")
    with pytest.raises(ValueError):
        SpecimenMakingAgent.reviewed_inputs(state, s)


def test_incompatible_selection_only_offers_the_reviewed_target(pair):
    pair.save_fleet_selection("bench")
    _state, view, _cell = offer(pair)
    assert [r["printer"] for r in view["routes"]] == ["bench"]
    assert not view[sf.KEY].get("paired_selection")
    with pytest.raises(ValueError):
        wc.schedule(view, 3, 2, True)


async def test_two_printers_require_both_routes_to_be_named_in_the_same_confirmation(
    pair, monkeypatch
):
    from tests.unit.test_support_free_pickup import workcell_controller

    _, display, _ = offer(pair)
    owner, pending = workcell_controller(pair, monkeypatch, route=display["routes"][1])
    view = await wc.preview(owner, "case")
    assert [r["printer"] for r in view["routes"]] == ["bench", "peer"]
    assert view[sf.KEY]["paired_selection"] == dispatch.snapshot(pair)
    choice = wc.Confirmation(
        pending_id="case",
        revision=view["revision"],
        confirmed=True,
        specimens=3,
        parallel_printers=2,
        first_station="printer_right",
        transfer_fit_confirmed=True,
        removal_confirmed=True,
        empty_pan_confirmed=True,
        support_free_pickup_confirmed=True,
        parameters=wc.Parameters(speed_mm_min=50.0, load_range_kgf=2000, end_displacement_mm=35.0),
    )
    with pytest.raises(ValueError):
        await wc.confirm(owner, choice)
    choice.paired_pickup_confirmed = True
    assert (await wc.confirm(owner, choice))["reviewed"]
    values = pending["request"]["agreed_inputs"]
    cell = await wc.for_execution(owner, pending, values)
    assert cell["mtc_task"]["task_id"] == "printer-scale-utm-right"
    assert cell["schedule"]["routes"][0]["printer"] == "peer"
    assert sf.admitted(cell, "bench") and sf.admitted(cell, "peer")
    pair.save_fleet_selection("bench")
    with pytest.raises(ValueError):
        await wc.for_execution(owner, pending, values)


async def test_authorized_pair_continues_even_after_the_request_has_returned(pair, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from tests.unit.test_support_free_pickup import workcell_controller

    _, display, _ = offer(pair)
    owner, _ = workcell_controller(pair, monkeypatch, route=display["routes"][1])
    state, cell = authorize(pair)
    owner._state = state
    boundary = state.run_metadata["orchestrator_planning_boundary"]
    boundary["constraints"] = dict(printer_selection=dispatch.snapshot(pair))
    owner._run_admitted_series = AsyncMock(return_value={"status": "finished"})
    owner._set_planning_handoff_task = lambda task: setattr(owner, "_planning_handoff_task", task)
    result = await asyncio.wait_for(
        owner._continue_admitted_series(boundary, 3, None, True, cell), 2
    )
    assert result["status"] == "started"
    assert (await owner._planning_handoff_task)["status"] == "finished"
    owner._run_admitted_series.assert_awaited_once_with(boundary, 3, None)
