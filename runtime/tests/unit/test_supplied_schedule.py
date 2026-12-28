"""The scheduler only allocates reviewed routes. No test communicates with equipment."""
from copy import deepcopy
import pytest
from experiments.supplied_schedule import plan_next

def inputs():
    candidates = [dict(profile_id=name, station="printer_"+side, resource="printer:"+name,
                       protocol="bambu_lan_v1", enabled=True, verified=True, ready=True, claimed=False, camera_key="wrist", read_only=False,
                       volume=[256,256,260], age_sec=.2, priority=10, revision="rev-"+name)
                  for name,side in (("A","left"), ("B","right"))]
    routes = [dict(printer=c["profile_id"], station=c["station"], camera="wrist",
                   task=dict(task_id="printer-scale-utm-"+c["station"].split("_")[-1],
                             revision=13, mode="planning", target="physical")) for c in candidates]
    return dict(policy=dict(policy="auto", allowed_profile_ids=["A","B"], active_profile_id="A",
                            revisions={c['profile_id']:c['revision'] for c in candidates}),
                routes=routes, candidates=candidates, occupied=[], size=[50]*3, limit=3,
                devices=dict(robot="robot1",utm="press1",scale="scale1"), completed=[])

def test_prefers_unused_then_least_recently_used_printer_and_preserves_policy():
    args=inputs()
    saved=deepcopy(args)
    assert plan_next(**args)['route']['printer']=="A"
    assert args==saved
    args['completed']=['A']
    assert plan_next(**args)['route']==args['routes'][1]
    args['completed'].append('B')
    assert plan_next(**args)['route']==args['routes'][0]
    args['completed'].append('A')
    assert plan_next(**args)['status']=='complete'

@pytest.mark.parametrize("busy", ["utm_platen","robot:robot1","scale:scale1","utm:press1"])
def test_shared_resource_wait(busy):
    args=inputs()
    args['occupied']=[busy]
    assert plan_next(**args)['status']=='waiting'


@pytest.mark.parametrize("busy", ["printer_left", "pickup:printer_left", "printer:A"])
def test_choose_other_lane_and_keep_its_task_and_camera(busy):
    args = inputs()
    args["occupied"] = [busy]
    result = plan_next(**args)
    assert result["status"] == "proposed" and result["dispatch_allowed"] is False
    assert result["route"] == args["routes"][1]
    assert set(result["resources"]) == {"printer:B", "pickup:printer_right", "camera:wrist",
                                        "utm_platen", "utm:press1", "robot:robot1", "scale:scale1", "disposal"}


@pytest.mark.parametrize("overrides", [
    {"enabled": False}, {"verified": False}, {"read_only": True}, {"age_sec": 999},
    {"claimed": True}, {"ready": False}, {"camera_key": "other"}, {"revision": "changed"},
    {"volume": [40, 256, 256]}, {"station": "printer_right"}, {"protocol": "other"}
])
def test_unavailable_candidate_never_selected(overrides):
    args = inputs()
    args["candidates"][0].update(overrides)
    assert plan_next(**args)["route"]["printer"] == "B"
    args["policy"]["policy"] = "fixed"
    assert plan_next(**args)["status"] == "waiting"


@pytest.mark.parametrize("task", [
    {"revision": 0}, {"revision": True}, {"target": "isaac"}, {"mode": "simulation"},
    {"task_id": "printer-scale-utm-right"}, {"task_id": "utm-pick-auto"},
])
def test_exclude_wrong_task(task):
    args = inputs()
    args["routes"][0]["task"].update(task)
    args["policy"]["allowed_profile_ids"] = ["A"]
    assert plan_next(**args)["status"] == "waiting"


def test_priority_breaks_ties_and_each_run_rebalances_from_fresh_health():
    args = inputs()
    args["candidates"][1]["priority"] = 1
    assert plan_next(**args)["route"]["printer"] == "B"
    args["completed"] = ["B"]
    assert plan_next(**args)["route"]["printer"] == "A"
    args["candidates"][0]["claimed"] = True
    assert plan_next(**args)["route"]["printer"] == "B"
    args["occupied"] = ["camera:wrist"]
    assert plan_next(**args)["status"] == "waiting"


