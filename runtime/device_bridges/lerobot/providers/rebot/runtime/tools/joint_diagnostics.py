#!/usr/bin/env python3
"""Compare installed Star Arm / RS defaults, VR bounds and optional saved observations (offline)."""
import argparse
import inspect
import json
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from lerobot.robots.rebot_b601_follower import RebotB601FollowerConfig
from lerobot.robots.rebot_b601_follower.motor_family import GRIPPER_MOTOR, JOINT_NAMES, RS_PROFILE
from lerobot.teleoperators.rebot_102_leader import RebotArm102LeaderConfig

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src/rebot_vr_mock"
sys.path.insert(0, str(PACKAGE))
from rebot_vr_mock.hardware_sink import BOUNDS
from rebot_vr_mock.model import build_model
from rebot_vr_mock.side_identity import SIDE_SCHEMA


def snapshot_joint(status, side, index):
    if status.get("side_schema") != SIDE_SCHEMA:
        raise ValueError(f"Cannot assign saved feedback to {side} with side schema {status.get('side_schema')!r}")

    def position(field):
        values = status.get(field, {}).get(side)
        return None if values is None else values[index]

    return {
        "timestamp": status["timestamp"],
        "controller_running": status.get("controller_running"),
        "tracking": status.get("tracking", {}).get(side),
        "reference_age_ms": status.get("reference_age_ms"),
        "last_reference_native_rad": position("last_accepted_reference_rad"),
        "last_submitted_native_rad": position("last_submitted_arm_rad"),
        "feedback_native_rad": position("raw"),
    }


def recording_summary(path, joint):
    import numpy as np
    from rerun.dataframe import load_recording

    recording = load_recording(str(path))
    columns = {str(c.entity_path): c for c in recording.schema().component_columns()
               if str(c.component) == "Scalars:scalars" and not c.is_static}

    def series(entity):
        if entity not in columns:
            raise ValueError(f"Missing Rerun scalar channel {entity}")
        view = recording.view(index="log_time", contents=entity)
        table = view.select("log_time", columns[entity]).read_all().drop_null()
        scalars = table.column(1).combine_chunks()
        if not len(scalars) or not np.all(scalars.value_lengths().to_numpy() == 1):
            raise ValueError(f"Expected individual joint samples at {entity}")
        values = scalars.flatten().to_numpy()
        if not np.isfinite(values).all():
            raise ValueError(f"Non-finite joint sample at {entity}")
        stamps = table.column(0).combine_chunks().to_numpy().astype("datetime64[ns]").astype("int64")
        return stamps, values

    action_t, action = series(f"/action.{joint}.pos")
    feedback_t, feedback = series(f"/observation.{joint}.pos")
    i = int(np.argmax(np.abs(action)))
    j = int(np.searchsorted(feedback_t, action_t[i], side="right")) - 1
    age_ms = (int(action_t[i]) - int(feedback_t[j])) / 1e6 if j >= 0 else None
    paired = age_ms is not None and 0 <= age_ms <= 50
    adjustment_path = f"/observation.trace.{joint}.sent_minus_requested_deg"
    adjustment = None
    if adjustment_path in columns:
        _, changes = series(adjustment_path)
        adjustment = float(changes[np.argmax(np.abs(changes))])
    return {
        "path": str(path),
        "action_samples": len(action),
        "feedback_samples": len(feedback),
        "largest_abs_action": {
            "value_deg": float(action[i]),
            "log_time_ns": int(action_t[i]),
            "preceding_feedback_deg": float(feedback[j]) if paired else None,
            "feedback_log_age_ms": age_ms if paired else None,
        },
        "largest_follower_adjustment_deg": adjustment,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--side", choices=("left", "right"), default="right")
    parser.add_argument("--joint", choices=[j for j in JOINT_NAMES if j != GRIPPER_MOTOR], default="shoulder_lift")
    parser.add_argument("--sink-status", type=Path, help="Saved hardware-sink-status.json")
    parser.add_argument("--loaded-limits", type=Path, help="Saved ROS parameter audit (loaded-limits.json)")
    parser.add_argument("--rrd", type=Path, help="Saved Star Arm Rerun recording (lerobot environment)")
    args = parser.parse_args()
    joint = args.joint
    index = JOINT_NAMES.index(joint)
    model_joint = f"{args.side}_joint{index + 1}"
    leader = RebotArm102LeaderConfig(port="offline")
    follower = RebotB601FollowerConfig(port="offline", motor_family="rs")
    direction = RS_PROFILE.joint_directions[joint]
    native = sorted(deg * direction for deg in follower.joint_limits[joint])
    guard = [math.degrees(v) for v in BOUNDS[index]]
    urdf, _ = build_model(PACKAGE / "vendor")
    limit = ET.fromstring(urdf).find(f"joint[@name='{model_joint}']/limit")
    report = {
        "public_joint": f"{args.side}_{joint}.pos",
        "model_joint": model_joint,
        "configured": {
            "leader_source": inspect.getfile(RebotArm102LeaderConfig),
            "follower_profile_source": inspect.getfile(type(RS_PROFILE)),
            "vr_source_tree": str(ROOT),
            "leader_servo_to_public_factor": leader.joint_directions[joint],
            "leader_public_deg": leader.joint_ranges[joint],
            "follower_public_to_native_factor": direction,
            "follower_public_deg": follower.joint_limits[joint],
            "follower_native_deg": native,
            "guard_native_deg": guard,
            "model_native_deg": [math.degrees(float(limit.attrib[k])) for k in ("lower", "upper")],
            "follower_matches_guard": all(math.isclose(a, b, abs_tol=1e-8) for a, b in zip(native, guard)),
        },
    }
    try:
        if args.loaded_limits:
            snapshot = json.loads(args.loaded_limits.read_text())
            report["loaded_snapshot"] = {
                "path": str(args.loaded_limits),
                "nodes_native_deg": {node: data["limits_deg"].get(model_joint) for node, data in snapshot.items()},
            }
        if args.sink_status:
            snapshot = json.loads(args.sink_status.read_text())
            report["sink_snapshot"] = {"path": str(args.sink_status), **snapshot_joint(snapshot, args.side, index)}
        if args.rrd:
            report["recording"] = recording_summary(args.rrd, f"{args.side}_{joint}")
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        parser.error(f"Invalid diagnostic snapshot: {exc}")
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
