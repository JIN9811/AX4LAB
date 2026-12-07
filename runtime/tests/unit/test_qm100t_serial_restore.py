import time

import pytest

from device_bridges.serial_communication.service import SerialService
from device_bridges.serial_communication.errors import SerialError
from test_serial_service import FakeTransport


@pytest.fixture
def restore_rig(tmp_path):
    ports = [{'port': '/dev/ttyUSB1', 'device_id': 'usb:QM:receiver', 'available': True}]
    opened = []
    def factory(settings):
        transport = FakeTransport()
        opened.append((settings['port'], transport))
        return transport
    kwargs = dict(port_provider=lambda: ports, transport_factory=factory, restore_interval_s=None)
    service = SerialService(tmp_path/'profiles.json', tmp_path/'logs', **kwargs)
    profile = service.create_profile({'module_id': 'qm_indicator', 'settings': {'port': '/dev/ttyUSB1'}})
    yield service, profile['id'], ports, opened, kwargs
    service.shutdown()


def test_unplug_then_renumber_restores_only_the_saved_receiver_without_transmitting(restore_rig):
    s, identity, ports, opened, _ = restore_rig
    s.connect(identity)
    s.sessions[identity].close()
    ports[:] = [{'port': '/dev/ttyUSB1', 'device_id': 'usb:other:receiver', 'available': True}]
    s.restore_once()
    assert len(opened) == 1
    assert s.status(identity)['auto_restore']['state'] == 'waiting_for_device'
    ports.append({'port': '/dev/ttyUSB4', 'device_id': 'usb:QM:receiver', 'available': True})
    s.restore_once(now=time.monotonic()+31)
    assert opened[-1][0] == '/dev/ttyUSB4'
    assert s.status(identity)['state'] == 'connected'
    assert s.status(identity)['active_settings']['device_id'] == 'usb:QM:receiver'
    assert all(t.sent == [] for _, t in opened)


def test_manual_disconnect_cancels_restoration_and_survives_restart(restore_rig):
    s, identity, ports, opened, kwargs = restore_rig
    s.connect(identity)
    s.disconnect(identity)
    s.restore_once(now=time.monotonic()+31)
    assert len(opened) == 1
    assert not s.status(identity)['auto_restore']['enabled']
    s.shutdown()
    other = SerialService(s.store.path, s.log_root, **kwargs)
    try:
        other.restore_once()
        assert len(opened) == 1
    finally:
        other.shutdown()


def test_authorized_receiver_restores_after_host_restart_but_not_after_settings_change(restore_rig):
    s, identity, ports, opened, kwargs = restore_rig
    s.connect(identity)
    s.shutdown()
    other = SerialService(s.store.path, s.log_root, **kwargs)
    try:
        other.restore_once()
        assert len(opened) == 2
        other.update_profile(identity, {'settings': {'baudrate': 57600}}, 1)
        other.sessions[identity].close()
        other.restore_once(now=time.monotonic()+31)
        assert len(opened) == 2
        assert other.status(identity)['auto_restore']['state'] == 'settings_changed'
    finally:
        other.shutdown()


def test_ambiguous_devices_are_not_opened_and_retries_are_bounded(restore_rig):
    s, identity, ports, opened, _ = restore_rig
    s.connect(identity)
    s.sessions[identity].close()
    ports.append({**ports[0], 'port': '/dev/ttyUSB4'})
    now = time.monotonic()
    s.restore_once(now=now)
    attempts = s.status(identity)['auto_restore']['attempts']
    for _ in range(20): s.restore_once(now=now+.1)
    assert s.status(identity)['auto_restore']['attempts'] == attempts
    assert len(opened) == 1


def test_connected_but_silent_receiver_is_reopened_without_machine_commands(restore_rig):
    s, identity, ports, opened, _ = restore_rig
    s.connect(identity)
    s.restore_once(now=time.monotonic()+31)
    assert len(opened) == 2
    assert opened[0][1].closed
    assert all(not t.sent for _, t in opened)
