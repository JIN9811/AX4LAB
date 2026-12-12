import threading
from types import SimpleNamespace

import pytest

pytest.importorskip('rclpy')

import grasp_overhead
from grasp_cameras import CameraControls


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