def test_rejects_invalid_series_arguments_and_client_provided_completions():
    from app.supplied_schedule import Request

    for change in ({"size": [0, 50, 50]}, {"size": [50, 50, float("inf")]},
                   {"run_ids": ["same", "same"]}, {"run_ids": ["../x"]}, {"limit": True},
                   {"completed": ["A"]}, {"run_ids": ["one", "two", "three", "four"]}):
        with pytest.raises(ValueError):
            Request(**{**dict(size=[50] * 3, limit=3, run_ids=[]), **change})


@pytest.fixture
def lab(tmp_path, monkeypatch, handoff_no_external):
    from types import SimpleNamespace as NS
    from app import supplied_schedule as s
    from orchestrator.state import OrchestratorState, Mode

    args = inputs()
    state = OrchestratorState(run_id="draft", experiment_id="exp", mode=Mode.LIVE)
    owner = NS(_paths=NS(memory_root=tmp_path), _deps=NS(run_root=tmp_path/"runs"),
               _run_starting=False, _admitting_execution=False, _planning_handoff_active=lambda: False,
               _run_task=None, _planning_request_lock=NS(locked=lambda: False), _state=state)
    snap = dict(roles=dict(robot=dict(policy_matches=True)), revision="rev")
    service = NS(current=lambda: owner, snapshot=lambda: snap, busy=lambda: False, paired=lambda key: True)
    scale = dict(profile_id="scale1", revision=1, session_id="session-1")
    view = dict(routes=args["routes"], cas_scale=scale, preparation_required=False, flow_digest="flow",
                removal=dict(task_id="utm-pick-auto", mode="planning", target="physical", revision=2),
                removal_identity=dict(task_id="utm-pick-auto", revision=2, task_sha256="a"*64, xml_sha256="b"*64))
    manager = NS(config=NS(profile=lambda key: NS(profile_id=key, enabled=True, read_only=False, verified=True)))
    owner._bound_printer = lambda assignment: manager
    async def inspect(owner, proposal, *params):
        proposal.update(view)
    monkeypatch.setattr(s.workcell_review, "selection", lambda path: dict(robot="robot1", utm="press1"))
    monkeypatch.setattr(s.workcell_review, "scale_binding", lambda owner: scale)
    monkeypatch.setattr(s.workcell_review, "requirements", lambda owner: (True, True))
    monkeypatch.setattr(s.workcell_review, "_inspect", inspect)
    monkeypatch.setattr(s.workcell_camera, "choice", lambda owner: dict(target_digest="d" * 64))
    monkeypatch.setattr(s.dispatch, "snapshot", lambda m: args["policy"])
    def read(m, profile, claims):
        assert claims is None
        return next(row for row in args["candidates"] if row["profile_id"] == profile.profile_id)
    monkeypatch.setattr(s.dispatch, "candidate", read)
    verified = []
    async def check(binding):
        verified.append(binding.task_id)
    status = dict(active_run=None, backend=dict(ready=True, busy=False, environment="physical",
                  connected=True, recovery_required=False, mode="planning", execution_recovery=dict(home_hold=True)))
    async def request(method, path, target):
        assert (method, path, target) == ("GET", "/status", "physical")
        return status
    monkeypatch.setattr(s.saved_runs, "_check_pickup_task", check)
    monkeypatch.setattr(s.saved_runs, "_request", request)
    return NS(api=s, service=service, recordings=verified, state=state, view=view, status=status, owner=owner,
              cell=s.Workcell(tmp_path), command=s.Request(size=[50] * 3, limit=3, run_ids=[]))


@pytest.mark.asyncio
async def test_local_api_proposes_without_actuation_and_rejects_untrusted_claims(lab):
    from fastapi import FastAPI
    from app.experiment_library import router
    import httpx

    app = FastAPI()
    app.state.experiment_devices = lab.service
    app.include_router(router)
    path = "/api/experiments/workcell/supplied-schedule"
    payload = lab.command.model_dump()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        assert (await client.post(path, json={**payload, "completed": ["A"]})).status_code == 422
        assert (await client.post(path, json=payload, headers={"Origin": "https://foreign"})).status_code == 403
        response = await client.post(path, json=payload)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["status"] == "proposed" and result["route"]["printer"] == "A"
    assert result["removal"] == lab.view["removal"] and result["non_actuating"] is True
    assert sorted(lab.recordings) == ["printer-scale-utm-left", "printer-scale-utm-right"]
    assert not lab.cell.path.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked", ["pause", "running", "unknown", "hold", "service", "camera", "removal",
                                     "intervening", "experiment", "stale_scale", "manual", "active_motion"])
