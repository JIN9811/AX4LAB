#!/usr/bin/env python3
"""Check a local B601 LeRobot v3 recording, then exercise the offline ACT training loader."""

import argparse
import json
import sys
from functools import lru_cache
from pathlib import Path

import av
import numpy as np
import pyarrow.parquet as pq


def require(condition, message):
    if not condition:
        raise ValueError(message)


def matrix(rows, key, width):
    values = np.asarray(rows[key].to_pylist(), dtype=np.float64)
    if width == 1 and values.ndim == 1:
        values = values[:, None]
    require(values.shape == (len(rows), width) and np.isfinite(values).all(), f"invalid {key}")
    return values


def timing_report(stamps, names, sample, fps, age_ms, skew_ms):
    require(np.isfinite(stamps).all() and np.isfinite(sample).all(), "non-finite timestamp")
    require(len(set(names)) == len(names), "duplicate source name")
    sample_dt = np.diff(sample)
    ages = (sample[:, None] - stamps) * 1000
    skew = np.ptp(stamps, axis=1) * 1000
    metrics = {
        "sample_fps": (len(sample) - 1) / (sample[-1] - sample[0])
        if len(sample) > 1 and sample[-1] > sample[0]
        else None,
        "sample_nonincreasing": int(np.count_nonzero(sample_dt <= 0)),
        "sample_gaps_over_two_ticks": int(np.count_nonzero(sample_dt > 2 / fps + 1e-8)),
        "max_skew_ms": float(max(skew)),
        "rows_over_skew_limit": int(np.count_nonzero(skew > skew_ms)),
        "sources": {},
    }
    for i, name in enumerate(names):
        dt = np.diff(stamps[:, i])
        updates = int(np.count_nonzero(dt > 0))
        span = stamps[-1, i] - stamps[0, i]
        metrics["sources"][name] = {
            "observed_update_hz": updates / span if span > 0 else None,
            "repeated_rows": int(np.count_nonzero(dt == 0)),
            "backwards": int(np.count_nonzero(dt < 0)),
            "max_age_ms": float(max(ages[:, i])),
            "future_rows": int(np.count_nonzero(ages[:, i] < -1e-5)),
            "stale_rows": int(np.count_nonzero(ages[:, i] > age_ms)),
        }
    return metrics


@lru_cache(maxsize=32)
def video_pts(path, height, width):
    # Decode once per packed file, not once per training row.
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        times = []
        for frame in container.decode(stream):
            require(
                frame.pts is not None and (frame.height, frame.width) == (height, width),
                f"video timestamp or size invalid in {path.name}",
            )
            times.append(float(frame.pts * frame.time_base))
    pts = np.asarray(times, dtype=np.float64)
    require(len(pts) and (np.diff(pts) > 0).all(), f"empty or unordered video {path}")
    return pts


def check_videos(root, info, episode, count):
    keys = [key for key, ft in info["features"].items() if ft["dtype"] == "video"]
    checked = {}
    for key in keys:
        prefix = f"videos/{key}/"
        path = root / info["video_path"].format(
            video_key=key,
            chunk_index=episode[prefix + "chunk_index"],
            file_index=episode[prefix + "file_index"],
        )
        start, end = (episode[prefix + field] for field in ("from_timestamp", "to_timestamp"))
        height, width = info["features"][key]["shape"][:2]
        pts = video_pts(path, height, width)
        fps = info["fps"]
        # Half-open intervals may share a file with the next episode. Allow container time-base rounding.
        first, last = np.searchsorted(pts, [start - 0.5 / fps, end - 0.5 / fps])
        selected = pts[first:last]
        require(
            len(selected) == count
            and np.allclose(selected, start + np.arange(count) / fps, rtol=0, atol=1e-3),
            f"{key}: missing or misaligned video frames in episode {episode['episode_index']}",
        )
        checked[key] = len(selected)
    return checked


