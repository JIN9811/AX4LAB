"""Independent fingers must not reuse absent feedback or mirror a HOLD pose."""
from types import SimpleNamespace
import time
import pytest
pytest.importorskip('rclpy')
from builtin_interfaces.msg import Time
from sensor_msgs.msg import JointState
from std_msgs.msg import Header
from rebot_vr_mock.control import Supervisor, JointMap, Clutch
from rebot_vr_mock.ros_node import MockSupervisor


def setup_gate(monkeypatch):
    monkeypatch.setattr(time, 'monotonic', lambda: 10.)
    gate = SimpleNamespace(supervisor=Supervisor(), positions={}, maps={}, gripper_maps={},
        get_clock=lambda: SimpleNamespace(now=lambda: SimpleNamespace(nanoseconds=100_000_000_000)))
    for side in ('left','right'):
        gate.maps[side] = JointMap(tuple(f'{side}_joint{i}' for i in range(1,7)),[(-3.,3.)]*6)
        gate.gripper_maps[side] = JointMap(tuple(f'{side}_gripper_joint{i}' for i in (1,2)),[(0.,.05),(0.,.05)])
    names = [n for s in ('left','right') for n in (*gate.maps[s].names,*gate.gripper_maps[s].names)]
    msg = JointState(header=Header(stamp=Time(sec=100)),name=names,position=[0.]*len(names))
    return gate, msg


def test_missing_finger_does_not_renew_arm_feedback(monkeypatch):
    gate,msg=setup_gate(monkeypatch)
    index=msg.name.index('left_gripper_joint2')
    del msg.name[index];del msg.position[index]
    MockSupervisor.on_state(gate,msg)
    assert gate.supervisor.states['left']==float('-inf')
    assert gate.supervisor.states['right']==10.


@pytest.mark.parametrize('value',[float('nan'),.08,-.001])
def test_invalid_finger_feedback_is_rejected(monkeypatch,value):
    gate,msg=setup_gate(monkeypatch)
    msg.position[msg.name.index('left_gripper_joint2')]=value
    MockSupervisor.on_state(gate,msg)
    assert gate.supervisor.mode=='FAULT'


def test_hold_keeps_each_finger_at_its_own_measured_position(monkeypatch):
    gate,msg=setup_gate(monkeypatch)
    msg.position[msg.name.index('left_gripper_joint1')]=.01
    msg.position[msg.name.index('left_gripper_joint2')]=.02
    MockSupervisor.on_state(gate,msg)
    gate.clutches={s:Clutch() for s in ('left','right')};gate.targets={};gate.ik_codes={};gate.triggers={}
    gate.cmd={s:s+'_arm' for s in ('left','right')};gate.grip={s:s+'_gripper' for s in ('left','right')}
    gate.gripper_ranges={s:(0.,.05) for s in ('left','right')}
    gate.gripper_max_velocity={n:.2 for m in gate.gripper_maps.values() for n in m.names}
    gate.trajectory_time_ns=20_000_000
    gate.sync_tick=lambda now:False
    published={}
    gate.publish_target=lambda side,names,values,publisher:published.update({publisher:list(values)})
    MockSupervisor.tick(gate)
    assert published['left_gripper']==[.01,.02]


@pytest.mark.parametrize('trigger',[0.,1.])
def test_gripper_default_speed_both_directions_without_changing_arm_or_range(monkeypatch,trigger):
    gate,msg=setup_gate(monkeypatch)
    msg.position=[.025 if 'gripper' in n else .1 for n in msg.name]
    MockSupervisor.on_state(gate,msg)
    gate.supervisor.allowed=lambda *args:True
    gate.clutches={s:Clutch() for s in ('left','right')};gate.targets={};gate.ik_codes={}
    gate.triggers={s:trigger for s in ('left','right')}
    gate.cmd={s:s+'_arm' for s in ('left','right')};gate.grip={s:s+'_gripper' for s in ('left','right')}
    gate.gripper_ranges={s:(0.,.05) for s in ('left','right')}
    gate.gripper_max_velocity={n:.2 for m in gate.gripper_maps.values() for n in m.names}
    gate.trajectory_time_ns=20_000_000
    gate.sync_tick=lambda now:False;gate.current_ik_target=lambda *args:None
    published={};gate.publish_target=lambda side,names,values,publisher:published.update({publisher:list(values)})
    MockSupervisor.tick(gate)
    for s in ('left','right'):
        assert published[s+'_arm']==pytest.approx([.1]*6)
        assert published[s+'_gripper']==pytest.approx([.025+(1 if trigger==0 else -1)*.004]*2)
    for name in gate.positions:
        if 'gripper' in name:gate.positions[name]=.0499 if trigger==0 else .0001
    MockSupervisor.tick(gate)
    for s in ('left','right'):assert published[s+'_gripper']==pytest.approx([.05 if trigger==0 else 0.]*2)
