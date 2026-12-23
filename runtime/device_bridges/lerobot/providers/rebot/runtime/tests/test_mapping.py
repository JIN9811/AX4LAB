import numpy as np
import pytest
from rebot_vr_mock.mapping import webxr_pose, parse_packet
from rebot_vr_mock.control import Pose


def test_webxr_forward_right_up_maps_to_robot_forward_left_up():
    p = webxr_pose([1, 2, -3], [0, 0, 0, 1])
    assert np.allclose(p.position, [3, -1, 2])
    assert np.allclose(p.quaternion, [0, 0, 0, 1])


def test_packet_requires_explicit_tracking_and_valid_analog_buttons():
    packet = dict(side='left', seq=1, timestamp=10.0, tracking_valid=True,
                  grip=False, trigger=0.0, position=[0,0,0], quaternion=[0,0,0,1])
    assert parse_packet(packet)['side'] == 'left'
    for change in [dict(side='other'),dict(trigger=2),dict(tracking_valid='true'),dict(seq=1.2),dict(grip='false')]:
        with pytest.raises(ValueError):
            parse_packet(packet | change)


@pytest.mark.parametrize('yaw', [-np.pi/2, np.pi/2])
def test_facing_arms_follow_same_world_controller_direction(yaw):
    from scipy.spatial.transform import Rotation
    from rebot_vr_mock.mapping import controller_in_base
    from rebot_vr_mock.control import Clutch
    base_rotation=Rotation.from_euler('z',yaw)
    world_to_base=Pose((0.,0.,0.),tuple(base_rotation.inv().as_quat()))
    clutch=Clutch()
    # Quest forward (-Z) must mean table/world +X for BOTH bases.
    first=webxr_pose([0,0,0],[0,0,0,1])
    second=webxr_pose([0,0,-.04],[0,0,0,1])
    tcp=Pose((.3,0.,.5),(0.,0.,0.,1.))
    clutch.engage(controller_in_base(first,world_to_base),tcp)
    target=clutch.update(controller_in_base(second,world_to_base))
    world_delta=base_rotation.apply(np.array(target.position)-tcp.position)
    assert np.allclose(world_delta,[.04,0.,0.])
    # Controller world +X rotation must also use the base's rotated axis.
    rotated=Pose(second.position,tuple(Rotation.from_euler('x',.1).as_quat()))
    target=clutch.update(controller_in_base(rotated,world_to_base))
    delta_world=base_rotation*Rotation.from_quat(target.quaternion)*base_rotation.inv()
    assert np.allclose(delta_world.as_rotvec(),[.1,0.,0.])


def test_packet_retains_coordinate_frame_for_ros_transform():
    packet=dict(side='left',seq=1,timestamp=1.,grip=False,tracking_valid=True,
                trigger=0.,position=[0,0,0],quaternion=[0,0,0,1])
    assert parse_packet(packet)['frame']=='world'
    assert parse_packet(packet | {'frame':'robot'})['frame']=='base'


@pytest.mark.parametrize('mount_yaw', [-np.pi/2, np.pi/2])
@pytest.mark.parametrize('controller_rpy', [[0, 0, 0], [.4, -.3, .8]])
@pytest.mark.parametrize('xr_axis,tool_axis', [
    ([0, 0, -1], [1, 0, 0]),  # roll about controller forward -> TCP forward
    ([1, 0, 0], [0, -1, 0]),  # tip up -> TCP nose up
    ([0, 1, 0], [0, 0, 1]),   # yaw about controller up -> TCP up
])
def test_tool_rotation_follows_hand_axes_for_both_facing_arms(
        mount_yaw, controller_rpy, xr_axis, tool_axis):
    from scipy.spatial.transform import Rotation as R
    from rebot_vr_mock.mapping import controller_in_base
    from rebot_vr_mock.control import Clutch
    mount = R.from_euler('z', mount_yaw)
    transform = Pose((0., 0., 0.), tuple(mount.inv().as_quat()))
    controller = R.from_euler('xyz', controller_rpy)
    tcp = R.from_euler('xyz', [-.2, .6, .7])
    clutch = Clutch(rotation_frame='tool')
    def mapped(rotation, position):
        return controller_in_base(webxr_pose(position, rotation.as_quat()), transform)
    clutch.engage(mapped(controller, [0, 0, 0]),
                  Pose((.3, 0., .5), tuple(tcp.as_quat())))
    moved = controller * R.from_rotvec(np.array(xr_axis) * .2)
    target = clutch.update(mapped(moved, [0, 0, -.04]))
    relative_tool = tcp.inv() * R.from_quat(target.quaternion)
    assert np.allclose(relative_tool.as_rotvec(), np.array(tool_axis) * .2)
    # Changing the rotation convention must not rotate translation with the hand.
    assert np.allclose(mount.apply(np.array(target.position) - [.3, 0., .5]), [.04, 0., 0.])
    # Re-clutching at another hand/tool pose cannot replay the previous rotation.
    clutch.release()
    clutch.engage(mapped(moved, [0, 0, -.04]), target)
    reset_target = clutch.update(mapped(moved, [0, 0, -.04]))
    assert (R.from_quat(reset_target.quaternion) * R.from_quat(target.quaternion).inv()).magnitude() < 1e-12


