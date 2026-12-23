"""Fixed blind inputs. Trial files are opened only by the calibration/evaluation process."""

import hashlib
import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "configs/gyroid50_36mm.json"


def digest(f):
    with Path(f).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def protocol():
    p = json.loads(CONFIG.read_text())
    d = np.linspace(0.0, p["stroke_mm"], 361)
    return dict(
        p,
        displacement_mm=d.tolist(),
        gap_mm=(p["height_mm"] - d).tolist(),
        video_mm=np.linspace(0.0, p["stroke_mm"], 185).tolist(),
        time_s=(60 * d / p["speed_mm_min"]).tolist(),
    )


def check_inputs(p):
    if p != protocol():
        raise ValueError(
            "Only the fixed geometry, nominal material and commanded trajectory are allowed"
        )


def folds():
    return {k: [j for j in "123" if j != k] for k in "123"}


def validate_split(train, key):
    if key not in folds() or sorted(train) != folds()[key]:
        raise ValueError(
            "Expected two distinct training trials and a separate held-out trial"
        )


def read_trial(path):
    from compare_fd import read_qm, unique_curve

    d, f, meta = read_qm(path)
    if not 1.98 <= meta["average_crosshead_rate_mm_min"] <= 2.02:
        raise ValueError("Wrong crosshead rate")
    return unique_curve(d, f)


def save_json(path, data):
    Path(path).write_text(
        json.dumps(data, indent=2, allow_nan=False, ensure_ascii=False) + "\n"
    )


def geometry(path):
    with np.load(path, allow_pickle=False) as mesh:
        v, tet = mesh["vertices"].astype(float), mesh["tets"]
    v = (v - v.min(0)) / np.ptp(v, axis=0) * 0.05 - [0.025, 0.025, 0]
    return v, tet


def render_hashes(path):
    h = hashlib.sha256()
    for i in range(len(protocol()["video_mm"])):
        h.update(bytes.fromhex(digest(path / "frames" / f"{i:04d}.png")))
    return {
        "ordered_frames_sha256": h.hexdigest(),
        "proxy_sha256": digest(path / "proxy.mp4"),
    }
