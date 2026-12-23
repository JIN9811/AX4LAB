"""Approved stand footprint and world/base transform regression, offline only."""
from pathlib import Path
import struct
import xml.etree.ElementTree as E
import numpy as np
from scipy.spatial.transform import Rotation
from rebot_vr_mock.model import build_model
from rebot_vr_mock.joint_limits import ARM_POSITION_BOUNDS
from rebot_vr_mock.measured_kinematics import MeasuredKinematics

VENDOR = Path(__file__).parents[1] / 'src/rebot_vr_mock/vendor'


def transform(element):
    out = np.eye(4)
    if element is not None:
        out[:3, 3] = np.fromstring(element.get('xyz', '0 0 0'), sep=' ')
        out[:3, :3] = Rotation.from_euler('xyz', np.fromstring(element.get('rpy', '0 0 0'), sep=' ')).as_matrix()
    return out


def test_stand_floor_is_60mm_from_utm_edge_and_130mm_inset_from_side_edges():
    root = E.fromstring(build_model(VENDOR)[0])
    for side, sign in (('left', 1), ('right', -1)):
        stand = root.find(f"link[@name='{side}_robot45_support']")
        assert stand is not None, 'main model must include the approved 45-degree stand'
        mount = transform(root.find(f"joint[@name='{side}_mount']/origin"))
        assert np.allclose(mount[:3, 2], [0, sign / np.sqrt(2), 1 / np.sqrt(2)], atol=1e-9)
        for kind in ('visual', 'collision'):
            geometry = stand.find(kind)
            filename = geometry.find('geometry/mesh').get('filename')
            path = VENDOR / filename.removeprefix('package://rebot_vr_mock/vendor/')
            data = path.read_bytes()
            count = struct.unpack_from('<I', data, 80)[0]
            dtype = np.dtype([('normal', '<f4', 3), ('vertices', '<f4', (3, 3)), ('attr', '<u2')])
            vertices = np.frombuffer(data, dtype, offset=84, count=count)['vertices'].reshape(-1, 3)
            t = mount @ transform(geometry.find('origin'))
            points = vertices @ t[:3, :3].T + t[:3, 3]
            bottom = points[abs(points[:, 2] - points[:, 2].min()) < 1e-5]
            assert np.max(abs(bottom[:, 2])) < 1e-7
            assert abs(bottom[:, 0].min() - .06) < 1e-7
            assert abs(bottom[:, 0].max() - .31) < 1e-7
            outside = bottom[:, 1].max() if sign == 1 else bottom[:, 1].min()
            assert abs(outside - sign * .32) < 1e-7


def test_measured_world_base_transform_includes_45_degree_pitch():
    fk = MeasuredKinematics(VENDOR / 'RS/urdf/ReBot_Arm_RS.urdf')
    for side, sign in (('left', 1), ('right', -1)):
        mount = np.eye(4)
        mount[:3, :3] = Rotation.from_euler('xyz', [0, -np.pi / 4, -sign * np.pi / 2]).as_matrix()
        mount[:3, 3] = [.185, sign * .26307790466239195, .056922095885517096]
        actual = fk.base_from_world(side)
        inverse = np.eye(4)
        inverse[:3, :3] = Rotation.from_quat(actual.quaternion).as_matrix()
        inverse[:3, 3] = actual.position
        assert np.allclose(inverse @ mount, np.eye(4), atol=1e-10)


def test_mount_change_preserves_official_home_and_configured_joint_limits():
    xml, srdf = build_model(VENDOR)
    root, sem = E.fromstring(xml), E.fromstring(srdf)
    official = E.parse(VENDOR / 'RS/urdf/ReBot_Arm_RS.urdf').getroot()
    for side in ('left', 'right'):
        state = sem.find(f"group_state[@name='home'][@group='{side}_arm']")
        assert len(state) == 6 and all(float(j.get('value')) == 0 for j in state)
        for i in range(1, 7):
            expected=dict(official.find(f"joint[@name='joint{i}']/limit").attrib)
            expected.update(lower=str(ARM_POSITION_BOUNDS[i-1][0]),upper=str(ARM_POSITION_BOUNDS[i-1][1]))
            assert root.find(f"joint[@name='{side}_joint{i}']/limit").attrib == expected
        exclusions = [e for e in sem.findall('disable_collisions') if side + '_robot45_support' in (e.get('link1'), e.get('link2'))]
        assert {frozenset((e.get('link1'), e.get('link2'))) for e in exclusions} == {
            frozenset((side + '_base_link', side + '_robot45_support')),
            frozenset(('table_top', side + '_robot45_support')),
        }
