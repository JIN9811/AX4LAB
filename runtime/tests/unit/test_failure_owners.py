"""Device owner review must work outside the original failing operation."""
import json
import os
import time
import threading
from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock

import pytest

from agents.core.orchestrator import error_recovery as er
from agents.manipulation.can_link import RS
from experiments.workcell import Workcell, Busy
from orchestrator.state import Mode, Stage, OrchestratorState


def case():
    state = OrchestratorState(run_id="R", experiment_id="E", mode=Mode.LIVE, stage=Stage.VISION,
        current_experiment_spec=dict(specimen_id="P", experiment_devices={"robot":RS,"utm":"press"}))
    gate = dict(run_id="R", experiment_id="E", loop_id=0, stage="vision", agent="vision_agent",
                gate_id="G", decision="error", phase="exception", reason_code="NOT_SEEN_BEFORE")
    return state, gate


@pytest.mark.parametrize("op", ["transfer", "measure", "remove", "future_task"])
def test_can_uses_the_last_closed_step_only(tmp_path,op):
    s,_=case()
    cell=Workcell(tmp_path)
    t=cell.begin(s,"manipulation")
    s.is_paused=True
    with cell.transaction() as db:
        db.execute("UPDATE cell_steps SET operation=?", (op,))
    t.update(operation=op,status="unknown")
    s.run_metadata["workcell"]=t
    with pytest.raises(Busy):
        cell.reserve_link_preparation(s)
    cell.finish(t,"unknown")
    held=cell.occupied()
    key=cell.reserve_link_preparation(s)
    with pytest.raises(Busy):
        cell.reserve_link_preparation(s)
    assert cell.record_manual(key,{"not_dispatched":True})
    assert held == cell.occupied()
    t["id"]="wrong"
    with pytest.raises(Busy):
        cell.reserve_link_preparation(s)


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["exception","workcell","pre","post"])
async def test_unknown_fault_all_active_owners_parallel(monkeypatch,phase):
    s,g=case()
    g.update(phase=phase, decision="error" if phase=="exception" else "block")
    meet=threading.Barrier(2,timeout=1)
    def inspect(scope,read):
        meet.wait()
        return read()
    agents={"a":NS(inspect_failure=inspect),"b":NS(inspect_failure=inspect),"c":NS()}
    registry=NS(active_names=lambda:list(agents), get=agents.__getitem__)
    def failed():
        raise OSError("private")
    readers={"failure.a":lambda:{"status":"retained"},"failure.b":failed}
    ctx=NS(tools=NS(resource=readers.get))
    choose=AsyncMock(return_value={"action":"reconcile","diagnosis":"ok"})
    monkeypatch.setattr(er,"choose",choose)
    rec=await er.review(ctx,s,g,registry=registry)
    assert rec["status"]=="reviewed"
    owners=rec["evidence"]["device_owners"]
    assert owners=={"a":{"status":"retained"},"b":{"status":"unavailable","error_type":"OSError"}}
    assert choose.await_args.args[1]["device_owners"]==owners
    assert rec["offered"]==["reconcile"]
    assert await er.review(ctx,s,g,registry=registry) is rec
    choose.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_wrong_run_stopped_or_virtual_probes():
    s,g=case()
    r=Mock()
    with pytest.raises(ValueError):
        await er.review(None,s,dict(g,run_id="different"),registry=r)
    s.stop_requested=True
    assert not await er.review(None,s,g,registry=r)
    s.stop_requested=False
    s.mode=Mode.TEST
    assert not await er.inspect_owners(None,s,r)
    r.active_names.assert_not_called()


@pytest.mark.parametrize("change",["ok","stale","pair","pid","absent"])
def test_existing_controller_identity_is_not_a_foreign_session(tmp_path,change):
    import fcntl
    from device_bridges.lerobot import owner_status
    path=tmp_path/"can-owner.lock"
    pair={"left":"L","right":"R"}
    d=dict(pid=os.getpid(), timestamp=time.time(), controller_running=True, raw={},
           adapter_serials=pair, lifecycle="session_v1",fault="No such device")
    if change=="pid":d["pid"]+=1
    if change=="stale":d["timestamp"]-=10
    if change=="pair":d["adapter_serials"]={}
    (tmp_path/"hardware-sink-status.json").write_text(json.dumps(d))
    p=NS(paths=NS(state_root=tmp_path))
    with path.open("wb") as lock:
        if change!="absent":
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        result=owner_status.controller(p,{"pair":pair,"ready":False})
    if change=="ok":
        assert result["owner"]=="registered_controller"
        assert result["controller_pid"]==os.getpid()
        assert result["joint_samples"]==0
    else:
        assert result["owner"]==("free" if change=="absent" else "unverified")


