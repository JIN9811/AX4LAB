import importlib.util
import json
import math
from pathlib import Path
from types import SimpleNamespace as N
import pytest
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock.hardware_gripper import Impedance
from rebot_vr_mock.hardware_observation import PositionReader,positions_to_joints


def sink_module():
    pytest.importorskip('rclpy')
    spec=importlib.util.spec_from_file_location('coordinate_sink',Path(__file__).parents[1]/'tools/hardware_sink.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


def test_fresh_encoder_wrap_keeps_known_turn_near_full_open(monkeypatch):
    sink=sink_module();reader=object.__new__(sink.Reader)
    reader.gripper_zero_native=0.;reader.profile=(0.,6.72)
    reader.previous_opening=6.25;reader.native_gripper_position=6.25
    reader.last_sample=sink.time.monotonic()
    monkeypatch.setattr(PositionReader,'read',lambda self:[0.]*6+[.02])
    assert reader.read()[6]==pytest.approx(math.tau+.02)
    # A paused but stationary encoder preserves its confirmed turn.
    reader.last_sample-=2
    assert reader.read()[6]==pytest.approx(math.tau+.02)
    # A changed ambiguous phase after lost continuity still requires a reference.
    reader.last_sample-=2
    monkeypatch.setattr(PositionReader,'read',lambda self:[0.]*6+[.3])
    with pytest.raises(ValueError,match='turn unresolved'):reader.read()


@pytest.mark.parametrize('side,zero_deg,open_deg',[
    ('left',-367.484,-13.469),('right',-368.868,-15.236)])
def test_native_turns_reach_display_and_torque_in_one_closed_reference(monkeypatch,side,zero_deg,open_deg):
    sink=sink_module();reader=object.__new__(sink.Reader)
    reader.gripper_zero_native=math.radians(zero_deg)
    native=[.1,.2,.3,.4,.5,.6,math.radians(open_deg)]
    monkeypatch.setattr(PositionReader,'read',lambda self:list(native))
    opened=reader.read()
    assert opened[:6]==native[:6]
    assert math.degrees(opened[6])==pytest.approx(open_deg-zero_deg)
    assert positions_to_joints(side,opened)[1][-2]==pytest.approx(opened[6]*.05/open_position(side))
    assert Impedance().torque(0.,opened[6],0.,10.)<0  # close from actual open
    native[6]=math.radians(zero_deg)
    closed=reader.read()
    assert closed[6]==pytest.approx(0.)
    assert positions_to_joints(side,closed)[1][-2]==pytest.approx(0.)
    assert Impedance().torque(math.radians(270),closed[6],0.,10.)>0
    assert reader.native_gripper_position==native[6]


def test_running_hold_with_another_zero_is_rejected_before_adoption():
    sink=sink_module()
    n=N(preserve_planning_support=False,readers={'right':N(gripper_zero_native=-6.4)},
        sessions={'right':N(resume=None)},grippers={'right':N(resume=None)},
        resume_targets={'right':{'arm':{'target':[.1]*6},'gripper':{'target':[4.7],'measured':[-.2]}}})
    with pytest.raises(RuntimeError,match='gripper.*reference'):
        sink.MotorSink.attach_resume(n,'right')
    assert n.grippers['right'].resume is None


def test_serial_bound_reference_loader_rejects_missing_and_nonfinite(tmp_path):
    from rebot_vr_mock.gripper_coordinates import load_gripper_zeros
    path=tmp_path/'zero.json'
    path.write_text(json.dumps({'schema':'gripper_closed_reference_v1','adapters':{'left-serial':{'closed_native_deg':-367.484},'right-serial':{'closed_native_deg':-368.868}}}))
    result=load_gripper_zeros(path,['right-serial','left-serial'])
    assert math.degrees(result['right-serial'])==pytest.approx(-368.868)
    assert math.degrees(result['left-serial'])==pytest.approx(-367.484)
    with pytest.raises(ValueError,match='missing'):load_gripper_zeros(path,['unknown'])
    path.write_text(json.dumps({'schema':'gripper_closed_reference_v1','adapters':{'right-serial':{'closed_native_deg':float('nan')}}}))
    with pytest.raises(ValueError):load_gripper_zeros(path,['right-serial'])


@pytest.mark.parametrize('turns',[-2,-1,0,1,2])
@pytest.mark.parametrize('opening_deg',[-.2,0.,270.,272.2,354.015])
def test_closed_reference_survives_native_turn_reset_without_clipping(monkeypatch,turns,opening_deg):
    sink=sink_module();reader=object.__new__(sink.Reader)
    reader.gripper_zero_native=math.radians(-46.25244621015515)
    native=reader.gripper_zero_native+math.radians(opening_deg)+turns*math.tau
    monkeypatch.setattr(PositionReader,'read',lambda self:[.1]*6+[native])
    q=reader.read()
    assert q[6]==pytest.approx(math.radians(opening_deg),abs=1e-12)
    assert reader.native_gripper_position==native
    assert q[:6]==[.1]*6


@pytest.mark.parametrize('value',[-.2,6.1])
def test_observation_does_not_clip_negative_or_large_measured_opening(value):
    assert positions_to_joints('left',[0.]*6+[value])[1][-2:]==pytest.approx([value*.05/open_position('left')]*2)


def test_old_wrapped_hold_migrates_both_values_preserving_torque_error():
    from rebot_vr_mock.gripper_coordinates import checked_gripper_resume
    saved={'gripper':{'zero_native':-.8,'target':[-1.57],'measured':[-1.58]}}
    result=checked_gripper_resume(saved,-.8)
    assert result['target'][0]==pytest.approx(-1.57+math.tau)
    assert result['measured'][0]==pytest.approx(-1.58+math.tau)
    assert result['target'][0]-result['measured'][0]==pytest.approx(.01)
    assert saved['gripper']['target']==[-1.57]