def audit(root, age_ms=100.0, skew_ms=80.0, extra_cameras=()):
    info = json.loads((root / "meta/info.json").read_text())
    require(not (root / "RECORDING_FAILED.json").exists(), "recording marked failed")
    features, fps = info["features"], info["fps"]
    require(fps > 0 and info["total_frames"] > 0, "empty dataset or invalid fps")
    # The front camera is global on the real rig. The native bimanual plugin
    # historically assigns its depth feature to left_front_depth.
    for name in ("front", "left_wrist", "right_wrist", *extra_cameras):
        rgb = features.get(f"observation.images.{name}", {})
        require(rgb.get("dtype") == "video" and rgb["shape"][-1] == 3, f"missing RGB video: {name}")
    for name in ("front", "left_wrist", "right_wrist"):
        depth_aliases = {f"observation.depth.{name}", f"observation.images.{name}_depth"}
        if name == "front":
            depth_aliases.add("observation.images.left_front_depth")
        depth = [features[k] for k in depth_aliases if k in features]
        require(len(depth) == 1 and depth[0]["dtype"] == "video" and depth[0]["shape"][-1] == 1,
                f"missing or ambiguous depth video: {name}")
    for key in ("observation.state", "action"):
        names = features[key]["names"]
        require(
            features[key]["shape"] == [14]
            and len(set(names)) == 14
            and all(sum(n.startswith(side + "_") for n in names) == 7 for side in ("left", "right")),
            f"{key} must contain seven named channels per arm",
        )
    time_key = next((k for k in ("recording.source_time", "observation.source_time") if k in features), None)
    meta_files = sorted((root / "meta/episodes").glob("chunk-*/*.parquet"))
    episodes = sorted(
        (
            row
            for f in meta_files
            for row in pq.read_table(
                f, columns=[n for n in pq.read_schema(f).names if not n.startswith("stats/")]
            ).to_pylist()
        ),
        key=lambda ep: ep["episode_index"],
    )
    require(len(episodes) == info["total_episodes"], "episode metadata count mismatch")
    data_files = sorted((root / "data").glob("chunk-*/*.parquet"))
    require(
        sum(pq.read_metadata(f).num_rows for f in data_files) == info["total_frames"],
        "data parquet count does not match meta/info",
    )
    report = {
        "root": str(root),
        "robot_type": info["robot_type"],
        "fps_configured": fps,
        "total_frames": info["total_frames"],
        "time_column": time_key,
        "episodes": [],
        "warnings": [],
    }
    if not time_key:
        report["warnings"].append("No acquisition timestamps: source rate, frame reuse and skew are unknown.")
    offset = 0
    for index, ep in enumerate(episodes):
        n = ep["length"]
        require(
            index == ep["episode_index"]
            and n > 0
            and ep["dataset_from_index"] == offset
            and ep["dataset_to_index"] == offset + n,
            "invalid episode indices or boundaries",
        )
        path = root / info["data_path"].format(
            chunk_index=ep["data/chunk_index"], file_index=ep["data/file_index"]
        )
        cols = ["episode_index", "index", "frame_index", "timestamp", "observation.state", "action"]
        cols += [
            k for k in (time_key, "observation.sample_time", "recording.requested_action") if k in features
        ]
        rows = pq.read_table(path, columns=cols, filters=[("episode_index", "=", index)])
        ids = np.arange(n)
        require(
            np.array_equal(rows["frame_index"], ids) and np.array_equal(rows["index"], ids + offset),
            f"missing, repeated or out-of-order rows in episode {index}",
        )
        require(np.allclose(rows["timestamp"], ids / fps, rtol=0, atol=1e-4), "incorrect LeRobot timeline")
        state = matrix(rows, "observation.state", 14)
        action = matrix(rows, "action", 14)
        result = {
            "episode": index,
            "rows": n,
            "tasks": ep["tasks"],
            "marked_validation_only": any("validation only" in task.lower() for task in ep["tasks"]),
            "state_span_per_joint": np.ptp(state, axis=0).tolist(),
            "decoded_frames": check_videos(root, info, ep, n),
        }
        if "recording.requested_action" in features:
            require(
                features["recording.requested_action"]["names"] == features["action"]["names"],
                "requested/sent action order differs",
            )
            requested = matrix(rows, "recording.requested_action", 14)
            result["rows_request_differs_from_sent"] = int(
                np.any(~np.isclose(requested, action, rtol=0, atol=1e-6), axis=1).sum()
            )
        if time_key:
            names = features[time_key]["names"]
            camera_names = {"front", "left_wrist", "right_wrist", *extra_cameras}
            if time_key == "recording.source_time":
                states = (
                    {"state.left", "state.right"}
                    if info["robot_type"] == "bi_rebot_b601_follower"
                    else {"state"}
                )
                expected = states | {"send_return"}
                for name in camera_names:
                    if "read." + name in names:
                        report["warnings"].append(
                            f"{name}: clock marks read completion; capture time is unknown."
                        )
                    else:
                        expected.add("camera." + name)
            else:
                expected = {"state", "action", *camera_names}
            require(
                expected.issubset(names), f"missing source timestamps: {sorted(expected.difference(names))}"
            )
            stamps = matrix(rows, time_key, len(names))
            sample = (
                stamps[:, names.index("send_return")]
                if time_key == "recording.source_time"
                else matrix(rows, "observation.sample_time", 1)[:, 0]
            )
            timing = result["timing"] = timing_report(stamps, names, sample, fps, age_ms, skew_ms)
            if timing["sample_nonincreasing"] or any(
                v["backwards"] or v["future_rows"] for v in timing["sources"].values()
            ):
                raise ValueError(f"invalid clock order in episode {index}")
            if (
                timing["sample_gaps_over_two_ticks"]
                or timing["rows_over_skew_limit"]
                or any(v["stale_rows"] or v["repeated_rows"] for v in timing["sources"].values())
            ):
                report["warnings"].append(
                    f"Episode {index} has repeated, late or uneven samples; inspect timing."
                )
        report["episodes"].append(result)
        offset += n
    require(offset == info["total_frames"], "episode lengths do not cover dataset")
    return report