@pytest.mark.asyncio
async def test_program_preparation_not_tied_to_disposal(monkeypatch):
    from app import run_programs as rp
    from agents.manipulation import can_link
    s,_=case()
    s.is_paused=True
    s.run_metadata["workcell"]=dict(id="id",run_id="R",loop_id=0,specimen_id="P",
        operation="transfer",resources=["robot:"+RS],status="unknown")
    services=NS(controller=NS(_state=s),_plc_bridge_service=lambda:NS(status=lambda:{}))
    monkeypatch.setattr(rp,"read",lambda *a:(s,"future_checkpoint","version",{}))
    monkeypatch.setattr(rp,"idle",lambda c:True)
    monkeypatch.setattr(rp,"models",AsyncMock(return_value={"ready":True}))
    read=AsyncMock(return_value={"ready":False})
    monkeypatch.setattr(can_link,"prepare",read)
    result=await rp.programs(services,"R")
    assert result["programs"]["can"]["ready"] is False
    assert read.await_args.args[-1] is None


@pytest.mark.asyncio
async def test_real_owners_do_not_repeat_completed_equipment_or_move_a_disconnected_arm():
    from agents.manipulation.agent import ManipulationAgent
    from agents.equipment.agent import LabEquipmentAgent
    from agents.vision.agent import VisionAgent
    from agents.registry import AgentRegistry
    registry=AgentRegistry()
    for cls in (ManipulationAgent, LabEquipmentAgent, VisionAgent):
        registry.register(cls())
    s,_=case()
    latest=Mock(return_value=dict(identity=dict(run_id="R",specimen_id="P"),profile_id="press",
                                  status="completed",execution_id="test"))
    sources={"failure.manipulation_agent":lambda:dict(links_ready=False,owner="registered_controller",
                joint_samples=0),"failure.vision_agent":lambda:dict(status="running",managed=True),
             "failure.equipment_agent":latest}
    ctx=NS(tools=NS(resource=sources.get))
    result=await er.inspect_owners(ctx,s,registry)
    assert result["manipulation_agent"]["next_action"]=="reconnect_existing_owner"
    assert result["vision_agent"]["next_action"]=="check_frame"
    assert result["equipment_agent"]["next_action"]=="preserve_result"
    latest.assert_called_once_with(run_id="R",profile_id="press")
    latest.return_value["identity"]["specimen_id"]="other"
    assert (await er.inspect_owners(ctx,s,registry))["equipment_agent"]=={"status":"no_matching_record"}


def test_passive_parameter_replies_are_not_commands(monkeypatch):
    import socket
    import struct
    from device_bridges.lerobot import owner_status as obs

    def frame(mid, value, index=0x7019, base=0x910000fd, size=8):
        return struct.pack("=IB3xIf", base | (mid << 8), size, index, value)

    queue = iter([b"", frame(7, 2, index=0x7005), frame(7, 2, size=5),
                  frame(7, 2, base=0x910000fe), frame(7, 2, base=0x920000fd),
                  frame(7, float("nan")), frame(0, 2), frame(8, 2),
                  *(frame(i, i/10) for i in range(1, 7)), frame(7, -.052232)])

    class Listen:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def bind(self, value): assert value == ("can1",)
        def settimeout(self, t): assert 0 < t <= .1
        def recv(self, n): return next(queue)

    monkeypatch.setattr(socket, "socket", lambda *_: Listen())
    read = obs._positions("can1")
    assert read["arm_rad"] == [.1, .2, .3, .4, .5, .6]
    assert read["gripper_native_rad"] == -.052232


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("change", ["ok", "busy", "ready", "expired", "no_reply", "links",
                                    "new_owner", "restored", "absent", "offline", "duplicate"])
