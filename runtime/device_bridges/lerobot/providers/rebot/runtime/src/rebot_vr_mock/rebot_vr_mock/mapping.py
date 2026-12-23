import math
import numpy as np
from scipy.spatial.transform import Rotation
from .control import Pose

XR_TO_ROBOT = np.array([[0, 0, -1], [-1, 0, 0], [0, 1, 0]])


def webxr_pose(position, quaternion):
    pose = Pose(tuple(position), tuple(quaternion))
    rotation = XR_TO_ROBOT @ Rotation.from_quat(pose.quaternion).as_matrix() @ XR_TO_ROBOT.T
    return Pose(tuple(XR_TO_ROBOT @ pose.position), tuple(Rotation.from_matrix(rotation).as_quat()))


def controller_in_base(world_pose, base_from_world):
    """Express a common world-frame controller pose in the mounted arm base."""
    rotation = Rotation.from_quat(base_from_world.quaternion)
    return Pose(tuple(rotation.apply(world_pose.position) + base_from_world.position),
                tuple((rotation * Rotation.from_quat(world_pose.quaternion)).as_quat()))


def parse_packet(packet):
    try:
        if packet['side'] not in ('left', 'right') or type(packet['seq']) is not int or packet['seq'] < 0:
            raise ValueError('side or sequence')
        if type(packet['grip']) is not bool or type(packet['tracking_valid']) is not bool:
            raise ValueError('tracking_valid and grip must be booleans')
        timestamp, trigger = float(packet['timestamp']), float(packet['trigger'])
        if not math.isfinite(timestamp) or not 0 <= trigger <= 1:
            raise ValueError('timestamp or trigger')
        frame = packet.get('frame', 'webxr')
        if frame not in ('webxr', 'robot'):
            raise ValueError('frame')
        pose = (webxr_pose(packet['position'], packet['quaternion']) if frame == 'webxr'
                else Pose(tuple(packet['position']), tuple(packet['quaternion'])))
        return dict(side=packet['side'], seq=packet['seq'], timestamp=timestamp,
                    grip=packet['grip'], trigger=trigger, valid=packet['tracking_valid'], pose=pose,
                    frame='world' if frame == 'webxr' else 'base')
    except (KeyError, TypeError, OverflowError) as exc:
        raise ValueError('invalid input packet') from exc
