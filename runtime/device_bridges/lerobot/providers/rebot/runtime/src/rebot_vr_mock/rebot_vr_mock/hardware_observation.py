"""Position-only RS observation; no enable, set-zero, mode or motion operations.

Motor IDs/models: Seeed reBotArm_control_py 6415d43 config/rebotarm_rs.yaml.
ROS signs and visual finger mapping: reBotArmController_ROS2 7506dc0
hardware_manager.py / ros_publishers.py / rebotarm_hardware.yaml.
"""
import math
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from .gripper_coordinates import motor_to_finger


POSITION_TIMEOUT = ('robstride_get_param_f32_host_id failed: '
                    'parameter 0x7019 not received within 100ms for host_id 0xFD')


def _position_failures(futures):
    """Read only completed futures, keeping the original motor ordering."""
    failures = []
    for mid, future in enumerate(futures, 1):
        try:
            if not math.isfinite(future.result()):
                raise ValueError('Invalid position response')
        except Exception as error:
            failures.append(dict(motor_id=mid, register='0x7019', host_id='0xFD',
                                 exception=type(error).__name__, error=str(error)))
    return failures


def positions_to_joints(side, raw):
    if side not in ('left', 'right') or len(raw) != 7:
        raise ValueError('A known arm and all seven motor positions are required')
    if not all(math.isfinite(value) for value in raw):
        raise ValueError('Motor positions must be finite')
    # Official ROS uses raw motor radians, unlike LeRobot public degree/sign mapping.
    # Preserve actual arm readings, even outside URDF limits: this is observation.
    # This is measured geometry, not a requested goal. Do not hide negative or
    # out-of-range observations by clipping them to the display's end stops.
    finger = motor_to_finger(side, raw[6])
    names = [f'{side}_joint{i}' for i in range(1, 7)]
    names += [f'{side}_gripper_joint{i}' for i in (1, 2)]
    return names, list(raw[:6]) + [finger] * 2


def resolve_channels(serials, net_root=Path('/sys/class/net')):
    channels = {}
    for side, expected in serials.items():
        found = []
        for path in sorted(Path(net_root).glob('can*')):
            serial = (path / 'device').resolve().parent / 'serial'
            if serial.is_file() and serial.read_text().strip() == expected:
                found.append(path.name)
        if len(found) != 1:
            raise RuntimeError(f'{side}: expected one adapter with serial {expected}; found {found}')
        channels[side] = found[0]
    if len(set(channels.values())) != len(channels):
        raise RuntimeError('Left and right must be different CAN adapters')
    return channels


class PositionReader:
    def __init__(self, channel, controller_factory=None):
        self._call_error = None
        if controller_factory is None:
            from motorbridge import Controller
            from motorbridge.errors import CallError
            controller_factory = Controller
            self._call_error = CallError
        self.lock = threading.Lock()
        self.pool = None
        self.controller = controller_factory(channel=channel)
        self.motors = []
        try:
            for mid in range(1, 8):
                self.motors.append(self.controller.add_robstride_motor(
                    mid, 0xFD, 'rs-06' if mid <= 3 else 'rs-00'))
            self.pool = ThreadPoolExecutor(max_workers=7, thread_name_prefix=f'{channel}-position')
        except Exception:
            self.close()
            raise

    def read(self):
        # The SDK has a separate parameter cache/lock per motor. Overlap independent
        # motors' 8 ms waits; never overlap two transactions on the same handle.
        with self.lock:
            if self.controller is None:
                raise RuntimeError('Position reader is closed')
            futures = [self.pool.submit(m.robstride_get_param_f32_host_id, 0x7019, 0xFD, 100)
                       for m in self.motors]
            wait(futures)  # Also drain the whole batch when any one motor fails.
            try:
                raw = [future.result() for future in futures]
                if not all(math.isfinite(value) for value in raw):
                    raise ValueError('Invalid position response')
            except Exception as exc:
                # Never replace the SDK exception or reissue the failed reads.
                failures = _position_failures(futures)
                exc.position_read_failures = failures
                exc.position_timeout_id = None
                missing = {row['motor_id'] for row in failures}
                if (len(futures) == 7 and missing and all(
                        type(futures[mid-1].exception()) is getattr(self, '_call_error', None)
                        and str(futures[mid-1].exception()) == POSITION_TIMEOUT for mid in missing)):
                    exc.position_timeout_ids = frozenset(missing)
                    if len(missing) == 1:
                        exc.position_timeout_id = failures[0]['motor_id']
                    # Partial samples are evidence of displacement only. Never
                    # expose them as a complete pose or supply a missing value.
                    exc.position_timeout_peers = {mid: f.result() for mid,f in enumerate(futures, 1)
                                                   if mid not in missing}
                if hasattr(exc, 'add_note'):
                    exc.add_note('0x7019 failed motor IDs: ' + ', '.join(str(row['motor_id']) for row in failures))
                raise
            return raw

    def close(self):
        # Do not use Controller context manager: its shutdown sends disable.
        # Close transport first so freeing native handles cannot transmit commands.
        with self.lock:
            if self.controller is None:
                return
            if self.pool is not None:
                self.pool.shutdown(wait=True)
            try:
                self.controller.close_bus()
            finally:
                for motor in self.motors:
                    motor.close()
                self.controller.close()
                self.controller = None
