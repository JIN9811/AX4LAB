"""Run with python -m integrations.material_policy from the VR workspace root."""

import argparse
import json
from pathlib import Path

import numpy as np
import torch

from .bridge import binding, fractions, propose
from .loop import Engine, folds, fresh, publish, restore, step
from .study import (
    REFERENCE,
    REVISION,
    D,
    cache_context,
    digest,
    load_context,
    measurement,
    read_target,
    save,
    teacher,
    validate,
    verify_geometry,
)


def replay(args):
    geom = verify_geometry()
    target = read_target(args.target)
    context = torch.from_numpy(load_context(args.context))
    sims = []
    audits = []
    for run in args.newton:
        result, y = teacher(run)
        audits.append(result)
        if y is not None:
            sims.append(y)
    engine = Engine(
        fractions(geom["volume_fraction"]),
        context,
        np.mean(sims, axis=0) if sims else None,
    )
    meta = {
        "geometry": geom,
        "cosmos": "nvidia/Cosmos3-Edge",
        "revision": REVISION,
        "context_sha256": digest(args.context),
        "newton": audits,
        "eligible_runs": len(sims),
        "target_sha256": digest(args.target),
        "target_name": args.target.name,
    }
    with fresh(args.out) as tmp:
        # Seal the no-UTM baseline before opening any measurement file.
        step(engine, target)
        publish(tmp / "v0", engine, target, meta)
        rows = []
        for i in (1, 2, 3):
            rows.append(
                measurement(
                    args.raw / f"Compression_3Axis_{i}.csv", f"3Axis_{i}", REFERENCE
                )
            )
        validate(rows)
        for i, row in enumerate(rows, 1):
            meta["parent_sha256"] = digest(tmp / f"v{i - 1}" / "hashes.json")
            step(engine, target, row)
            publish(tmp / f"v{i}", engine, target, meta)
        cv = folds(rows, engine)
        save(tmp / "holdout.json", cv)
        pred = [item["predicted_N"] for item in cv["trials"]]
        blind = np.load(tmp / "v0" / "world.npz")["force_N"][REFERENCE, 1:]
        final = np.load(tmp / "v3" / "world.npz")["force_N"][REFERENCE, 1:]
        np.savetxt(
            tmp / "holdout.csv",
            np.column_stack([D[1:], blind, final, *[r["force"] for r in rows], *pred]),
            delimiter=",",
            comments="",
            header="displacement_mm,blind_N,fit_all_N,utm1_N,utm2_N,utm3_N,hold1_N,hold2_N,hold3_N",
        )
        save(
            tmp / "summary.json",
            {
                "history": engine.history,
                "newton": audits,
                "mean_holdout_kN": cv["mean_trial_rmse"],
                "hardware_action": None,
            },
        )
    print(cv["mean_trial_rmse"])


def advance(args):
    model, target, meta = restore(args.checkpoint)
    if args.command == "observe":
        index = binding(args.proposal, meta["parent_sha256"])
        record = json.loads((args.proposal / "proposal.json").read_text())
        chosen = json.loads((args.checkpoint / "policy.json").read_text())["ranked"][0][
            "index"
        ]
        if (
            index != chosen
            or digest(args.proposal / "mesh_check.json") != record["mesh_check_sha256"]
        ):
            raise ValueError(
                "Proposal is not the checked design chosen by the parent policy"
            )
        sample = measurement(args.csv, args.trial_id, index)
        sample["proposal_sha256"] = digest(args.proposal / "proposal.json")
        sample["stl_sha256"] = record["stl_sha256"]
        step(model, target, sample)
    else:
        target = read_target(args.target)
        meta.update(target_sha256=digest(args.target), target_name=args.target.name)
    print(publish(args.out, model, target, meta)["ranked"][0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, fields in {
        "encode": "snapshot",
        "replay": "context raw target",
        "propose": "checkpoint ax4lab",
        "retarget": "checkpoint target",
        "observe": "checkpoint proposal csv",
    }.items():
        cmd = commands.add_parser(name)
        for field in fields.split() + ["out"]:
            cmd.add_argument("--" + field, required=True, type=Path)
        if name == "replay":
            cmd.add_argument("--newton", type=Path, nargs="*", default=[])
        if name == "observe":
            cmd.add_argument("--trial-id", required=True)
    args = parser.parse_args()
    if args.command == "encode":
        cache_context(args.snapshot, args.out)
    elif args.command == "replay":
        replay(args)
    elif args.command == "propose":
        print(propose(args.checkpoint, args.ax4lab, args.out)["parameters"])
    else:
        advance(args)


if __name__ == "__main__":
    main()
