"""RS setup is a local operation, not a general service or motor command."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from device_bridges.lerobot import manipulation_api as api

CAN = '/api/manipulation/can'
PAIR = {'left': 'USB-A', 'right': 'USB-B'}


class Bench:
    def __init__(self):
        self.pair = {}
        self.up = False

    def can_status(self):
        return {'pair': self.pair, 'ready': self.up}

    def can_save(self, pair):
        self.pair = pair
        return self.can_status()

    def can_on(self):
        if not self.pair:
            raise RuntimeError('Pair not registered')
        self.up = True
        return self.can_status()


@pytest.fixture
def bench(monkeypatch):
    robot = Bench()
    monkeypatch.setattr(api, '_provider', lambda: robot)
    monkeypatch.setattr(api.task_console, '_reserve', lambda _: (None, None), raising=False)
    # A simulated peer address avoids any contact with the operator server.
    app = FastAPI()
    @app.middleware('http')
    async def local(req, next_handler):
        req.scope['client'] = (req.headers.get('test-peer', '127.0.0.1'), 1234)
        return await next_handler(req)
    app.include_router(api.router)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        yield client, robot


def test_settings_do_not_start_hardware(bench):
    client, robot = bench
    assert client.get(CAN).json() == {'pair': {}, 'ready': False}
    assert client.put(CAN, json=PAIR).json() == {'pair': PAIR, 'ready': False}
    assert not robot.up
    assert client.post(CAN + '/on', json={}).json()['ready'] is True


@pytest.mark.parametrize('headers', [{'test-peer': '192.0.2.5'}, {'origin': 'https://example.org'}])
def test_no_remote_discovery_or_changes(bench, headers):
    client, robot = bench
    assert client.get(CAN, headers=headers).status_code == 403
    assert client.put(CAN, json=PAIR, headers=headers).status_code == 403
    assert client.post(CAN + '/on', json={}, headers=headers).status_code == 403
    assert not robot.pair and not robot.up


def test_can_on_cannot_take_a_command_or_interface(bench):
    client, robot = bench
    assert client.put(CAN, json={**PAIR, 'iface': 'can8'}).status_code == 422
    assert client.put(CAN, json={**PAIR, 'left': 'bad/serial'}).status_code == 422
    assert client.put(CAN, json={**PAIR, 'left': 'USB-B'}).status_code == 422
    assert client.post(CAN + '/on', json={'command': 'down'}).status_code == 422
    assert not robot.pair and not robot.up


@pytest.fixture
def manual_records(bench, monkeypatch):
    records = []

    class Cell:
        def record_manual(self, ticket, result, *, synchronous):
            records.append((ticket, result, synchronous))

    monkeypatch.setattr(api.task_console, '_reserve', lambda action: (Cell(), 'ticket:' + action))
    return records


def test_busy_workcell_blocks_save(bench, monkeypatch):
    client, robot = bench

    def busy(action):
        raise api.HTTPException(409, 'Busy')

    monkeypatch.setattr(api.task_console, '_reserve', busy)
    assert client.put(CAN, json=PAIR).status_code == 409
    assert not robot.pair


def test_successful_can_changes_release_workcell(bench, manual_records):
    client, _ = bench
    assert client.put(CAN, json=PAIR).status_code == 200
    assert client.post(CAN + '/on', json={}).status_code == 200
    assert manual_records == [
        ('ticket:rs.can.save', {'success': True}, True),
        ('ticket:rs.can.on', {'success': True}, True),
    ]


@pytest.mark.parametrize('phase', ['preflight', 'lost_reply', 'postcheck'])
def test_can_on_failure_releases_ticket_only_before_dispatch(bench, manual_records, tmp_path, monkeypatch, phase):
    from device_bridges.lerobot.providers.rebot.provider import RebotProvider
    from device_bridges.lerobot.providers.rebot.runtime.tools import rs_can
    client, _ = bench
    paths = SimpleNamespace(runtime_root=tmp_path, state_root=tmp_path / 'state')
    monkeypatch.setattr(api, '_provider', lambda: RebotProvider(paths=paths))
    sent = []

    def status(root, *, state):
        error = 'CAN verification failed' if phase == 'preflight' or sent else ''
        return dict(pair=PAIR, adapters=[], ready=False, provisioned=True, error=error)

    def request(pair):
        sent.append(pair)
        if phase == 'lost_reply':
            raise RuntimeError('CAN verification failed')

    monkeypatch.setattr(rs_can, 'status', status)
    monkeypatch.setattr(rs_can, '_request_up', request)
    result = client.post(CAN + '/on', json={})
    assert result.status_code == 409
    assert result.json()['detail'] == 'CAN verification failed'
    if phase == 'preflight':
        assert sent == []
        assert manual_records == [('ticket:rs.can.on', {'not_dispatched': True}, True)]
    else:
        assert sent == [PAIR]
        assert manual_records == []


@pytest.mark.parametrize(('proof', 'released'), [
    (None, False),
    (1, False),
    (True, True),
])
def test_failed_save_needs_explicit_preflight_proof(bench, manual_records, monkeypatch, proof, released):
    client, robot = bench

    def fail(pair):
        exc = OSError('Profile unavailable')
        if proof is not None:
            exc.not_dispatched = proof
        raise exc

    monkeypatch.setattr(robot, 'can_save', fail)
    assert client.put(CAN, json=PAIR).status_code == 409
    expected = [('ticket:rs.can.save', {'not_dispatched': True}, True)] if released else []
    assert manual_records == expected


@pytest.mark.parametrize(('code', 'stderr', 'safe'), [
    (2, 'RS_CAN_PRECHECK_FAILED: Setup required\n', True),
    (1, 'RS_CAN_PRECHECK_FAILED: arbitrary\n', False),
    (2, 'other error RS_CAN_PRECHECK_FAILED: untrusted\n', False),
    (2, 'RS_CAN_PRECHECK_FAILED: untrusted\nowner started\n', False),
])
def test_only_pre_owner_rejection_releases_workcell(tmp_path, monkeypatch, code, stderr, safe):
    from device_bridges.lerobot.providers.rebot import provider as mod
    root = SimpleNamespace(runtime_root=tmp_path, workcell_root=tmp_path)
    provider = mod.RebotProvider(paths=root)
    assert provider.capabilities()['endpoints']['can_on'] == CAN + '/on'
    def issue(args, **kwargs):
        if args[2] == 'status':
            return SimpleNamespace(returncode=0, stdout='{"container_running":false,"motor_pids":[]}', stderr='')
        return SimpleNamespace(returncode=code, stderr=stderr, stdout='')
    monkeypatch.setattr(mod.subprocess, 'run', issue)
    result = provider.prepare_service('planning')
    assert not result['success']
    assert result.get('not_dispatched', False) is safe


def test_can_status_shows_stale_hold_even_before_activation(tmp_path, monkeypatch):
    from device_bridges.lerobot.providers.rebot.provider import RebotProvider
    from device_bridges.lerobot.providers.rebot.runtime.tools import rs_can
    state = tmp_path / 'state'
    state.mkdir()
    (state / 'motor-hold-targets.json').write_text('{"adapter_serials":{}}')
    root = SimpleNamespace(runtime_root=tmp_path, state_root=state)
    monkeypatch.setattr(rs_can, '_discover', lambda: [])
    monkeypatch.setattr(rs_can, '_links_ready', lambda *_: True)
    monkeypatch.setattr(rs_can, '_calibration', lambda *_: {})
    monkeypatch.setattr(rs_can, 'ALLOWLIST', tmp_path / 'no-policy')
    info = RebotProvider(paths=root).can_status()
    assert not info['ready']
    assert 'motor-hold-targets' in info['error']


def test_prepare_recovers_only_a_confirmed_exited_owner(tmp_path, monkeypatch):
    from device_bridges.lerobot.providers.rebot import provider as mod
    root = SimpleNamespace(runtime_root=tmp_path, workcell_root=tmp_path)
    provider = mod.RebotProvider(paths=root)
    evidence = dict(container_running=True, motor_pids=[], restore_owner_pid=99999999)
    calls = []
    def issue(args, **kwargs):
        calls.append(args[2:])
        return SimpleNamespace(returncode=0, stdout=mod.json.dumps(evidence), stderr='')
    monkeypatch.setattr(mod.subprocess, 'run', issue)
    monkeypatch.setattr(mod, '_session_command', lambda args: args)
    assert provider.prepare_service('planning')['success']
    assert calls == [['status'], ['start', '--no-auto-reset-errors', '--headless',
                                  '--restore-owner-pid', '99999999']]
    for change in (dict(motor_pids=[321]), dict(restore_owner_pid=None)):
        calls.clear()
        evidence.update(motor_pids=[], restore_owner_pid=99999999)
        evidence.update(change)
        result = provider.prepare_service('planning')
        assert result['not_dispatched'] and not result['success']
        assert calls == [['status']]


@pytest.mark.parametrize('name', ['planning', 'tasks', 'workcell', 'vision'])
def test_web_service_does_not_own_manipulation_children(tmp_path, monkeypatch, name):
    from device_bridges.lerobot.providers.rebot import provider as mod
    root = SimpleNamespace(runtime_root=tmp_path, workcell_root=tmp_path)
    provider = mod.RebotProvider(paths=root)
    calls = []
    def issue(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    monkeypatch.setattr(mod.subprocess, 'run', issue)
    monkeypatch.setattr(mod.Path, 'read_text', lambda _: '0::/app.slice/ax4lab-live.service\n')
    assert provider.service_action(name, 'start', {})['success']
    assert calls[0][:3] == ['systemd-run', '--user', '--scope']
    monkeypatch.setattr(mod.Path, 'read_text', lambda _: '0::/app.slice/run-123.scope\n')
    assert provider.service_action(name, 'start', {})['success']
    assert 'systemd-run' not in calls[1]


def test_controller_exit_and_late_sample_are_distinct(tmp_path, monkeypatch):
    from device_bridges.lerobot.providers.rebot import provider as mod
    root = SimpleNamespace(runtime_root=tmp_path, state_root=tmp_path, workcell_root=tmp_path)
    provider = mod.RebotProvider(paths=root)
    def offline(*args, **kwargs):
        raise OSError('offline')
    monkeypatch.setattr(mod, 'urlopen', offline)
    phase = tmp_path / '.runtime/planning/services.json'
    phase.parent.mkdir(parents=True)
    phase.write_text('{"phase":"ready"}')
    snapshot = tmp_path / 'hardware-sink-status.json'
    data = dict(pid=mod.os.getpid(), controller_running=True, timestamp=1, input_source='direct',
                planning_support=True, manual_enable=True, enabled=True, recovery=dict(busy=False),
                tracking=dict(left=False, right=False), teaching={k:dict(phase='HOLD') for k in ('left','right')})
    snapshot.write_text(mod.json.dumps(data))
    assert provider.service_status()['services']['controller']['feedback_pending']
    data.update(pid=99999999, controller_running=False, timestamp=mod.time.time())
    snapshot.write_text(mod.json.dumps(data))
    controller = provider.service_status()['services']['controller']
    assert not controller['connected'] and controller['restore_owner_pid'] == data['pid']
    phase.write_text('{"phase":"stopped"}')
    assert 'restore_owner_pid' not in provider.service_status()['services']['controller']


def test_unconfirmed_torque_does_not_report_disabled(tmp_path, monkeypatch):
    from device_bridges.lerobot.providers.rebot import provider as mod
    root = SimpleNamespace(runtime_root=tmp_path, state_root=tmp_path, workcell_root=tmp_path)
    def offline(*args, **kwargs):
        raise OSError('offline')
    monkeypatch.setattr(mod, 'urlopen', offline)
    (tmp_path / 'hardware-sink-status.json').write_text(mod.json.dumps(dict(
        timestamp=mod.time.time(), enabled=False, controller_running=True, off_unconfirmed=['left'])))
    status = mod.RebotProvider(paths=root).service_status()['services']['controller']
    assert status['state'] == 'off_unconfirmed' and status['off_unconfirmed'] == ['left']
    assert status['interrupted']
