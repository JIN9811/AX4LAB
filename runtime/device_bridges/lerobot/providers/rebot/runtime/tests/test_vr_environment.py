"""VR references must use the same equipment coordinates as measured planning."""
import math
from pathlib import Path
import xml.etree.ElementTree as E
import pytest
from rebot_vr_mock.hardware_observation import positions_to_joints
from rebot_vr_mock.hardware_sink import OutputLease
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock.hardware_gripper import OPEN_POSITION
from rebot_vr_mock.model import build_model, seed_mock_from_measured

VENDOR=Path(__file__).parents[1]/'src/rebot_vr_mock/vendor'

@pytest.mark.parametrize('opening',[0.,1.,2.5,OPEN_POSITION])
def test_measured_gripper_returns_same_motor_target_through_vr(opening):
    raw=[0.,.1,.2,0.,0.,0.,opening]
    references={side:positions_to_joints(side,raw)[1][:7] for side in ('left','right')}
    lease=OutputLease();lease.reference(references,1.)
    for side in references:
        assert lease.values[side]==pytest.approx(raw)

@pytest.mark.parametrize('opening',[1.,2.5,OPEN_POSITION,5.])
def test_virtual_start_and_measured_display_use_identical_gripper_opening(opening):
    raw={side:[0.,.1,.2,0.,0.,0.,opening] for side in ('left','right')}
    root=E.fromstring(seed_mock_from_measured(build_model(VENDOR)[0],raw)[0])
    for side in raw:
        names,values=positions_to_joints(side,raw[side])
        for name,value in zip(names,values):
            initial=root.find(f"ros2_control/joint[@name='{name}']/state_interface[@name='position']/param")
            assert float(initial.text)==pytest.approx(value)

def test_model_full_rail_travel_never_increases_motor_open_limit():
    lease=OutputLease()
    lease.reference({s:[0.,.1,.2,0.,0.,0.,.05] for s in ('left','right')},1.)
    assert all(q[6]==pytest.approx(open_position(side)) for side,q in lease.values.items())
