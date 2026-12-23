"""Serial auto-restore reports OS failures without copying exception messages."""
import errno
import time

import pytest

from device_bridges.serial_communication.errors import SerialError
from device_bridges.serial_communication.service import SerialService
from test_serial_service import FakeTransport


@pytest.mark.parametrize('module,explicit', [('qm_indicator', False), ('cas_mwii_plus', True)])
def test_restore_error_details_and_reconnect(tmp_path, module, explicit):
    ports = [{'port': '/dev/fake', 'device_id': 'usb:registered'}]
    opened = []

    def factory(settings):
        if len(opened) == 1:
            opened.append(None)
            try:
                raise OSError(errno.EIO, 'private serial detail')
            except OSError as exc:
                raise SerialError('connect_failed', f'private path: {exc}') from exc
        transport = FakeTransport()
        opened.append(transport)
        return transport

    s = SerialService(tmp_path/'profiles.json', tmp_path/'logs', port_provider=lambda: ports,
                      transport_factory=factory, restore_interval_s=None)
    try:
        identity = s.create_profile({'module_id': module, 'settings': {'port': '/dev/fake'}})['id']
        s.connect(identity)
        s.sessions[identity].close()
        now, before = time.monotonic(), time.time()
        s.restore_once(now=now)
        status = s.status(identity)['auto_restore']
        assert status['state'] == 'waiting_for_device'
        assert status['last_error'] == 'connect_failed'
        assert status['last_errno'] == errno.EIO
        assert status['last_errno_name'] == 'EIO'
        assert before <= status['last_error_at'] <= time.time()
        assert 'private' not in str(status)
        s.restore_once(now=now+.1)
        assert s.status(identity)['auto_restore'] == status

        ports[0]['device_id'] = 'usb:another'
        s.restore_once(now=now+31)
        status = s.status(identity)['auto_restore']
        assert status['last_error'] == 'port_unavailable'
        assert status['last_errno'] is None and status['last_errno_name'] is None
        assert len(opened) == 2
        ports.append({'port': '/dev/new', 'device_id': 'usb:registered'})
        if explicit:
            status = s.connect(identity)['auto_restore']
        else:
            s.restore_once(now=now+62)
            status = s.status(identity)['auto_restore']
            assert status['last_restored_at'] >= before
        assert status['state'] == 'connected'
        assert status['device_id'] == 'usb:registered'
        for field in ('last_error', 'last_errno', 'last_errno_name', 'last_error_at'):
            assert status[field] is None
        assert opened[-1].sent == []
    finally:
        s.shutdown()
