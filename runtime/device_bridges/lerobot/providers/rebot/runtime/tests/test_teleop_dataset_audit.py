"""Corrupt timing and a missing video frame must not pass as a healthy episode."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from audit_teleop_dataset import timing_report, check_videos


def test_clock_metrics_separate_reuse_from_lost_sampling_intervals():
    now = np.array([1.0, 1.034, 1.14])
    stamps = np.column_stack(([0.99, 0.99, 0.98], now))
    result = timing_report(stamps, ["camera.front", "send_return"], now, 30, 100.0, 80.0)
    cam = result["sources"]["camera.front"]
    assert (cam["repeated_rows"], cam["backwards"], cam["stale_rows"]) == (1, 1, 1)
    assert result["sample_gaps_over_two_ticks"] == result["rows_over_skew_limit"] == 1


def test_missing_frame_in_second_episode_of_shared_video_is_detected(tmp_path, monkeypatch):
    import audit_teleop_dataset as audit

    key = "observation.images.front"
    episode = {"episode_index": 1}
    for k, v in dict(chunk_index=0, file_index=0, from_timestamp=1.0, to_timestamp=1.1).items():
        episode[f"videos/{key}/{k}"] = v
    info = dict(features={key: dict(dtype="video", shape=[32, 48, 3])}, fps=30, video_path="test.mp4")
    pts = np.arange(33) / 30.0
    monkeypatch.setattr(audit, "video_pts", lambda *args: pts)
    assert check_videos(tmp_path, info, episode, 3)[key] == 3
    pts = np.delete(pts, 31)
    with pytest.raises(ValueError, match="missing or misaligned"):
        check_videos(tmp_path, info, episode, 3)


def test_quest_mock_record_through_training_loader(tmp_path, monkeypatch):
    """Use the installed record CLI, real video codecs and trainer, with an in-memory Quest broker."""
    import time
    from unittest.mock import Mock
    from lerobot.cameras.realsense.configuration_realsense import RealSenseCameraConfig
    from lerobot.configs.dataset import DatasetRecordConfig
    from lerobot.configs.video import RGBEncoderConfig, DepthEncoderConfig
    from lerobot.scripts import lerobot_record as recorder
    from lerobot_teleoperator_quest3 import devices
    from rebot_vr_mock.lerobot_contract import ACTION_NAMES
    from audit_teleop_dataset import audit, training_batch

    session = Mock()
    session.rpc.side_effect = lambda req: {
        "action": {key: (2.0 if req["op"] == "action" else 1.0) for key in ACTION_NAMES},
        "observation": dict.fromkeys(ACTION_NAMES, 0.0),
        "state_time": time.monotonic(),
        "ticket": "test",
        "control": None,
    }
    cameras = {
        n: RealSenseCameraConfig(
            serial_number_or_name=str(i), width=64, height=48, fps=30, use_rgb=True, use_depth=True
        )
        for i, n in enumerate(("front", "left_wrist", "right_wrist"))
    }

    def frames_with_times():
        images = {}
        times = {}
        for n in cameras:
            images[n] = np.zeros((48, 64, 3), np.uint8)
            images[n + "_depth"] = np.full((48, 64, 1), 0.25, np.float32)
            times["camera." + n] = time.monotonic()
        return images, times

    session.frames_with_times.side_effect = frames_with_times
    monkeypatch.setattr(devices, "get_session", lambda workspace: session)
    monkeypatch.setattr(recorder, "make_robot_from_config", devices.RebotVR)
    monkeypatch.setattr(recorder, "make_teleoperator_from_config", devices.Quest3)
    monkeypatch.setattr(
        recorder,
        "init_keyboard_listener",
        lambda: (None, dict(exit_early=False, stop_recording=False, rerecord_episode=False)),
    )
    root = tmp_path / "native_record"
    cfg = recorder.RecordConfig(
        robot=devices.RebotVRConfig(cameras=cameras),
        teleop=devices.Quest3Config(),
        play_sounds=False,
        dataset=DatasetRecordConfig(
            repo_id="local/native_record",
            root=root,
            no_stamp=True,
            single_task="mock test",
            num_episodes=1,
            episode_time_s=0.25,
            push_to_hub=False,
            encoder_threads=1,
            rgb_encoder=RGBEncoderConfig(vcodec="h264", preset="ultrafast"),
            depth_encoder=DepthEncoderConfig(
                extra_options={"x265-params": "pools=1:frame-threads=1:log-level=error"}
            ),
        ),
    )
    recorder.record(cfg)
    report = audit(root)
    episode = report["episodes"][0]
    assert episode["rows_request_differs_from_sent"] == report["total_frames"] >= 2
    assert set(episode["decoded_frames"].values()) == {report["total_frames"]}
    assert training_batch(root, report["total_frames"], 2)["action"] == [2, 4, 14]