def training_batch(root, n, batch_size):
    from lerobot.configs.default import DatasetConfig
    from lerobot.configs.train import TrainPipelineConfig
    from lerobot.distributed.parallel_dims import ParallelDims
    from lerobot.policies.act.configuration_act import ACTConfig
    from lerobot.scripts.lerobot_train import make_dataloaders, make_train_eval_datasets

    cfg = TrainPipelineConfig(
        dataset=DatasetConfig(
            repo_id=f"local/{root.name}",
            root=str(root),
            video_backend="pyav",
            depth_output_unit="m",
            use_imagenet_stats=False,
        ),
        policy=ACTConfig(device="cpu", chunk_size=4, n_action_steps=4),
        num_workers=0,
        batch_size=min(n, batch_size),
    )
    dataset, evaluation = make_train_eval_datasets(cfg)
    loader, _ = make_dataloaders(
        cfg, dataset, evaluation, step=0, parallel_dims=ParallelDims(1, 1, 1, 1, 1, "cpu")
    )
    batch = next(iter(loader))
    shapes = {k: list(batch[k].shape) for k in ["observation.state", "action", *dataset.meta.camera_keys]}
    require(shapes["action"] == [cfg.batch_size, 4, 14], "unexpected action chunk shape")
    require(shapes["observation.state"] == [cfg.batch_size, 14], "unexpected state shape")
    return shapes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "--loader", action="store_true", help="also decode a batch via the real LeRobot trainer"
    )
    parser.add_argument(
        "--expect-camera",
        action="append",
        default=[],
        help="require an additional RGB stream and its clock, e.g. --expect-camera utm",
    )
    parser.add_argument("--strict", action="store_true", help="return code 2 on quality warnings")
    parser.add_argument("--max-age-ms", type=float, default=100.0)
    parser.add_argument("--max-skew-ms", type=float, default=80.0)
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    try:
        for limit in [args.max_age_ms, args.max_skew_ms]:
            require(np.isfinite(limit) and limit >= 0, "invalid clock tolerance")
        report = audit(root, args.max_age_ms, args.max_skew_ms, args.expect_camera)
        if args.loader:
            report["training_batch"] = training_batch(root, report["total_frames"], 2)
    except Exception as exc:
        print(json.dumps({"root": str(root), "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if args.strict and report["warnings"] else 0


if __name__ == "__main__":
    sys.exit(main())
