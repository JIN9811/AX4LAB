import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from rebot_vr_mock.grasp_search import Region

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

import scale_weigh
from scale_weigh import (CasScale, ScaleWeighError, WeightReading, plan_scale_pan,
                         plan_scale_paths, weigh_and_regrasp)


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        elapsed = 0.0

        def monotonic(self):
            return self.elapsed

        def time(self):
            return 1000.0 + self.elapsed

        def sleep(self, seconds):
            self.elapsed += seconds

    clock = Clock()
    monkeypatch.setattr(scale_weigh, 'time', clock)
    return clock


class Robot:
    def __init__(self, events, *, route=True, clear=True, holding=True):
        self.events = events
        self.plan = object() if route else None
        self.clear = clear
        self.holding = holding

    def prepare(self):
        self.events.append('checked route')
        return self.plan

    def place_and_retreat(self, plan):
        assert plan is self.plan
        self.events.append('released and retreated')

    def verify_supported_and_clear(self, plan):
        assert plan is self.plan
        self.events.append('checked support and clearance')
        return self.clear

    def regrasp_and_lift(self, plan):
        assert plan is self.plan
        self.events.append('regrasped and lifted')

    def verify_holding(self, plan):
        assert plan is self.plan
        self.events.append('checked holding')
        return self.holding


class Scale:
    def __init__(self, clock, events, readings=(), *, ready=True):
        self.clock, self.events = clock, events
        self.readings = iter(readings)
        self.sequence = 0
        self.ready = ready

    def verify_ready(self):
        self.events.append('checked scale connection')
        if not self.ready:
            raise RuntimeError('Scale is disconnected')

    def read(self, timeout_s):
        self.events.append('read mass')
        self.sequence += 1
        reading = next(self.readings, 0.0)
        if isinstance(reading, WeightReading):
            return reading
        return WeightReading(reading, self.clock.time(), self.sequence)


def test_reads_fresh_stable_mass_while_clear_then_regrasps(clock):
    events = []
    stale = WeightReading(42.0, clock.time() - 1, 1)
    scale = Scale(clock, events, [stale, 18.0, 12.2, 12.3, 12.25])
    result = weigh_and_regrasp(Robot(events), scale)

    assert result.weight_g == 12.25
    assert result.specimen_state == 'held'
    assert [sample.sequence for sample in result.samples] == [3, 4, 5]
    assert events.index('released and retreated') < events.index('checked support and clearance')
    assert events.index('read mass') == events.index('checked support and clearance') + 1
    assert events[-3:] == ['read mass', 'regrasped and lifted', 'checked holding']


@pytest.mark.parametrize('ready,route', [(False, True), (True, False)])
def test_missing_scale_connection_or_regrasp_path_keeps_grip(clock, ready, route):
    events = []
    with pytest.raises(ScaleWeighError) as error:
        weigh_and_regrasp(Robot(events, route=route), Scale(clock, events, ready=ready))
    assert error.value.specimen_state == 'held'
    assert 'released and retreated' not in events


def test_unverified_clearance_blocks_weighing_and_regrasp(clock):
    events = []
    with pytest.raises(ScaleWeighError) as error:
        weigh_and_regrasp(Robot(events, clear=False), Scale(clock, events))
    assert error.value.specimen_state == 'unknown'
    assert 'read mass' not in events
    assert 'regrasped and lifted' not in events


def test_unstable_or_duplicate_measurements_leave_verified_specimen_on_scale(clock):
    events = []
    scale = Scale(clock, events, [12.0, WeightReading(12.0, 1000.25, 1), 12.0, 0.0, 12.0])
    with pytest.raises(ScaleWeighError) as error:
        weigh_and_regrasp(Robot(events), scale, timeout_s=1.3)
    assert error.value.phase == 'weigh'
    assert error.value.specimen_state == 'on_scale'
    assert error.value.weight_g is None
    assert 'regrasped and lifted' not in events


def test_failed_lift_verification_retains_mass_and_requires_reconciliation(clock):
    events = []
    with pytest.raises(ScaleWeighError) as error:
        weigh_and_regrasp(Robot(events, holding=False), Scale(clock, events, [12.0] * 3))
    assert error.value.specimen_state == 'unknown'
    assert error.value.weight_g == 12.0


def test_cancellation_during_weigh_leaves_verified_specimen_on_scale(clock):
    events = []

    def check():
        if 'read mass' in events:
            raise RuntimeError('Canceled')

    with pytest.raises(ScaleWeighError, match='Canceled') as error:
        weigh_and_regrasp(Robot(events), Scale(clock, events, [12.0]*3), check=check)
    assert error.value.specimen_state == 'on_scale'
    assert 'regrasped and lifted' not in events


def pan_targets(dimensions=(.04, .03, .02)):
    pan = Region(x=.7, y=-.27, z=.125, yaw=0., size=.13, surface='scale_pan', circle=True)
    attachment = np.eye(4)
    attachment[:3, 3] = [.006, .003, -.020]
    return plan_scale_pan(attachment, np.eye(4), dimensions, pan, yaw=np.pi / 2)


