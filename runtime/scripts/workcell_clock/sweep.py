"""Run the AX4LAB virtual series with a discrete clock and recorded timing samples.
The early-release policies are simulation only. No printer, robot or UTM adapters are opened.
"""

from __future__ import annotations

import asyncio
import csv
import json
import random
import selectors
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from unittest.mock import patch

from agents.base_agent import AgentContext
from app import virtual_series
from app.control.contracts import ControllerDeps
from experiments.benchmark import _run_botorch_strategy
from experiments.specimen_queue import bo_lookahead, outstanding_observations
from orchestrator.state import Mode, OrchestratorState
from scripts.workcell_clock.dispatch import forecast
from utils.test_mode_execution_profiles import TestModeExecutionProfileStore

ROOT = Path(__file__).parent
SPACE = {"cell_size_mm": [6.0, 9.0], "wall_thickness_mm": [0.6, 0.9]}
ROUTES = [{"printer": name, "station": "printer_" + name.lower()} for name in ("Left", "Right")]
N = 10
PRINT = 7200
UTM = 1800
SEED = 20261227

POLICIES = ("current", "early_lhs", "early_all", "agent_sync", "agentic")


def decision_table():
    if TRACE["source"] != INPUT["source"]:
        raise ValueError("Timing and ORC data must refer to the same history")
    table = {}
    for d in TRACE["decisions"]:
        key = d["testing"], d["printer_unavailable_s"]
        expected = forecast(INPUT, key[0], print_s=PRINT, test_s=UTM, unavailable_s=key[1])
        if (
            not all(d[k] == v for k, v in expected.items())
            or d["choice"] not in expected["choices"]
        ):
            raise ValueError("Refresh the native trace for these workcell timings")
        table[key] = d
    return table


def configure(directory):
    global ROOT, INPUT, TIMES, TRANSFERS, TRACE, DECISIONS
    ROOT = directory
    INPUT = json.loads((ROOT / "inputs.json").read_text())
    TIMES = [r["durations"] for r in INPUT["rows"]]
    TRANSFERS = {
        s: [e for e in INPUT["mtc"] if e["side"] == s] for s in ("Left", "Right", "Unload")
    }
    TRACE = json.loads((ROOT / "decisions.json").read_text())
    DECISIONS = decision_table()
    optimize.cache_clear()


class VirtualSelector(selectors.DefaultSelector):
    # asyncio's standard timer heap orders ties. This program owns no live sockets.
    now = 0.0

    def select(self, timeout=None):
        if timeout is None:
            raise RuntimeError("No scheduled event")
        if timeout > 0:
            self.now += timeout
        return super().select(0)


class ClockLoop(asyncio.SelectorEventLoop):
    def __init__(self):
        self.clock = VirtualSelector()
        super().__init__(self.clock)
        self._clock_resolution = 1.0e-6  # preserve sub-ms wakeups across several simulated years

    def time(self):
        return self.clock.now


def point(p):
    return {"cell_size_mm": p[0], "wall_thickness_mm": p[1]}


def response(p):
    # Replay exact stored initial values. Use a local numerical proxy at unseen
    # coordinates, solely to exercise the optimizer. No physical quality claim.
    vals = sorted(
        (((p[0] - r["cell"]) / 3.0) ** 2 + ((p[1] - r["wall"]) / 0.3) ** 2, r["sea"])
        for r in INPUT["rows"]
    )
    if vals[0][0] < 1e-18:
        return vals[0][1]
    return sum(v / d for d, v in vals[:3]) / sum(1 / d for d, v in vals[:3])