def test_native_observation_keeps_fault_and_joint_count(monkeypatch, side, change):
    from device_bridges.lerobot import owner_status as obs
    from agents.manipulation.agent import ManipulationAgent
    other = "left" if side == "right" else "right"
    links = dict(pair={side:"A", other:"B"}, ready=change != "offline",
                 adapters=[dict(interface="can1", serial="A", up=True),
                           dict(interface="can0", serial="B", up=True)])
    if change == "duplicate":
        links["adapters"].append(links["adapters"][0])
    can = Mock(side_effect=[links, dict(links, ready=change!="links")])
    backend = dict(busy=change=="busy", ready=change=="ready", execution_recovery=dict(state="fault"))
    tasks = dict(connected=True, status=dict(backend=backend, active_run=None))
    p = NS(can_status=can, service_status=lambda:dict(services=dict(tasks=tasks)))
    owner = dict(owner="registered_controller",controller_pid=55,joint_samples=7,fault="retained")
    monkeypatch.setattr(obs, "controller", Mock(side_effect=[
        dict(owner), dict(owner, controller_pid=56 if change=="new_owner" else 55)]))
    state = dict(pid=55, adapter_serials=links["pair"], timestamp=time.time(),
                 feedback_errors={side:"Gripper encoder turn unresolved"}, raw={other:[.1]*7})
    latest = dict(state, feedback_errors={}) if change=="restored" else state
    monkeypatch.setattr(obs,"snapshot",Mock(side_effect=[state,latest]))
    sample = dict(arm_rad=[.2]*6,gripper_native_rad=-.052,observed_at=time.time()-(5 if change=="expired" else 0))
    listen = Mock(return_value=None if change=="absent" else sample,
                  side_effect=TimeoutError if change=="no_reply" else None)
    monkeypatch.setattr(obs,"_positions",listen)
    result = ManipulationAgent.inspect_failure(dict(devices=dict(robot=RS)), lambda:obs.read(p))
    assert result["joint_samples"] == 7 and result["fault"] == "retained"
    if change=="ok":
        listen.assert_called_once_with("can1")
        assert result["native_observation"][side]["gripper_turn"]=="unresolved"
        assert not result["ready"] and result["next_action"]=="verify_controller_feedback"
        assert len(json.dumps(result,allow_nan=False)) <= 1536
    else:
        assert "native_observation" not in result
        if change in ("ready","busy","offline","duplicate"):
            listen.assert_not_called()


@pytest.mark.parametrize("change", ["ok", "stale", "duplicate", "busy", "phase", "owner", "switched",
                                   "camera_off", "wrong_side", "malformed", "nonfinite", "wrong_worker"])
def test_match_only_current_optical_observations(tmp_path,change):
    from device_bridges.lerobot.owner_status import _wrist_estimate
    folder = tmp_path/".runtime/grasp-search"
    folder.mkdir(parents=True)
    p = NS(paths=NS(runtime_root=tmp_path))
    now = time.time()
    cam = dict(state="error" if change=="camera_off" else "streaming",in_use=False,last_frame_at=now)
    status = dict(timestamp=now,camera_status=dict(cameras={"d405_left":cam}),busy=change=="busy",worker_pid=2)
    (folder/"status.json").write_text(json.dumps(status))
    row = dict(frames=3,side="right" if change=="wrong_side" else "left",worker_pid=3 if change=="wrong_worker" else 2,
               controller_pid=56 if change=="owner" else 55,diagnostic_only=change!="switched",native_rad=-.052,
               frame_time=now-(5 if change=="stale" else .5),gap_mm=float("nan") if change=="nonfinite" else 100.,
               estimate_deg=403.26)
    msg = json.dumps(dict(timestamp=now,aperture=row))
    (folder/".d405-left-a.json").write_text("{" if change=="malformed" else msg)
    if change=="duplicate":
        (folder/".d405-left-b.json").write_text(msg)
    result = _wrist_estimate(p, "left", 55, .03 if change=="phase" else -.052)
    if change=="ok":
        assert result["diagnostic_only"] and result["gap_mm"]==100.
    else:
        assert result is None