@pytest.mark.parametrize('yaw', [-np.pi/2, np.pi/2])
@pytest.mark.parametrize('xr_move,world_move', [
    ([0, 0, -.03], [.03, 0, 0]),
    ([.03, 0, 0], [0, -.03, 0]),
    ([0, .03, 0], [0, 0, .03]),
])
def test_tool_mode_xyz_translation_stays_table_aligned(yaw, xr_move, world_move):
    from scipy.spatial.transform import Rotation as R
    from rebot_vr_mock.mapping import controller_in_base
    from rebot_vr_mock.control import Clutch
    base = R.from_euler('z', yaw)
    transform = Pose((.1, -.38, 0), tuple(base.inv().as_quat()))
    hand = R.from_euler('xyz', [.3, .4, 1.2]).as_quat()
    home = Pose((.3, .2, .4), tuple(R.from_euler('xyz', [.2, -.4, .8]).as_quat()))
    clutch = Clutch(rotation_frame='tool')
    clutch.engage(controller_in_base(webxr_pose([0, 0, 0], hand), transform), home)
    target = clutch.update(controller_in_base(webxr_pose(xr_move, hand), transform))
    assert np.allclose(base.apply(np.array(target.position) - home.position), world_move)
    assert (R.from_quat(home.quaternion).inv() * R.from_quat(target.quaternion)).magnitude() < 1e-12


def test_clutch_rejects_unknown_rotation_frame():
    from rebot_vr_mock.control import Clutch
    with pytest.raises(ValueError):
        Clutch(rotation_frame='unknown')


@pytest.mark.parametrize('yaw', [-np.pi/2, np.pi/2])
@pytest.mark.parametrize('axis', [0, 1, 2])
@pytest.mark.parametrize('sign', [-1, 1])
def test_common_world_xyz_and_rotation_with_tilted_hand_and_tcp(yaw, axis, sign):
    from scipy.spatial.transform import Rotation as R
    from rebot_vr_mock.mapping import controller_in_base
    from rebot_vr_mock.control import Clutch
    base = R.from_euler('z', yaw)
    transform = Pose((.1, -.38, 0), tuple(base.inv().as_quat()))
    hand = R.from_euler('xyz', [.4, -.3, .2])
    home = Pose((.2, .1, .3), tuple(R.from_euler('xyz', [-.2, .6, .7]).as_quat()))
    delta = np.eye(3)[axis] * sign
    clutch = Clutch(rotation_frame='world')
    origin = Pose((1., 2., 3.), tuple(hand.as_quat()))
    mapped = lambda pose: controller_in_base(pose, transform)
    clutch.engage(mapped(origin), home)
    moved = Pose(tuple(np.array(origin.position) + .03*delta),
                 tuple((R.from_rotvec(.1*delta)*hand).as_quat()))
    target = clutch.update(mapped(moved))
    assert np.allclose(base.apply(np.array(target.position)-home.position), .03*delta)
    relative_world = base * R.from_quat(target.quaternion) * R.from_quat(home.quaternion).inv() * base.inv()
    assert np.allclose(relative_world.as_rotvec(), .1*delta)
    clutch.release()
    clutch.engage(mapped(moved), target)
    reclutched = clutch.update(mapped(moved))
    assert np.allclose(reclutched.position, target.position)
    assert (R.from_quat(reclutched.quaternion)*R.from_quat(target.quaternion).inv()).magnitude()<1e-12
