"""Passively verify that a placed specimen has transferred load to its support."""
from collections import deque
import socket
import struct
import threading
import time

import numpy as np

from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.hardware_observation import resolve_channels


class TorqueReader:
    """Read RS type-2 feedback on the existing SocketCAN channel without polling motors."""

    def __init__(self, channel):
        self.bus = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        try:
            feedback = 0x80000000 | (2 << 24) | 0xfd
            mask = 0x80000000 | (31 << 24) | 0xff
            self.bus.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_FILTER, struct.pack('=II', feedback, mask))
            self.bus.bind((channel,))
            self.bus.settimeout(.12)
        except BaseException:
            self.bus.close()
            raise
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.samples = deque(maxlen=150)
        self.error = None
        self.worker = threading.Thread(target=self._read, name='placement-torque', daemon=True)
        self.worker.start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.worker.join()
        self.bus.close()

    def _read(self):
        frame = struct.Struct('=IB3x8s')
        cycle = {}
        first = 0.
        while not self.stop.is_set():
            try:
                identifier, size, payload = frame.unpack(self.bus.recv(frame.size))
                motor = (identifier >> 8) & 0xff
                if size != 8 or not 1 <= motor <= 6:
                    continue
                if identifier & (0x3f << 16):
                    raise RuntimeError('RS torque feedback reports a motor fault')
                now = time.monotonic()
                if now-first > .016 or motor in cycle:
                    cycle.clear()
                    first = now
                maximum = 36. if motor <= 3 else 14.
                cycle[motor] = maximum * (int.from_bytes(payload[4:6], 'big') / 32767. - 1.)
                if len(cycle) == 6:
                    with self.lock:
                        self.samples.append((now, [cycle[i] for i in range(1, 7)]))
                    cycle.clear()
            except (OSError, RuntimeError) as exc:
                self.error = exc
                return

    def samples_since(self, start):
        with self.lock:
            if self.error or not self.samples or time.monotonic()-self.samples[-1][0] > .16:
                raise RuntimeError('Placement torque feedback unavailable or stale') from self.error
            return np.asarray([values for stamp, values in self.samples if stamp >= start])

    def wait_ready(self, check):
        end = time.monotonic()+.5
        while time.monotonic() < end:
            check()
            if self.error:
                break
            with self.lock:
                if self.samples:
                    return
            time.sleep(.02)
        raise RuntimeError('No fresh RS torque input for placement') from self.error


def feedforward(status, side):
    values = np.asarray((status.get('support_torque') or {}).get(side), dtype=float)
    if values.shape != (6,) or not np.isfinite(values).all():
        raise RuntimeError('Placement gravity feedback unavailable')
    return values


def vertical_jacobian(model, joints, side, relative):
    components = []
    for motor in range(1, 7):
        key = f'{side}_joint{motor}'
        before, after = dict(joints), dict(joints)
        before[key] -= .0001
        after[key] += .0001
        low = fk(model, before)[side+'_tcp'] @ relative
        high = fk(model, after)[side+'_tcp'] @ relative
        components.append((high[2, 3]-low[2, 3])/.0002)
    return np.asarray(components)


class SupportLoad:
    def __init__(self, samples, gravity, jacobian):
        self.jacobian = np.asarray(jacobian)
        self.power = float(self.jacobian @ self.jacobian)
        if not np.isfinite(self.power) or self.power < .005:
            raise RuntimeError('This placement pose cannot resolve vertical support load')
        self.zero = np.median(samples, axis=0)
        self.gravity = gravity
        self.noise = float(np.quantile(abs(self.project(samples, gravity)), .95))

    def project(self, samples, gravity):
        # Positive: the support unloads motor torque in the upward direction.
        return -(samples-self.zero-(gravity-self.gravity)) @ self.jacobian / self.power

    def assess(self, samples, gravity):
        load = self.project(samples, gravity)
        minimum = float(np.quantile(load, .10))
        median = float(np.median(load))
        return dict(projected_n=median, minimum_n=minimum, noise_n=self.noise,
                    supported=minimum > max(.30, 3*self.noise) and median < 3.5)


def stationary_sample(node, reader):
    start = time.monotonic()
    while time.monotonic()-start < .55:
        node.pick_check()
        time.sleep(.025)
    samples = reader.samples_since(start)
    if len(samples) < 17:
        raise RuntimeError('Insufficient fresh torque feedback for placement')
    status, joints = node.state(True)
    return samples, feedforward(status, node.side), joints


def slow_touchdown(path):
    points = path.joint_trajectory.points
    end = points[-1].time_from_start
    duration = end.sec + end.nanosec / 1e9
    scale = max(1., 3./duration)
    for point in points:
        elapsed = point.time_from_start
        ns = round((elapsed.sec * 10**9 + elapsed.nanosec) * scale)
        elapsed.sec, elapsed.nanosec = divmod(ns, 10**9)
        point.velocities = [v/scale for v in point.velocities]
        point.accelerations = [a/scale**2 for a in point.accelerations]
    return path


def confirm_support(node, reader, load):
    settled, gravity, _ = stationary_sample(node, reader)
    evidence = load.assess(settled, gravity)
    node.log('PLACEMENT_SUPPORT_LOAD', **evidence)
    if not evidence['supported']:
        raise RuntimeError('Support load not confirmed; retaining the specimen')


def touch_support(node, trajectory, relative, reader, check):
    samples, gravity, joints = stationary_sample(node, reader)
    load = SupportLoad(samples, gravity, vertical_jacobian(node.model, joints, node.side, relative))
    start = time.monotonic()

    def watch():
        status, _ = node.pick_check()
        check()
        recent = reader.samples_since(time.monotonic()-.12)
        if len(recent) >= 4 and time.monotonic()-start > .20:
            projection = load.project(recent, feedforward(status, node.side))
            if abs(float(np.median(projection))) > 4.5:
                raise RuntimeError('Unexpected load during touchdown; retaining the specimen')

    check()
    node.pick_run_trajectory(trajectory, check=watch)
    confirm_support(node, reader, load)
    return load


def open_torque_reader(node):
    status, _ = node.state(True)
    return TorqueReader(resolve_channels(status['adapter_serials'])[node.side])