async def test_no_next_proposal_while_incomplete_or_changed(lab, blocked, monkeypatch):
    if blocked == "pause":
        lab.state.is_paused = True
    elif blocked == "running":
        lab.owner._run_starting = True
    elif blocked == "unknown":
        lab.command.run_ids.append("unknown")
    elif blocked == "hold":
        lab.state.run_metadata["guardian_recovery_wait"] = dict(status="waiting")
    elif blocked == "service":
        lab.service.busy = lambda: True
    elif blocked == "camera":
        monkeypatch.setattr(lab.api.workcell_camera, "choice", lambda owner: None)
    elif blocked == "removal":
        lab.view["removal_identity"]["revision"] += 1
    elif blocked == "intervening":
        snapshots = iter([lab.service.snapshot(), dict(revision="changed")])
        lab.service.snapshot = lambda: next(snapshots)
    elif blocked == "experiment":
        lab.state.stage = lab.api.Stage.MANIPULATION
    elif blocked == "stale_scale":
        monkeypatch.setattr(lab.api.workcell_review, "scale_binding", lambda owner: {})
    elif blocked == "manual":
        lab.cell.begin_manual("lerobot.rollout.start")
    elif blocked == "active_motion":
        lab.status["active_run"] = {"id": "in_progress"}
    result = await lab.api.preview(lab.service, lab.command)
    assert result["status"] == "waiting" and "route" not in result and result["dispatch_allowed"] is False


def _archive(lab, rid, profile, when, *, cleared=True):
    """Build a private single-cycle receipt and claims journal in the test sandbox."""
    import json
    from orchestrator.approval_binding import fingerprint

    root = lab.owner._deps.run_root / rid
    key = "specimen-" + rid
    proof = dict(run_id=rid, experiment_id="e-" + rid, loop=0, cycles=1, specimen_id=key, csv_sha256="c"*64)
    outcome = dict(schema=lab.api.result_continuation.SCHEMA, identity=proof, stage="complete",
                   evidence=dict(test_no=rid, guardian_sha256="a"*64, mass_sha256="b"*64,
                                 clearance_session="clear-" + rid),
                   completed=["analysis", "knowledge", "bo"], decision="continue", timestamp=when)
    out = root / "recovery/results.json"
    out.parent.mkdir(parents=True)
    out.write_text(json.dumps(dict(body=outcome, digest=fingerprint(outcome))))
    out.chmod(0o600)
    action = dict(run_id=rid, cycle=0, specimen_id=key, stage="spc", operation="print", attempt=1, digest="d-" + rid)
    binding = dict(action=action, printer_profile_id=profile, revision="rev-" + profile, resource="printer:" + profile,
                   station=next(r["station"] for r in inputs()["routes"] if r["printer"] == profile))
    assert lab.cell.reserve(action, binding)["dispatch"]
    job = "job-" + rid
    lab.cell.record(action, dict(task_id=job))
    lab.cell.reconcile(action, dict(task_id=job, resource=binding["resource"], terminal=True, cleared=cleared))
    part = dict(run_id=rid, specimen_id=key, loop_id=0, existing_specimen=True, device_assignment=binding,
                print_result=dict(existing_specimen=True, post_print_action="lower_bed", published=True,
                                  print_body_skipped=True, post_publish_status=dict(task_id=job)),
                fabrication_report=dict(digital_thread=dict(geometry_request=dict(specimen_size_mm=[50]*3))))
    agent = root/"runtime/loops/loop-000001/specimen_agent/attempt-000001"
    agent.mkdir(parents=True)
    manifest = dict(run_id=rid, experiment_id="e-" + rid, specimen_id=key, loop_index=0, agent="specimen_agent",
                    stage="specimen", status="completed")
    (agent/"manifest.json").write_text(json.dumps(manifest))
    (agent/"result.json").write_text(json.dumps(dict(status="completed", data=dict(specimen_result=part))))
    return out