@pytest.mark.parametrize("change",["ok","enabled","schema","pid","active","healthy"])
def test_hold_request_is_not_a_live_session(tmp_path,change):
    from device_bridges.lerobot.owner_status import _handoff_state
    pair = dict(left="L",right="R")
    state = dict(timestamp=time.time(),controller_running=True,pid=1,enabled=change=="enabled",hold_requested=True,
                 side_schema="schema",adapter_serials=pair,fault="latched")
    (tmp_path/"hardware-sink-status.json").write_text(json.dumps(state))
    receipt = dict(arms={"left":{}},side_schema="other" if change=="schema" else "schema",adapter_serials=pair)
    (tmp_path/"motor-hold-targets.json").write_text(json.dumps(receipt))
    data = _handoff_state(NS(paths=NS(state_root=tmp_path)),dict(pair=pair),
                          dict(owner="free" if change=="active" else "registered_controller",
                               controller_pid=3 if change=="pid" else 1,fault="" if change=="healthy" else "latched"))
    if change=="ok":
        assert data == dict(hold_requested=True, session_enabled=False,missing_targets=["left","right"])
    else:
        assert data == {}


def mode_report():
    pair = dict(left="L",right="R")
    now = time.time()
    bank = {s:[dict(id=i,at=now-.01,mode=mode,flags=0) for i in range(1,8)]
            for s,mode in (("left",0),("right",2))}
    packet = dict(started=now-.02,sampled_at=now,pid=78,adapter_serials=pair,arms=bank,diagnostic_only=True)
    return dict(feedback_modes_available=True, controller_running=True, pid=78,adapter_serials=pair,manual_enable=True,
                hold_requested=True,enabled=False,commanded_velocity={},last_submitted_arm_rad={},fault="fault",
                local_trajectory=False,tracking={},vr_allowed={},recovery={"busy":False},last_mode_observation=packet)


@pytest.mark.parametrize("case", ("ok","active","old","other_owner","missing","duplicate","flags","bad_mode",
                                  "reversed","unbound","late","changed","wrong_op","expired"))
def test_actual_modes_are_observation_only(case):
    from device_bridges.lerobot import owner_status as owner
    data=mode_report()
    sample=data["last_mode_observation"]
    bank=sample["arms"]["left"]
    if case=="active":data["enabled"]=True
    if case=="old": sample["started"]-=5
    if case=="other_owner": sample["pid"]+=1
    if case=="missing": bank.pop()
    if case=="duplicate": bank[0]["id"]=2
    if case=="flags": bank[0]["flags"]=68
    if case=="bad_mode": bank[0]["mode"]=True
    if case=="reversed": bank.reverse()
    if case=="unbound": sample["adapter_serials"]={}
    if case=="late": bank[0]["at"]+=2
    if case=="changed": data["fault"]=""
    if case=="wrong_op": sample["diagnostic_only"]=False
    if case=="expired":
        for row in sample["arms"].values():
            for entry in row:entry["at"]-=70
        sample["started"]-=70
        sample["sampled_at"]-=70
    result=owner.observed_modes(data)
    if case=="ok":
        assert result["diagnostic_only"] and "ready" not in result
        assert "left RUN 0/7" in owner.mode_note(result) and "right RUN 7/7" in owner.mode_note(result)
    else:assert result is None


@pytest.mark.parametrize("why",["ok","unsupported","controller_change","busy","stop","stale_response"])
def test_manual_program_prepare_only_calls_mode_observation(tmp_path,monkeypatch,why):
    from contextlib import nullcontext
    from agents.manipulation import can_link
    from device_bridges.lerobot import hold_recovery,owner_status
    data=mode_report()
    provider=NS(can_status=lambda:dict(ready=True,pair=data["adapter_serials"]))
    if why=="busy":data["recovery"]["busy"]=True
    if why=="unsupported":data.pop("feedback_modes_available")
    calls=[]
    def run(cmd,timeout):
        assert cmd==['/usr/bin/python3',tmp_path/'tools/planning_ros.py','feedback-modes']
        calls.append(cmd)
        reply=mode_report()["last_mode_observation"]
        if why=="stale_response":reply["started"]-=1
        else:reply["started"]=reply["arms"]["left"][0]["at"]=time.time()
        for group in reply["arms"].values():
            for item in group:item["at"]=time.time()
        reply["sampled_at"]=time.time()
        return json.dumps(dict(success=True,message=json.dumps(reply)))
    mock=NS(ROOT=tmp_path,RUNTIME=tmp_path,run=run,ros_command=lambda x:x,lifecycle_lock=nullcontext)
    monkeypatch.setattr(hold_recovery,"_paths",lambda p:(tmp_path,tmp_path))
    monkeypatch.setattr(hold_recovery,"_planning",lambda p:mock)
    monkeypatch.setattr(owner_status,"snapshot",lambda p:data)
    monkeypatch.setattr(owner_status,"controller",lambda *a:dict(owner="registered_controller",
                       controller_pid=79 if why=="controller_change" and calls else 78))
    def guard():
        if why=="stop":raise ValueError("stopped")
    if why in {"stop","busy","controller_change"}:
        with pytest.raises(ValueError):can_link.observe_motor_modes(provider,guard)
    else:
        assert bool(can_link.observe_motor_modes(provider,guard))==(why=="ok")
    assert len(calls)==int(why in {"ok","stale_response","controller_change"})


