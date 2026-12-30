"""Rebot profiles must retain their native command schemas, without device I/O."""
import json
from pathlib import Path

import pytest
import yaml

from device_bridges.lerobot_bridge import LeRobotBridge, LeRobotBridgeConfig
from mcp_tools.lerobot_schemas import LeRobotSessionRequest


@pytest.fixture
def bridge(tmp_path):
    raw = yaml.safe_load((Path(__file__).parents[2] / "configs/lerobot.yaml").read_text())
    cfg = LeRobotBridgeConfig.from_config(raw, repo_root=tmp_path)
    return LeRobotBridge(cfg)


def test_rgbd_smolvla_uses_recorded_rgb_views_and_state_without_changing_dataset(bridge,tmp_path):
    (tmp_path/'meta').mkdir()
    fields = {'observation.state': {'shape':[14]},
              'observation.images.wrist': {'dtype':'video','shape':[480,640,3]},
              'observation.depth.wrist': {'dtype':'video','shape':[480,640,1]}}
    info = tmp_path/'meta/info.json'
    info.write_text(json.dumps({'features':fields}))
    profile = bridge._profile('rebot_b601_rs')
    request = LeRobotSessionRequest(profile_id=profile.profile_id, policy_type='smolvla', dataset_path=str(tmp_path))
    def inputs(req):
        return [arg for arg in bridge._train_args(profile,req) if arg.startswith('--policy.input_features=')]
    [value] = inputs(request)
    assert json.loads(value.split('=',1)[1]) == {
        'observation.state': {'type':'STATE','shape':[14]},
        'observation.images.wrist': {'type':'VISUAL','shape':[3,480,640]}}
    assert inputs(request.model_copy(update={'resume':True})) == []
    assert inputs(request.model_copy(update={'policy_type':'act'})) == []
    assert inputs(request.model_copy(update={'train_extra_args':['--policy.input_features={}']})) == ['--policy.input_features={}']
    assert json.loads(info.read_text())['features'] == fields


@pytest.mark.parametrize("profile_id,robot,leader", [
    ("rebot_b601_rs", "bi_rebot_b601_follower", "bi_rebot_102_leader"),
    ("rebot_b601_rs_quest", "rebot_vr", "quest3"),
])
def test_rebot_profiles_are_listed_and_selectable(bridge, profile_id, robot, leader):
    profiles = {p["profile_id"]: p for p in bridge.profiles_list()["profiles"]}
    assert profile_id in profiles
    profile = profiles[profile_id]
    assert (profile["robot_type"], profile["teleop_type"]) == (robot, leader)
    assert profile["safety_limits"]["live_enabled"]
    assert not profile["safety_limits"]["allow_policy_rollout"]
    assert profile["supported_workflows"] == ["teleoperate", "record"]
    # Registration alone cannot validate an unconfigured local installation.
    assert not bridge.profiles_validate({"profile_id": profile_id})["ok"]
    selected = bridge.configure({"profile_id": profile_id})
    assert selected["selected_profile_id"] == profile_id
    assert selected["default_profile_id"] == "robotis_omx_ai"


@pytest.mark.parametrize("profile_id", ["rebot_b601_rs", "rebot_b601_rs_quest"])
def test_rebot_preview_never_adds_single_arm_serial_or_fake_ports(bridge, profile_id):
    profile = bridge._profile(profile_id)
    assert profile.profile_id == profile_id
    request = LeRobotSessionRequest(profile_id=profile_id, camera_enabled=False)
    command = bridge._workflow_command(profile, "teleoperate", request, ["--fps=30"])
    assert not any(arg.startswith(("--robot.port=", "--teleop.port=")) for arg in command)
    assert not any("FAKE" in arg for arg in command)
    if profile_id == "rebot_b601_rs":
        assert "--robot.left_arm_config.motor_family=rs" in command
        assert "--robot.right_arm_config.motor_family=rs" in command
        assert "--robot.left_arm_config.can_adapter=socketcan" in command
        assert "--robot.right_arm_config.can_adapter=socketcan" in command
    else:
        assert "--robot.type=rebot_vr" in command
        assert "--teleop.type=quest3" in command


def test_existing_omx_preview_keeps_serial_arguments(bridge):
    profile = bridge._profile("robotis_omx_ai")
    command = bridge._workflow_command(profile, "teleoperate", LeRobotSessionRequest(camera_enabled=False), [])
    assert any(arg.startswith("--robot.port=") for arg in command)
    assert any(arg.startswith("--teleop.port=") for arg in command)


@pytest.mark.parametrize("profile_id", ["rebot_b601_rs", "rebot_b601_rs_quest"])
def test_shared_workflows_and_profile_isolation(bridge, profile_id, monkeypatch, tmp_path):
    request = {"profile_id": profile_id, "mode": "test", "dataset_repo_id": "local/test",
               "dataset_root": str(tmp_path), "camera_enabled": False, "policy_type": "act"}
    assert bridge._profile(profile_id).safety_limits["allow_training"]
    train = bridge.train_start(request)
    assert train["ok"] and "lerobot-train" in train["command_preview"]
    assert not any(arg.startswith(("--robot.", "--teleop.")) for arg in train["command_preview"])
    assert bridge.train_status(request)["session_id"] == train["session_id"]
    other = "rebot_b601_rs" if profile_id.endswith("quest") else "rebot_b601_rs_quest"
    assert bridge.train_status({"profile_id": other})["status"] == "IDLE"
    assert bridge.train_cancel({"profile_id": other})["status"] == "IDLE"
    assert bridge.train_status(request)["status"] == "COMPLETED"

    meta = tmp_path / "local/test/meta"
    meta.mkdir(parents=True)
    (meta / "info.json").write_text('{"total_episodes":1}')
    monkeypatch.setattr(bridge, "_start_live_process", lambda **kw: {"ok": True})
    viz = bridge.visualize_start(request)
    assert viz["ok"] and viz["workflow"] == "visualize"
    assert bridge.visualize_status(request)["session_id"] == viz["session_id"]
    assert bridge.visualize_stop({"profile_id": other})["status"] == "IDLE"
    assert bridge.visualize_stop(request)["session_id"] == viz["session_id"]
    rollout = bridge.rollout_start(request)
    assert rollout["ok"] and rollout["virtual_bridge_simulation"]
    assert bridge.rollout_stop({**request, "session_id": rollout["session_id"]})["status"] == "STOPPED"


def test_isaac_sim_lifecycle_uses_scene_owner_without_stopping_workcell(bridge, monkeypatch):
    import subprocess
    from device_bridges.lerobot.providers.rebot import provider

    commands = []
    monkeypatch.setattr(provider, "_session_command", lambda cmd: cmd)

    def capture(cmd, **kwargs):
        commands.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", capture)
    for action in ("start", "stop"):
        assert bridge.rebot_provider.service_action("isaac", action, {})["success"]
    assert [cmd[-1] for cmd in commands] == ["isaac", "isaac-stop"]
    assert all(Path(cmd[-2]).name == "scene_cli.py" for cmd in commands)
