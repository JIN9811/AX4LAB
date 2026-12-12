from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from rebot_vr_mock.measured_kinematics import MeasuredKinematics
from rebot_vr_mock.mapping import controller_in_base
from rebot_vr_mock.control import Pose
from rebot_vr_mock.model import MOUNTS, MOUNT_PITCH
ROOT=Path(__file__).parents[1]

def test_measured_tcp_matches_zero_and_base_rotation():
    fk=MeasuredKinematics(ROOT/'src/rebot_vr_mock/vendor/RS/urdf/ReBot_Arm_RS.urdf')
    zero=fk.tcp([0.]*6)
    # Native base axis is -Z. Rotate whole TCP exactly around this axis.
    q=[.2,0.,0.,0.,0.,0.];moved=fk.tcp(q);rotation=Rotation.from_euler('z',-.2)
    pivot=fk.chain[0][2][:3,3]
    assert np.allclose(moved.position,pivot+rotation.apply(np.array(zero.position)-pivot),atol=1e-8)
    assert np.allclose(Rotation.from_quat(moved.quaternion).as_matrix(),rotation.as_matrix()@Rotation.from_quat(zero.quaternion).as_matrix())

def test_mount_inverse_round_trip():
    fk=MeasuredKinematics(ROOT/'src/rebot_vr_mock/vendor/RS/urdf/ReBot_Arm_RS.urdf')
    for side,(xyz,yaw) in MOUNTS.items():
        mount=Pose(xyz,tuple(Rotation.from_euler('xyz',[0.,MOUNT_PITCH,yaw]).as_quat()))
        origin=controller_in_base(mount,fk.base_from_world(side))
        assert np.allclose(origin.position,0,atol=1e-12)
        assert np.allclose(Rotation.from_quat(origin.quaternion).as_matrix(),np.eye(3))
