"""Exercise the existing transfer, camera and planning boundaries without actuators."""
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from agents.manipulation import saved_task
from agents.manipulation.agent import ManipulationAgent
from agents.vision.agent import VisionAgent
from device_bridges.lerobot.saved_runs import receipt
from orchestrator.state import Mode, OrchestratorState
from tests.unit.test_experiment_library import lab  # noqa: F401


def transfer():
    state = OrchestratorState(mode=Mode.LIVE, run_id="test-run", experiment_id="exp")
    task = dict(task_id="printer-scale-utm-left", revision=12, mode="planning", target="physical")
    state.current_experiment_spec = dict(specimen_id="s1", mtc_task=task, confirm_live_execute=True)
    specimen = state.run_metadata["specimen_result"] = dict(specimen_id="s1")
    payload = saved_task.payload_for(state, task, specimen, {})
    release = [{"target":"place"}, {"target":"open"}, {"action":"detach"},
               {"target":"retreat"}, {"target":"home"}]
    terminal = dict(id="position", type="MtcTransfer", params=dict(destination="utm_platen",
        operation="run", mtc={"branches":[{"stages":release}]}))
    run = dict(id="a"*32, task_id=task["task_id"], mode="planning", revision=12,
        research={**payload["research"], "target":"physical"}, plan_only=False,
        snapshot={"id":task["task_id"], "root":dict(id="seq", type="Sequence", children=[terminal])},
        node_states={"seq":"SUCCESS", "position":"SUCCESS"}, status="SUCCEEDED", finished_at="2026-01-01T10:00:00Z")
    return state, payload, run

async def finish(state, payload, run):
    async def dispatch(ctx, name, request):
        assert name == "lerobot.manipulation.start"
        return dict(receipt(run), ok=True)
    agent = ManipulationAgent()
    response = await saved_task.execute(NS(_call_tool=dispatch), state, None, payload)
    decision = agent._decision(task_id=run["task_id"], response=response,
                               preflight={"status":"pass"}, verification={})
    state.run_metadata["manipulation_result"] = response
    state.run_metadata["robot_task_result"] = agent._robot_task_result(
        state=state, task_id=run["task_id"], payload=payload, response=response, preflight={},
        stage_machine={}, decision=decision, evidence_refs=[], decisions=[])
    return response


@pytest.mark.asyncio
async def test_completed_transfer_allows_camera_not_equipment_or_rollout_calls():
    state, payload, run = transfer()
    response = await finish(state, payload, run)
    assert VisionAgent._post_manipulation_completion_requested(state)
    context = VisionAgent._post_manipulation_context(state)
    ctx = NS(tools=NS(list_tools=lambda: pytest.fail("RS is not a rollout")))
    assert VisionAgent._refresh_rollout_status_for_utm_completion(
        state=state, ctx=ctx, post_place_context=context)["ok"]
    assert state.run_metadata["robot_task_result"]["handoff_status"] == "needs_post_place_vision"
    done = VisionAgent._stop_verified_rollout(state=state, ctx=ctx, completion={"session_id":payload["session_id"]})
    assert done["ok"] and not done["rollout_stop_called"]
    assert response["status"] == "SUCCEEDED"
    assert state.run_metadata["robot_task_result"]["handoff_status"] != "ready_for_equipment"
    state.loop_count += 1
    assert not VisionAgent._post_manipulation_completion_requested(state)


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["no_home", "only_plan", "skipped", "other_run", "other_revision", "missing"])
async def test_task_success_alone_never_proves_release_and_home(bad):
    state, payload, run = transfer()
    if bad == "no_home":
        run["snapshot"]["root"]["children"][0]["params"]["mtc"]["branches"][0]["stages"].pop()
    elif bad == "only_plan":
        run["plan_only"] = True
    elif bad == "skipped":
        run["node_states"]["position"] = "SKIPPED"
    elif bad == "other_run":
        run["research"]["run_id"] = "other"
    elif bad == "other_revision":
        run["revision"] += 1
    elif bad == "missing":
        del run["snapshot"]
    await finish(state, payload, run)
    assert not VisionAgent._post_manipulation_completion_requested(state)