def test_scale_pan_centers_tcp_xy_and_preserves_level_height_and_attachment():
    targets = pan_targets()
    assert targets['object_settled'][:3, 3] == pytest.approx([.697, -.264, .135])
    assert targets['point'] == pytest.approx([.697, -.264, .125])
    assert targets['final'][:3, 3] == pytest.approx([.7, -.27, .160])
    assert targets['pre'][:3, 3] == pytest.approx([.7, -.27, .215])
    assert targets['regrasp'][:3, 3] == pytest.approx([.7, -.27, .155])
    assert targets['lift'] == pytest.approx(targets['pre'])
    with pytest.raises(ValueError, match='footprint'):
        pan_targets(dimensions=(.14, .03, .02))


def test_scale_preflight_validates_open_regrasp_before_any_release(clock):
    events = []
    targets = pan_targets()
    robot = Robot(events)

    def plan_arm(stage, start, end):
        events.append(stage)
        if stage == 'approach_open':
            assert start == pytest.approx(targets['pre'])
            assert end == pytest.approx(targets['regrasp'])
            return None
        return (start, end)

    robot.prepare = lambda: plan_scale_paths(targets, np.eye(4), plan_arm=plan_arm,
                                             check_gripper=lambda *_: True)
    with pytest.raises(ScaleWeighError, match='approach_open') as error:
        weigh_and_regrasp(robot, Scale(clock, events))
    assert error.value.specimen_state == 'held'
    assert 'released and retreated' not in events
    assert 'read mass' not in events


def test_cas_uses_fresh_profile_read_and_normalizes_mass_units(monkeypatch):
    ident = 'a' * 32
    calls = []

    class Response:
        def __init__(self, value):
            self.value = value

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, *args):
            return json.dumps(self.value).encode()

    def open_request(request, timeout):
        calls.append((request.get_method(), request.selector, request.data))
        if request.selector.endswith('/profiles'):
            return Response({'profiles': [{'id': ident, 'module_id': 'cas_mwii_plus', 'module_available': True}]})
        if request.selector.endswith('/status'):
            return Response({'profile_id': ident, 'state': 'connected', 'session_id': 'session-1',
                             'needs_reconnect': False})
        return Response({'kind': 'measurement', 'valid': True, 'units': {'weight': 'kg'},
                         'values': {'weight': .01275}, 'stable': None, 'received_at': 1000., 'sequence': 8})

    scale = CasScale(url='http://127.0.0.1:7861', profile_id=ident)
    monkeypatch.setattr(scale.opener, 'open', open_request)
    scale.verify_ready()
    assert scale.read(1.5) == WeightReading(12.75, 1000., 8)
    reads = [(method, path, json.loads(body)) for method, path, body in calls if method == 'POST']
    assert reads == [('POST', f'/api/serial/profiles/{ident}/read', {'timeout_s': 1.5})]
    assert all('/latest' not in path for _, path, _ in calls)


def test_demo_records_simulated_release_weigh_and_regrasp():
    script = Path(scale_weigh.__file__)
    run = subprocess.run([sys.executable, str(script), '--demo'], check=True, capture_output=True, text=True)
    data = json.loads(run.stdout)
    assert data['mode'] == 'simulation'
    assert data['weight_g'] == 12.25 and data['specimen_state'] == 'held'
    steps = [event['step'] for event in data['events']]
    assert steps[steps.index('support_and_clearance_verified'):] == [
        'support_and_clearance_verified', 'scale_read', 'scale_read', 'scale_read',
        'approach_open', 'close_on_pan', 'lift_loaded', 'holding_verified',
    ]


def test_cas_retries_a_missed_print_reply_within_existing_measurement_deadline(clock, monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError
    scale = CasScale(profile_id='a' * 32)
    scale.session_id = 'same-session'
    monkeypatch.setattr(scale, '_session', lambda: 'same-session')
    replies = []

    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, *args):
            return json.dumps({'kind': 'measurement', 'valid': True, 'units': {'weight': 'g'},
                               'values': {'weight': 31.29}, 'stable': True,
                               'received_at': clock.time(), 'sequence': len(replies)}).encode()

    def send(request, timeout):
        replies.append(clock.time())
        if len(replies) == 1:
            clock.sleep(json.loads(request.data)['timeout_s'])
            raise HTTPError(request.full_url, 504, 'Gateway Timeout', {},
                            BytesIO(b'{"detail":{"code":"timeout","message":"Measurement request timed out"}}'))
        clock.sleep(.1)
        return Response()

    monkeypatch.setattr(scale.opener, 'open', send)
    grams, samples = scale_weigh.collect_stable_weight(scale, check=lambda: None, timeout_s=6.)
    assert grams == 31.29
    assert len(samples) == 3
    assert clock.elapsed < 6.