@lru_cache(maxsize=100)
def optimize(observed, pending, seed=7, *, pending_trend=False):
    payload = {
        "initial_design_size": 4,
        "sequential_only": True,
        "objective": {"direction": "maximize"},
        "prior_evaluations": [{"parameters": point(p), "score": response(p)} for p in observed],
        "pending_designs": [point(p) for p in pending],
        "pending_trend": pending_trend,
        "num_restarts": 12,
        "raw_samples": 256,
    }
    b = _run_botorch_strategy(
        payload=payload,
        parameter_space=SPACE,
        base_request={"run_id": "virtual-clock"},
        budget=N,
        seed=seed,
        acquisition="expected_improvement",
        kappa=2.0,
        evaluator=None,
    )
    assert b["ok"], b.get("failure")
    t = b["surrogate_trace"][0]
    p = t["selected"]["parameters"]
    assert t["next_experiment_step"] == len(observed) + len(pending) + 1
    if t["phase"] == "acquisition":
        assert t["model"]["training_count"] == len(observed)
        assert t["model"]["pending_count"] == len(pending)
        assert t["acquisition_class"] == "qLogExpectedImprovement"
    return (p["cell_size_mm"], p["wall_thickness_mm"]), t["acquisition_class"]


def draw(index):
    # Only measured variation. Keep both device service durations fixed.
    rng = random.Random(SEED + index)
    draws = []
    for n in range(1, N + 1):
        s = "Left" if n % 2 else "Right"
        eligible = [r for r in TIMES if (r["decision"] > 10) == (n <= 8)]
        r = dict(rng.choice(eligible))
        for k, source in [("load", s), ("unload", "Unload")]:
            choice = rng.choice(TRANSFERS[source])
            r[k] = choice["seconds"]
            r[k + "_source"] = choice["id"]
        draws.append(r)
    return draws


def now():
    return asyncio.get_running_loop().time()


class Simulation:
    def __init__(self, index, policy, draws, outage):
        self.index = index
        self.policy = policy
        self.draws = draws
        self.start = now()
        self.outage = outage
        self.not_before = {}
        self.decisions = []
        self.jobs = {}
        self.events = []
        self.proposals = []
        self.completed = []

    async def event(self, n, stage, duration, lane):
        t = now() - self.start
        assert duration > 0
        await asyncio.sleep(duration)
        self.events.append(
            {
                "n": n,
                "stage": stage,
                "lane": lane,
                "start_s": round(t, 4),
                "end_s": round(now() - self.start, 4),
            }
        )

    def ask(self, n):
        assert len(self.proposals) == n - 1
        done = len(self.completed)
        positions = [(p["cell"], p["wall"]) for p in self.proposals]
        p, method = optimize(tuple(positions[:done]), tuple(positions[done:]))
        assert p not in positions and (method == "LatinHypercube") == (n <= 4)
        self.proposals.append(
            {
                "n": n,
                "observed": done,
                "pending": n - 1 - done,
                "method": method,
                "cell": p[0],
                "wall": p[1],
                "time_s": round(now() - self.start, 4),
            }
        )

    async def fabricate(self, n):
        lane = "Left" if n % 2 else "Right"
        if (delay := self.not_before.get(n, 0) - now()) > 0:
            await asyncio.sleep(delay)
        await self.event(n, "prepare", self.draws[n - 1]["prepare"], lane)
        await self.event(n, "print", PRINT, lane)

    async def early_job(self, n):
        if n > 4:
            await self.event(n, "advance BO", self.draws[n - 1]["decision"], "Planning")
        self.ask(n)
        await self.event(n, "design", self.draws[n - 1]["design"], "Planning")
        await self.fabricate(n)


