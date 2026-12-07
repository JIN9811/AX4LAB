"""Check recorded B601 kinematics on a pinned static USDZ, using an anonymous session layer."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
from pxr import Gf, Usd, UsdGeom, UsdPhysics
from scipy.spatial.transform import Rotation

from experiments.disconnected_lab.b601_model import file_digest, planning_model


@dataclass
class _Revolute:
    zero: np.ndarray
    anchor: np.ndarray
    axis: np.ndarray
    transform_op: object

    def set_angle(self, radians):
        rotation = Rotation.from_rotvec(self.axis * radians).as_matrix()
        delta = np.eye(4)
        delta[:3, :3] = rotation
        delta[:3, 3] = self.anchor - rotation @ self.anchor
        # USD matrices use row vectors. The relative rotation is in the child joint frame.
        matrix = (self.zero @ delta).T
        self.transform_op.Set(Gf.Matrix4d(matrix.tolist()))


def _bind_joint(prims, name, robot):
    prim = prims.get(name)
    if not prim or not prim.IsA(UsdPhysics.RevoluteJoint):
        raise ValueError(f"Missing USD revolute joint: {name}")
    joint = UsdPhysics.RevoluteJoint(prim)
    parent = joint.GetBody0Rel().GetTargets()
    child = joint.GetBody1Rel().GetTargets()
    source = robot.find(f"joint[@name='{name}']")
    if (source is None or len(parent) != 1 or len(child) != 1 or child[0].GetParentPath() != parent[0]
            or child[0].name != source.find("child").get("link") or parent[0].name != source.find("parent").get("link")):
        raise ValueError(f"Joint body relationship differs: {name}")
    limit = source.find("limit")
    expected = np.degrees([float(limit.get(key)) for key in ("lower", "upper")])
    limits = [joint.GetLowerLimitAttr().Get(), joint.GetUpperLimitAttr().Get()]
    if not np.allclose(limits, expected, rtol=0, atol=1e-4):
        raise ValueError(f"Joint limits differ: {name}")
    axis_name = joint.GetAxisAttr().Get()
    if axis_name not in {"X", "Y", "Z"}:
        raise ValueError(f"Unknown USD joint axis: {name}")
    quat = joint.GetLocalRot1Attr().Get()
    axis = Rotation.from_quat([*quat.GetImaginary(), quat.GetReal()]).apply(np.eye(3)["XYZ".index(axis_name)])
    canonical = np.fromstring(source.find("axis").get("xyz"), sep=" ")
    if not np.allclose(axis, canonical, rtol=0, atol=1e-5):
        raise ValueError(f"Joint axis differs: {name}")
    link = UsdGeom.Xformable(prim.GetStage().GetPrimAtPath(child[0]))
    zero = np.array(link.GetLocalTransformation()).T
    return _Revolute(zero, np.array(joint.GetLocalPos1Attr().Get()), axis, link.MakeMatrixXform())


def _arm_report(prims, side, goal, robot, reference, sample_times=None, optical_frame=None):
    from rebot_vr_mock.local_trajectory import Trajectory

    if not isinstance(goal, dict) or not isinstance(goal.get("serialized_owner_json"), str):
        raise ValueError(f"Invalid recorded {side} arm goal")
    command = json.loads(goal["serialized_owner_json"])
    if not isinstance(command, dict) or not isinstance(command.get("points"), list):
        raise ValueError(f"Invalid {side} trajectory payload")
    names = [f"{side}_joint{i}" for i in range(1, 7)]
    if (goal.get("action_type") != "control_msgs/action/FollowJointTrajectory" or
            goal.get("controller") != f"/physical_{side}_arm_controller/follow_joint_trajectory" or
            goal.get("owner_topic") != "/planning/trajectory_command" or command.get("side") != side or
            command.get("op") != "load" or command.get("names") != names):
        raise ValueError(f"Recorded goal does not match the {side} arm contract")
    trajectory = Trajectory(command["points"])
    joints = [_bind_joint(prims, name, robot) for name in names]
    base, tool = prims[f"{side}_base_link"], prims[f"{side}_gripper_end"]
    samples = []
    times = sample_times if sample_times is not None else (0., trajectory.duration / 2., trajectory.duration)
    for time_s in times:
        if not 0 <= time_s <= trajectory.duration:
            raise ValueError("Capture extends beyond the recorded trajectory")
        positions, _ = trajectory.sample(time_s)
        for joint, angle in zip(joints, positions, strict=True):
            joint.set_angle(angle)
        cache = UsdGeom.XformCache()
        world = cache.GetLocalToWorldTransform(tool)
        local = np.array(world * cache.GetLocalToWorldTransform(base).GetInverse()).T
        expected = reference.tcp(positions)
        translation_error = float(np.linalg.norm(local[:3, 3] - expected.position))
        orientation_error = (Rotation.from_matrix(local[:3, :3]).inv() * Rotation.from_quat(expected.quaternion)).magnitude()
        if not translation_error <= 1e-6 or not orientation_error <= 1e-5:
            raise ValueError(f"USD pose differs from MoveIt forward kinematics at {side} t={time_s}")
        samples.append({"time_s": time_s, "gripper_world_m": list(world.ExtractTranslation()),
                        "position_error_m": translation_error, "orientation_error_rad": orientation_error})
        if sample_times is not None:
            samples[-1]["positions_rad"] = list(positions)
            if optical_frame and optical_frame.startswith(side + "_"):
                camera = prims[optical_frame]
                if not camera.GetPath().HasPrefix(tool.GetPath()) or robot.find(f"link[@name='{optical_frame}']") is None:
                    raise ValueError("Optical frame does not belong to the recorded wrist")
                # Convert USD row-vector transforms to row-major matrices acting on column vectors.
                samples[-1]["world_from_optical"] = np.asarray(cache.GetLocalToWorldTransform(camera)).T.reshape(-1).tolist()
    return {"samples": samples, **({"joint_names": names} if sample_times is not None else {})}


def _check_jaws(prims, config):
    from rebot_vr_mock.gripper_assets import AssetConfig

    # AssetConfig defaults to hard jaws on a missing file, which is insufficient evidence here.
    if not config.is_file():
        raise ValueError("An explicit gripper selection file is required")
    selected = AssetConfig(config).read()["arms"]
    for side, kind in selected.items():
        for finger in ("left", "right"):
            link = prims[f"{side}_gripper_{finger}"]
            jaws = [p for p in link.GetChildren() if p.GetName().startswith("Selected") and p.GetName().endswith("Jaw")]
            if len(jaws) != 1 or jaws[0].GetName() != f"Selected{kind.title()}Jaw" or not jaws[0].IsA(UsdGeom.Mesh):
                raise ValueError(f"Selected {side} jaw does not match the reviewed workcell")
    return selected


def check_transfer(scene, expected_scene_sha, data, package, gripper_config, *, specimen_offset_mm=None, sample_times=None, optical_frame=None):
    from rebot_vr_mock.measured_kinematics import MeasuredKinematics

    if not isinstance(data, dict) or data.get("frame") != "world":
        raise ValueError("Expected transfer data in the workcell world frame")
    goals = data.get("recorded_goals")
    if data.get("transmitted") is not False or not isinstance(goals, dict) or goals.keys() != {"left", "right"}:
        raise ValueError("Expected a disconnected dual-arm recording")
    if scene.suffix.lower() != ".usdz" or file_digest(scene) != expected_scene_sha:
        raise ValueError("Reviewed USDZ checksum mismatch")
    robot, _, identity = planning_model(package)
    if any(data.get(key) != value for key, value in identity.items()):
        raise ValueError("Recording and canonical MoveIt asset identities differ")
    stage = Usd.Stage.Open(str(scene), Usd.Stage.LoadAll)
    if not stage or stage.GetRootLayer().customLayerData.get("robotSha256") != identity["urdf_sha256"]:
        raise ValueError("Reviewed scene and canonical URDF differ")
    if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z or UsdGeom.GetStageMetersPerUnit(stage) != 1.:
        raise ValueError("Expected a Z-up metre workcell")
    root = stage.GetDefaultPrim()
    rig = root.GetChild("B601")
    if not rig or not root.GetChild("QM100T") or not root.GetChild("SyntheticSpecimen"):
        raise ValueError("Reviewed workcell components are missing")
    stage.SetEditTarget(stage.GetSessionLayer())
    names = {f"{side}_{suffix}" for side in ("left", "right")
             for suffix in ("base_link", "gripper_end", "gripper_left", "gripper_right", *(f"joint{i}" for i in range(1, 7)))}
    if optical_frame:
        names.add(optical_frame)
    prims = {}
    for prim in Usd.PrimRange(rig):
        name = prim.GetName()
        if name in names:
            if name in prims:
                raise ValueError(f"Ambiguous B601 prim: {name}")
            prims[name] = prim
    if prims.keys() != names:
        raise ValueError("Incomplete B601 joint or frame map")
    selected = _check_jaws(prims, gripper_config)
    reference = MeasuredKinematics(package / "vendor/RS/urdf/ReBot_Arm_RS.urdf")
    arms = {side: _arm_report(prims, side, data["recorded_goals"][side], robot, reference, sample_times, optical_frame)
            for side in ("left", "right")}
    fixture = {"reference_model": "QM100T", "placement_calibrated":
               root.GetChild("QM100T").GetCustomDataByKey("audit:placementCalibrated")}
    if specimen_offset_mm is not None:
        from experiments.disconnected_lab.platen_fit import assess_placement
        fixture["static_fit"] = assess_placement(stage, package, specimen_offset_mm)
    scene_frames = {}
    if optical_frame:
        bases = {side: prims[f"{side}_base_link"] for side in arms}
        if not all(base.HasAPI(UsdPhysics.ArticulationRootAPI) for base in bases.values()):
            raise ValueError("Missing explicit B601 arm articulation root")
        scene_frames = {"default_prim": str(root.GetPath()), "optical_prim": str(prims[optical_frame].GetPath()),
                        "arm_articulations": {s: str(base.GetPath()) for s,base in bases.items()}}
    return {**scene_frames, "scope": "sampled_kinematics", "scene_sha256": expected_scene_sha,
            "urdf_sha256": identity["urdf_sha256"], "srdf_sha256": identity["srdf_sha256"],
            "workcell_sha256": identity["workcell_sha256"], "selected_jaws": selected, "arms": arms,
            "fixture": fixture,
            "collision_checked": False, "physics_stepped": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("scene_sha256", help="SHA-256 of the previously reviewed USDZ")
    parser.add_argument("transfer", type=Path, help="B601 transfer stage's recorded data object")
    parser.add_argument("moveit_package", type=Path)
    parser.add_argument("gripper_config", type=Path, help="Explicit MoveIt gripper-assets.json selection")
    parser.add_argument("--specimen-offset-mm", type=float, nargs=3, metavar=("X", "Y", "Z"),
                        help="Check static coupon fit at a world translation in mm; use 0 0 0 for the authored pose.")
    args = parser.parse_args()
    try:
        data = json.loads(args.transfer.read_bytes())
        result = check_transfer(args.scene, args.scene_sha256, data, args.moveit_package, args.gripper_config,
                                specimen_offset_mm=args.specimen_offset_mm)
        print(json.dumps(result, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        parser.exit(2, f"Workcell check failed: {exc}\n")


if __name__ == "__main__":
    main()
