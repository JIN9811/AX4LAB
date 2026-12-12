"""Read v3 episode indexes in the web process. Run edits in the configured LeRobot environment."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pyarrow.parquet as pq


def modern(info):
    return str(info.get("codebase_version", "")).startswith("v3.")


def episode_index(root):
    rows = {}
    for part in sorted((root / "meta/episodes").glob("chunk-*/*.parquet")):
        names = pq.read_schema(part).names
        columns = [k for k in names if k in ("episode_index", "length") or k.endswith(("/chunk_index", "/file_index"))]
        for row in pq.read_table(part, columns=columns).to_pylist():
            index = int(row["episode_index"])
            if index in rows:
                raise ValueError("Duplicate v3 episode index")
            rows[index] = row
    return rows


def shard(root, info, row, video=None):
    prefix = f"videos/{video}" if video else "data"
    path = info["video_path" if video else "data_path"].format(
        chunk_index=row[f"{prefix}/chunk_index"], file_index=row[f"{prefix}/file_index"], video_key=video)
    location = (root / path).resolve()
    if not location.is_relative_to(root.resolve()):
        raise ValueError("Dataset shard outside the dataset root")
    return location


def verify(root, info):
    rows = episode_index(root)
    videos = [k for k, v in info["features"].items() if v["dtype"] == "video"]
    errors = []
    if sorted(rows) != list(range(info["total_episodes"])):
        errors.append("Non-contiguous episode metadata")
    frames = 0
    # One read per shared shard, with bounded memory even for long recordings.
    by_shard = {}
    for index, row in rows.items():
        by_shard.setdefault(shard(root, info, row), {})[index] = 0
        for video in videos:
            if not shard(root, info, row, video).is_file():
                errors.append(f"Missing video {video} for episode {index}")
    for part, counts in by_shard.items():
        if not part.is_file():
            errors.append(f"Missing data shard {part}")
            continue
        invalid = set()
        for batch in pq.ParquetFile(part).iter_batches(columns=["episode_index", "frame_index"]):
            frames += batch.num_rows
            for index, frame in zip(batch.column("episode_index").to_pylist(), batch.column("frame_index").to_pylist()):
                if index not in counts or frame != counts[index]:
                    invalid.add(index)
                if index in counts:
                    counts[index] += 1
        invalid.update(index for index, count in counts.items() if count != rows[index]["length"])
        errors.extend(f"Inconsistent frames in episode {index}" for index in invalid)
    if frames != info["total_frames"]:
        errors.append("Incorrect total frame count")
    return dict(ok=not errors, path=str(root), total_episodes=len(rows), total_frames=frames,
                video_keys=videos, errors=errors, warnings=[])


def materialize(sources, destination, repo_id, python_command):
    script = Path(__file__).resolve().parents[1] / "scripts/lerobot_dataset_v3.py"
    command = python_command() if python_command else [sys.executable]
    request = dict(destination=str(destination), repo_id=repo_id,
                   sources=[dict(path=str(src.path), repo_id=src.repo_id, episodes=indices)
                            for src, indices in sources])
    result = subprocess.run([*command, str(script)], input=json.dumps(request), text=True,
                            capture_output=True, env={**os.environ, "HF_HUB_OFFLINE": "1",
                                                     "HF_DATASETS_OFFLINE": "1"})
    if result.returncode:
        raise ValueError(f"LeRobot v3 edit failed. {result.stderr[-1200:]}")
