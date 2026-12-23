"""Isaac Lab offline design episodes. Never mixes simulated and measured rewards."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import torch
from isaaclab.utils.datasets import EpisodeData, HDF5DatasetFileHandler

from .bridge import episode
from .study import ACTIONS, digest, save


def tensor_dict(d):
    return {
        k: tensor_dict(v) if isinstance(v, dict) else torch.from_numpy(v)
        for k, v in d.items()
    }


def round_trip(path, records):
    ds = HDF5DatasetFileHandler()
    ds.create(str(path), env_name="AX4LAB-PLA-Gyroid36")
    try:
        for record in records:
            ep = EpisodeData()
            ep.data = tensor_dict(record)
            ds.write_episode(ep)
        ds.flush()
    finally:
        ds.close()
    restored = HDF5DatasetFileHandler()
    restored.open(str(path))
    rewards = []
    try:
        if len(list(restored.get_episode_names())) != len(records):
            raise ValueError("Missing episodes")
        for i, record in enumerate(records):
            data = restored.load_episode(f"demo_{i}", device="cpu").data
            torch.testing.assert_close(data, tensor_dict(record), rtol=0, atol=0)
            rewards.append(data["rewards"].item())
    finally:
        restored.close()
    return rewards


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--checkpoint", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    ck = args.checkpoint
    if args.out.exists():
        raise FileExistsError(args.out)
    hashes = json.loads((ck / "hashes.json").read_text())
    for key in ("world.npz", "ledger.json", "policy.json"):
        if digest(ck / key) != hashes[key]:
            raise ValueError("Checkpoint hash mismatch")
    with np.load(ck / "world.npz") as a:
        goal = a["target_N"]
        simulated = [
            episode(act, goal, f) for act, f in zip(ACTIONS, a["force_N"], strict=True)
        ]
    rows = json.loads((ck / "ledger.json").read_text())["rows"]
    measured = [
        episode(ACTIONS[row["index"]], goal, np.r_[0.0, row["force"]]) for row in rows
    ]
    selected = json.loads((ck / "policy.json").read_text())["ranked"][0]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.out.parent) as name:
        out = Path(name)
        rewards = round_trip(out / "surrogate.hdf5", simulated)
        actual = round_trip(out / "utm.hdf5", measured) if measured else []
        if abs(rewards[selected["index"]] - selected["utility"]) > 1.0e-4:
            raise ValueError("Reward units differ from policy")
        report = {
            "verified_round_trip": True,
            "source_checkpoint": digest(ck / "hashes.json"),
            "action_fields": ["cell_size_mm", "wall_thickness_mm"],
            "stroke_mm": [0.1, 36.0, 0.1],
            "surrogate_rewards": rewards,
            "observed_rewards": actual,
            "observed_trials": [r["name"] for r in rows],
            "policy_action": selected["index"],
            "best_surrogate_action": int(np.argmax(rewards)),
        }
        save(out / "check.json", report)
        out.rename(args.out)
    print(
        "Verified Isaac Lab episodes",
        len(simulated),
        "surrogate,",
        len(measured),
        "measured",
    )


if __name__ == "__main__":
    main()