class Cell:
    _broadcast_event = None
    _append_planning_message = None
    _closed_loop_static_design_constraints = staticmethod(dict)

    def _active_safety_sources(self):
        return []

    def _clear_previous_specimen_tail_state(self, *args):
        pass

    def _store_planning_resume_context(self, **kw):
        pass

    async def emit_runtime_event(self, **kw):
        pass

    def __init__(self, sim, profile):
        self.sim = sim
        self._state = OrchestratorState(
            run_id="virtual-clock", experiment_id="timing", mode=Mode.TEST
        )
        self._state.run_metadata["bo_settings"] = {
            "strategy": "bo",
            "bo_backend": "botorch",
            "acquisition": "expected_improvement",
        }
        self.spec = {
            "test_mode_profile": profile,
            "printer_test_path": "virtual_bridge",
            "test_printer_transport": "virtual",
            "execution_policy": profile["execution_policy"],
            "parallel_printers": 2,
        }
        ctx = AgentContext(
            None, None, None, None, None, None, None, owner_current_state=lambda: self._state
        )
        self._deps = ControllerDeps(None, "orchestrator", ctx, ROOT, {}, {}, {})

    async def _run_planning_design_stage(self, *, cycle_index, **kw):
        n = cycle_index
        if n <= 2:
            self.sim.ask(n)
        if n not in self.sim.jobs:
            await self.sim.event(n, "design", self.sim.draws[n - 1]["design"], "Planning")
        p = self.sim.proposals[n - 1]
        params = point((p["cell"], p["wall"]))
        self._state.run_metadata["orchestrator_design_contract"] = {
            "phase": "initial_design" if n <= 4 else "acquisition",
            "initial_design": {
                "target": 4,
                "points": [{"status": "planned"} for i in range(n + 1, 5)],
            },
            "cycle_index": n,
            "requested_parameters": params,
            "parameter_space": SPACE,
        }
        return {**self.spec, "specimen_id": str(n), "geometry_type": "gyroid", **params}

    async def _run_planning_specimen_stage(self, spec, *, defer_wait):
        n = int(spec["specimen_id"])
        assert defer_wait and virtual_series.all_virtual(spec, self._state)
        assert spec["printer_profile_id"] == ROUTES[(n - 1) % 2]["printer"]
        if n in self.sim.jobs:
            await self.sim.jobs[n]
        else:
            await self.sim.fabricate(n)
        return {
            "specimen": {
                "printer_path": "virtual_bridge",
                "specimen_id": str(n),
                "selected_printer": {"profile_id": spec["printer_profile_id"]},
            }
        }

    async def _finish_planning_specimen(self, spec, packet, completion):
        assert spec["specimen_id"] == packet["specimen_id"]

    async def _run_planning_loop_tail(
        self, spec, *, cycle_index, total_cycles, pending_design=None
    ):
        n = cycle_index
        sim = self.sim
        d = sim.draws[n - 1]
        s = self._state
        assert s.loop_count == n - 1 == len(sim.completed) and int(spec["specimen_id"]) == n
        await sim.event(n, "observe", d["observe"], "Checks")
        await sim.event(n, "load", d["load"], "Robot")
        # The advisory call uses the forecast while placement is being checked.
        # Committing a release is a separate event, always after verification.
        blocked = sim.outage if n == 4 else 0
        advice = DECISIONS[n, blocked] if sim.policy.startswith("agent") and n + 2 <= N else None

        async def consult():
            await sim.event(n + 2, "schedule", advice["inference_s"], "ORC")

        request = asyncio.create_task(consult()) if advice and sim.policy == "agentic" else None
        await sim.event(n, "verify", d["verify"], "Checks")
        if blocked:
            sim.not_before[n + 2] = now() + blocked
            sim.events.append(
                {
                    "n": n + 2,
                    "stage": "unavailable",
                    "lane": "Right",
                    "start_s": round(now() - sim.start, 4),
                    "end_s": round(now() - sim.start + blocked, 4),
                }
            )
        early = n + 2 <= N and (sim.policy == "early_all" or (n <= 2 and sim.policy == "early_lhs"))
        if advice:
            if request is None:
                request = asyncio.create_task(consult())
            sim.decisions.append(advice)
            early = advice["choice"] == "release"

        async def release():
            if request is not None:
                await request
            await sim.early_job(n + 2)

        if early:
            sim.jobs[n + 2] = asyncio.create_task(release())
        await sim.event(n, "test", UTM, "UTM")
        if request is not None:
            await request
        await sim.event(n, "readback", d["readback"], "Checks")
        await sim.event(n, "unload", d["unload"], "Robot")
        await sim.event(n, "clear", d["clear"], "Checks")
        if pending_design:
            await pending_design
        await sim.event(n, "analysis", d["analysis"], "Planning")
        if not early:
            await sim.event(n, "decision", d["decision"], "Planning")
        # An early proposal is modelled as prepared only on the virtual clock.
        # The production dispatcher still consumes the normal queue handoff.
        await sim.event(n, "guardian", d["guardian"], "Planning")
        sim.completed.append(n)
        s.run_metadata.pop("next_design_request", None)
        if n + 2 <= N:
            slot = bo_lookahead(s)
            assert not outstanding_observations(s) and slot == {
                "ordinal": n + 2,
                "pending_specimen_ids": [str(n + 1)],
            }
            if not early:
                sim.ask(n + 2)
            p = sim.proposals[n + 1]
            s.run_metadata["next_design_request"] = {
                "status": "ready",
                "constraints": point((p["cell"], p["wall"])),
                "lookahead": slot,
            }
        if n == 9:
            assert outstanding_observations(s) == ["10"]
        return {
            "ok": True,
            "decision": "continue" if n < N else "stop",
            "planned_final_stop": n == N,
        }


