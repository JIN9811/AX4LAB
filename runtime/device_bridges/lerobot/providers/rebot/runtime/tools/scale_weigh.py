"""Weigh a verified held specimen on the scale pan, then pick it up again."""

from collections import deque
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
from statistics import median
import sys
import time
from typing import Protocol, TypeVar
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

SCALE_RELEASE_CLEARANCE_M = .005


@dataclass(frozen=True)
class WeightReading:
    grams: float
    received_at: float
    sequence: int
    stable: bool | None = None


@dataclass(frozen=True)
class WeighResult:
    weight_g: float
    samples: tuple[WeightReading, ...]
    specimen_state: str = 'held'


class ScaleWeighError(RuntimeError):
    def __init__(self, phase, specimen_state, reason, weight_g=None):
        super().__init__(f'{phase}: {reason}')
        self.phase = phase
        self.specimen_state = specimen_state
        self.weight_g = weight_g


class ScaleReadError(RuntimeError):
    """Only instrument/data failure; never a cancellation or robot fault."""


class ScaleResponseTimeout(ScaleReadError):
    """A print request got no measurement; retry within the measurement budget."""


Plan = TypeVar('Plan')


class ScaleRobot(Protocol[Plan]):
    """Adapt the existing table placement path to the registered scale pan."""

    def prepare(self) -> Plan:
        """Check current holding and plan placement, open retreat, regrasp and lift without moving."""

    def place_and_retreat(self, plan: Plan) -> None:
        """Use the checked pan placement pose, release and withdraw fully clear of the pan."""

    def verify_supported_and_clear(self, plan: Plan) -> bool:
        """Verify that the specimen is supported and aligned for regrasp, with the gripper fully clear."""

    def regrasp_and_lift(self, plan: Plan) -> None:
        """Use the checked short return path and require gripper contact before lifting."""

    def verify_holding(self, plan: Plan) -> bool:
        """Verify that the specimen followed the lift and remains held at the endpoint."""


class ScaleReader(Protocol):
    def verify_ready(self) -> None:
        """Raise if the configured scale connection is unavailable."""

    def read(self, timeout_s: float) -> WeightReading:
        """Request a fresh reading with a host Unix timestamp and session sequence."""


def plan_scale_pan(tcp_box, reference_world, dimensions, support, *, yaw=0., pre_height=.055,
                   tcp_offset_xy=(0., 0.)):
    """Place relative to the pan center, checking the actual settled footprint."""
    from rebot_vr_mock.point_place import placement_targets

    if support.surface != 'scale_pan':
        raise ValueError('Scale weighing requires the registered scale pan')
    point = [support.x, support.y, support.z]
    targets = placement_targets(tcp_box, reference_world, dimensions, point, yaw, support=support,
                                pre_height=pre_height, release_clearance=SCALE_RELEASE_CLEARANCE_M)
    # User-selected XY reference is the fingertip plane, not the inferred box
    # center. Translate the whole placement so approach/regrasp and attached
    # geometry stay coherent; retain the existing Z, rotation and pan footprint.
    for axis, center in enumerate((support.x, support.y)):
        point[axis] += center + tcp_offset_xy[axis] - targets['final'][axis, 3]
    targets = placement_targets(tcp_box, reference_world, dimensions, point, yaw, support=support,
                                pre_height=pre_height, release_clearance=SCALE_RELEASE_CLEARANCE_M)
    regrasp = targets['final'].copy()
    regrasp[:3, 3] += targets['object_settled'][:3, 3] - targets['object_final'][:3, 3]
    return dict(targets, point=point, regrasp=regrasp, lift=targets['pre'].copy())


def plan_scale_paths(targets, current_tcp, *, plan_arm, check_gripper):
    """Require every arm and jaw motion before releasing the specimen.

    ``plan_arm(stage, start, end)`` returns a collision-checked path or None.
    The ``loaded`` stages model the attached specimen. The ``open`` stages
    model fully opened jaws and the settled specimen fixed on the scale.
    ``check_gripper(stage, tcp)`` verifies the full jaw motion at that TCP.
    Both callbacks plan without moving the robot.
    """
    from rebot_vr_mock.bimanual_reorient import rigid

    paths = {}

    def arm(stage, start, end):
        path = plan_arm(stage, start, end)
        if path is None:
            raise RuntimeError(f'No collision-checked scale path for {stage}')
        paths[stage] = path

    clear, release, regrasp = targets['pre'], targets['final'], targets['regrasp']
    arm('carry_loaded', rigid(current_tcp), clear)
    arm('descend_loaded', clear, release)
    if check_gripper('release', release) is not True:
        raise RuntimeError('Gripper opening at the scale could not be verified')
    arm('retreat_open', release, clear)
    arm('approach_open', clear, regrasp)
    if check_gripper('close', regrasp) is not True:
        raise RuntimeError('Gripper closure at the scale could not be verified')
    arm('lift_loaded', regrasp, targets['lift'])
    return paths


