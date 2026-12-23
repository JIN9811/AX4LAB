"""Immutable offline SDL iterations and leave-one-trial-out diagnostics."""

import json
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import torch
from integrations.cosmos_compression.rom import NAMES

from .learning import Actor, World, dist, update_actor, update_world, utility, weights
from .study import (
    ACTIONS,
    PROTOCOL,
    REFERENCE,
    D,
    design,
    digest,
    save,
    split,
    validate,
)

SEED = 3612


def rmse(x, y):
    return float(np.sqrt(np.mean(np.square(x - y))))


class Engine:
    def __init__(self, phi, context, simulation=None):
        torch.manual_seed(SEED)
        self.phi = np.asarray(phi)
        self.context = context
        self.simulation = simulation
        self.world = World(self.phi)
        self.actor = Actor(self.context)
        self.rows = []
        self.history = []

    def learn(self, sample=None):
        rows = self.rows if sample is None else self.rows + [sample]
        validate(rows)
        w, p, a = weights(self.world), weights(self.actor), weights(self.actor.adapter)
        if rows or self.simulation is not None:
            update_world(self.world, rows, self.simulation)
        update_actor(self.actor, self.world().detach())
        self.rows = rows
        changes = {
            "world_L2": dist(self.world, w),
            "actor_L2": dist(self.actor, p),
            "adapter_L2": dist(self.actor.adapter, a),
        }
        if sample is not None:
            changes["observation"] = sample["name"]
        return changes


@torch.no_grad()
def answer(engine, target):
    goal = torch.tensor(target[None, :], dtype=torch.float32) / 1000
    logits = engine.actor(goal)
    p = logits.softmax(1)[0]
    ablated = engine.actor(goal, ablate=True).softmax(1)[0]
    curves = engine.world()
    scores = utility(goal, curves)[0]
    indices = p.argsort(descending=True).tolist()
    top = indices[0]
    ranked = []
    for i in indices:
        curve = curves[i].numpy()
        ranked.append(
            dict(
                index=i,
                **design(i),
                relative_density=float(engine.phi[i]),
                probability=float(p[i]),
                utility=float(scores[i]),
                peak_kN=float(curve.max()),
                end_kN=float(curve[-1]),
                work_J=float(np.trapezoid(curve, D)),
                target_rmse_kN=rmse(curve[1:], target[1:] / 1000),
                measured_count=sum(r["index"] == i for r in engine.rows),
            )
        )
    return {
        "hardware_action": None,
        "mode": "offline_research",
        "ranked": ranked,
        "target_work_J": float(np.trapezoid(target * 0.001, D)),
        "adapter_ablation_total_variation": float((p - ablated).abs().sum() / 2),
        "best_world_index": int(scores.argmax()),
        "model_utility_regret": float(scores.max() - scores[top]),
        "reference_coefficients": dict(
            zip(NAMES, engine.world.coefficients()[REFERENCE].tolist())
        ),
    }


def step(engine, target, sample=None):
    before = None
    if sample is not None:
        predicted = engine.world().detach().numpy()[sample["index"], 1:]
        before = rmse(predicted, np.array(sample["force"]) * 0.001)
    delta = engine.learn(sample)
    current = answer(engine, target)
    engine.history.append(
        dict(
            **delta,
            pre_update_rmse_kN=before,
            selected=current["ranked"][0],
            coefficients=current["reference_coefficients"],
            adapter_ablation_total_variation=current[
                "adapter_ablation_total_variation"
            ],
        )
    )


