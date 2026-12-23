"""Offline AX4LAB 36 mm experiment. Mechanical baseline, not a hardware client."""

import argparse
import json
from pathlib import Path

import numpy as np

from contracts import (
    CONFIG,
    HERE,
    check_inputs,
    digest,
    folds,
    geometry,
    protocol,
    read_trial,
    save_json,
    validate_split,
)
from physics_newton import particles
from rom import NAMES, constitutive, evaluate, force, identify, prior, rollout

DEFAULT_ASSET = HERE.parent / "isaac_sim/assets/gyroid_50mm.npz"


def load(path):
    return json.loads(path.read_text())


def save_prediction(root, label, theta, train, info):
    p = protocol()
    d = np.asarray(p["displacement_mm"])
    folder = root / label
    folder.mkdir(exist_ok=False)
    y, plastic, dens = constitutive(d, theta)
    if not np.isfinite(y).all() or np.any(y < 0):
        raise ValueError("Invalid force")
    np.savez(
        folder / "state.npz",
        displacement_mm=d,
        time_s=p["time_s"],
        force_N=y,
        nominal_stress_Pa=y / 0.0025,
        collapse_strain=plastic,
        densification_term=dens,
        platen_gap_mm=p["gap_mm"],
        theta=theta,
    )
    save_json(
        folder / "model.json",
        {
            "method": "effective_1d_v1",
            "condition_hash": digest(CONFIG),
            "parameters": dict(zip(NAMES, theta.tolist())),
            "calibrated_on": train,
            "observations": {"FD": bool(train), "RGBD": False, "material_test": False},
            "metadata": info,
            "state_sha256": digest(folder / "state.npz"),
        },
    )


def prepare(root, mesh):
    check_inputs(protocol())
    v, t = geometry(mesh)
    _, vol = particles(v, t)
    phi = vol.sum() / 0.05**3
    if not 0.15 < phi < 0.28:
        raise ValueError("Unexpected solid fraction")
    asset = load(DEFAULT_ASSET.with_suffix(".json"))
    if asset["source"] != protocol()["geometry"] or load(mesh.parent / "mesh.json")[
        "source_sha256"
    ] != digest(DEFAULT_ASSET):
        raise ValueError("Wrong specimen asset")
    root.mkdir(parents=True, exist_ok=True)
    save_prediction(
        root,
        "A",
        prior(phi),
        [],
        {
            "phi": phi,
            "mesh_sha256": digest(mesh),
            "stl_sha256": asset["sha256"],
            "asset_sha256": digest(DEFAULT_ASSET),
            "published_prior": "https://doi.org/10.3390/polym16081175",
            "prospectively_blinded": False,
        },
    )
    save_json(root / "protocol.json", protocol())
    # Sensitivity to the three 20% literature cases, not confidence limits.
    scenarios = []
    for E, sy, ed in [(53.22, 1.3, 0.325), (557.1, 3.49, 0.371), (441.97, 9.29, 0.41)]:
        th = prior(phi)
        th[[0, 1, 4]] = [E, sy, ed]
        scenarios.append(force(protocol()["displacement_mm"], th))
    np.savez(root / "A" / "literature_sensitivity.npz", forces_N=scenarios)
    print("A ready", phi, flush=True)


def read_state(root, label):
    path = root / label
    meta = load(path / "model.json")
    if (
        meta["condition_hash"] != digest(CONFIG)
        or digest(path / "state.npz") != meta["state_sha256"]
    ):
        raise ValueError("Model or conditions changed")
    if label == "A" and meta["calibrated_on"]:
        raise ValueError("Measured fit in blind arm")
    with np.load(path / "state.npz") as f:
        return {k: f[k] for k in f.files}


def trial(raw, key):
    return raw / f"Compression_3Axis_{key}.csv"


def calibrate(root, raw):
    check_inputs(load(root / "protocol.json"))
    theta = read_state(root, "A")["theta"]
    for test, train in [*folds().items(), (None, list("123"))]:
        if test:
            validate_split(train, test)
        paths = [trial(raw, k) for k in train]
        if len(set(map(digest, paths))) != len(paths) or (
            test and digest(trial(raw, test)) in set(map(digest, paths))
        ):
            raise ValueError("Duplicate trial file")
        cases = [read_trial(path) for path in paths]
        b, info = identify(cases, theta)
        # Leave-in sensitivity uses only training files in the given split.
        each = np.stack([identify([curve], theta)[0] for curve in cases])
        info.update(
            train_sha256=list(map(digest, paths)),
            held_out=test,
            subset_min=each.min(0).tolist(),
            subset_max=each.max(0).tolist(),
            bounds_order=list(NAMES),
            uncertainty="training-subset spread, not a confidence interval",
        )
        name = f"B-holdout-{test}" if test else "B-fit"
        save_prediction(root, name, b, train, info)
        print(name, b, flush=True)


