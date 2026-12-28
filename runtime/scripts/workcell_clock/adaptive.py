"""Offline schedule stress test and BO quality comparison on recorded data."""

import json
import random
import sys
from dataclasses import replace
from pathlib import Path
from statistics import median

from experiments.pickup_schedule import Lane, plan
from scripts.workcell_clock import sweep


def quality(seed, pending_count, *, pending_trend=False):
    points, best = [], []
    for i in range(sweep.N):
        available = max(0, i - pending_count)
        p, _ = sweep.optimize(tuple(points[:available]), tuple(points[available:]), seed,
                              pending_trend=pending_trend)
        assert p not in points
        points.append(p)
        best.append(max(map(sweep.response, points)))
    return {
        "seed": seed,
        "pending": pending_count,
        "pending_trend": pending_trend,
        "best": best[-1],
        "mean_best": sum(best) / len(best),
        "initial": points[:4],
        "curve": best,
    }


def replay(seed, adaptive, scenario, width=2, events=None, *, pickup_window_s=120):
    """Replan after each transfer. Only the next pickup can change at that event."""
    rng = random.Random(2100 + seed)
    samples = sweep.draw(seed)
    loads = [round(median(x["seconds"] for x in sweep.TRANSFERS[s])) for s in ("Left", "Right")]
    duration = [7200 if scenario != "mixed" else rng.randrange(4800, 9601) for _ in range(width)]
    clock, next_n, wait, gap, optimized = 0, width + 1, 0, 0, 0
    lanes = [
        Lane(str(i), str(i), i + 1, t + 90, t, loads[i % 2], 98) for i, t in enumerate(duration)
    ]
    order = []
    delayed = None

    def event(n, stage, lane, start, end):
        if events is not None and end > start:
            events.append({"n": n, "stage": stage, "lane": lane, "start_s": start, "end_s": end})

    names = ["Left", "Right"] + [f"Printer {i + 1}" for i in range(2, width)]
    for i in range(10):
        # A single line stalls at a known receipt. The delivered part stays on that printer.
        if scenario == "delay" and i == 3:
            delayed = lanes[-1].ordinal
            lanes[-1] = replace(lanes[-1], ready=lanes[-1].ready + 3600)
        clock = max(clock, min(l.ready for l in lanes))
        if adaptive:
            inputs = [
                replace(l, ready=max(0, l.ready - clock), wait=max(0, clock - l.ready))
                for l in lanes
            ]
            schedule, solver = plan(inputs, next_n, 10, busy=0, test=1800, after=335,
                                    unload=78, pickup_window_s=pickup_window_s)
            clock += schedule[0]["pickup_s"]
            chosen = next(l for l in lanes if l.ordinal == schedule[0]["ordinal"])
            optimized += solver == "CP-SAT"
        else:
            chosen = min(lanes, key=lambda l: l.ready)
        assert chosen.ready <= clock
        wait += clock - chosen.ready
        order.append(chosen.ordinal)
        lanes.remove(chosen)
        sample = samples[chosen.ordinal - 1]
        name = names[int(chosen.station)]
        # A stall extends the running job. Keep its recorded start on the Gantt.
        started = chosen.ready - chosen.print_s - (3600 if chosen.ordinal == delayed else 0)
        event(chosen.ordinal, "print", name, started, chosen.ready)
        event(chosen.ordinal, "waiting", name, chosen.ready, clock)
        start = clock
        event(chosen.ordinal, "observe", "Checks", clock, clock + round(sample["observe"]))
        clock += round(sample["observe"] + sample["verify"]) + chosen.load_s
        event(
            chosen.ordinal,
            "load",
            "Robot",
            start + round(sample["observe"]),
            clock - round(sample["verify"]),
        )
        event(chosen.ordinal, "verify", "Checks", clock - round(sample["verify"]), clock)
        if next_n <= 10:
            # ORC advice and drafting overlap only the measured transfer window.
            design = sample["design"]
            if adaptive:
                lead = chosen.load_s + sample["verify"] - sweep.DECISIONS[i + 1, 0]["inference_s"]
                design = max(0, design - max(0, lead))
            prep = round(design + sample["prepare"])
            lead = sweep.DECISIONS[i + 1, 0]["inference_s"]
            event(
                next_n,
                "schedule",
                "ORC",
                start + round(sample["observe"]),
                start + round(sample["observe"]) + lead,
            )
            design_at = start + round(sample["observe"]) + lead if adaptive else clock
            event(next_n, "design", "Design", design_at, design_at + sample["design"])
            event(next_n, "prepare", name, clock + round(design), clock + prep)
            gap += prep
            lanes.append(replace(chosen, ordinal=next_n, ready=clock + prep + chosen.print_s))
            next_n += 1
        event(chosen.ordinal, "test", "UTM", clock, clock + 1800)
        end_test = clock + 1800
        unload = end_test + round(sample["readback"])
        event(chosen.ordinal, "readback", "Checks", end_test, unload)
        event(chosen.ordinal, "unload", "Robot", unload, unload + round(sample["unload"]))
        clock += 1800 + round(
            sum(
                sample[s]
                for s in ("readback", "unload", "clear", "analysis", "decision", "guardian")
            )
        )
        event(chosen.ordinal, "analysis", "Planning", unload + round(sample["unload"]), clock)
    assert sorted(order) == list(range(1, 11))
    return {
        "total_s": clock,
        "pickup_wait_s": wait,
        "refill_gap_s": gap,
        "cp_sat": optimized,
        "order": order,
    }