def folds(rows, engine):
    validate(rows)
    if not rows or any(r["index"] != REFERENCE for r in rows):
        raise ValueError("Only the original reference repeats support this comparison")
    # Fresh initialization for every fold. Never load experimental weights here.
    result = []
    for held in rows:
        train = split(rows, held["name"])
        torch.manual_seed(SEED)
        model = World(engine.phi)
        if engine.simulation is not None:
            update_world(model, [], engine.simulation)
        blind = model().detach().numpy()[REFERENCE, 1:]
        update_world(model, train, engine.simulation)
        pred = model().detach().numpy()[REFERENCE, 1:]
        avg = np.mean([r["force"] for r in train], axis=0) * 0.001
        y = np.asarray(held["force"]) * 0.001
        result.append(
            {
                "held_out": held["name"],
                "train": [r["name"] for r in train],
                "blind": rmse(blind, y),
                "calibrated": rmse(pred, y),
                "mean_baseline": rmse(avg, y),
                "predicted_N": (pred * 1000).tolist(),
            }
        )
    return {
        "unit": "kN",
        "interval_mm": [0.1, 36.0],
        "trials": result,
        "mean_trial_rmse": {
            key: float(np.mean([r[key] for r in result]))
            for key in ("blind", "calibrated", "mean_baseline")
        },
    }


@contextmanager
def fresh(output):
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as name:
        tmp = Path(name)
        yield tmp
        tmp.rename(output)


def publish(output, engine, target, meta):
    with fresh(output) as tmp:
        report = answer(engine, target)
        idx = report["ranked"][0]["index"]
        predicted = engine.world().detach().numpy() * 1000
        np.savetxt(
            tmp / "prediction.csv",
            np.column_stack([D, target, predicted[idx], predicted[REFERENCE]]),
            delimiter=",",
            comments="",
            header="displacement_mm,target_N,selected_N,reference_N",
        )
        np.savez_compressed(
            tmp / "world.npz",
            displacement_mm=D,
            force_N=predicted,
            target_N=target,
            actions=np.array(ACTIONS),
        )
        torch.save(
            {
                "world": engine.world.state_dict(),
                "actor": engine.actor.state_dict(),
                "features": engine.context,
            },
            tmp / "models.pt",
        )
        save(
            tmp / "ledger.json",
            {
                "history": engine.history,
                "rows": engine.rows,
                "phi": engine.phi.tolist(),
                "simulation": None
                if engine.simulation is None
                else engine.simulation.tolist(),
            },
        )
        save(tmp / "policy.json", report)
        save(
            tmp / "provenance.json",
            dict(
                meta,
                seed=SEED,
                protocol=PROTOCOL,
                actions=ACTIONS,
                versions={
                    k: version(k)
                    for k in (
                        "torch",
                        "transformers",
                        "nvidia-physicsnemo",
                        "numpy",
                        "scipy",
                    )
                },
            ),
        )
        save(tmp / "hashes.json", {p.name: digest(p) for p in sorted(tmp.iterdir())})
    return report


def restore(folder):
    hashes = json.loads((folder / "hashes.json").read_text())
    for name in (
        "world.npz",
        "models.pt",
        "provenance.json",
        "policy.json",
        "ledger.json",
        "prediction.csv",
    ):
        if hashes.get(name) != digest(folder / name):
            raise ValueError(f"Checkpoint hash mismatch for {name}")
    meta = json.loads((folder / "provenance.json").read_text())
    if meta["actions"] != [list(a) for a in ACTIONS] or meta["protocol"] != PROTOCOL:
        raise ValueError("Incompatible design space")
    data = json.loads((folder / "ledger.json").read_text())
    validate(data["rows"])
    weights_dict = torch.load(
        folder / "models.pt", weights_only=True, map_location="cpu"
    )
    sim = data["simulation"]
    engine = Engine(
        data["phi"], weights_dict["features"], None if sim is None else np.asarray(sim)
    )
    engine.world.load_state_dict(weights_dict["world"])
    engine.actor.load_state_dict(weights_dict["actor"])
    engine.rows = data["rows"]
    engine.history = data["history"]
    with np.load(folder / "world.npz") as a:
        target = a["target_N"]
    meta["parent_sha256"] = digest(folder / "hashes.json")
    return engine, target, meta
