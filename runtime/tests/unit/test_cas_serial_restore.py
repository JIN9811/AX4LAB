"""CAS connection recovery must preserve identity without treating idle as failure."""
import time

import pytest

from device_bridges.serial_communication.errors import SerialError
from device_bridges.serial_communication.service import SerialService
from test_serial_service import FakeTransport


@pytest.fixture
def cas_rig(tmp_path):
    ports = [{'port': '/dev/ttyUSB0', 'device_id': 'usb:CAS:receiver', 'available': True}]
    opened = []

    def factory(settings):
        transport = FakeTransport()
        opened.append((settings['port'], transport))
        return transport

    kwargs = dict(port_provider=lambda: ports, transport_factory=factory, restore_interval_s=None)
    service = SerialService(tmp_path/'profiles.json', tmp_path/'logs', **kwargs)
    profile = service.create_profile({'module_id': 'cas_mwii_plus', 'settings': {'port': '/dev/ttyUSB0'}})
    yield service, profile['id'], ports, opened, kwargs
    service.shutdown()


def test_connected_cas_restores_after_server_restart_and_reads_fresh(cas_rig):
    service, identity, _, opened, kwargs = cas_rig
    service.connect(identity)
    assert service.status(identity)['auto_restore']['enabled']
    assert service.read(identity, .5)['values']['weight'] == 8.56
    service.shutdown()
    restored = SerialService(service.store.path, service.log_root, **kwargs)
    try:
        restored.restore_once()
        assert len(opened) == 2
        assert opened[-1][1].sent == []
        assert restored.latest(identity)['measurement'] is None
        assert restored.status(identity)['state'] == 'connected'
        assert restored.read(identity, .5)['values']['weight'] == 8.56
        assert opened[-1][1].sent == [b'P']
    finally:
        restored.shutdown()


@pytest.mark.parametrize('previous_reply', [False, True])
def test_idle_cas_keeps_same_connection_even_when_measurement_is_stale(cas_rig, previous_reply):
    service, identity, _, opened, _ = cas_rig
    service.connect(identity)
    session = service.sessions[identity]
    if previous_reply:
        service.read(identity, .5)
        with session.cv:
            session.measurement['received_at'] -= 3600
    service.restore_once(now=time.monotonic()+3600)
    assert service.status(identity)['auto_restore']['enabled']
    assert service.sessions[identity] is session
    assert len(opened) == 1
    assert not opened[0][1].closed


def test_cas_reply_timeout_does_not_close_healthy_transport(cas_rig):
    service, identity, _, opened, _ = cas_rig
    service.connect(identity)
    opened[0][1].reply = False
    with pytest.raises(SerialError, match='timed out'):
        service.read(identity, .1)
    service.restore_once(now=time.monotonic()+31)
    assert service.status(identity)['auto_restore']['enabled']
    assert len(opened) == 1
    opened[0][1].reply = True
    assert service.read(identity, .5)['values']['weight'] == 8.56


def test_cas_unplug_recovers_only_saved_usb_after_renumbering_with_bounded_retries(cas_rig):
    service, identity, ports, opened, _ = cas_rig
    service.connect(identity)
    opened[0][1].closed = True
    deadline = time.monotonic()+1
    while service.sessions[identity].state != 'error' and time.monotonic() < deadline:
        time.sleep(.01)
    assert service.sessions[identity].state == 'error'
    ports[:] = [{'port': '/dev/ttyUSB0', 'device_id': 'usb:OTHER:receiver', 'available': True}]
    now = time.monotonic()
    service.restore_once(now=now)
    status = service.status(identity)['auto_restore']
    assert status['state'] == 'waiting_for_device'
    for _ in range(20):
        service.restore_once(now=now+.1)
    assert service.status(identity)['auto_restore']['attempts'] == status['attempts']
    assert len(opened) == 1
    ports.append({'port': '/dev/ttyUSB4', 'device_id': 'usb:CAS:receiver', 'available': True})
    service.restore_once(now=now+31)
    assert len(opened) == 2
    assert opened[-1][0] == '/dev/ttyUSB4'
    assert all(not transport.sent for _, transport in opened)
    assert service.read(identity, .5)['values']['weight'] == 8.56


def test_manual_cas_disconnect_is_preserved_across_restart(cas_rig):
    service, identity, _, opened, kwargs = cas_rig
    service.connect(identity)
    assert service.status(identity)['auto_restore']['enabled']
    service.disconnect(identity)
    service.shutdown()
    restored = SerialService(service.store.path, service.log_root, **kwargs)
    try:
        restored.restore_once()
        assert len(opened) == 1
        assert not restored.status(identity)['auto_restore']['enabled']
    finally:
        restored.shutdown()


def test_cas_settings_change_requires_explicit_reconnect(cas_rig):
    service, identity, _, opened, _ = cas_rig
    service.connect(identity)
    service.update_profile(identity, {'settings': {'baudrate': 19200}}, 1)
    service.sessions[identity].close()
    service.restore_once()
    assert len(opened) == 1
    assert service.status(identity)['auto_restore']['state'] == 'settings_changed'


def test_never_connected_cas_is_not_opened(cas_rig):
    service, identity, _, opened, _ = cas_rig
    service.restore_once()
    assert not opened
    assert not service.status(identity)['auto_restore']['enabled']
