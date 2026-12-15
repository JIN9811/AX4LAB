"""Offline experimental routing, including legacy policy and separate disposal paths."""
from types import SimpleNamespace as NS

import pytest

from agents.manipulation.agent import ManipulationAgent
from app.route_authoring import environment_digest, environment_evidence
from orchestrator.state import Mode, OrchestratorState
from utils.equipment_profiles import EquipmentProfileStore

RS = "rebot_b601_rs"


def choose(root, key=RS):
    with EquipmentProfileStore(root).edit_selection() as catalog:
        catalog["experiment_robot"] = key


def test_planner_uses_applied_utm(tmp_path):
    from experiments.device_selection import bind_spec
    store = EquipmentProfileStore(tmp_path)
    press = store.create("QM100T")
    store.apply(press.profile_id)
    choose(tmp_path)
    plan = bind_spec({"specimen_id": "s1"}, tmp_path)
    assert plan["equipment_profile_id"] == press.profile_id
    assert plan["lerobot_profile_id"] == RS
    with pytest.raises(ValueError):
        bind_spec({"equipment_profile_id": "utm_windows_v1"}, tmp_path)
    store.apply("utm_windows_v1")
    with pytest.raises(ValueError):
        bind_spec(plan, tmp_path)


def test_review_changed(tmp_path):
    owner = NS(_paths=NS(memory_root=tmp_path), _state=OrchestratorState(run_id="run", experiment_id="exp"))
    old = environment_digest(environment_evidence(owner, []))
    choose(tmp_path)
    assert environment_digest(environment_evidence(owner, [])) != old
    assert environment_evidence(owner, [])["experiment_devices"]["robot"] == RS


def test_review_projection_is_current_until_selection_changes(tmp_path):
    from app.route_authoring import draft_header, fingerprint
    from app.route_conversation import projection
    choose(tmp_path)
    owner = NS(_paths=NS(memory_root=tmp_path), _state=OrchestratorState(run_id="run", experiment_id="exp"),
               _planning_session_id="session", _run_task=None, _planning_handoff_active=lambda: False,
               _test_scenario=NS(active=False))
    context = dict(environment_evidence(owner, []), graphs=[])
    draft = draft_header(NS(summary="", study_id=None, kind="plan", language="en"), context, [], {}, "test", "model")
    draft["setup_revision"] = 1
    draft["digest"] = fingerprint(draft)
    view = {"pending_request": {"purpose": "route_design", "request": {"draft": draft}}, "setup": {"revision": 1}}
    projection(owner, view)
    assert not view["route_design_stale"]
    choose(tmp_path, None)
    projection(owner, view)
    assert view["route_design_stale"]


def test_inherited_rs_or_quest_cannot_use_legacy_disposal(tmp_path):
    from experiments.device_selection import role_error
    for executor in (RS, RS + "_quest"):
        assert role_error({}, tmp_path, "robot", executor=executor, clearance=True) == "RS_CLEARANCE_TASK_REQUIRED"
        assert role_error({}, tmp_path, "robot", executor=executor) == "RS_TRANSFER_TASK_REQUIRED"


def physical(tmp_path):
    choose(tmp_path)
    state = OrchestratorState(run_id="run", experiment_id="exp", mode=Mode.LIVE,
                              current_experiment_spec={"specimen_id": "s1"})
    return state, NS(paths=NS(memory_root=tmp_path))


@pytest.mark.asyncio
async def test_no_omx_fallback(tmp_path):
    state, ctx = physical(tmp_path)
    result = await ManipulationAgent()._run_task(state, ctx)
    assert result.data["failure_code"] == "RS_TRANSFER_TASK_REQUIRED"
    assert not result.success
    choose(tmp_path, None)
    state.current_experiment_spec = {"specimen_id": "s2"}
    result = await ManipulationAgent()._run_task(state, ctx)
    assert not result.success
    assert result.data["failure_code"] == "ROBOT_NOT_ASSIGNED"


@pytest.mark.asyncio
async def test_rs_clearance(tmp_path):
    from utils.utm_clear_cycle import scope
    state, ctx = physical(tmp_path)
    state.current_experiment_spec["mtc_task"] = {"task_id": "pick", "revision": 6,
                                                 "target": "physical", "mode": "planning"}
    state.run_metadata["utm_clear_execution"] = {**scope(state), "session_id": "clear", "state": "requested"}
    result = await ManipulationAgent()._run_task(state, ctx)
    assert not result.success
    assert result.data["failure_code"] == "RS_CLEARANCE_TASK_REQUIRED"
    assert "manipulation_skill_attempts" not in state.run_metadata


def test_disabled_press_never_falls_back(tmp_path):
    from experiments.device_selection import bind_spec, role_error
    with EquipmentProfileStore(tmp_path).edit_selection() as data:
        data["experiment_utm_off"] = True
    spec = bind_spec({}, tmp_path)
    assert not spec.get("equipment_profile_id")
    assert role_error(spec, tmp_path, "utm") == "UTM_NOT_ASSIGNED"


def test_explicit_rs_task_uses_saved_executor_not_omx(tmp_path):
    from experiments.device_selection import bind_spec, role_error
    state, ctx = physical(tmp_path)
    task = {"task_id": "transfer", "revision": 6, "target": "physical", "mode": "planning"}
    state.current_experiment_spec = bind_spec({"mtc_task": task}, tmp_path)
    agent = ManipulationAgent()
    assert not role_error(state.current_experiment_spec, tmp_path, "robot")
    assert agent._strategy(state, paths=ctx.paths) == "saved_mtc"
    merged = agent._spec(state, paths=ctx.paths)
    assert merged["lerobot_profile_id"] == RS
    assert not merged.get("policy_path")
    payload = agent._lerobot_payload(state, "", "saved_mtc", paths=ctx.paths)
    assert payload["mtc_task"] == task
    assert payload["profile_id"] == RS
    assert "policy_path" not in payload
    assert not payload["confirm_live_execute"]


@pytest.mark.asyncio
async def test_changed_selection_rejects_specimen_retry_before_handoff(tmp_path):
    from app.controller import MainController
    owner = NS(_paths=NS(memory_root=tmp_path))
    choose(tmp_path)
    for plan in ({}, {"experiment_devices": {"robot": "robotis_omx_ai"}}):
        with pytest.raises(ValueError, match="device selection changed"):
            await MainController._run_planning_specimen_stage(owner, plan, emit_handoff=False)


def test_blank_selection_leaves_legacy_spec_unchanged(tmp_path):
    from experiments.device_selection import bind_spec
    assert bind_spec({"specimen_id":"s0"}, tmp_path) == {"specimen_id":"s0"}
