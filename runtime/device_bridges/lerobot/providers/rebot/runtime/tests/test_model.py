from pathlib import Path
import xml.etree.ElementTree as ET

from rebot_vr_mock.model import build_model

VENDOR = Path(__file__).parents[1] / 'src/rebot_vr_mock/vendor'


def test_dual_model_preserves_official_independently_commanded_fingers():
    urdf, srdf = build_model(VENDOR)
    root = ET.fromstring(urdf)
    links = [x.get('name') for x in root.findall('link')]
    assert len(set(links)) == len(links)
    driven = [j.get('name') for j in root.findall('ros2_control/joint') if j.find('command_interface') is not None]
    assert len(driven) == 16
    assert 'left_joint1' in driven and 'right_joint6' in driven
    assert 'left_gripper_joint2' in driven
    assert 'left_tcp' in links and 'right_tcp' in links
    assert root.find("joint[@name='right_gripper_joint2']/mimic") is None
    assert all(p.text == 'mock_components/GenericSystem' for p in root.findall('ros2_control/hardware/plugin'))
    sem = ET.fromstring(srdf)
    assert {g.get('name') for g in sem.findall('group')} >= {'left_arm', 'right_arm', 'both_arms'}
    for side in ('left', 'right'):
        assert sem.find(f"end_effector[@name='{side}_gripper']").attrib == {
            'name': f'{side}_gripper', 'parent_link': f'{side}_gripper_end',
            'group': f'{side}_gripper', 'parent_group': f'{side}_arm'}
    assert not any(c.get('link1').startswith('left_') and c.get('link2').startswith('right_') for c in sem.findall('disable_collisions'))


def test_model_preserves_vendor_joint_limits_and_resolves_meshes():
    urdf, _ = build_model(VENDOR)
    root = ET.fromstring(urdf)
    assert float(root.find("joint[@name='left_joint2']/limit").get('lower')) == 0
    for mesh in root.findall('.//mesh'):
        path = mesh.get('filename').replace('package://rebot_vr_mock/vendor/', '')
        assert (VENDOR / path).is_file(), path


def test_real_hardware_is_rejected():
    import pytest
    with pytest.raises(ValueError, match='mock'):
        build_model(VENDOR, hardware='real')


def test_model_and_motor_gate_share_vr_command_limits():
    """The VR limits use public degrees with reversed motor signs."""
    import math
    import pytest
    from rebot_vr_mock.hardware_hold import BOUNDS
    from rebot_vr_mock.hardware_sink import OutputLease
    public_limits = ((-145.,145.),(-200.,0.),(-200.,0.),(-90.,80.),(-90.,90.),(-90.,90.))
    native_limits = [tuple(sorted(math.radians(-q) for q in pair)) for pair in public_limits]
    root = ET.fromstring(build_model(VENDOR)[0])
    for side in ('left', 'right'):
        for i, expected in enumerate(native_limits, 1):
            limit = root.find(f"joint[@name='{side}_joint{i}']/limit")
            assert tuple(float(limit.get(k)) for k in ('lower','upper')) == pytest.approx(expected)
            assert BOUNDS[i-1] == pytest.approx(expected)
    # A previously valid physical elbow target must reach the motor gate unchanged.
    frame = {s:[0.,.1,math.radians(190),0.,0.,0.,.025] for s in ('left','right')}
    gate = OutputLease();gate.reference(frame,1.)
    assert gate.values['left'][2] == math.radians(190)
    # Changing the model must not leave a looser S6 output guard behind.
    frame['right'][5] = math.radians(91)
    with pytest.raises(ValueError):gate.reference(frame,2.)