@pytest.mark.asyncio
async def test_verified_three_run_series_rechecks_read_only_and_stops_at_three(lab):
    async def plan():
        original = lab.cell.path.read_bytes()
        answer = await lab.api.preview(lab.service, lab.command)
        assert lab.cell.path.read_bytes() == original
        return answer

    _archive(lab, "right", "B", "2026-12-22T11:00:00Z")
    lab.command.run_ids = ["right"]
    next_run = await plan()
    assert next_run["route"]["printer"] == "A" and next_run["ordinal"] == 2
    _archive(lab, "left", "A", "2026-12-22T12:00:00Z")
    lab.command.run_ids.insert(0, "left")   # Use actual completion sequence, not client preference.
    next_run = await plan()
    assert next_run["route"]["printer"] == "B" and next_run["ordinal"] == 3
    _archive(lab, "right2", "B", "2026-12-22T13:00:00Z")
    lab.command.run_ids.append("right2")
    final = await plan()
    assert final["status"] == "complete" and final["completed"] == 3 and "route" not in final
    assert len(lab.recordings) == 4  # No live request for a fourth job.


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["tampered", "mismatch", "unreleased", "unknown", "other_job"])
async def test_unverified_archive_can_never_advance(lab, change):
    out = _archive(lab, "r1", "A", "2026-12-22T11:00:00Z", cleared=change != "unreleased")
    lab.command.run_ids = ["r1"]
    if change == "tampered":
        out.write_text(out.read_text().replace('"continue"', '"stop"'))
    if change == "mismatch":
        lab.command.size = [40] * 3
    if change == "unknown":
        lab.command.run_ids.append("r2")
    if change == "other_job":
        with lab.cell.transaction() as db:
            db.execute("UPDATE claims SET task_id = 'other-job'")
    result = await lab.api.preview(lab.service, lab.command)
    assert result["status"] == "waiting" and result["reason"] == "UNVERIFIED_SERIES_RUN"
    assert not lab.recordings


@pytest.mark.asyncio
async def test_fresh_printer_claim_blocks_lane_without_modifying_claims(lab):
    action = dict(run_id="other", cycle=0, specimen_id="p", stage="manual", operation="publish", attempt=1, digest="i")
    assert lab.cell.reserve(action, dict(printer_profile_id="A", revision=1, resource="printer:A",
                                         station="printer_left"))["dispatch"]
    before = lab.cell.path.read_bytes()
    plan = await lab.api.preview(lab.service, lab.command)
    assert plan["route"]["printer"] == "B" and before == lab.cell.path.read_bytes()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["pass", "occupied", "wrong_size", "stale", "changed_task", "different_target", "revoked"])
async def test_next_choice_is_bound_to_the_normal_orc_and_rechecked_at_execution(lab, monkeypatch, tmp_path, change):
    await _scheduled_review(lab, monkeypatch, tmp_path, change, repeat=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["pass", "occupied", "changed_task", "revoked"])
async def test_same_chat_plan_keeps_schedule_and_rechecks_live_changes(lab, monkeypatch, tmp_path, change):
    await _scheduled_review(lab, monkeypatch, tmp_path, change, repeat=True)


