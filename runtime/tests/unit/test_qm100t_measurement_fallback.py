from copy import deepcopy
import threading
import time

import pytest

from device_bridges.windows_pyautogui.qm100t_measurement import QMMeasurementReader


class Receiver:
    def __init__(self):
        self.lock = threading.RLock()
        self.session = 'serial-one'
        self.connected = True
        self.measurement = {'received_at': time.time(), 'valid': True, 'checksum_valid': True,
            'variant': 'observed60', 'values': {'load': 0., 'disp1': 0., 'disp2': 314.46, 'load_range': 2000},
            'units': {'load': 'kgf', 'disp1': 'mm', 'disp2': 'mm', 'load_range': 'kgf'}}
    def status(self, _):
        return {'state': 'connected' if self.connected else 'error', 'needs_reconnect': False,
            'session_id': self.session, 'active_revision': 1, 'saved_revision': 1,
            'active_settings': {'device_id': 'usb:1659:9123:QM:None', 'port': '/dev/ttyUSB1'}}
    def latest(self, _):
        return {'state': 'connected', 'stale': False, 'measurement': deepcopy(self.measurement)}


def rig():
    receiver = Receiver()
    calls = []
    def windows():
        calls.append('windows')
        return {'ok': True, 'measurement': {**deepcopy(receiver.measurement),
            'received_at': time.time(), 'values': {'load': 0., 'disp1': 0., 'disp2': 314.46, 'load_range': 2000},
            'source': 'windows_native', 'session_id': 'same-window'}}
    return receiver, calls, QMMeasurementReader(windows, lambda: receiver)


def test_serial_is_used_then_falls_back_and_recovers_without_changing_cycle_session():
    receiver, calls, read = rig()
    first = read()['measurement']
    assert first['source'] == 'serial_auxiliary'
    assert first['session_id'] == 'same-window'
    assert read()['measurement']['source'] == 'serial_auxiliary'
    assert len(calls) == 1
    receiver.connected = False
    fallback = read()['measurement']
    assert fallback['source'] == 'windows_native'
    receiver.connected, receiver.session = True, 'serial-two'
    restored = read()['measurement']
    assert restored['source'] == 'serial_auxiliary'
    assert restored['session_id'] == fallback['session_id'] == first['session_id']
    assert restored['serial_session_id'] == 'serial-two'
    assert len(calls) == 3


@pytest.mark.parametrize('fault', ['stale', 'checksum', 'units', 'position_mismatch', 'missing'])
def test_unusable_auxiliary_never_blocks_windows_measurement(fault):
    receiver, calls, read = rig()
    if fault == 'stale': receiver.measurement['received_at'] -= 3
    if fault == 'checksum': receiver.measurement['checksum_valid'] = False
    if fault == 'units': receiver.measurement['units']['disp2'] = 'in'
    if fault == 'position_mismatch': receiver.measurement['values']['disp2'] = 600.
    if fault == 'missing': read.serial_owner = lambda: None
    assert read()['measurement']['source'] == 'windows_native'


def test_background_reconnect_cannot_hold_up_windows_fallback():
    receiver, calls, read = rig()
    held, release = threading.Event(), threading.Event()
    def reconnect():
        with receiver.lock:
            held.set()
            release.wait(2)
    thread = threading.Thread(target=reconnect)
    thread.start()
    assert held.wait(1)
    started = time.monotonic()
    try:
        assert read()['measurement']['source'] == 'windows_native'
        assert time.monotonic()-started < .2
    finally:
        release.set()
        thread.join()


@pytest.mark.asyncio
async def test_cycle_accepts_live_source_changes_without_a_stop_or_session_error():
    from agents.equipment.qm100t_cycle import Cycle
    receiver, _, reader = rig()
    cycle = object.__new__(Cycle)
    cycle.reader, cycle.session = reader, None
    assert (await cycle.read())['source'] == 'serial_auxiliary'
    receiver.connected = False
    assert (await cycle.read())['source'] == 'windows_native'
    receiver.connected, receiver.session = True, 'reconnected'
    assert (await cycle.read())['source'] == 'serial_auxiliary'
    assert cycle.session == 'same-window'
