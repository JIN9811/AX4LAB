"""Clock-explicit control contracts, independent of ROS and motor libraries."""
from dataclasses import dataclass
import math
import numpy as np
from scipy.spatial.transform import Rotation

# XRoboToolkit-based UR_ros2 XrConfig.timeout_sec default; shared by input layers.
INPUT_TIMEOUT_S = 0.2


def source_monotonic_time(source_stamp, ros_now, mono_now, max_age):
    if not all(math.isfinite(v) for v in (source_stamp, ros_now, mono_now)):
        raise ValueError('nonfinite source timestamp')
    age = ros_now-source_stamp
    if not -0.03 <= age <= max_age:
        raise ValueError('stale or future source timestamp')
    return mono_now-max(0.0,age)


def command_current(source_time, engaged_at, now):
    return source_time >= engaged_at and 0 <= now-source_time <= 0.1


@dataclass(frozen=True)
class Pose:
    position: tuple
    quaternion: tuple

    def __post_init__(self):
        if len(self.position) != 3 or len(self.quaternion) != 4:
            raise ValueError('pose shape')
        if not np.isfinite((*self.position, *self.quaternion)).all():
            raise ValueError('nonfinite pose')
        if abs(np.linalg.norm(self.quaternion) - 1) > 0.01:
            raise ValueError('quaternion must be normalized')


class Clutch:
    def __init__(self, scale=1.0, rotation_frame='world'):
        if not math.isfinite(scale) or not 0.5 <= scale <= 5.0:
            raise ValueError('scale must be between 0.5 and 5.0')
        self.scale = scale
        if rotation_frame not in ('world', 'tool'):
            raise ValueError('rotation_frame must be world or tool')
        self.rotation_frame = rotation_frame
        self.origin = None
        self.home = None

    def engage(self, controller_pose, measured_tcp):
        self.origin, self.home = controller_pose, measured_tcp

    def release(self):
        self.origin = self.home = None

    def update(self, controller_pose):
        if self.origin is None:
            return None
        position = np.array(self.home.position) + self.scale * (
            np.array(controller_pose.position) - self.origin.position)
        current = Rotation.from_quat(controller_pose.quaternion)
        origin = Rotation.from_quat(self.origin.quaternion)
        home = Rotation.from_quat(self.home.quaternion)
        # Tool mode transfers controller-local rotation to the captured TCP axes.
        # The incoming controller basis already maps forward/left/up to X/Y/Z.
        # Translation stays in the mounted base frame, independent of grip pose.
        rotation = (home * origin.inv() * current if self.rotation_frame == 'tool'
                    else current * origin.inv() * home)
        return Pose(tuple(position), tuple(rotation.as_quat()))


class InputGuard:
    def __init__(self, max_age=INPUT_TIMEOUT_S):
        self.max_age = max_age
        self.sequence = -1

    def accept(self, sequence, source_time, now, valid):
        if (type(sequence) is not int or sequence <= self.sequence or not valid
                or not math.isfinite(source_time) or not math.isfinite(now)
                or not -0.05 <= now - source_time <= self.max_age):
            return False
        self.sequence = sequence
        return True


class Supervisor:
    """A fresh controller output cannot renew an expired human-input lease."""
    def __init__(self, input_timeout=INPUT_TIMEOUT_S, feedback_timeout=0.1):
        self.mode = 'HOLD'
        self.reason = 'startup'
        self.input_timeout = input_timeout
        self.feedback_timeout = feedback_timeout
        self.states = {s: -math.inf for s in ('left', 'right')}
        self.inputs = {s: -math.inf for s in self.states}
        self.grips = {s: False for s in self.states}
        self.blocked = {s: True for s in self.states}

    def feedback(self, side, stamp):
        if math.isfinite(stamp) and stamp >= self.states[side]:
            self.states[side] = stamp

    def input(self, side, stamp, *, grip, valid):
        if not valid:
            self.blocked[side] = True
            self.grips[side] = False
            return
        if not math.isfinite(stamp) or stamp < self.inputs[side]:
            self.blocked[side] = True
            return
        # A resumed stream must not hide a gap between timer invocations.
        if stamp - self.inputs[side] > self.input_timeout:
            self.blocked[side] = True
        self.inputs[side] = stamp
        self.grips[side] = bool(grip)
        if not grip:
            self.blocked[side] = False

    def trip(self, reason):
        self.mode, self.reason = 'FAULT', reason
        self.blocked = {s: True for s in self.states}

    def fresh(self, now):
        return all(0 <= now - stamp <= self.feedback_timeout for stamp in self.states.values())

    def request_mode(self, mode, now):
        if mode not in ('HOLD', 'TELEOP') or not self.fresh(now):
            return False  # PLAN execution is outside this mock release.
        if mode == 'TELEOP' and (self.mode == 'FAULT' or any(self.grips.values())):
            return False
        self.mode, self.reason = mode, 'explicit request'
        if mode == 'HOLD':
            self.blocked = {s: True for s in self.states}
        return True

    def allowed(self, side, now):
        if not self.fresh(now):
            self.trip('stale joint feedback')
            return False
        if not 0 <= now - self.inputs[side] <= self.input_timeout:
            self.blocked[side] = True
        return self.mode == 'TELEOP' and self.grips[side] and not self.blocked[side]


class JointMap:
    def __init__(self, names, limits):
        self.names, self.limits = tuple(names), tuple(limits)

    def validate(self, names, positions):
        if len(names) != len(positions) or len(names) != len(self.names) or set(names) != set(self.names):
            raise ValueError('incomplete or duplicate joint names')
        values = dict(zip(names, positions))
        ordered = tuple(float(values[n]) for n in self.names)
        if any(not math.isfinite(q) or not lo <= q <= hi for q, (lo, hi) in zip(ordered, self.limits)):
            raise ValueError('invalid joint position')
        return ordered
