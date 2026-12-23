"""Newton diagnostic renderer input and offline Isaac Lab fixed-trajectory replay."""

import argparse
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from contracts import protocol, save_json
from run_experiment import DEFAULT_ASSET, load

CASES = ("A", "B-fit", "B-holdout-1", "B-holdout-2", "B-holdout-3")


def warp_surface(vertices, rest):
    # Interpolate displacements, not current coordinates. No correction for penetration.
    dist, idx = cKDTree(rest).query(vertices, k=8)
    weight = (dist + 1.0e-8) ** -2
    weight /= weight.sum(1, keepdims=True)

    def transfer(q):
        return vertices + np.einsum("ij,ijk->ik", weight, q[idx] - rest[idx])

    return transfer


def diagnostic(path):
    audit = load(path / "audit.json")
    values = np.loadtxt(path / "forces.csv", delimiter=",")
    d = values[:, 0]
    if (
        not np.isfinite(values).all()
        or d[0] != 0
        or abs(d[-1] - 36) > 1.0e-7
        or (np.diff(d) <= 0).any()
    ):
        raise ValueError("Never extrapolate an interrupted MPM calculation")
    with np.load(DEFAULT_ASSET) as f:
        v = f["collision_vertices"].astype(float)
        v = (v - v.min(0)) / np.ptp(v, axis=0) * 0.05 - [0.025, 0.025, 0.0]
        faces = f["collision_faces"]
    q = np.load(path / "initial.npz")["positions"]
    transfer = warp_surface(v, q)
    steps = np.arange(0, len(d), (len(d) - 1) // 184)
    if len(steps) != 185 or steps[-1] != len(d) - 1:
        raise ValueError("Missing MPM displacement samples")
    p = np.stack([v] + [transfer(np.load(path / f"q-{i:05d}.npy")) for i in steps[1:]])
    # Uniform stroke sampling for visualization only. Solver increments use a smooth ramp.
    grid = np.asarray(protocol()["video_mm"])
    left = np.searchsorted(d[steps], grid, side="right").clip(1, len(steps) - 1) - 1
    u = ((grid - d[steps[left]]) / (d[steps[left + 1]] - d[steps[left]]))[:, None, None]
    x = (1 - u) * p[left] + u * p[left + 1]
    if not np.isfinite(x).all():
        raise ValueError("Nonfinite particle trajectory")
    np.savez_compressed(
        path / "rollout.npz",
        positions=x.astype("f4"),
        faces=faces,
        physical_times_s=30 * grid,
        displacement_mm=grid,
        top_N=np.interp(grid, d, values[:, 1]),
        bottom_N=np.interp(grid, d, values[:, 2]),
    )
    save_json(
        path / "render_input.json",
        {
            "source": "Newton_MPM_diagnostic",
            "training_allowed": False,
            "solver_audit": audit,
            "initial_height_m": 0.05,
            "displacement_mm": 36,
            "speed_mm_min": 2,
            "timeline": "nominal display time, not simulation time",
            "surface": "8-neighbor displacement interpolation",
        },
    )


class Replay:
    """A read-only path with one command per prescribed sample, no online dynamics."""

    def __init__(self, root=None):
        self.root = root
        self.close()

    def reset(self, case_id):
        self.close()
        if case_id not in CASES:
            raise ValueError("Unknown replay")
        self.path = self.root / case_id
        with np.load(self.path / "rollout.npz") as data:
            self.data = {k: data[k] for k in data.files}
        self.depth = np.load(self.path / "depth-metres.npz")["depth"]
        self.i = 0
        return self.observe()

    def observe(self):
        from PIL import Image

        i = self.i
        with Image.open(self.path / "frames" / f"{i:04d}.png") as im:
            rgb = np.array(im.convert("RGB"))
        return {
            "positions_m": self.data["positions"][i],
            "reaction_N": self.data["force_N"][i],
            "depth_m": self.depth[i],
            "rgb": rgb,
            "time_s": self.data["physical_times_s"][i],
        }

    def step(self, platen_displacement_m):
        if self.data is None:
            raise RuntimeError("reset required")
        if self.i == 184:
            raise StopIteration
        if not np.isclose(
            platen_displacement_m,
            self.data["displacement_mm"][self.i + 1] * 0.001,
            atol=1.0e-9,
            rtol=0.0,
        ):
            raise ValueError(
                "Offline replay accepts only the next recorded displacement"
            )
        self.i += 1
        return self.observe()

    def close(self):
        self.data = None
        self.depth = None
        self.path = None
        self.i = -1


def export(root):
    import torch
    from isaaclab.utils.datasets import EpisodeData, HDF5DatasetFileHandler
    from pxr import Usd

    replay = Replay(root)
    dataset = HDF5DatasetFileHandler()
    dst = root / "isaaclab.hdf5"
    if dst.exists():
        raise FileExistsError(dst)
    dataset.create(str(dst), env_name="AX4LAB-gyroid36-offline")
    dataset.add_env_args(
        {
            "case_order": list(CASES),
            "command": "absolute_crosshead_m",
            "source": "reduced_kinematic_proxy",
            "live": False,
        }
    )
    for name in CASES:
        stage = Usd.Stage.Open(str(root / name / "proxy-replay.usda"))
        assert (
            stage.GetEndTimeCode() == 184
            and stage.GetPrimAtPath("/World/Specimen").IsValid()
        )
        state0 = replay.reset(name)
        episode = EpisodeData()
        episode.seed = 3612
        episode.add(
            "initial_state/positions_m", torch.from_numpy(state0["positions_m"])
        )
        for d in protocol()["video_mm"][1:]:
            state = replay.step(d / 1000.0)
            episode.add("actions", torch.tensor([d / 1000.0], dtype=torch.float64))
            # Images are downsampled observations. Full RGB-D and surface remain in the run.
            for k in ("rgb", "depth_m"):
                episode.add("obs/" + k, torch.from_numpy(state[k][::4, ::4].copy()))
            for k in ("time_s", "reaction_N"):
                episode.add("states/" + k, torch.tensor([state[k]]))
        episode.pre_export()
        dataset.write_episode(episode)
        print("exported", name, flush=True)
        replay.close()
    dataset.flush()
    dataset.close()
    verify = HDF5DatasetFileHandler()
    verify.open(str(dst))
    assert verify.get_num_episodes() == len(CASES)
    for i, name in enumerate(CASES):
        episode = verify.load_episode(f"demo_{i}", device="cpu")
        assert (
            len(episode.data["actions"]) == 184
            and abs(float(episode.get_action(183)[0]) - 0.036) < 1.0e-8
        )
        assert float(episode.get_state(183)["time_s"].item()) == 1080.0
    verify.close()
    print("verified", dst)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("stage", choices=["diagnostic", "export"])
    cli.add_argument("root", type=Path)
    args = cli.parse_args()
    (diagnostic if args.stage == "diagnostic" else export)(args.root)