@pytest.mark.parametrize("case",["missing","other_side","flags","expired","busy","offline"])
def test_man_identifies_unmatched_live_hold_targets(case):
    from device_bridges.lerobot import owner_status
    from agents.manipulation.agent import ManipulationAgent
    data=mode_report()
    record=data["last_mode_observation"]
    if case=="expired":
        for k in ("started","sampled_at"):record[k]-=90
        for arm in record["arms"].values():
            for r in arm:r["at"]-=90
    if case=="flags":record["arms"]["right"][4]["flags"]=2
    sample=owner_status.observed_modes(data,historical=True)
    assert sample and sample["diagnostic_only"]
    evidence=dict(fault="existing",owner="registered_controller",links_ready=case!="offline",
                  active=False,busy=case=="busy",ready=False,handoff=dict(missing_targets=["left"] if case=="other_side" else ["right"]))
    evidence["last_mode_observation" if case=="expired" else "mode_observation"]=sample
    reply=ManipulationAgent.inspect_failure(dict(devices=dict(robot=RS)),lambda:evidence)
    assert not reply["ready"]
    if case=="expired":
        assert not owner_status.observed_modes(data) and "last observation" in owner_status.mode_note(sample)
    assert reply["next_action"]==dict(missing="reconcile_running_motor_targets",flags="review_motor_fault_flags",
        expired="reconcile_controller_targets",other_side="verify_controller_feedback",busy="reconcile_active_task",
        offline="reconnect_existing_owner")[case]


@pytest.mark.asyncio
@pytest.mark.parametrize("case",["ok","failed","not_started","unconfirmed","active","timeout","stop"])
async def test_new_reconnect_observes_without_repeating_or_changing_receipt(monkeypatch,case):
    from agents.manipulation import can_link
    result=dict(status="feedback_incomplete",owner="registered_controller",enabled=False,controller_pid=78,
                note="connected",motion_requested=False,controller_start_requested=True,fault="retained")
    if case=="failed":result["status"]="unknown"
    if case=="not_started":result["controller_start_requested"]=False
    if case=="unconfirmed":result["owner"]="unverified"
    if case=="active":result["enabled"]=True
    before=dict(result)
    calls=[]
    def observe(provider, guard, expected_pid):
        guard()
        assert expected_pid==78
        calls.append(1)
        if case=="timeout":raise TimeoutError()
        return can_link.owner_status.observed_modes(mode_report())
    def guard():
        if case=="stop":raise ValueError()
    monkeypatch.setattr(can_link,"observe_motor_modes",observe)
    await can_link._observe_reconnected_owner(None,result,guard)
    assert len(calls)==int(case in {"ok","timeout"})
    if case=="ok":
        assert result.pop("mode_observation")["diagnostic_only"]
        assert "RUN 7/7" in result["note"]
        result["note"]=before["note"]
    assert before==result


@pytest.mark.parametrize("case",["absent","matching","wrong_time","wrong_serial","wrong_fault","partial","stale",
                                 "symlink","duplicate","bad_file","wrong_schema","other_controller","changed","active","stopped","flags"])
