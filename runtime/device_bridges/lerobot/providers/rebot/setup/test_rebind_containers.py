"""Exercise migration payloads offline. No Docker daemon or device access."""
import copy
import json
from pathlib import Path
import sys

import pytest

import rebind_containers as rebind


VR = "ax4lab-manipulation:jazzy"
PLANNING = "ax4lab-manipulation:planning-jazzy"
SCRIPT = ("source /workspace/install/setup.bash && exec ros2 launch "
          "/workspace/.runtime/planning/physical-planning.launch.py "
          "rviz:=true web:=false measured_start_file:=/runtime-state/hardware-sink-status.json")


def inspected(name="rebot-planning"):
    return {
        "Name": "/" + name, "State": {"Running": False}, "Id": "old-id",
        "Mounts": [{"Source": "/old", "Destination": "/workspace"}],
        "Config": {"Image": "old-image", "Labels": {}, "Entrypoint": ["/ros_entrypoint.sh"],
                   "Cmd": ["bash", "-c", SCRIPT]},
        "HostConfig": {"Binds": ["/old:/workspace", "/prior:/runtime-state:ro", "/tmp:/tmp"]},
    }


def test_rebind_planning_keeps_ros_entrypoint_and_replaces_only_rviz():
    old = inspected()
    original = copy.deepcopy(old)
    result = rebind.payload(old, Path("/new"), Path("/new-state"), VR)
    assert result["Image"] == PLANNING
    assert result["Entrypoint"] == ["/ros_entrypoint.sh"]
    assert result["Cmd"] == ["bash", "-c", SCRIPT.replace("rviz:=true", "rviz:=false")]
    assert result["HostConfig"]["Binds"] == ["/new:/workspace", "/new-state:/runtime-state:ro", "/tmp:/tmp"]
    assert old == original


def test_direct_argv_and_similarly_named_arguments():
    old = inspected()
    old["Config"]["Cmd"] = ["ros2", "launch", "file.py", "rviz:=true", "show_rviz:=true", "rviz:=trueish"]
    result = rebind.payload(old, Path("/new"), Path("/state"), VR, planning_image="custom:planning")
    assert result["Image"] == "custom:planning"
    assert result["Cmd"][-3:] == ["rviz:=false", "show_rviz:=true", "rviz:=trueish"]


def test_vr_command_and_console_image_are_unchanged():
    old = inspected("rebot-vr-physical")
    result = rebind.payload(old, Path("/new"), Path("/state"), VR)
    assert result["Image"] == VR
    assert result["Cmd"] == old["Config"]["Cmd"]
    old = inspected("rebot-task-console")
    old["HostConfig"]["Binds"].append("/old/.runtime/task-console:/data")
    result = rebind.payload(old, Path("/new"), Path("/state"), VR)
    assert result["Image"] == "old-image"
    assert result["Cmd"] == old["Config"]["Cmd"]
    assert "/new/console:/opt/rebot-tasks/console:ro" in result["HostConfig"]["Binds"]


def test_running_container_untouched():
    old = inspected()
    old["State"]["Running"] = True
    with pytest.raises(ValueError, match="must be stopped"):
        rebind.payload(old, Path("/new"), Path("/state"), VR)


def test_rebind_preview_cli_uses_planning_override(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["rebind", "--runtime", "/new", "--state", "/state",
                                      "--image", VR, "--planning-image", "custom:planning"])
    monkeypatch.setattr(rebind.subprocess, "check_output",
                        lambda argv, **kw: "rebot-planning" if argv[1] == "ps" else json.dumps([inspected()]))
    monkeypatch.setattr(rebind, "call", lambda *a: pytest.fail("no mutation in preview"))
    rebind.main()
    assert json.loads(capsys.readouterr().out)["image"] == "custom:planning"


@pytest.mark.parametrize("kwargs, expected", [({}, PLANNING), ({"planning_image": "custom:planning"}, "custom:planning")])
def test_idle_switch_uses_same_payload(monkeypatch, tmp_path, kwargs, expected):
    monkeypatch.setattr(sys, "path", list(sys.path))
    import activate_when_idle as idle
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"paths": {"REBOT_RUNTIME_ROOT": "/old", "REBOT_STATE_ROOT": str(tmp_path)}}))
    monkeypatch.setattr(idle, "active_owners", lambda: {})
    monkeypatch.setattr(idle, "stopped_containers", lambda: [inspected()])
    monkeypatch.setattr(idle, "synchronize", lambda old: None)
    monkeypatch.setattr(idle, "activate", lambda *args, **kwargs: {})
    calls = []
    monkeypatch.setattr(rebind, "call", lambda *args: calls.append(args) or {"Id": "new-id"})
    assert idle.switch(profile, Path("/old"), VR, apply=True, **kwargs)
    assert len(calls) == 2
    assert calls[1][1] == "/containers/create?name=rebot-planning"
    assert calls[1][2]["Image"] == expected
    assert "rviz:=false" in calls[1][2]["Cmd"][-1]