def metrics(sim):
    e = sorted(sim.events, key=lambda x: x["start_s"])
    lanes = defaultdict(float)
    stages = defaultdict(float)
    by = {}
    for x in e:
        t = x["start_s"]
        end = x["end_s"]
        key = x["lane"]
        n = x["n"]
        assert t >= lanes[key] - 0.001, (x, lanes[key])
        lanes[key] = end
        assert end > t and (n, x["stage"]) not in by
        by[n, x["stage"]] = (t, end)
        stages[x["stage"]] += end - t
    shared_end = 0
    blocked = 0
    ready_wait = 0
    starved = 0
    for n in range(1, N + 1):
        prev = 0
        for k in (
            "design",
            "prepare",
            "print",
            "observe",
            "load",
            "verify",
            "test",
            "readback",
            "unload",
            "clear",
            "analysis",
            "guardian",
        ):
            begin, end = by[n, k]
            assert begin >= prev - 0.001
            prev = end
        assert (
            abs(by[n, "test"][1] - by[n, "test"][0] - UTM) < 0.001
            and abs(by[n, "print"][1] - by[n, "print"][0] - PRINT) < 0.001
        )
        assert by[n, "observe"][0] >= shared_end - 0.001
        if n > 1:
            starved += max(0, by[n, "print"][1] - shared_end)
        ready_wait += by[n, "observe"][0] - by[n, "print"][1]
        shared_end = by[n, "guardian"][1]
        if n > 2:
            assert by[n, "prepare"][0] >= by[n - 2, "load"][1] - 0.001
            blocked += by[n, "prepare"][0] - by[n - 2, "load"][1]
    for choice in sim.decisions:
        plan = sim.proposals[choice["next_specimen"] - 1]
        offered = choice["choices"][choice["choice"]]
        assert (plan["observed"], plan["pending"]) == (offered["measured"], offered["pending"])
        assert plan["time_s"] >= by[plan["n"], "schedule"][1] - 0.001
    assert sim.completed == list(range(1, N + 1)) and len(sim.proposals) == N
    assert all(t.done() and t.exception() is None for t in sim.jobs.values())
    return {
        "policy": sim.policy,
        "trial": sim.index,
        "total_s": shared_end,
        "utm_test_s": round(stages["test"], 4),
        "utm_idle_s": round(shared_end - stages["test"], 4),
        "waiting_for_print_s": round(starved, 4),
        "printer_gap_after_transfer_s": round(blocked, 4),
        "ready_queue_s": round(ready_wait, 4),
        "transfer_s": round(stages["load"], 4),
        "retrieval_s": round(stages["unload"], 4),
        "last_clear_s": by[10, "clear"][1],
        "printer_pct": round(100 * PRINT * 5 / shared_end, 3),
        "utm_pct": round(100 * UTM * 10 / shared_end, 3),
    }


async def run(index, policy, profile, outage=0):
    sim = Simulation(index, policy, draw(index), outage)
    cell = Cell(sim, profile)
    assert virtual_series.parallel_virtual(cell.spec, cell._state)
    first = await cell._run_planning_design_stage(cycle_index=1)
    result = await virtual_series.run(cell, first, cell.spec, N)
    assert (
        result["planned_final_stop"]
        and cell._state.run_metadata["specimen_pipeline"]["completed"] == 10
    )
    return metrics(sim), sim