def collect_stable_weight(scale: ScaleReader, *, check, timeout_s):
    """Require three consecutive distinct, positive readings within 0.1 g."""
    deadline = time.monotonic() + timeout_s
    samples = deque(maxlen=3)
    last_sequence, last_received_at = 0, 0.
    while deadline - time.monotonic() >= .1:
        check()
        remaining = deadline - time.monotonic()
        if remaining < .1:
            break
        requested_at = time.time()
        try:
            sample = scale.read(min(remaining, 3.))
        except ScaleResponseTimeout:
            check()
            samples.clear()
            time.sleep(max(0., min(.25, deadline - time.monotonic())))
            continue
        check()
        if time.monotonic() >= deadline:
            break
        if (type(sample.sequence) is int and sample.sequence > last_sequence
                and requested_at <= sample.received_at <= time.time() and sample.received_at > last_received_at):
            last_sequence, last_received_at = sample.sequence, sample.received_at
            if sample.stable is not False and math.isfinite(sample.grams) and sample.grams > 0:
                samples.append(sample)
                values = [reading.grams for reading in samples]
                if len(values) == 3 and max(values) - min(values) <= .1 + 1e-9:
                    return median(values), tuple(samples)
            else:
                samples.clear()
        else:
            samples.clear()
        time.sleep(max(0., min(.25, deadline - time.monotonic())))
    raise ScaleReadError('Timed out waiting for three fresh and stable scale readings')


def weigh_and_regrasp(robot: ScaleRobot, scale: ScaleReader, *, check=lambda: None, timeout_s=12.) -> WeighResult:
    """Run one isolated cycle starting with an already verified held specimen.

    ``check`` raises on cancellation or a failed safety check.
    A failed operation reports the last verified specimen state. A motion whose
    endpoint could not be verified reports ``unknown`` for reconciliation.
    """
    if type(timeout_s) not in (float, int) or not math.isfinite(timeout_s) or timeout_s < .1:
        raise ValueError('Measurement timeout must be at least 0.1 seconds')
    phase, state, weight_g = 'prepare', 'held', None
    try:
        check()
        scale.verify_ready()
        check()
        plan = robot.prepare()
        if plan is None:
            raise RuntimeError('No checked placement and regrasp path')
        check()
        phase, state = 'place', 'unknown'
        robot.place_and_retreat(plan)
        phase = 'verify_placement'
        check()
        if robot.verify_supported_and_clear(plan) is not True:
            raise RuntimeError('Scale support, regrasp alignment or gripper clearance could not be verified')
        phase, state = 'weigh', 'on_scale'
        weight_g, samples = collect_stable_weight(scale, check=check, timeout_s=timeout_s)
        check()
        phase, state = 'regrasp', 'unknown'
        robot.regrasp_and_lift(plan)
        phase = 'verify_holding'
        check()
        if robot.verify_holding(plan) is not True:
            raise RuntimeError('Specimen did not verify as held after the lift')
    except (RuntimeError, OSError, ValueError) as exc:
        raise ScaleWeighError(phase, state, str(exc), weight_g) from exc
    return WeighResult(weight_g, samples)