def test_man_reconciles_only_incident_diagnostics(tmp_path,monkeypatch,case):
    from device_bridges.lerobot import owner_status as reader
    from agents.manipulation.agent import ManipulationAgent
    root=tmp_path/"state"
    root.mkdir()
    archive=root/"motor-fault-archive"
    archive.mkdir()
    provider=NS(paths=NS(runtime_root=tmp_path,state_root=root))
    first={"left":dict(error="gone",timestamp=500.)}
    data=dict(pid=42,controller_running=True,timestamp=600.,fault="left: gone",first_fault_timing=first,
              enabled=False,adapter_serials=dict(left="L",right="R"),side_schema="current",
              commanded_velocity={},last_submitted_arm_rad={})
    control={k:data[k] for k in ("first_fault_timing","fault","side_schema")}
    if case=="changed":control["fault"]="right: different error"
    (root/"motor-control-state.json").write_text(json.dumps(control))
    monkeypatch.setattr(reader,"snapshot",lambda p:dict(data,pid=43 if case=="other_controller" else 42))
    handoff={"missing_targets":["right"]}
    plan=tmp_path/".runtime/planning/recovery-hold.json"
    plan.parent.mkdir(parents=True)
    plan.write_text(json.dumps(dict(timestamp=300.,arms=dict(right=dict(target=[0]*6)))))
    mock=dict(stale_at_fault=False,measured=[0.]*7,ack_target=[1.]*6,ack_feedforward=[2.]*6,
              gripper_ack_target=6.,acquired_monotonic=46.94,acknowledged_monotonic=46.95)
    packet=dict(schema="rebot.fault_diagnostics.v1",diagnostic_only=True,side="left",fault="left: gone",
                side_schema="current",adapter_serials=data["adapter_serials"],first_fault=500.,fault_monotonic=47.,
                samples=dict(right=mock))
    if case=="wrong_time":packet["first_fault"]=490.
    if case=="wrong_serial":packet["adapter_serials"]={"left":"R","right":"L"}
    if case=="wrong_fault":packet["fault"]="right: gone"
    if case=="wrong_schema":packet["side_schema"]="different"
    if case=="partial":mock.pop("ack_target")
    if case=="stale":mock["acquired_monotonic"]-=2
    path=archive/"a.json"
    if case=="symlink":path.symlink_to(plan)
    elif case=="bad_file":path.write_text("{")
    elif case!="absent":path.write_text(json.dumps(packet))
    if case=="duplicate":(archive/"b.json").write_bytes(path.read_bytes())
    originals={p:p.read_bytes() for p in tmp_path.rglob("*.json")}
    review=reader._target_history(provider,data,handoff)
    assert {p:p.read_bytes() for p in tmp_path.rglob("*.json")}==originals
    if case in {"other_controller","changed"}:
        assert review is None
        return
    assert review["planning"]=="separate_snapshot" and review["diagnostic_only"]
    assert "ack_target" not in json.dumps(review)
    facts=dict(owner="registered_controller",active=case=="active",links_ready=case!="stopped",
               busy=False,ready=False,fault=data["fault"],handoff=handoff,target_review=review)
    if case=="flags":
        facts["mode_observation"]={"right":dict(modes=[2]*7,flags=[1]*7),"left":dict(flags=[0]*7)}
    result=ManipulationAgent.inspect_failure(dict(devices=dict(robot=RS)),lambda:facts)
    assert result["ready"] is False
    if case in {"matching","partial","stale"}:
        assert review["samples"]==(["right"] if case=="matching" else [])
        assert result["next_action"]=="review_fault_sample"
    else:
        expect={"duplicate":"conflicting_controller_records","bad_file":"check_controller_archive",
                "symlink":"check_controller_archive","active":"reconcile_active_task","flags":"review_motor_fault_flags",
                "stopped":"reconnect_existing_owner"}.get(case,"missing_controller_record")
        assert result["next_action"]==expect


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["ok", "wrong_tool", "proposal", "not_native", "busy", "stop",
                                   "run_changed", "superseded", "replaced", "feedback_changed", "replaced_after", "stale", "no_sample", "flags"])
