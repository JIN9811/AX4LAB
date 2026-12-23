"""Joint-model evaluation. No claim of real image ground truth."""

import argparse
from pathlib import Path

import numpy as np

from contracts import digest, folds, protocol, read_trial, render_hashes, save_json
from rom import evaluate, force, rollout
from run_experiment import load, read_state, trial

LABELS = ("A", "A-extra", "B-fit", *["B-holdout-" + k for k in folds()])


def validate_record(name, record):
    expected = (
        []
        if name in ("A", "A-extra")
        else list("123")
        if name == "B-fit"
        else folds()[name[-1]]
    )
    if (
        record.get("label") != name
        or record.get("calibrated_on") != expected
        or record.get("frames") != 185
    ):
        raise ValueError("Unexpected prediction source or length")
    if (
        not record.get("training")
        or min(record["training"][0][k] for k in ["video_to_theta", "physics_to_gate"])
        <= 0
    ):
        raise ValueError("Disconnected training graph")


def red_extent(bgr):
    b, g, r = bgr.astype(np.int16).transpose(2, 0, 1)
    mask = (r > 55) & (r > g + 30) & (r > b + 25)
    y = np.flatnonzero(mask.sum(1) > 5)
    if not len(y):
        raise ValueError("Synthetic specimen not visible")
    return int(y.min()), int(y.max())


def video_metrics(video, proxy):
    import cv2

    caps = [cv2.VideoCapture(str(v)) for v in (video, proxy)]
    edges = []
    try:
        if not all(c.isOpened() for c in caps):
            raise RuntimeError(
                "H.264 decode unavailable. Run report36 using the Predict Python environment."
            )
        for i in range(185):
            frames = [c.read()[1] for c in caps]
            if any(x is None for x in frames):
                raise ValueError("Truncated video")
            image, reference = frames
            ref = cv2.resize(
                reference, image.shape[1::-1], interpolation=cv2.INTER_AREA
            )
            edges.append([red_extent(image), red_extent(ref)])
        if any(c.read()[0] for c in caps):
            raise ValueError("Extra frames")
    finally:
        for cap in caps:
            cap.release()
    e = np.asarray(edges)
    delta = np.abs(e[:, 0] - e[:, 1])
    return {
        "unit": "pixels",
        "proxy_edge_mae": float(delta.mean()),
        "proxy_edge_max": int(delta.max()),
        "start_end_edges": e[[0, -1], 0].tolist(),
        "clip_join_change": (e[93, 0] - e[92, 0]).tolist(),
        "measured_video_error": None,
    }


def verify_trials(root, raw):
    hashes = {k: digest(trial(raw, k)) for k in folds()}
    if (
        len(set(hashes.values())) != 3
        or hashes != load(root / "ax4lab.json")["measurements"]
    ):
        raise ValueError("Raw trial identity changed")
    for k in [*folds(), None]:
        name = "B-holdout-" + k if k else "B-fit"
        expected = folds()[k] if k else list("123")
        m = load(root / name / "model.json")
        if (
            m["calibrated_on"] != expected
            or [hashes[j] for j in expected] != m["metadata"]["train_sha256"]
        ):
            raise ValueError("Calibration split provenance mismatch")


