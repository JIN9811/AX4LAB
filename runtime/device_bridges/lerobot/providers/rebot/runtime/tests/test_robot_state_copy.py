"""Planning state edits must not copy each mesh vertex through Python."""
import copy
import pytest

pytest.importorskip('moveit_msgs')
from geometry_msgs.msg import Point
from shape_msgs.msg import Mesh
from moveit_msgs.msg import RobotState, AttachedCollisionObject
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
from moveit_msgs.msg import RobotTrajectory


def test_endpoint_keeps_payload_isolated_without_recursive_mesh_copy(monkeypatch):
    from grasp_pick import PickMixin
    state = RobotState()
    state.joint_state.name = ['right_joint1']
    state.joint_state.position = [.1]
    attachment = AttachedCollisionObject(link_name='right_tcp')
    attachment.object.id = 'fixture'
    attachment.object.meshes = [Mesh(vertices=[Point(x=.02)])]
    state.attached_collision_objects = [attachment]
    before = copy.deepcopy(state)
    path = RobotTrajectory(joint_trajectory=JointTrajectory(
        joint_names=['right_joint1'], points=[JointTrajectoryPoint(positions=[.4])]))
    def recursive_copy(*args):
        raise AssertionError('Planning endpoint recursively copies collision vertices')
    monkeypatch.setattr(Mesh, '__deepcopy__', recursive_copy, raising=False)
    result = PickMixin.pick_end_state(state, path)
    assert list(result.joint_state.position) == [.4]
    assert result.attached_collision_objects == state.attached_collision_objects
    result.attached_collision_objects[0].object.meshes[0].vertices[0].x = .09
    assert state == before