async def test_man_owns_interrupted_controller_review(monkeypatch, change):
    from agents.manipulation import can_link as link
    from utils.utm_clear_cycle import scope
    s, _ = case()
    s.is_paused = True
    s.run_metadata["workcell"] = dict(scope(s), id="step", operation="remove")
    if change == "run_changed":
        s.run_metadata["workcell"]["specimen_id"] = "different"
    data = dict(mode_report(), timestamp=time.time(), first_fault_timing={"left": {"timestamp": 5.}},
                raw={"right":[0.]*7}, feedback_errors={"left":"Gripper encoder turn unresolved"})
    if change == "flags":
        data["last_mode_observation"]["arms"]["right"][5]["flags"] = 2
    sample = link.owner_status.observed_modes(data)
    provider = Mock()
    provider.can_status.return_value = dict(ready=True, pair=data["adapter_serials"])
    backend = dict(connected=True, busy=change == "busy", environment="physical", mode="planning",
                   execution_recovery=dict(state="fault"))
    provider.service_status.return_value = dict(services=dict(tasks=dict(connected=True, status=dict(backend=backend))))
    services = NS(controller=NS(_execution_context_for_owner=Mock()), _lerobot_bridge=lambda:NS(rebot_provider=provider))
    monkeypatch.setattr(link.owner_status, "snapshot", lambda _:data.copy())
    monkeypatch.setattr(link.owner_status, "controller", lambda *_:dict(owner="registered_controller",controller_pid=data["pid"]))
    def facts(_):
        return dict(owner="registered_controller", controller_pid=data["pid"], links_ready=True, busy=False,
                    active=False, ready=False, fault=data["fault"], handoff=dict(missing_targets=["left","right"]),
                    mode_observation=None if change == "stale" else sample,
                    target_review=dict(archive="absent", diagnostic_only=True))
    reconcile = Mock(side_effect=facts)
    monkeypatch.setattr(link.owner_status, "read", reconcile)
    async def decision(copy, ctx, tool, payload):
        assert copy is not s and copy == s and tool == "reconcile_rs_controller"
        assert payload["status"]["workcell_step"] == "step" and payload["status"]["diagnostic_only"]
        access = payload["status"]["access"]
        assert access["scope"] == "read_only" and access["actuation_allowed"] is False
        assert access["allowed"] == ["reconcile_rs_controller"]
        current = payload["status"]["current_feedback"]
        assert current["registered_links_ready"] and current["converted_vector_available"] == {"left":False,"right":True}
        assert current["mode_reports"]["left"]["responses"] == current["mode_reports"]["left"]["stopped"] == 7
        assert current["mode_reports"]["right"]["responses"] == current["mode_reports"]["right"]["run"] == 7
        if change == "superseded":
            data["last_mode_observation"]["sampled_at"] -= 0.001
        assert current["at"] > payload["status"]["incident"]["first_fault_at"]["left"]
        assert current["feedback_errors"] == data["feedback_errors"]
        assert "fault" not in current and "first_fault_timing" not in payload["status"]
        if change == "replaced":
            data["pid"] += 1
        if change == "feedback_changed":
            data["raw"] = {}
        if change == "stop":
            s.stop_requested = True
        return dict(owner="manipulation_agent", status="accepted", llm_used=change!="not_native",
                    scope_valid=True, call_id="call", proposal_id="id",
                    request=dict(tool="recover_rs_hold" if change=="wrong_tool" else tool,
                                 arguments=dict(proposal_id="changed" if change=="proposal" else "id")))
    monkeypatch.setattr(link, "select_manipulation_tool", decision)
    def observe(p, guard, expected_pid):
        guard()
        assert p is provider and expected_pid == 78
        if change == "replaced_after":
            data["pid"] += 1
        return None if change == "no_sample" else sample
    read = Mock(side_effect=observe)
    monkeypatch.setattr(link, "observe_motor_modes", read)
    if change in {"busy", "stop", "run_changed"}:
        with pytest.raises(ValueError):
            await link.reconcile_controller(services, s, lambda:None)
    else:
        r = await link.reconcile_controller(services, s, lambda:None)
        assert r["actuation_performed"] is False
        if change in {"ok", "flags"}:
            assert r["status"]=="observed" and r["running_without_target"] == ["right"]
            assert r["facts"]["next_action"] == ("missing_controller_record" if change=="ok" else "review_motor_fault_flags")
        else:
            assert "facts" not in r and r["status"] != "observed"
    assert read.call_count == int(change not in {"busy","run_changed"})
    assert reconcile.call_count == int(change in {"ok","flags","stale"})
    if change in {"wrong_tool","proposal","not_native"}:
        assert r["mode_observation"] == sample and r["status"] == "review"
    provider.service_action.assert_not_called()
    provider.can_on.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("has_return", [True, False])
