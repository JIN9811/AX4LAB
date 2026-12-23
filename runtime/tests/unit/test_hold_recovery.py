"""Offline planning service fixture. No ROS, Docker, PLC or motors."""
from contextlib import contextmanager
from copy import deepcopy
import json
from time import time
from types import SimpleNamespace as NS

import pytest


SIDES = ("left", "right")
FAULT = "Motor 1 on can1: no fresh mode 2 status"


def both(value):
    return {s:deepcopy(value) for s in SIDES}


@pytest.fixture
def rig(tmp_path, monkeypatch):
    from device_bridges.lerobot import hold_recovery as hr
    paths = NS(runtime_root=tmp_path, state_root=tmp_path / "state")
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools/planning.py").touch()
    paths.state_root.mkdir()
    now = time()
    state = dict(timestamp=now, controller_running=True, pid=77, lifecycle="session_v1",
                 manual_enable=True, planning_support=True, gravity_compensation=True, gravity_ready=True,
                 enabled=True, hold_requested=True, released_sides=[], feedback_frames=100,
                 fault=f"left: {FAULT}", first_fault_timing=dict(left=dict(error=FAULT,timestamp=now-10)),
                 side_errors=dict(left=FAULT), feedback_errors={}, raw=both([0.0]*7), tracking=both(False),
                 local_trajectory=False, local_trajectories={}, teaching=both(dict(phase="HOLD")),
                 teaching_rearm=False, recovery_rearm=False, recovery=dict(phase="IDLE",busy=False),
                 motor_fault_incident=None, vr_allowed=both(False), vr_mode="TELEOP", gravity_waiting={},
                 gravity_rearm=[], support_torque=both([1.]*6), commanded_velocity=both([0.]*6),
                 control_timing=dict(arms=both(dict(feedback_age_ms=10.))), isolated_motors=both([]))
    box = NS(provider=NS(paths=paths), state=state, module=hr, calls=[], lock=False, owners=[77],
             valid=True, fault_after=None, modify=lambda op,s:None, telemetry=True, connected=True)
    def publish():
        (paths.state_root / 'hardware-sink-status.json').write_text(json.dumps(state))
    publish()
    box.publish=publish

    @contextmanager
    def lifecycle_lock():
        assert not box.lock
        box.lock=True
        try:
            yield
        finally:
            box.lock=False

    class Manager:
        def owners(self):
            return box.owners

        def container_running(self):
            return box.connected

        def state(self, fresh=False):
            if box.telemetry:
                state.update(timestamp=time(), feedback_frames=state["feedback_frames"]+1)
                publish()
            return deepcopy(state)

        def service(self, op, arm="both"):
            assert arm == "both" and box.lock
            box.calls.append(op)
            if op == box.fault_after:
                raise RuntimeError("service timed out")
            if op == "torque-off":
                state.update(enabled=False, released_sides=list(SIDES))
            elif op == "reset-errors":
                assert state["released_sides"] == list(SIDES) and not state["enabled"]
                state.update(side_errors={}, fault="", first_fault_timing={}, isolated_motors={},
                             support_torque={}, gravity_ready=False, commanded_velocity={})
            elif op == "torque-on":
                assert state["fault"] == "" and not state["enabled"]
                state.update(enabled=True, released_sides=[], gravity_ready=True, support_torque=both([0.]*6),
                             commanded_velocity=both([0.]*6), isolated_motors=both([]))
            elif op == "rearm":
                assert state["enabled"] and state["gravity_ready"] and not state["fault"]
                state.update(hold_requested=False)
            else:
                raise AssertionError(op)
            box.modify(op,state)

        def resume(self):
            assert box.lock
            self.rearm()

        def model_status(self):
            return dict(valid=box.valid,refresh_required=not box.valid)

        def rearm(self):
            if not self.model_status()["valid"]:
                self.stop()
                self.start()
            else:
                self.service("rearm")

    def wait_for(test,seconds=15):
        for i in range(5):
            if result:=test():
                return result
        raise RuntimeError("no fresh status")

    plan = NS(Manager=Manager, lifecycle_lock=lifecycle_lock, wait_for=wait_for, ROOT=tmp_path,
              RUNTIME=paths.state_root, STATUS=paths.state_root/'hardware-sink-status.json')
    box.plan=plan
    monkeypatch.setattr(hr,"_planning",lambda paths:plan)
    return box


def run(rig, *, guard=lambda:True, confirmed=True, identity=None):
    hr=rig.module
    target=identity if identity is not None else hr.inspect(rig.provider)
    return hr.recover(rig.provider,target,guard=guard,confirmed=confirmed)


def test_snapshot_identity_ignores_periodic_heartbeat(rig):
    hr=rig.module
    d=hr.inspect(rig.provider)
    rig.state["timestamp"]=time()
    rig.publish()
    assert d==hr.inspect(rig.provider)==dict(controller_pid=77,side="left",fault="left: "+FAULT,
                                            first_fault_timestamp=rig.state["first_fault_timing"]["left"]["timestamp"])
    assert not rig.calls


