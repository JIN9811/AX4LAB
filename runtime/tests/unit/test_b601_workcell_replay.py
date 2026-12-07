"""CPU-only rehearsal of a recorded synthetic transfer against the reviewed scene."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("AX4LAB_WORKCELL_FIXTURE"),
                                reason="requires the isolated MoveIt, OpenUSD and scene fixtures")
SCENE = Path("/review/workcell.usdz")
GRIPPERS = Path("/review/gripper-assets.json")
SCENE_SHA = "28901994d41ba4af94ec42ac747fc8962a588942128e4b0d4bf9fb31bac6a094"


@pytest.fixture(scope="module")
def recorded():
    from tools.repository_layout.sandbox import require_boundary

    require_boundary()
    from experiments.disconnected_lab import adapters
    from experiments.disconnected_lab.commands import CommandLog
    from experiments.job_queue import DeviceJobQueue

    commands = CommandLog(DeviceJobQueue(), "fixture-run", "fixture-experiment", "fixture-session")
    return adapters.transfer_fixture("fixture-run", "fixture-tire", commands)


def test_transfer_uses_actual_planning_launch_model(recorded):
    from pxr import Usd
    from rebot_vr_mock.model import build_model
    from experiments.disconnected_lab.adapters import PACKAGE
    urdf, _ = build_model(PACKAGE / "vendor", managed_grippers=True)
    expected = hashlib.sha256(urdf.encode()).hexdigest()
    stage = Usd.Stage.Open(str(SCENE))
    assert stage.GetRootLayer().customLayerData["robotSha256"] == expected
    assert recorded["urdf_sha256"] == expected


def test_recorded_dual_arm_replay_matches_moveit_fk(recorded):
    from experiments.disconnected_lab.workcell_replay import check_transfer
    from experiments.disconnected_lab.adapters import PACKAGE
    result = check_transfer(SCENE, SCENE_SHA, recorded, PACKAGE, GRIPPERS)
    assert result["scope"] == "sampled_kinematics"
    assert result["scene_sha256"] == SCENE_SHA
    for side in ("left", "right"):
        arm = result["arms"][side]
        assert [s["time_s"] for s in arm["samples"]] == [0, .5, 1]
        assert max(s["position_error_m"] for s in arm["samples"]) < 1e-6
        assert max(s["orientation_error_rad"] for s in arm["samples"]) < 1e-5
        assert arm["samples"][0]["gripper_world_m"] != arm["samples"][-1]["gripper_world_m"]
    assert result["selected_jaws"] == {"left": "soft", "right": "soft"}
    assert result["fixture"]["placement_calibrated"] is False
    assert recorded["transmitted"] is False
    assert result["collision_checked"] is False and result["physics_stepped"] is False
    with SCENE.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == SCENE_SHA


@pytest.mark.parametrize("defect", ["prior", "package", "mesh", "scene", "wrong_side", "joint_order", "transmitted", "time", "not_load"])
def test_replay_rejects_stale_or_ambiguous_assets_and_goals(recorded, defect):
    from experiments.disconnected_lab.workcell_replay import check_transfer
    from experiments.disconnected_lab.adapters import PACKAGE
    data = deepcopy(recorded)
    if defect == "prior":
        prior = json.loads(Path("/review/prior-capture.json").read_text())
        data = next(s["data"] for s in prior["stages"] if s["action"] == "b601.transfer")
    if defect == "package": data["workcell_sha256"] = "0" * 64
    if defect == "mesh": data["mesh_hashes"].pop(next(iter(data["mesh_hashes"])))
    if defect == "transmitted": data["transmitted"] = True
    if defect in {"wrong_side", "joint_order", "time", "not_load"}:
        goal = data["recorded_goals"]["left"]
        cmd = json.loads(goal["serialized_owner_json"])
        if defect == "wrong_side": cmd["side"] = "right"
        if defect == "joint_order": cmd["names"].reverse()
        if defect == "time": cmd["points"][1]["t"] = 0.
        if defect == "not_load": cmd["op"] = "cancel"
        goal["serialized_owner_json"] = json.dumps(cmd)
    with pytest.raises(ValueError):
        check_transfer(SCENE, "0" * 64 if defect == "scene" else SCENE_SHA, data, PACKAGE, GRIPPERS)


@pytest.mark.parametrize("setting", ["missing", "invalid", "hard"])
def test_scene_requires_explicit_matching_removable_jaws(tmp_path, recorded, setting):
    from experiments.disconnected_lab.workcell_replay import check_transfer
    from experiments.disconnected_lab.adapters import PACKAGE
    selected = tmp_path / "gripper-assets.json"
    if setting != "missing":
        selected.write_text(json.dumps({"schema": "rebot.gripper-assets.v1",
                                        "arms": {"left": setting, "right": "soft"}}))
    with pytest.raises(ValueError):
        check_transfer(SCENE, SCENE_SHA, recorded, PACKAGE, selected)


def test_exercises_each_axis_with_a_synthetic_multijoint_recording(recorded):
    from experiments.disconnected_lab.workcell_replay import check_transfer
    from experiments.disconnected_lab.adapters import PACKAGE
    data = deepcopy(recorded)
    for side, goal in data["recorded_goals"].items():
        command = json.loads(goal["serialized_owner_json"])
        start = command["points"][0]["q"]
        # Move each synthetic target toward the interior of the arm's software limits.
        command["points"][1]["q"] = [q + (.01 if i in (1, 2) or q <= 0 else -.01) for i, q in enumerate(start)]
        goal["serialized_owner_json"] = json.dumps(command)
    result = check_transfer(SCENE, SCENE_SHA, data, PACKAGE, GRIPPERS)
    for arm in result["arms"].values():
        assert max(sample["position_error_m"] for sample in arm["samples"]) < 1e-6
        assert max(sample["orientation_error_rad"] for sample in arm["samples"]) < 1e-5


@pytest.mark.parametrize("case", ["other_frame", "invalid_goals", "invalid_data", "invalid_goal"])
def test_malformed_transfer_has_no_kinematic_result(recorded, case):
    from experiments.disconnected_lab.workcell_replay import check_transfer
    from experiments.disconnected_lab.adapters import PACKAGE
    data = deepcopy(recorded)
    if case == "other_frame":
        data["frame"] = "camera"
    elif case == "invalid_goals":
        data["recorded_goals"] = None
    elif case == "invalid_data":
        data = []
    else:
        data["recorded_goals"]["left"]["serialized_owner_json"] = "[]"
    with pytest.raises(ValueError):
        check_transfer(SCENE, SCENE_SHA, data, PACKAGE, GRIPPERS)