async def _scheduled_review(lab, monkeypatch, tmp_path, change, *, repeat):
    import app
    import json
    from dataclasses import replace
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock, Mock
    from app import bootstrap, workcell_review as wc
    from orchestrator.state import Mode
    from tests.unit.test_planning_dialogue import response
    from utils.runtime_paths import current_paths

    paths = replace(current_paths(), run_root=tmp_path / "runs", memory_root=tmp_path,
                    artifact_root=tmp_path/"artifacts", log_root=tmp_path/"logs")
    c = bootstrap.load_runtime(paths=paths)
    c._state.mode = Mode.LIVE
    c.planning_snapshot()
    c._handoff_planning_to_design = AsyncMock(return_value={"ok": True})
    manager = lab.owner._bound_printer(None)
    manager.config.profiles = {
        r["printer"]: NS(profile_id=r["printer"], station=r["station"], label="Lab-" + r["printer"],
                         enabled=True, verified=True, revision=7, read_only=False)
        for r in lab.view["routes"]
    }
    manager.for_profile = lambda profile: NS(save_bed_clear_evidence=Mock())
    lab.service.current = lambda: c
    c._bound_printer = lambda assignment: manager
    mock_app = NS(state=NS(experiment_devices=lab.service))
    monkeypatch.setattr(app, "main", NS(app=mock_app, controller=c, _printer_bridge_manager=lambda: manager), raising=False)
    monkeypatch.setattr(lab.api.dispatch, "manual_clearance", lambda manager: None)
    _archive(lab, "first", "B", "2026-12-22T11:00:00Z")
    lab.command.run_ids.append("first")
    plan = await lab.api.preview(lab.service, lab.command)
    assert plan["status"] == "proposed" and plan["route"]["printer"] == "A" and plan["ordinal"] == 2
    if change == "stale":
        plan["reference"]["proposal_sha256"] = "f" * 64
    lab.view.update(task=lab.view["routes"][0]["task"], utm="QM100T",
                    stages=["design", "specimen", "vision", "manipulation", "equipment",
                            "analysis", "knowledge", "bo", "guardian"])
    size = 40 if change == "wrong_size" else 50
    dims = f"{size}×{size}×{size} mm"
    message = "기존 시편 1개 압축시험 " + dims + " 미출력 하강 검토"
    restatement = "미출력 하강부터 동일한 조건으로 다시 검토해줘"
    key = c._planning_session_id
    async def classify(*args, **kwargs):
        return dict(intent="plan_active_workflow" if kwargs["message"] in (message, restatement) else "confirm_pending")
    async def reply(*, prompt):
        packet = json.loads(prompt)
        if packet["message"] == message:
            assert packet["scheduled_pickup"] == dict(label="Lab-A", station="printer_left", ordinal=2)
            assert "execute" not in packet["allowed_actions"]
            updates = [dict(field="goal", value="압축시험", source_quote="압축시험"),
                       dict(field="specimen_size_mm", value=[size]*3, source_quote=dims)]
            return response("review", "Lab-A에서 시편 1개 압축시험을 검토합니다.", updates), "ok"
        if packet["message"] == restatement:
            assert packet["admission_status"]["missing_inputs"] == []
            assert packet["agreed_inputs"] == req["agreed_inputs"]
            return response("review", "기존 계획을 유지합니다."), "ok"
        return response("execute", "계획대로 진행합니다."), "ok"
    monkeypatch.setattr("app.control.dialogue.classify_chat_request", classify)
    monkeypatch.setattr(c, "_complete_live_planning_prompt", reply)
    turn = c.planning_message(message=message, session_id=key, constraints={"supplied_schedule": plan["reference"]})
    if change == "stale":
        with pytest.raises(ValueError, match="Refresh the schedule"):
            await turn
        assert not c._planning_pending_request()
        return
    review = await turn
    c._handoff_planning_to_design.assert_not_awaited()
    if change == "wrong_size":
        assert not review["ok"]
        return
    assert review["ok"], review.get("message")
    pending = c._planning_pending_request()
    req = pending["request"]
    assert req["agreed_inputs"]["requested_printer"]["profile_id"] == "A"
    assert req["supplied_schedule"] == plan["reference"]
    assert req["review"]["settings"]["start_print_on_dispatch"] is False
    assert req["review"]["settings"]["specimen_count"] == 1
    assert req["review"]["settings"]["design_stl"] == "reference_only"
    monkeypatch.setattr(wc, "existing_printer_target", lambda owner: "B" if change == "different_target" else "A")
    if change == "different_target":
        with pytest.raises(ValueError, match="Lower Bed"):
            await wc.preview(c, pending["pending_id"])
        return
    view = await wc.preview(c, pending["pending_id"])
    assert view["routes"] == [plan["route"]] and view["supplied_schedule"]["ordinal"] == 2
    await wc.confirm(c, wc.Confirmation(
        pending_id=pending["pending_id"], revision=view["revision"], specimens=1, parallel_printers=1,
        confirmed=True, empty_bed_confirmed=True, transfer_fit_confirmed=True, empty_pan_confirmed=True,
        first_station=plan["route"]["station"], removal_confirmed=True, camera_restart_confirmed=True,
        parameters=dict(speed_mm_min=50., end_displacement_mm=35., load_range_kgf=2000),
        next_design=dict(cell_size_bounds_mm=[5., 10.], wall_thickness_bounds_mm=[.6, 1.2])))
    if repeat:
        original = deepcopy(c._workcell_review)
        bound = dict(message=restatement, session_id=key, expected_pending_id=pending["pending_id"])
        altered = dict(plan["reference"], proposal_sha256="0" * 64)
        with pytest.raises(ValueError, match="different supplied specimen schedule"):
            await c.planning_message(**bound, constraints={"supplied_schedule": altered})
        echo = {"supplied_schedule": plan["reference"]} if change in {"pass", "changed_task"} else {}
        reply = await c.planning_message(**bound, constraints=echo)
        assert reply["ok"], reply.get("message")
        assert c._planning_pending_request() == pending
        assert c._workcell_review == original
        c._handoff_planning_to_design.assert_not_awaited()
    if change == "occupied":
        lab.cell.begin_manual("lerobot.rollout.start")
    if change == "revoked":
        monkeypatch.setattr(wc, "requirements", lambda owner: (False, False))
    if change == "changed_task":
        lab.view["routes"][0]["task"]["revision"] += 1
    result = await c.planning_message(message="확인한 계획대로 진행", session_id=key,
                                      expected_pending_id=pending["pending_id"])
    if change != "pass":
        assert not result["ok"]
        c._handoff_planning_to_design.assert_not_awaited()
        return
    assert result["ok"], result.get("message")
    c._handoff_planning_to_design.assert_awaited_once()
    handoff = c._handoff_planning_to_design.await_args.kwargs
    assert handoff["constraints"]["requested_printer"]["profile_id"] == "A"
    assert "supplied_schedule" not in handoff["constraints"]
    data = handoff["workcell_inputs"]
    assert data["schedule"]["routes"] == [plan["route"]]
    assert data["schedule"]["width"] == data["schedule"]["limit"] == 1
    assert data["supplied_schedule"]["ordinal"] == 2
    assert data["next_design"]["output"] == "design_only"
    assert data["next_design"]["sampling"] == {"policy": "per_run_v1"}