def run(root, raw):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out = root / "joint"
    verify_trials(root, raw)
    d = np.asarray(protocol()["displacement_mm"])
    curves = {}
    quality = {}
    records = {}
    for label in LABELS:
        key = "A" if label == "A-extra" else label
        folder = out / label
        r = load(folder / "record.json")
        validate_record(label, r)
        if label != "A" and r["start_adapter"] != records["A"]["adapter_sha256"]:
            raise ValueError("Different starting weights")
        for f, k in [
            ("predict.mp4", "video"),
            ("adapter.pt", "adapter"),
            ("state.npz", "state"),
        ]:
            if digest(folder / f) != r[k + "_sha256"]:
                raise ValueError("Modified prediction")
        if digest(root / key / "rollout.npz") != r["source_geometry"]:
            raise ValueError("Inconsistent geometry")
        if render_hashes(root / key) != r["input_digests"]:
            raise ValueError("Synthetic inputs modified")
        records[label] = r
        with np.load(folder / "state.npz") as s:
            np.testing.assert_allclose(s["displacement_mm"], d)
            np.testing.assert_allclose(s["time_s"], d * 30)
            np.testing.assert_allclose(s["force_N"], force(d, s["theta"]), atol=0.02)
            curves[label] = s["force_N"].astype(float)
            theta = s["theta"]
        quality[label] = video_metrics(folder / "predict.mp4", root / key / "proxy.mp4")
        with np.load(root / key / "rollout.npz") as proxy:
            q = proxy["positions"]
            predicted = rollout(q[0].astype(float), proxy["displacement_mm"], theta)
            quality[label].update(
                comparison="generated RGB vs conditioning proxy only",
                geometry_drift_max_mm=float(
                    1000 * np.linalg.norm(predicted - q, axis=-1).max()
                ),
                fd_drift_max_N=float(
                    np.max(np.abs(curves[label] - read_state(root, key)["force_N"]))
                ),
            )
            np.savez_compressed(
                folder / "surface.npz",
                positions_m=predicted,
                faces=proxy["faces"],
                time_s=proxy["physical_times_s"],
                displacement_mm=proxy["displacement_mm"],
                force_N=force(proxy["displacement_mm"], theta),
                theta=theta,
            )
    if len({len(r["training"]) for r in records.values()}) != 1:
        raise ValueError("Mismatched steps in control experiment")
    trials = {k: read_trial(trial(raw, k)) for k in folds()}
    shared = d >= max(x[0] for x, _ in trials.values())
    measured = {
        k: np.interp(d, x, y, left=np.nan, right=np.nan) for k, (x, y) in trials.items()
    }
    scores = {}
    columns = {
        "d_mm": d,
        "nominal_time_s": d * 30,
        **{k + "_N": v for k, v in curves.items()},
    }
    fig, axes = plt.subplots(
        1, 3, figsize=(14.6, 4.9), layout="constrained", sharey=True
    )
    for ax, (k, (x, y)) in zip(axes, trials.items()):
        baseline = np.mean([measured[t] for t in folds()[k]], axis=0)
        hold = "B-holdout-" + k
        cases = {
            "A": curves["A"],
            "A-extra": curves["A-extra"],
            "B-fit": curves["B-fit"],
            "B-holdout": curves[hold],
            "two-curve-mean": baseline,
        }
        scores[k] = {
            name: evaluate(d, pred, x, y)
            for name, pred in cases.items()
            if name != "two-curve-mean"
        }
        common = {
            name: float(np.mean((pred[shared] - measured[k][shared]) ** 2) ** 0.5)
            for name, pred in cases.items()
        }
        scores[k]["common_rmse_N"] = common
        columns["3Axis_" + k + "_N"] = measured[k]
        columns["mean_others_" + k + "_N"] = baseline
        ax.plot(d, measured[k] / 1000, color="#19293b", lw=1.8, label="Measured")
        ax.plot(d, curves["A"] / 1000, color="#ce682e", lw=2, label="A   prior")
        ax.plot(
            d,
            curves["B-fit"] / 1000,
            color="#7662ba",
            ls=":",
            lw=2,
            label="B   in-sample",
        )
        ax.plot(
            d, curves[hold] / 1000, color="#007c78", ls="--", lw=2, label="B   held out"
        )
        ax.set(
            xlim=(0, 36),
            ylim=(0, 12.5),
            xlabel="Crosshead travel (mm)",
            title=f"3Axis_{k}     /     RMSE    {common['A'] / 1000:.2f}  →  {common['B-holdout'] / 1000:.2f} kN",
        )
        ax.set_xticks(np.arange(0, 37, 6))
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(color="#dde3e9", lw=0.55)
        ax.set_axisbelow(True)
    axes[0].set_ylabel("Force (kN)")
    axes[0].legend(ncol=2, fontsize=8, loc="upper center", frameon=False)
    fig.suptitle(
        "AX4LAB     /     PLA Gyroid    ·    50 mm    ·    2 mm/min    ·    36 mm stroke",
        fontsize=15,
    )
    fig.savefig(out / "comparison.png", dpi=145)
    fig.savefig(out / "comparison.svg")
    plt.close(fig)
    np.savetxt(
        out / "curves.csv",
        np.stack(list(columns.values()), axis=1),
        delimiter=",",
        header=",".join(columns),
        comments="",
        fmt="%.8g",
    )
    metrics = {
        name: float(np.mean([x["common_rmse_N"][name] for x in scores.values()]))
        for name in cases
    }
    disagreement = np.std([curves["B-holdout-" + k] for k in trials], axis=0)
    result = {
        "common_range_mm": [float(d[shared][0]), 36],
        "mean_trial_rmse_N": metrics,
        "trials": scores,
        "visual_proxy_check": quality,
        "real_RGBD": None,
        "highest_split_spread": {
            "d_mm": float(d[np.argmax(disagreement)]),
            "sd_N": float(disagreement.max()),
        },
    }
    save_json(out / "metrics.json", result)
    manifest = load(root / "ax4lab.json")
    manifest.pop("revisions", None)
    manifest.update(
        experiment=root.parent.name,
        status="pilot_joint_completed",
        model="Cosmos-Predict2.5-2B + reduced model",
        teacher="reduced-order render",
        newton_teacher=False,
        mechanics_validated=False,
        mean_common_rmse_N=metrics,
        records=records,
        visual_input="pre-adapter simulated trajectory, measured RGB-D unavailable",
        observed_camera=False,
        scripts={p.name: digest(p) for p in sorted(Path(__file__).parent.glob("*.py"))},
        artifacts=[
            "metrics.json",
            "comparison.png",
            "comparison.svg",
            "curves.csv",
            *[f"{label}/predict.mp4" for label in LABELS],
            *[f"{label}/surface.npz" for label in LABELS],
        ],
    )
    save_json(out / "ax4lab.json", manifest)
    print(metrics, quality["A"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("root", type=Path)
    cli.add_argument("raw", type=Path)
    args = cli.parse_args()
    run(args.root, args.raw)