def forecast(root, label):
    state = read_state(root, label)
    if digest(DEFAULT_ASSET) != load(root / "A/model.json")["metadata"]["asset_sha256"]:
        raise ValueError("Geometry changed")
    with np.load(DEFAULT_ASSET) as mesh:
        v = mesh["collision_vertices"].astype(float)
        faces = mesh["collision_faces"]
    v = (v - v.min(0)) / np.ptp(v, axis=0) * 0.05 - [0.025, 0.025, 0.0]
    d = np.asarray(protocol()["video_mm"])
    x = rollout(v, d, state["theta"])
    path = root / label
    f, crush, dens = constitutive(d, state["theta"])
    np.savez_compressed(
        path / "rollout.npz",
        positions=x,
        faces=faces,
        displacement_mm=d,
        physical_times_s=30 * d,
        force_N=f,
        collapse_strain=crush,
        densification_term=dens,
    )
    save_json(
        path / "render_input.json",
        {
            "speed_mm_min": 2,
            "initial_height_m": 0.05,
            "displacement_mm": 36,
            "source": "reduced_kinematic_proxy",
            "fracture": False,
            "validated_geometry": False,
        },
    )


def compare(root, raw):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    data = {k: read_trial(trial(raw, k)) for k in "123"}
    d = np.array(protocol()["displacement_mm"])
    a, fit = [read_state(root, k)["force_N"] for k in ["A", "B-fit"]]
    report = {}
    cols = {"stroke_mm": d, "nominal_s": d * 30, "A_N": a, "B_fit_N": fit}
    fig, axes = plt.subplots(1, 3, figsize=(15, 5), sharey=True, layout="constrained")
    for ax, (k, (x, f)) in zip(axes, data.items()):
        train = load(root / ("B-holdout-" + k) / "model.json")
        validate_split(train["calibrated_on"], k)
        if digest(trial(raw, k)) in train["metadata"]["train_sha256"]:
            raise ValueError("Held-out trial was used")
        h = read_state(root, "B-holdout-" + k)["force_N"]
        # Simple empirical alternative, defined only on the intersection of known support.
        mean = np.mean(
            [np.interp(d, *data[j], left=np.nan, right=np.nan) for j in folds()[k]],
            axis=0,
        )
        y = np.interp(d, x, f, left=np.nan, right=np.nan)
        scores = {
            label: evaluate(d, pred, x, f)
            for label, pred in [("A", a), ("B_fit", fit), ("B_holdout", h)]
        }
        common = np.isfinite(mean + y)
        scores["common_rmse_N"] = {
            name: float(np.sqrt(np.mean((pred[common] - y[common]) ** 2)))
            for name, pred in [("A", a), ("B_holdout", h), ("two_curve_mean", mean)]
        }
        report[k] = scores
        cols.update(
            {f"observed_{k}_N": y, f"B_holdout_{k}_N": h, f"two_curve_mean_{k}_N": mean}
        )
        ax.plot(d, y * 0.001, color="#1c273c", label="UTM", lw=1.7)
        ax.plot(d, a * 0.001, color="#cf6728", label="A  /  no UTM", lw=2)
        ax.plot(d, fit * 0.001, color="#7771b8", ls=":", label="B  /  fit all", lw=2)
        ax.plot(d, h * 0.001, color="#00877d", ls="--", lw=2, label="B  /  held out")
        ax.set(
            xlim=(0, 36),
            ylim=(0, None),
            xlabel="Crosshead travel (mm)",
            title=f"3Axis_{k}    ·    train on {' + '.join(folds()[k])}",
        )
        ax.set_xticks(np.arange(0, 37, 6))
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(color="#e5e8ea", lw=0.6)
        ax.set_axisbelow(True)
    axes[0].set_ylabel("Load (kN)")
    axes[0].legend(frameon=False, loc="upper center", ncol=2, fontsize=8)
    fig.suptitle(
        "PLA Gyroid   /   50 mm cube    ·    2 mm/min    ·    effective crush model",
        fontsize=15,
    )
    fig.savefig(root / "comparison.png", dpi=150)
    fig.savefig(root / "comparison.svg")
    plt.close(fig)
    np.savetxt(
        root / "comparison.csv",
        np.stack(list(cols.values()), axis=1),
        delimiter=",",
        header=",".join(cols),
        comments="",
        fmt="%.8g",
    )
    save_json(root / "metrics.json", report)
    average = {
        method: float(np.mean([r["common_rmse_N"][method] for r in report.values()]))
        for method in ("A", "B_holdout", "two_curve_mean")
    }
    save_json(
        root / "ax4lab.json",
        {
            "experiment": root.name,
            "mode": "offline",
            "hardware_action": None,
            "specimen": protocol()["geometry"],
            "condition_hash": digest(CONFIG),
            "status": "reduced_order_only",
            "support_mm": [0, 36],
            "physical_duration_s": 1080,
            "measured_RGBD": None,
            "displacement_kind": "crosshead",
            "mean_common_rmse_N": average,
            "measurements": {k: digest(trial(raw, k)) for k in "123"},
            "revisions": {p.name: digest(p) for p in sorted(HERE.glob("*.py"))},
            "artifacts": [
                "comparison.png",
                "comparison.csv",
                "metrics.json",
                "protocol.json",
            ],
        },
    )
    print(average)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "stage", choices=["prepare", "calibrate", "forecast", "evaluate"]
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mesh", type=Path)
    parser.add_argument("--raw", type=Path)
    parser.add_argument(
        "--label",
        default="A",
        choices=["A", "B-fit", *["B-holdout-" + k for k in "123"]],
    )
    args = parser.parse_args()
    if args.stage in ("prepare", "forecast") and args.raw:
        parser.error("No raw measurement path allowed for prediction")
    if args.stage == "prepare":
        prepare(args.out, args.mesh)
    elif args.stage == "forecast":
        forecast(args.out, args.label)
    elif args.stage == "calibrate":
        calibrate(args.out, args.raw)
    else:
        compare(args.out, args.raw)
