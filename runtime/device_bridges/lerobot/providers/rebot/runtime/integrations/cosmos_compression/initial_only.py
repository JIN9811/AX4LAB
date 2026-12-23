"""Ablation. At inference only a shared initial image, mechanics and noise are available."""

import argparse
from pathlib import Path

import cv2
import numpy as np
import torch

from contracts import digest, save_json
from joint import restore, sample
from predict36 import DEFAULT_HF, load_predict
from run_experiment import load


def seed_clips(first):
    if first.shape[2] != 1:
        raise ValueError("Only frame zero may initialize the rollout")
    first_clip = first.new_zeros((*first.shape[:2], 24, *first.shape[3:]))
    first_clip[:, :, :1] = first
    return first_clip, torch.zeros_like(first_clip)


def experiment(root):
    model = load_predict(DEFAULT_HF)
    inp = root / "A/frames/0000.png"
    raw = cv2.resize(cv2.imread(str(inp)), (416, 240), interpolation=cv2.INTER_AREA)
    x = (
        torch.from_numpy(raw[:, :, ::-1].copy())
        .permute(2, 0, 1)[None, :, None]
        .float()
        .cuda()
        / 127.5
        - 1
    )
    clips = seed_clips(model[3].encode(x).float())
    for label in ("A", "B-fit"):
        source = root / "joint" / label
        record = load(source / "record.json")
        for filename, key in [
            ("adapter.pt", "adapter_sha256"),
            ("state.npz", "state_sha256"),
        ]:
            if digest(source / filename) != record[key]:
                raise ValueError("State changed")
        restore(
            model[1],
            torch.load(source / "adapter.pt", map_location="cpu", weights_only=True),
        )
        theta = torch.tensor(np.load(source / "state.npz")["theta"], device="cuda")
        dest = root / "initial-only" / label
        dest.mkdir(parents=True, exist_ok=False)
        sample(model, clips, theta, dest, 3614, 1.0, 20)
        save_json(
            dest / "record.json",
            {
                "mode": "initial only at inference, adapter trained on synthetic clips",
                "frame0_sha256": digest(inp),
                "adapter_sha256": record["adapter_sha256"],
                "state_sha256": record["state_sha256"],
                "video_sha256": digest(dest / "predict.mp4"),
                "steps": 20,
                "sigma": 1.0,
                "seed": 3614,
                "prompt": "empty",
                "measured_video_error": None,
            },
        )
        print("finished", label, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("root", type=Path)
    experiment(cli.parse_args().root)
