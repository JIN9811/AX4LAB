"""Compare discrete SEA proposals on fixed synthetic observations and a paid acquisition ledger."""
import argparse
from collections import Counter
from hashlib import sha256
from importlib.metadata import version
import json
from math import exp, pi, sin
from pathlib import Path
from random import Random
from statistics import correlation, mean, stdev

from learning.discrete_source_kg import choose, observation_cost

WIDTHS = tuple(1.5 + .25 * i for i in range(15))
SEEDS = tuple(range(8))
CASES = ("informative", "misleading_interior", "inverted")
CAPS = (10, 12, 15, 20, 25, 30)
BUDGET = CAPS[-1]
COSTS = {"fem": 1, "fabrication": 3, "utm": 2}
NOISE = {"fem": .012, "utm": .005}
SCALE = .1


def fixture(seed, case):
    """Pre-sample a shared target and one reading per width/source, independent of query order."""
    if case not in CASES:
        raise ValueError("Unknown FEM scenario")
    rng = Random(seed)
    left = rng.uniform(.19, .43)
    center = left if rng.random() < .5 else 1 - left
    decoy = 1 - center
    spread = rng.uniform(.09, .17)
    amplitude = rng.uniform(.08, .11)
    table = {"utm": [], "fem": []}
    for i in range(len(WIDTHS)):
        x = i / (len(WIDTHS) - 1)
        trend = .078 + .038 * x
        envelope = sin(pi * x) ** 2
        favorite = exp(-.5 * ((x - center) / spread) ** 2)
        distractor = exp(-.5 * ((x - decoy) / spread) ** 2)
        target = trend + envelope * (amplitude * favorite + .025 * distractor)
        if case == "informative":
            fem = .018 + target
        elif case == "misleading_interior":
            # The proxy agrees at both seed widths but puts the stronger interior peak on the other side.
            fem = .018 + trend + envelope * (.025 * favorite + amplitude * distractor)
        else:
            fem = .29 - target
        table["utm"].append(target + rng.gauss(0., NOISE["utm"]))
        table["fem"].append(fem + rng.gauss(0., NOISE["fem"]))
    return table


def play(table, policy):
    if policy not in {"sea_mf", "utm_only"}:
        raise ValueError("Unknown policy")
    ledger, paid = [], []
    seen = set()
    spend = 0

    def buy(i, source, phase, price):
        nonlocal spend
        if ((i, source) in seen or not 0 <= i < len(WIDTHS)
                or price != observation_cost(COSTS, source, decimal_prices=True) or spend + price > BUDGET
                or (policy == "utm_only" and source != "utm")):
            raise ValueError("Ineligible proposal or incorrect debit")
        value = table[source][i]
        spend += price
        seen.add((i, source))
        paid.append((i, source, value))
        ledger.append({"phase": phase, "index": i, "width_mm": WIDTHS[i], "source": source,
                       "value_j_per_g": value, "cost": price, "spend": spend})

    for source in (("utm", "fem") if policy == "sea_mf" else ("utm",)):
        for i in (0, len(WIDTHS) - 1):
            buy(i, source, "initial", observation_cost(COSTS, source, decimal_prices=True))

    while spend < BUDGET:
        try:
            # With UTM-only data the production overlap guard uses the target GP and scores only UTM actions.
            proposal = choose(WIDTHS, paid, COSTS, BUDGET - spend, noise_sd=NOISE, scale=SCALE, unit="j_per_g")
        except ValueError as exc:
            if policy != "sea_mf" or str(exc) != "Two paired anchors need concordant source rankings for SEA transfer":
                raise
            return {"events": ledger, "stop": "held_discordant_seeds"}
        choice = proposal["next"]
        if choice is None:
            return {"events": ledger, "stop": proposal["stop"]}
        buy(choice["index"], choice["source"], "proposed", choice["cost"])
    return {"events": ledger, "stop": "budget"}


def at_spend(trace, cap):
    bought = [r for r in trace["events"] if r["spend"] <= cap]
    target = [r["value_j_per_g"] for r in bought if r["source"] == "utm"]
    return {"spend": bought[-1]["spend"] if bought else 0, "best_utm": max(target, default=None),
            "utm_count": len(target)}


def last_common(mf, utm):
    common = {r["spend"] for r in mf["events"]} & {r["spend"] for r in utm["events"]}
    spend = max(common)
    a, b = at_spend(mf, spend), at_spend(utm, spend)
    return {"spend": spend, "mf": a, "utm_only": b, "delta": a["best_utm"] - b["best_utm"]}


def paired_summary(deltas):
    return {"mean": mean(deltas), "sample_sd": stdev(deltas), "min": min(deltas), "max": max(deltas),
            "wins": sum(d > 0 for d in deltas), "ties": deltas.count(0), "losses": sum(d < 0 for d in deltas)}


def summarize(trials, case):
    pairs = [(r["mf"][case], r["utm_only"]) for r in trials]
    curve = []
    for cap in CAPS:
        a = [at_spend(mf, cap) for mf, _ in pairs]
        b = [at_spend(utm, cap) for _, utm in pairs]
        delta = [x["best_utm"] - y["best_utm"] for x,y in zip(a,b,strict=True)]
        curve.append({"cost_cap": cap, "mf_mean_best_utm": mean(x["best_utm"] for x in a),
                      "baseline_mean_best_utm": mean(y["best_utm"] for y in b),
                      "mf_mean_spend": mean(x["spend"] for x in a), "baseline_mean_spend": mean(y["spend"] for y in b),
                      "mf_mean_utm_count": mean(x["utm_count"] for x in a),
                      "baseline_mean_utm_count": mean(y["utm_count"] for y in b),
                      "paired_delta": paired_summary(delta)})
    matched = [last_common(mf, utm) for mf, utm in pairs]
    return {"by_cap": curve, "at_last_equal_actual_spend": matched,
            "matched_spend_counts": dict(Counter(row["spend"] for row in matched)),
            "matched_delta": paired_summary([row["delta"] for row in matched]),
            "mf_stops": dict(Counter(mf["stop"] for mf, _ in pairs))}


def run():
    from tools.repository_layout.sandbox import require_boundary
    import torch
    require_boundary()
    if torch.get_num_threads() != 1 or torch.get_default_device().type != "cpu":
        raise RuntimeError("This benchmark requires single-threaded CPU execution")
    trials = []
    for seed in SEEDS:
        tables = {case: fixture(seed, case) for case in CASES}
        target = tables["informative"]["utm"]
        if any(table["utm"] != target for table in tables.values()):
            raise ValueError("Paired comparisons must share identical target readings")
        baseline = play(tables["informative"], "utm_only")
        trials.append({"seed": seed, "utm_only": baseline,
                       "mf": {case: play(table, "sea_mf") for case, table in tables.items()},
                       "fixture_sha256": {case: sha256(json.dumps(table, sort_keys=True).encode()).hexdigest()
                                          for case, table in tables.items()},
                       "full_grid_observed_correlation": {case: correlation(target, table["fem"])
                                                         for case, table in tables.items()}})
    return {"protocol": {"synthetic": True, "unit": "J/g", "widths_mm": WIDTHS, "seeds": SEEDS,
                         "initial_indexes": [0, len(WIDTHS)-1], "budget": BUDGET, "costs": COSTS,
                         "source_noise_sd_j_per_g": NOISE, "prior_scale_j_per_g": SCALE},
            "packages": {p: version(p) for p in ("botorch","gpytorch","torch","numpy")}, "trials": trials,
            "summary": {case: summarize(trials, case) for case in CASES}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(), indent=2, allow_nan=False) + "\n")
