"""The camera service must wait for its ROS children, even if the launcher exits first."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from device_bridges.camera_vision.utm_runtime_bridge import (
    UTMRuntimeConfig,
    UTMRuntimeProcessManager,
)

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux camera stack")


@pytest.fixture
def manager(tmp_path, monkeypatch):
    service = UTMRuntimeProcessManager(
        UTMRuntimeConfig(
            workspace_root=tmp_path,
            script_path=tmp_path / "camera-launcher",
            log_dir=tmp_path / "logs",
            ros_setup_paths=[],
            stop_timeout_sec=0.5,
        )
    )
    # Do not discover or signal other sessions on the test host.
    monkeypatch.setattr(service, "_iter_process_cmdlines", lambda: [])
    monkeypatch.setattr(
        service,
        "_terminate_stale_runtime_processes",
        lambda: pytest.fail("external cleanup attempted"),
    )
    return service


def live(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_bytes().rpartition(b")")[2].split()[0] not in (
            b"Z",
            b"X",
        )
    except FileNotFoundError:
        return False


@pytest.mark.parametrize("managed_only", [False, True])
def test_stop_waits_for_tracker_that_outlives_launcher(tmp_path, manager, managed_only):
    marker = tmp_path / "ready"
    launcher = subprocess.Popen(
        [
            sys.executable,
            "-c",
            """
import os, signal, sys, time
from pathlib import Path
if not os.fork():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    Path(sys.argv[1]).write_text(str(os.getpid()))
time.sleep(15)
""",
            str(marker),
        ],
        start_new_session=True,
    )
    manager._process = launcher
    child = None
    try:
        until = time.monotonic() + 5
        while (not marker.exists() or not marker.stat().st_size) and time.monotonic() < until:
            time.sleep(0.01)
        child = int(marker.read_text())
        assert os.getsid(child) == launcher.pid == os.getpgid(child)
        assert live(child)
        result = (
            manager.stop(
                managed_only=True,
                expected_pid=launcher.pid,
                expected_target=manager.cycle_target_digest(),
            )
            if managed_only
            else manager.shutdown()
        )
        assert result["ok"] and result["status"] == "stopped"
        assert result["previous_pid"] == launcher.pid and launcher.returncode is not None
        assert not live(child)
        assert manager.status()["status"] == "stopped"
    finally:
        if launcher.poll() is None:
            launcher.kill()
            launcher.wait(timeout=4)
        if child and live(child) and os.getsid(child) == launcher.pid:
            os.kill(child, signal.SIGKILL)


def test_shutdown_leaves_external_vision_running(manager, monkeypatch):
    monkeypatch.setattr(
        manager,
        "_iter_process_cmdlines",
        lambda: [{"pid": 999999, "cmd": "usb_cam_node_exe --ros-args -r __ns:=/camera"}],
    )
    result = manager.shutdown()
    assert result.get("was_running") is False
    assert manager.status()["managed"] is False
    assert manager.status()["status"] == "running"


def test_tracking_node_alone_is_not_a_running_camera(manager, monkeypatch):
    monkeypatch.setattr(
        manager,
        "_iter_process_cmdlines",
        lambda: [{"pid": 999999, "cmd": "python3 tracking_node --ros-args -r image:=/image_utm"}],
    )
    snapshot = manager.status()
    assert not snapshot["ok"] and snapshot["status"] == "error" and not snapshot["managed"]
    assert snapshot["external_pids"] == [999999]
    assert snapshot["failure_code"] == "UTM_RUNTIME_INCOMPLETE"


def test_wrong_or_non_private_pid_cannot_target_another_session(manager, monkeypatch):
    # A process launched in the test runner's group must never receive a group signal.
    monkeypatch.setattr(os, "killpg", lambda *a: pytest.fail("unexpected signal"))
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
    manager._process = other
    try:
        changed = manager.stop(
            managed_only=True,
            expected_pid=other.pid + 1,
            expected_target=manager.cycle_target_digest(),
        )
        assert changed["failure_code"] == "UTM_VISION_OWNERSHIP_CHANGED"
        result = manager.shutdown()
        assert not result["ok"] and result["failure_code"] == "UTM_RUNTIME_STOP_UNCONFIRMED"
        assert manager._process is other and other.poll() is None
    finally:
        other.terminate()
        other.wait(timeout=4)


def test_runtime_probe_cannot_override_an_incomplete_camera(manager, monkeypatch):
    monkeypatch.setattr(
        manager,
        "_iter_process_cmdlines",
        lambda: [{"pid": 999999, "cmd": "tracking_node --ros-args -r image:=/image_utm"}],
    )
    monkeypatch.setattr(
        manager,
        "graph",
        lambda: {
            "diagnostics": {
                "ros2_available": True,
                "workspace_found": True,
                "script_found": True,
                "topic_seen": True,
            }
        },
    )
    snapshot = manager.probe()
    assert snapshot["failure_code"] == "UTM_RUNTIME_INCOMPLETE" and not snapshot["ok"]


def test_topic_missing_before_launch_vs_running():
    from device_bridges.camera_vision.utm_runtime_bridge import runtime_probe_result

    snapshot = {
        "diagnostics": {
            "ros2_available": True,
            "workspace_found": True,
            "script_found": True,
            "topic_seen": False,
        }
    }
    before = runtime_probe_result({"ok": True, "status": "stopped"}, snapshot)
    during = runtime_probe_result({"ok": True, "status": "running"}, snapshot)
    assert before["ok"] and not before["failure_code"]
    assert not during["ok"] and during["failure_code"] == "UTM_TOPIC_NOT_READY"