@pytest.mark.parametrize("change", [
    dict(fault="left: overcurrent"), dict(feedback_errors={"right":"disconnected"}),
    dict(side_errors=dict(left=FAULT,right=FAULT)),dict(timestamp=0.),dict(gravity_ready=False),
    dict(enabled=False),dict(local_trajectory=True),dict(teaching_rearm=True),dict(recovery_rearm=True),
    dict(recovery=dict(busy=True)),dict(motor_fault_incident=dict(id="incident")),
    dict(first_fault_timing={}),dict(isolated_motors={"left":[1],"right":[]}),
    dict(raw=both([0.]*6)),dict(tracking={"left":True,"right":False}),
    dict(control_timing=dict(arms=both(dict(feedback_age_ms=150.)))),
    dict(commanded_velocity=both([0.1]*6)),dict(planning_support=False),
])
def test_reject_unsettled_or_other_fault(rig,change):
    rig.state.update(change)
    rig.publish()
    with pytest.raises(rig.module.RecoveryError):
        rig.module.inspect(rig.provider)
    assert not rig.calls


@pytest.mark.parametrize("case",["no","guard","owner","changed","missing","duplicate","unconnected","stale","moved"])
def test_no_action_without_current_authority(rig,case):
    identity=rig.module.inspect(rig.provider)
    if case=="owner":rig.owners=[78]
    if case=="missing":rig.owners=[]
    if case=="duplicate":rig.owners=[77,78]
    if case=="unconnected":rig.connected=False
    if case=="changed":rig.state["first_fault_timing"]["left"]["timestamp"]+=1
    if case=="stale":rig.telemetry=False
    if case=="moved":rig.plan.RUNTIME=rig.provider.paths.runtime_root
    with pytest.raises(rig.module.RecoveryError):
        run(rig,identity=identity,confirmed=case!="no",guard=lambda:case!="guard")
    assert not rig.lock and not rig.calls


def test_armed_in_place(rig):
    result=run(rig)
    assert result["status"]=="armed" and result["armed"] and result["hold_verified"]
    assert result["completed"]==rig.calls==["torque-off","reset-errors","torque-on","rearm"]
    assert not rig.lock


def test_model_refresh_does_not_restart(rig):
    rig.valid=False
    result=run(rig)
    assert result["status"]=="hold" and result["hold_verified"] and not result["armed"]
    assert rig.calls==["torque-off","reset-errors","torque-on"] and not rig.lock


@pytest.mark.parametrize("op", ["torque-off","reset-errors","torque-on","rearm"])
def test_ambiguous_command_not_retried(rig,op):
    rig.fault_after=op
    with pytest.raises(rig.module.RecoveryError) as error:
        run(rig)
    assert error.value.evidence["step"]==op and error.value.evidence["completed"]==rig.calls[:-1]
    assert rig.calls[-1]==op and rig.calls.count(op)==1 and not rig.lock


@pytest.mark.parametrize("op,change", [
    ("torque-off",dict(released_sides=["left"])),
    ("torque-off",dict(enabled=True)),
    ("torque-off",dict(pid=99)),
    ("reset-errors",dict(fault="fault remains")),
    ("torque-on",dict(gravity_ready=False)),
    ("torque-on",dict(feedback_errors=dict(left="new"))),
    ("rearm",dict(hold_requested=True)),
])
def test_service_reply_requires_matching_readback(rig,op,change):
    rig.modify=lambda cmd,s:s.update(change) if cmd==op else None
    with pytest.raises(rig.module.RecoveryError):
        run(rig)
    assert rig.calls[-1]==op and rig.calls.count(op)==1


def test_lost_reservation_after_off(rig):
    with pytest.raises(rig.module.RecoveryError):
        run(rig,guard=lambda:not rig.calls)
    assert rig.calls==["torque-off"]


def test_external_planning_client_uses_its_own_package(tmp_path):
    import sys
    from device_bridges.lerobot.hold_recovery import _planning

    tools = tmp_path / "tools"
    tools.mkdir()
    (tools/"rs_can.py").write_text("marker='profile-local'\n")
    (tools/"planning.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "ROOT=Path(__file__).resolve().parents[1]\nsys.path.insert(0,str(ROOT))\n"
        "from . import rs_can\nmarker=rs_can.marker\n")
    original=list(sys.path)
    plan=_planning((tmp_path,tmp_path/"observer"))
    assert plan.marker=="profile-local" and sys.path==original


@pytest.mark.parametrize("link", [
    dict(link_recovery=dict(phase="confirming_hold", samples=2, restored=False)),
    dict(link_recovery=dict(phase="waiting_feedback", restored=False)),
    dict(link_recovery_blocked=True),
])
def test_manual_power_cycle_does_not_compete_with_owner_or_override_its_veto(rig,link):
    rig.state.update(link)
    rig.publish()
    with pytest.raises(rig.module.RecoveryError):
        rig.module.inspect(rig.provider)
    assert not rig.calls