@pytest.mark.asyncio
async def test_waiting_schedule_keeps_controller_evidence_without_dispatch(lab,monkeypatch):
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock
    from experiments.device_selection import RS
    from device_bridges.lerobot import owner_status, task_console
    link=dict(phase="handoff_required",restored=True,running=dict(left=0,right=7))
    current=AsyncMock(return_value=link)
    monkeypatch.setattr(owner_status,"current_recovery",current)
    monkeypatch.setattr(lab.api.workcell_review,"selection",lambda path:dict(robot=RS,utm="press1"))
    lab.status["backend"].update(ready=False, execution_recovery=dict(state="fault",message="old error"))
    plan=await lab.api.preview(lab.service,lab.command)
    assert plan["status"]=="waiting" and plan["reason"]=="ROBOT_NOT_READY" and not plan["dispatch_allowed"]
    assert plan["robot_recovery"]==link and "오른팔" in plan["note"]
    monkeypatch.setattr(task_console,"_read",AsyncMock(return_value=deepcopy(lab.status)))
    req=NS(app=NS(state=NS(experiment_devices=lab.service)))
    data=await task_console.b601_task_console_status(req)
    detail=data["backend"]["execution_recovery"]
    assert detail["link_recovery"]==link and detail["controller_message"]=="old error"
    assert detail["message"]==plan["note"] and detail["state"]=="fault"
    assert not data["backend"]["ready"]
    assert current.await_count==2


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["off_home", "home", "stale", "owner_changed", "busy", "holding", "one_degree", "gripper", "malformed"])
async def test_home_diagnosis_never_issues_an_experiment_permit(lab, monkeypatch, case):
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock
    import math
    from experiments.device_selection import RS
    from device_bridges.lerobot import owner_status, task_console
    b = lab.status["backend"]
    b.update(execution_recovery=dict(state="ready", message="ready"), unresolved=False)
    pair = dict(left="A", right="B")
    provider = NS(can_status=lambda: dict(ready=True, pair=pair))
    lab.owner._deps.agent_context = NS(tools=NS(resource=lambda key: NS(rebot_provider=provider)))
    monkeypatch.setattr(lab.api.workcell_review, "selection", lambda path: dict(robot=RS, utm="press1"))
    monkeypatch.setattr(owner_status, "controller", lambda *_: dict(
        owner="registered_controller", controller_pid=101, fault="", joint_samples=14))
    def sides(fn):
        return {side: fn() for side in pair}
    data = dict(controller_running=True, pid=101, adapter_serials=pair, enabled=True, gravity_ready=True,
                planning_support=True, fault="", released_sides=[], side_errors={}, feedback_errors={},
                local_trajectory=False, recovery=dict(busy=False), tracking=sides(lambda: False),
                teaching=sides(lambda: dict(phase="HOLD")), isolated_motors=sides(list),
                commanded_velocity=sides(lambda: [0.] * 6), raw=sides(lambda: [0.] * 6 + [7.03]),
                last_submitted_arm_rad=sides(lambda: [0.] * 6))
    data["raw"]["left"][4:6] = [math.radians(2.65), math.radians(-4.86)]
    if case == "owner_changed":
        data["pid"] = 102
    elif case == "home":
        b["execution_recovery"]["home_hold"] = True
    elif case == "busy":
        b["busy"] = True
    elif case == "holding":
        b["attachment"] = "specimen"
    elif case == "one_degree":
        data["raw"]["left"][4:6] = [math.radians(1), math.radians(-1)]
    elif case == "gripper":
        data["raw"]["left"][:6] = [0.] * 6
    elif case == "malformed":
        data["raw"]["right"][0] = float("nan")
    def sample(_):
        assert case not in {"busy", "home", "holding"}
        if case == "stale":
            raise ValueError("expired")
        return data
    monkeypatch.setattr(owner_status, "snapshot", sample)
    before = deepcopy(lab.status)
    plan = await lab.api.preview(lab.service, lab.command)
    monkeypatch.setattr(task_console, "_read", AsyncMock(return_value=deepcopy(lab.status)))
    request = NS(app=NS(state=NS(experiment_devices=lab.service)))
    fetched = await task_console.b601_task_console_status(request)
    result = fetched["backend"]["execution_recovery"]
    assert before == lab.status
    assert not plan["dispatch_allowed"] and plan["non_actuating"]
    assert result.get("home_hold") is (True if case == "home" else None)
    assert result["state"] == "ready" and fetched["backend"]["ready"]
    if case == "off_home":
        assert result["home_offsets"] == plan["home_offsets"]
        assert result["message"] == plan["note"] and "왼팔 6축" in plan["note"]
        assert [x["measured_deg"] for x in result["home_offsets"]] == [2.65, -4.86]
        assert result["controller_message"] == "ready"
    else:
        assert "home_offsets" not in plan and "home_offsets" not in result
    if case == "home":
        assert "note" not in plan and result["message"] == "ready"
    else:
        assert plan["status"] == "waiting" and plan["reason"] == "ROBOT_NOT_READY"


@pytest.mark.asyncio
async def test_printer_checks_overlap_read_only_robot_status(lab, monkeypatch):
    import asyncio

    started = asyncio.Event()
    status_started = asyncio.Event()

    async def check(binding):
        started.set()
        await status_started.wait()

    async def request(method, path, target):
        assert (method, path, target) == ("GET", "/status", "physical")
        status_started.set()
        await started.wait()
        return lab.status

    monkeypatch.setattr(lab.api.saved_runs, "_request", request)
    monkeypatch.setattr(lab.api.saved_runs, "_check_pickup_task", check)
    proposal = await asyncio.wait_for(lab.api.preview(lab.service, lab.command), timeout=3)
    assert proposal["status"] == "proposed"