def test_orc_builds_qm_trial_for_this_specimen_only(tmp_path):
    from app.controller import MainController
    from agents.equipment.qm100t_cycle import trial_values
    from utils.equipment_profiles import EquipmentProfileStore
    store = EquipmentProfileStore(tmp_path)
    profile = store.create("Lab press", equipment_module="qm100t")
    store.apply(profile.profile_id)
    controller = MainController.__new__(MainController)
    controller._paths = NS(memory_root=tmp_path)
    controller._state = OrchestratorState(mode=Mode.LIVE, run_id="run1", experiment_id="E1")
    controller._validated_printer_defaults = lambda **kw: dict(printer_model="test", printer_profile="test",
        slicer_profile_hint="test", layer_height_mm=.2, nozzle_diameter_mm=.4, storage="test")
    parameters = dict(x_mm=50., y_mm=50., z_mm=50., speed_mm_min=2., end_displacement_mm=25., load_range_kgf=2000)
    constraints = {"geometry_type":"gyroid", "specimen_size_mm":[50,50,50],
        "qm100t_trial":{"profile_id":profile.profile_id, "confirmed":True, "parameters":parameters, "flow_digest":"a"*64}}
    controller._state.run_metadata["orchestrator_planning_boundary"] = dict(key="run1:design", workcell_review_required=True)
    controller._run_workcell = ("run1:design", dict(size=[50,50,50], experiment_devices={"utm": profile.profile_id},
                                                qm100t_trial=constraints.pop("qm100t_trial")))
    def plan(name):
        return controller._build_planning_spec(base_spec={"specimen_id":name}, constraints=constraints)
    trial = plan("s1")["qm100t_trial"]
    assert trial["parameters"] == parameters
    assert trial_values(parameters, trial["test_no"])["test_no"] == trial["test_no"]
    assert trial == plan("s1")["qm100t_trial"]
    assert trial["test_no"] != plan("s2")["qm100t_trial"]["test_no"]
    assert "test_no" not in controller._run_workcell[1]["qm100t_trial"]
    constraints["specimen_size_mm"] = [50,50,45]
    with pytest.raises(ValueError, match="dimensions"):
        plan("changed")


@pytest.mark.asyncio
async def test_live_review_requires_an_operator_and_matching_profile_flow_and_pending(lab, monkeypatch, tmp_path):
    from dataclasses import replace
    from app import main
    from agents.equipment.qm100t_cycle import ORDER
    from utils.equipment_profiles import EquipmentProfileStore
    c, owner = lab
    monkeypatch.setattr(owner, "_paths", replace(owner._paths, memory_root=tmp_path))
    owner._state.mode = Mode.LIVE
    store = EquipmentProfileStore(owner._paths.memory_root)
    profile = store.create("Custom", equipment_module="qm100t")
    store.apply(profile.profile_id)
    profile_id = profile.profile_id
    flow = {"enabled":True, "profile_id":profile_id, "blocks":[
        {"id":k, "skill":{"skill_id":k, "skill_version":"0.5.0"}} for k in ORDER]}
    monkeypatch.setattr(main, "_equipment_skill_flow_store", lambda: NS(get=lambda key: flow))
    pending = {"purpose":"run_review", "pending_id":"p",
               "request":{"review":{"identity":{"graph_digest":"demo"}},
                          "agreed_inputs":{"specimen_size_mm":[50,50,50]}}}
    monkeypatch.setattr(owner, "_planning_pending_request", lambda: pending)
    parameters = {"end_displacement_mm":25., "speed_mm_min":2., "load_range_kgf":2000}
    path = "/api/experiments/workcell"
    response = c.get(path, params={"pending_id":"p"})
    assert response.status_code == 200
    data = response.json()
    assert data["utm"] and data["size"] == [50,50,50]
    command = {"pending_id":"p", "revision":data["revision"], "parameters":parameters, "confirmed":True}
    assert c.post(path, json={**command,"confirmed":False}).status_code == 409
    assert c.post(path, json=command, headers={"origin":"https://other.invalid"}).status_code == 403
    assert c.post(path, json=command).is_success
    owner.start.assert_not_called()
    from app import workcell_review as wc
    inputs = await wc.for_execution(owner, pending, {"specimen_size_mm":[50,50,50]})
    assert inputs["qm100t_trial"]["parameters"] == {**parameters, "x_mm":50., "y_mm":50., "z_mm":50.}
    assert "confirm_live_execute" not in inputs
    flow["version"] = 2
    with pytest.raises(ValueError):
        await wc.for_execution(owner, pending, {"specimen_size_mm":[50,50,50]})
    assert c.post(path, json=command).status_code == 409
    pending["pending_id"] = "different"
    assert c.post(path, json=command).status_code == 409


@pytest.mark.asyncio
async def test_terminal_rs_task_uses_utm_image_before_equipment(tmp_path):
    from mcp_tools.tool_registry import ToolRegistry
    from tests.unit.test_vision_agent import _CtxStub
    state, payload, run = transfer()
    state.mode = Mode.TEST
    state.current_experiment_spec.update(test_mode_autofill=True, printer_test_path="virtual_bridge",
                                         test_printer_transport="virtual")
    payload["mtc_task"]["target"] = run["research"]["target"] = "isaac"
    payload.update(runtime_mode="test", confirm_live_execute=False)
    await finish(state, payload, run)
    frame = tmp_path / "utm.png"
    frame.write_bytes(b"fixture")
    tools, captures = ToolRegistry(), []
    def capture(request):
        captures.append(request)
        return dict(ok=True, tool="vision.utm_specimen_presence.capture", schema="vision_utm_specimen_presence.v1",
                    status="confirmed", detected=True, source="virtual_utm_bridge", frame_id="post-transfer",
                    topic="/image_utm", confidence=.94, bbox_xyxy=[20,30,90,110], annotated_frame_path=str(frame),
                    raw_frame_path=str(frame), width=160, height=120, run_id=state.run_id, specimen_id="s1",
                    session_id=payload["session_id"])
    tools.register("vision.utm_specimen_presence.capture", capture)
    result = await VisionAgent().run(state, _CtxStub(tools))
    assert len(captures) == 1
    assert result.success, result.summary
    assert state.run_metadata["robot_task_result"]["handoff_status"] == "ready_for_equipment"