class CasScale:
    """Use an operator-connected AX4LAB CAS profile through its loopback API."""

    def __init__(self, url=None, profile_id=None):
        from rebot_vr_mock.workcell_live import NoRedirect

        self.url = (url or os.environ.get('REBOT_SCALE_AX4LAB_URL', 'http://127.0.0.1:7861')).rstrip('/')
        target = urlsplit(self.url)
        if (target.scheme not in ('http', 'https') or target.hostname not in ('localhost', '127.0.0.1', '::1')
                or target.path or target.query or target.fragment or target.username is not None):
            raise ValueError('Use an AX4LAB loopback origin')
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.profile_id = profile_id or os.environ.get('REBOT_SCALE_PROFILE_ID')
        self.session_id = None

    def _request(self, path, *, body=None, timeout=2.):
        request = Request(self.url + '/api/serial' + path)
        if body is not None:
            request.data = json.dumps(body).encode()
            request.add_header('Content-Type', 'application/json')
        try:
            with self.opener.open(request, timeout=timeout) as response:
                value = json.loads(response.read(65536))
        except HTTPError as exc:
            try:
                detail = json.loads(exc.read(65536)).get('detail', {})
            except (ValueError, OSError):
                detail = {}
            if exc.code == 504 and isinstance(detail, dict) and detail.get('code') == 'timeout':
                raise ScaleResponseTimeout('CAS print request received no measurement before timeout') from exc
            raise ScaleReadError(f'AX4LAB scale request failed (HTTP {exc.code})') from exc
        except (OSError, ValueError) as exc:
            raise ScaleReadError('AX4LAB scale API unavailable or returned invalid data') from exc
        if not isinstance(value, dict):
            raise ScaleReadError('Invalid AX4LAB scale response')
        return value

    def _session(self):
        status = self._request(f'/profiles/{self.profile_id}/status')
        session = status.get('session_id')
        if (status.get('profile_id') != self.profile_id or status.get('state') != 'connected'
                or status.get('needs_reconnect') is not False or not isinstance(session, str) or not session):
            raise ScaleReadError('Connect the CAS MWII Plus profile in AX4LAB with its current settings')
        return session

    def verify_ready(self):
        self.session_id = None
        profiles = self._request('/profiles').get('profiles')
        if not isinstance(profiles, list):
            raise ScaleReadError('AX4LAB did not return serial profiles')
        candidates = [profile['id'] for profile in profiles if isinstance(profile, dict)
                      and profile.get('module_id') == 'cas_mwii_plus' and profile.get('module_available') is True
                      and isinstance(profile.get('id'), str) and re.fullmatch(r'[a-f0-9]{32}', profile['id'])
                      and (self.profile_id is None or profile['id'] == self.profile_id)]
        if len(candidates) != 1:
            raise ScaleReadError('Select a unique AX4LAB CAS MWII Plus profile')
        self.profile_id = candidates[0]
        self.profile_revision = next((p.get('revision') for p in profiles
                                      if isinstance(p, dict) and p.get('id') == self.profile_id), None)
        self.session_id = self._session()

    def read(self, timeout_s):
        if self.session_id is None:
            raise ScaleReadError('Check the scale connection before weighing')
        row = self._request(f'/profiles/{self.profile_id}/read', body={'timeout_s': timeout_s},
                            timeout=timeout_s + .5)
        if self._session() != self.session_id:
            raise ScaleReadError('AX4LAB changed scale connections during weighing')
        try:
            unit = row['units']['weight']
            value, timestamp, sequence, stable = row['values']['weight'], row['received_at'], row['sequence'], row['stable']
            grams = value * {'mg': .001, 'g': 1., 'kg': 1000.}[unit]
        except (KeyError, OverflowError, TypeError) as exc:
            raise ScaleReadError('The CAS reply has no mass in mg, g or kg') from exc
        if (row.get('kind') != 'measurement' or row.get('valid') is not True
                or type(value) not in (float, int) or not math.isfinite(grams)
                or type(timestamp) not in (float, int) or not math.isfinite(timestamp)
                or type(sequence) is not int or sequence < 1 or (stable is not None and type(stable) is not bool)):
            raise ScaleReadError('Invalid CAS MWII Plus measurement')
        return WeightReading(grams, timestamp, sequence, stable)


def _demo():
    import numpy as np
    from rebot_vr_mock.grasp_search import Region

    pan = Region(x=.7, y=-.27, z=.125, yaw=0., size=.13, surface='scale_pan', circle=True)
    attachment, current_tcp = np.eye(4), np.eye(4)
    attachment[2, 3] = -.02
    current_tcp[:3, 3] = [.45, -.2, .25]
    targets = plan_scale_pan(attachment, current_tcp @ attachment, [.04, .03, .02], pan)
    events = []

    def record(step, **detail):
        events.append(dict(step=step, **detail))

    class SimulatedRobot:
        tcp = current_tcp.copy()
        gripping = True
        on_pan = False

        def prepare(self):
            paths = plan_scale_paths(targets, self.tcp, plan_arm=lambda stage, start, end: (start, end),
                                     check_gripper=lambda stage, tcp: True)
            record('paths_planned', paths=list(paths), validation='simulated')
            return paths

        def move(self, paths, step):
            start, end = paths[step]
            if not np.allclose(self.tcp, start):
                raise RuntimeError('Simulated TCP did not match the planned start')
            self.tcp = end.copy()
            record(step, tcp_m=self.tcp[:3, 3].round(6).tolist())

        def place_and_retreat(self, paths):
            self.move(paths, 'carry_loaded')
            self.move(paths, 'descend_loaded')
            self.gripping, self.on_pan = False, True
            record('release_on_pan')
            self.move(paths, 'retreat_open')

        def clear(self):
            return bool(self.on_pan and not self.gripping and np.allclose(self.tcp, targets['pre']))

        def verify_supported_and_clear(self, paths):
            record('support_and_clearance_verified')
            return self.clear()

        def regrasp_and_lift(self, paths):
            self.move(paths, 'approach_open')
            self.gripping = True
            record('close_on_pan')
            self.move(paths, 'lift_loaded')
            self.on_pan = False

        def verify_holding(self, paths):
            record('holding_verified')
            return bool(self.gripping and not self.on_pan and np.allclose(self.tcp, targets['lift']))

    robot = SimulatedRobot()

    class SimulatedScale:
        readings = iter(enumerate((12.2, 12.25, 12.3), start=1))

        def verify_ready(self):
            record('scale_ready')

        def read(self, timeout_s):
            if not robot.clear():
                raise RuntimeError('Simulated scale is not clear of the gripper')
            sequence, grams = next(self.readings)
            record('scale_read', grams=grams, sequence=sequence)
            return WeightReading(grams, time.time(), sequence)

    result = weigh_and_regrasp(robot, SimulatedScale())
    return dict(mode='simulation', weight_g=result.weight_g, specimen_state=result.specimen_state, events=events)


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='Run the scale placement, weighing and regrasp simulation.')
    parser.add_argument('--demo', action='store_true', required=True, help='Use synthetic motion and weight readings.')
    parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/rebot_vr_mock'))
    print(json.dumps(_demo(), indent=2))