def pct(a, p):
    a = sorted(a)
    i = (len(a) - 1) * p
    b = int(i)
    return round(a[b] + (a[min(b + 1, len(a) - 1)] - a[b]) * (i - b), 3)


def write_csv(p, rows):
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


async def main(directory, count):
    directory.mkdir(exist_ok=True, parents=True)
    start = time.perf_counter()
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(virtual_series, "_routes", return_value=ROUTES),
    ):
        profile = TestModeExecutionProfileStore(Path(tmp) / "test.json").resolve("virtual_bridge")
        rows = {k: [] for k in POLICIES}
        delayed = []
        for i in range(count):
            for policy in POLICIES:
                result, sim = await run(i, policy, profile)
                rows[policy].append(result)
                if i == 0:
                    print(result, flush=True)
            for policy in ("early_all", "agentic"):
                result, sim = await run(i, policy, profile, outage=2700)
                proposal = sim.proposals[5]
                delayed.append(
                    {
                        **result,
                        "unavailable_s": 2700,
                        "measured_for_6": proposal["observed"],
                        "pending_for_6": proposal["pending"],
                    }
                )
            if (i + 1) % 100 == 0:
                print(i + 1, round(time.perf_counter() - start, 2), flush=True)
        stats = {}
        for policy, rs in rows.items():
            stats[policy] = {
                k: [pct([r[k] for r in rs], p) for p in (0.05, 0.5, 0.95)] for k in list(rs[0])[2:]
            }
            diff = [a["total_s"] - b["total_s"] for a, b in zip(rows["current"], rs)]
            stats[policy]["saved_s"] = [pct(diff, p) for p in (0.05, 0.5, 0.95)]
        index = min(
            range(count),
            key=lambda i: sum(
                abs(rows[k][i]["total_s"] - stats[k]["total_s"][1]) for k in POLICIES
            ),
        )
        example = {}
        for policy in POLICIES:
            r, sim = await run(index, policy, profile)
            assert r == rows[policy][index]
            example[policy] = {
                "metrics": r,
                "events": sorted(sim.events, key=lambda x: x["start_s"]),
                "proposals": sim.proposals,
            }
            print(policy, stats[policy]["total_s"], stats[policy]["saved_s"])
        outage = {}
        for policy in ("early_all", "agentic"):
            rs = [r for r in delayed if r["policy"] == policy]
            outage[policy] = {
                "total_s": pct([r["total_s"] for r in rs], 0.5),
                "observed": rs[0]["measured_for_6"],
            }
        example["current"]["printers"] = INPUT.get("printers", {})
        example["agentic"]["dispatch"] = dict(
            **TRACE,
            outage=outage,
            agent_profile=INPUT.get("agent_profile"),
            prefetch_saved_s=pct(
                [a["total_s"] - b["total_s"] for a, b in zip(rows["agent_sync"], rows["agentic"])],
                0.5,
            ),
        )
        out = {
            "schema": "ax4lab.workcell_timing.v1",
            "recorded_at": datetime.now(UTC).isoformat(),
            "measurements": dict(Counter(row["side"] for row in INPUT["mtc"])),
            "source": INPUT["source"],
            "samples": count,
            "seed": SEED,
            "representative": index,
            "print_s": PRINT,
            "test_s": UTM,
            "elapsed_s": round(time.perf_counter() - start, 3),
            "optimizer_unique": optimize.cache_info().misses,
            "stats": stats,
            "example": example,
        }
        (directory / "summary.json").write_text(json.dumps(out, indent=2))
        write_csv(directory / "trials.csv", [r for v in rows.values() for r in v])
        write_csv(directory / "delayed.csv", delayed)
        write_csv(
            directory / "events.csv",
            [dict(policy=k, **e) for k in POLICIES for e in example[k]["events"]],
        )
        print("DONE", out["elapsed_s"], optimize.cache_info())


if __name__ == "__main__":
    configure(Path(sys.argv[1]))
    with asyncio.Runner(loop_factory=ClockLoop) as r:
        r.run(main(Path(sys.argv[2]), int(sys.argv[3])))