@pytest.mark.asyncio
async def test_rs_review_binds_only_verified_task_and_size(lab, tmp_path, monkeypatch):
    from app import main, workcell_review as wc
    from tests.unit.test_device_binding import choose
    from dataclasses import replace
    client, owner = lab
    monkeypatch.setattr(owner, "_paths", replace(owner._paths, memory_root=tmp_path))
    monkeypatch.setattr(owner, "_workcell_review", (None, 0, {}), raising=False)
    choose(tmp_path)
    owner._state.mode = Mode.LIVE
    pending = dict(pending_id="rs", purpose="run_review", request=dict(review={"identity":{"setup_revision":3}},
                   agreed_inputs=dict(specimen_size_mm=[50,50,50])))
    monkeypatch.setattr(owner, "_planning_pending_request", lambda: pending)
    devices = main.app.state.experiment_devices
    snapshot = devices.snapshot()
    snapshot["roles"]["printer"] = dict(policy="fixed", selected="fixed", allowed=["fixed"],
        options=[dict(profile_id="fixed", enabled=True, verified=True, station="printer_left",camera_key="wrist")])
    monkeypatch.setattr(wc, "scale_binding", lambda owner: dict(profile_id="sc",session_id="sess",revision=1))
    monkeypatch.setattr(devices, "snapshot", lambda: snapshot)
    index = [{"id":"printer-scale-utm-left", "revision":12}]
    async def inventory():
        return "live_index", index
    monkeypatch.setattr(wc.device_capabilities, "_inventory", inventory)
    url = "/api/experiments/workcell"
    data = client.get(url+"?pending_id=rs").json()
    assert not data["issues"]
    command = dict(pending_id="rs", revision=data["revision"], confirmed=True)
    assert client.post(url, json=command).status_code == 409
    command["transfer_fit_confirmed"] = True
    assert client.post(url, json=command).status_code == 409
    command["empty_pan_confirmed"] = True
    assert client.post(url, json=command).is_success
    assert (await wc.for_execution(owner, pending, {}))["mtc_task"] == data["task"]
    visible = client.get(url+"?pending_id=rs").json()
    assert visible["revision"] == data["revision"]
    assert visible["reviewed_schedule"] == {"specimens":1,"parallel_printers":1,"first_station":"printer_left"}
    async def offline():
        return "offline_index", index
    monkeypatch.setattr(wc.device_capabilities, "_inventory", offline)
    draft = client.get(url+"?pending_id=rs").json()
    assert draft["preparation_required"] and draft["revision"] != data["revision"]
    assert not draft["issues"] and draft["routes"] == data["routes"]
    command["revision"] = draft["revision"]
    assert client.post(url, json=command).status_code == 409
    command["prepare_rs"] = True
    assert client.post(url, json=command).is_success
    assert (await wc.for_execution(owner, pending, {}))["prepare_rs"]
    from app import rs_startup
    from device_bridges.lerobot import saved_runs
    from unittest.mock import AsyncMock
    inputs = await wc.for_execution(owner, pending, {})
    boundary = {"key":"test-rs"}
    owner._state.run_metadata["orchestrator_planning_boundary"] = boundary
    wc.bind_run(owner, boundary, inputs)
    assert "prepare_rs" not in wc.run_inputs(owner)
    setup = AsyncMock()
    verify = AsyncMock()
    monkeypatch.setattr(rs_startup, "ensure_ready", setup)
    monkeypatch.setattr(saved_runs, "_check_pickup_task", verify)
    monkeypatch.setattr(owner, "_execution_context_for_owner", lambda *a: object())
    monkeypatch.setattr(owner, "_active_safety_sources", lambda: [])
    spec = dict(fabrication_route=draft["routes"][0], mtc_task=draft["task"], specimen_size_mm=draft["size"])
    for flags in ({"execution_policy":{"manipulation":"preflight_only"}}, {"dry_run":True}, {"printer_test_path":"virtual_bridge"}):
        with pytest.raises(rs_startup.PreparationError):
            await rs_startup.before_fabrication(owner, dict(spec, **flags))
        setup.assert_not_awaited()
        wc.bind_run(owner, boundary, inputs)
    with pytest.raises(rs_startup.PreparationError):
        await rs_startup.before_fabrication(owner, spec)
    assert setup.await_args.kwargs["approved"] is True
    verify.assert_not_awaited()
    monkeypatch.setattr(wc.device_capabilities, "_inventory", inventory)
    await rs_startup.before_fabrication(owner, spec)
    assert setup.await_args.kwargs["approved"] is False
    verify.assert_awaited_once()
    index[0]["revision"] += 1
    with pytest.raises(rs_startup.PreparationError):
        await rs_startup.before_fabrication(owner, spec)
    verify.assert_awaited_once()
    assert "reviewed_schedule" not in client.get(url+"?pending_id=rs").json()
    with pytest.raises(ValueError):
        await wc.for_execution(owner, pending, {})
    owner.start.assert_not_called()