@pytest.mark.parametrize("declined", [True, False])
async def test_controller_review_checks_return_in_same_run_without_motion(monkeypatch, has_return, declined):
    from app import platen_return as pr, run_programs as rp
    s, _ = case()
    s.is_paused = True
    proof = dict(source_session="removal", source="failed")
    receipt = AsyncMock(return_value="a"*64 if has_return else None)
    if not has_return:
        receipt.side_effect = ValueError("unverified")
    monkeypatch.setattr(pr, "return_receipt", receipt)
    execute = AsyncMock()
    monkeypatch.setattr(pr, "robot_check", execute)
    review = dict(status="review" if declined else "observed", mode_observation={"diagnostic_only":True})
    if not declined:
        review["facts"] = dict(next_action="missing_controller_record")
    result = await rp._followup(s, proof, dict(ready=False, connected={"controller": True},
                                              controller_review=review), lambda:None)
    receipt.assert_awaited_once_with(s, proof)
    execute.assert_not_awaited()
    assert result["next_action"] == ("verify_robot_services" if declined else "missing_controller_record")
    assert result["paired_return_verified"] is has_return
    assert s.is_paused and result["run_id"] == s.run_id


@pytest.mark.parametrize("tool", ["reconcile_rs_controller", "recover_rs_hold", "prepare_rs_services"])
def test_man_native_service_catalog_exposes_only_current_operation(tool):
    from pathlib import Path
    from agents.harness.owner_decision import OwnerDecision
    from graphs import load_graph_config
    from graphs.schema import ModuleHarnessConfig
    from graphs.review_catalog import module_snapshot
    root = Path(__file__).resolve().parents[2] / "graphs"
    graph = load_graph_config(root / "configs/atr_closed_loop.yaml")
    module = module_snapshot(root / "modules", graph)["manipulation"]
    settings = ModuleHarnessConfig.model_validate(module["harness"])
    model = OwnerDecision(NS(owner_decision_settings=lambda owner: settings), "manipulation", "manipulation_plan")
    offered = {t: {"proposal_id": "f"*64} for t in (tool, "return_to_owner")}
    assert model.native and model.prompt_tools(offered) == offered
    request, bindings = model._native_request(offered, ["task:configured"], True, False)
    assert bindings == {name:name for name in offered}
    assert {row["function"]["name"] for row in request.tools} == set(offered)
    for row in request.tools:
        assert row["function"]["parameters"]["properties"]["proposal_id"]["enum"] == ["f"*64]


@pytest.mark.parametrize('change', ['match','expired','fault','new_pid','incomplete','feedback',
                                    'flag','wrong_counts','claim','tracking','not_registered'])
def test_report_recovers_only_current_registered_controller(monkeypatch,change):
    from device_bridges.lerobot import owner_status as m
    now=time.time()
    pair=dict(left='L',right='R')
    arms={s:[dict(id=i,mode=2 if s=='right' else 0,flags=0,at=now-.01) for i in range(1,8)] for s in pair}
    sample=dict(arms=arms,pid=11,adapter_serials=pair,started=now-.02,sampled_at=now,diagnostic_only=True)
    row=dict(phase="handoff_required",running=dict(left=0,right=7),restored=True,samples=2,sampled_at=now)
    d=dict(link_recovery=row,controller_running=True,planning_support=True,manual_enable=True,
           hold_requested=True,enabled=False,commanded_velocity={},last_submitted_arm_rad={},
           local_trajectory=False,tracking=dict.fromkeys(pair,False),vr_allowed=dict.fromkeys(pair,False),
           recovery={"phase":"IDLE"},fault='offline',timestamp=now,pid=11,adapter_serials=pair,
           raw=dict(left=[0.]*7,right=[0.]*7),feedback_modes_available=True,last_mode_observation=sample)
    owner=dict(owner='registered_controller',controller_pid=11,fault='offline')
    if change=='expired':d['timestamp']-=3
    if change=='fault':d['motor_fault_incident']={'motor_id':3}
    if change=='new_pid':owner['controller_pid']+=1
    if change=='incomplete':d['raw']['left'].pop()
    if change=='feedback':d['feedback_errors']={'right':'stale'}
    if change=='flag':arms['left'][2]['flags']=3
    if change=='wrong_counts':row['running']['left']=1
    if change=='claim':row['samples']=1
    if change=='tracking':d['tracking']['right']=True
    if change=='not_registered':owner['owner']='free'
    monkeypatch.setattr(m,'snapshot',lambda provider:d)
    monkeypatch.setattr(m,'controller',lambda provider,links:owner)
    verified=m.recovery_status(NS(can_status=lambda:dict(ready=True,pair=pair)))
    if change=='match':
        assert verified==dict(phase="handoff_required", running=dict(left=0,right=7),restored=True)
    else:
        assert verified is None