def main():
    sweep.configure(Path(sys.argv[1]))
    dest = Path(sys.argv[2])
    dest.mkdir(exist_ok=True, parents=True)
    count = int(sys.argv[3])
    summary = {"schema": "ax4lab.adaptive_study.v1", "source": sweep.INPUT["source"]}
    for scenario in ("equal", "delay", "mixed"):
        rows = [(replay(i, False, scenario), replay(i, True, scenario)) for i in range(count)]
        diff = [a["total_s"] - b["total_s"] for a, b in rows]
        summary[scenario] = {
            "trials": count,
            "wins": sum(x > 0 for x in diff),
            "ties": diff.count(0),
            "losses": sum(x < 0 for x in diff),
            "mean_saved_s": sum(diff) / count,
            "median_saved_s": median(diff),
            "max_loss_s": max(0, -min(diff)),
            "max_saved_s": max(diff),
            "medians": {
                k: [median(pair[j][k] for pair in rows) for j in (0, 1)]
                for k in ("total_s", "pickup_wait_s", "refill_gap_s")
            },
        }
        representative = min(
            range(count),
            key=lambda i: abs(rows[i][1]["total_s"] - summary[scenario]["medians"]["total_s"][1]),
        )
        example = []
        for policy in (False, True):
            events = []
            result = replay(representative, policy, scenario, events=events)
            example.append(
                {"events": sorted(events, key=lambda e: e["start_s"]), "total_s": result["total_s"]}
            )
        summary[scenario].update(representative=representative, example=example)
        (dest / (scenario + ".json")).write_text(json.dumps(rows))
        print(scenario, summary[scenario]["medians"], flush=True)
    outcomes = []
    for seed in range(7, 7 + int(sys.argv[4])):
        baseline, early = [quality(seed, n) for n in (1, 2)]
        trend = quality(seed, 2, pending_trend=True)
        assert baseline["initial"] == early["initial"] == trend["initial"]
        outcomes.append([baseline, early, trend])
        (dest / "quality.json").write_text(json.dumps(outcomes))
    summary["proxy"] = {
        "seeds": len(outcomes),
        "policies": ["one_pending", "two_pending", "two_pending_trend"],
        "medians": {
            k: [median(pair[j][k] for pair in outcomes) for j in (0, 1, 2)]
            for k in ("best", "mean_best")
        },
    }
    (dest / "summary.json").write_text(json.dumps(summary, indent=2))
    print(summary["proxy"])


if __name__ == "__main__":
    main()
