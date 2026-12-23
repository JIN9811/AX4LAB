"""Policy retrieval under disjoint synthetic goals. No new mechanical observations."""

import argparse
from pathlib import Path

import torch
from torch.nn import functional as F

from .learning import update_actor, utility
from .loop import Engine, restore
from .study import D, save


def grade(logits, scores):
    choices = logits.argmax(1)
    oracle = scores.argmax(1)
    gaps = scores.max(1).values - scores.gather(1, choices[:, None]).squeeze(1)
    return {
        "match_fraction": float((choices == oracle).double().mean()),
        "mean_regret_kN2": float(gaps.mean()),
        "maximum_regret_kN2": float(gaps.max()),
    }


def compare(replay):
    states = [restore(replay / f"v{i}")[0] for i in range(4)]
    final = states[-1]
    # Validation goals are random piecewise-linear curves, distinct from the
    # 75 scaled curves used for actor training. Fixed independently of UTM.
    generator = torch.Generator().manual_seed(7013)
    anchors = torch.rand(128, 5, generator=generator)
    peak = anchors[:, 0:1] * 7 + 5
    knots = torch.cat(
        [
            torch.zeros(128, 1),
            peak,
            peak * (0.35 + 0.5 * anchors[:, 1:4]),
            peak * (0.7 + 0.8 * anchors[:, 4:]),
        ],
        dim=1,
    )
    d = torch.tensor(D, dtype=torch.float32)
    x = torch.tensor([0.0, 2.5, 8.0, 17.0, 25.0, 36.0])
    j = torch.searchsorted(x, d).clamp(1, len(x) - 1)
    goals = torch.lerp(knots[:, j - 1], knots[:, j], (d - x[j - 1]) / (x[j] - x[j - 1]))
    curves = final.world().detach()
    scores = utility(goals, curves)
    result = {
        "goal_count": len(goals),
        "basis": "policy vs enumerated surrogate only",
        "seed": 7013,
    }
    random = F.normalize(torch.randn(final.context.shape, generator=generator), dim=1)
    for name, features in (
        ("cosmos", None),
        ("numeric", torch.zeros_like(final.context)),
        ("random_id", random),
    ):
        if features is not None:
            actor = Engine(final.phi, features).actor
            for s in states:
                update_actor(actor, s.world().detach())
        else:
            actor = final.actor
        with torch.no_grad():
            result[name] = grade(actor(goals), scores)
    return result


if __name__ == "__main__":
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("--replay", type=Path, required=True)
    cmd.add_argument("--out", type=Path, required=True)
    args = cmd.parse_args()
    if args.out.exists():
        raise FileExistsError(args.out)
    result = compare(args.replay)
    print(result)
    save(args.out, result)
