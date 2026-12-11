"""Read-only shared media values. No ROS, CAN, or control imports."""
from dataclasses import dataclass
import threading
import numpy as np
from .gripper_width import model_span
from .gripper_coordinates import motor_to_finger

SIDES = ('left', 'right')
JOINT_NAMES = [n for s in SIDES for n in
               [*[f'{s}_joint{i}' for i in range(1, 7)], f'{s}_gripper_joint1']]
JOINT_UNITS = ['rad'] * 6 + ['m']
JOINT_UNITS *= 2


@dataclass(frozen=True)
class Frame:
    time: float  # host perf_counter at acquisition, not hardware exposure time
    rgb: np.ndarray
    depth: np.ndarray


class FrameHub:
    def __init__(self):
        self.lock = threading.Lock()
        self.frames = {}
        self.errors = {}

    def put(self, name, frame):
        with self.lock:
            self.frames[name] = frame
            self.errors.pop(name, None)

    def snapshot(self):
        with self.lock:
            return dict(self.frames)

    def error(self, name, exc):
        with self.lock:
            self.errors[name] = str(exc)


@dataclass
class Telemetry:
    state_time: float
    action_time: float
    state: np.ndarray
    action: np.ndarray
    enabled: bool
    fault: str


def joint_vector(values, action=False):
    try:
        result = []
        for side in SIDES:
            result.extend(values[f'{side}_joint{i}'] for i in range(1, 7))
            # Matches hardware_observation.positions_to_joints exactly. Do not
            # mix a motor-radian action with a finger-coordinate observation.
            if action and not np.isfinite(values[f'{side}_gripper_motor']):
                raise ValueError('non-finite gripper command')
            finger = (motor_to_finger(side,min(model_span(side), max(0., values[f'{side}_gripper_motor'])))
                      if action else values[f'{side}_gripper_joint1'])
            result.append(finger)
        a = np.asarray(result, dtype=np.float32)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('missing/invalid joint values') from exc
    if a.shape != (14,) or not np.all(np.isfinite(a)):
        raise ValueError('non-finite joint values')
    return a


def build_features(cameras):
    features = {
        'observation.state': {'dtype':'float32', 'shape':(14,), 'names':JOINT_NAMES},
        'action': {'dtype':'float32', 'shape':(14,), 'names':JOINT_NAMES},
        'observation.source_time': {'dtype':'float64', 'shape':(2+len(cameras),),
                                    'names':['state', 'action', *cameras]},
        'observation.sample_time': {'dtype':'float64', 'shape':(1,), 'names':['host_monotonic_s']},
    }
    for name, cfg in cameras.items():
        h, w = cfg['height'], cfg['width']
        features[f'observation.images.{name}'] = {
            'dtype':'video', 'shape':(h,w,3), 'names':['height','width','channels']}
        features[f'observation.depth.{name}'] = {
            'dtype':'video', 'shape':(h,w,1), 'names':['height','width','channels'],
            'info':{'is_depth_map':True}}
    return features


def pack_sample(frames, telemetry, now, cameras, max_age=.1, max_skew=.08):
    if telemetry is None:
        raise ValueError('missing robot telemetry')
    if telemetry.fault or not telemetry.enabled:
        raise ValueError('robot fault or both arms not enabled')
    if any(name not in frames for name in cameras):
        raise ValueError('missing camera frame')
    stamps = [telemetry.state_time, telemetry.action_time, *[frames[n].time for n in cameras]]
    if not all(np.isfinite(t) and 0 <= now-t <= max_age for t in stamps):
        raise ValueError('stale source frame/robot feedback')
    if max(stamps)-min(stamps) > max_skew:
        raise ValueError('source timestamp skew too large')
    for vector in (telemetry.state, telemetry.action):
        if np.shape(vector) != (14,) or not np.all(np.isfinite(vector)):
            raise ValueError('invalid robot vector')
    result = {'observation.state':telemetry.state.astype(np.float32, copy=True),
              'action':telemetry.action.astype(np.float32, copy=True),
              'observation.source_time':np.asarray(stamps, dtype=np.float64),
              'observation.sample_time':np.asarray([now], dtype=np.float64)}
    for name in cameras:
        f = frames[name]
        if f.rgb.dtype != np.uint8 or f.depth.dtype != np.float32:
            raise ValueError('expected RGB uint8 and depth float32 metres')
        result[f'observation.images.{name}'] = f.rgb
        result[f'observation.depth.{name}'] = f.depth
    return result
