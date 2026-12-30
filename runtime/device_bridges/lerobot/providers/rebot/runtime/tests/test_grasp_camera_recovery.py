import threading
from types import SimpleNamespace

import pytest

pytest.importorskip('rclpy')

import grasp_overhead
import grasp_cameras
from grasp_cameras import CameraControls


def test_idle_pinned_wrist_reopens_once_on_usb_return(tmp_path, monkeypatch):
    controls = CameraControls(tmp_path, None)
    controls.modes = dict(left='connected', right='connected')
    calls = []
    closed = []
    usb = {('2-1.1', '7')}
    monkeypatch.setattr(grasp_cameras, 'wrist_usb_devices', lambda: usb.copy())

    def start(python, side, log):
        calls.append(side)
        state = 'error' if side == 'left' else 'streaming'
        return SimpleNamespace(status=lambda now: (state,None,''), close=lambda: closed.append(side))

    monkeypatch.setattr(grasp_cameras, 'WristCamera', start)
    controls.start_pinned()
    calls.clear()
    for plug in (None, '45', '45', '50', '50'):
        if plug:
            usb = {('2-1.1','7'), ('3-1.3',plug)}
        controls.next_probe = 0
        controls.recover_arrivals()
    assert calls == closed == ['left', 'left']
    controls.modes['left'] = 'disabled'
    controls.next_probe = 0
    usb.add(('3-1.3','51'))
    controls.recover_arrivals()
    assert calls == ['left', 'left']


def test_usb_probe_filters_unrelated_ports_and_partial_arrivals(tmp_path):
    for name, product in [('3-1.3','0b5b'), ('2-2','1234'), ('1-1','0b5b')]:
        dev = tmp_path / name
        dev.mkdir()
        (dev/'idProduct').write_text(product+'\n')
        (dev/'idVendor').write_text('8086\n')
        if name != '1-1':
            (dev/'devnum').write_text('48\n')
    assert grasp_cameras.wrist_usb_devices(tmp_path) == {('3-1.3', '48')}


def test_disabled_d555_does_not_autoreconnect(tmp_path, monkeypatch):
    controls = CameraControls(tmp_path, None)
    node = SimpleNamespace(camera_controls=controls)
    monkeypatch.setattr(grasp_overhead, 'request_d555_frame', lambda _: pytest.fail('Disabled camera was requested'))
    with pytest.raises(RuntimeError, match='D555 is disabled'):
        grasp_overhead.capture_table(node, {}, infer=False)


def test_missing_d555_frame_reconnects_and_retries_once(monkeypatch):
    calls = []
    controls = SimpleNamespace(d555_enabled=lambda: True,
        recover_d555=lambda force=False: calls.append(('recover', force)) or force)
    node = SimpleNamespace(camera_controls=controls, stop_event=threading.Event())

    def miss(_):
        calls.append(('capture',))
        raise grasp_overhead.D555ExposureUnavailable('No fresh frame')

    monkeypatch.setattr(grasp_overhead, 'request_d555_frame', miss)
    with pytest.raises(grasp_overhead.D555ExposureUnavailable):
        grasp_overhead.capture_table(node, {}, infer=False)
    assert calls == [('recover', False), ('capture',), ('recover', True), ('capture',)]
