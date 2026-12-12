"""Offline fixture uses the installed LeRobot configs, no ROS graph or CAN."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools/joint_diagnostics.py"


def test_cli_compares_joint_in_same_frame_and_does_not_invent_legacy_commands(tmp_path):
    pytest.importorskip("lerobot.robots.rebot_b601_follower.motor_family")
    status = tmp_path / "old-status.json"
    status.write_text(json.dumps({"side_schema": "operator_left_right_v2", "timestamp": 10.5,
                                 "controller_running": False, "raw": {"right": [0, 0.5, 0, 0, 0, 0, 0]}}))
    limits = tmp_path / "loaded.json"
    limits.write_text(json.dumps({"move_group": {"limits_deg": {"right_joint2": [0, 169]}}}))
    run = subprocess.run([sys.executable, str(SCRIPT), "--side", "right", "--joint", "shoulder_lift",
                          "--sink-status", str(status), "--loaded-limits", str(limits)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    report = json.loads(run.stdout)
    assert report["model_joint"] == "right_joint2"
    assert report["configured"]["follower_native_deg"] == [0, 200]
    assert report["configured"]["model_native_deg"] == pytest.approx([0, 200])
    assert report["configured"]["guard_native_deg"] == pytest.approx([0, 200])
    assert report["configured"]["follower_matches_guard"] is True
    assert report["loaded_snapshot"]["nodes_native_deg"]["move_group"] == [0, 169]
    sample = report["sink_snapshot"]
    assert sample["timestamp"] == 10.5
    assert sample["feedback_native_rad"] == 0.5
    assert sample["last_reference_native_rad"] is None
    assert sample["last_submitted_native_rad"] is None


@pytest.mark.parametrize("traced", [False, True])
def test_rrd_preserves_unmeasured_stages_and_rejects_old_feedback(tmp_path, traced):
    pytest.importorskip("lerobot.robots.rebot_b601_follower.motor_family")
    rr = pytest.importorskip("rerun")
    path = tmp_path / "joints.rrd"
    rec = rr.RecordingStream("mock-arm", recording_id="joint-trace-test")
    rec.save(path)
    before = [rr.TimeColumn("log_time", timestamp=[10.0])]
    after = [rr.TimeColumn("log_time", timestamp=[11.0])]
    rec.send_columns("observation.right_shoulder_lift.pos", before, rr.Scalars.columns(scalars=[-100]))
    rec.send_columns("action.right_shoulder_lift.pos", after, rr.Scalars.columns(scalars=[-190]))
    if traced:
        rec.send_columns("observation.trace.right_shoulder_lift.sent_minus_requested_deg", after,
                         rr.Scalars.columns(scalars=[8]))
    rec.flush()
    rec.disconnect()
    run = subprocess.run([sys.executable, str(SCRIPT), "--rrd", str(path)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    summary = json.loads(run.stdout)["recording"]
    assert summary["largest_abs_action"]["value_deg"] == -190
    assert summary["largest_abs_action"]["preceding_feedback_deg"] is None
    assert summary["largest_follower_adjustment_deg"] == (8 if traced else None)
