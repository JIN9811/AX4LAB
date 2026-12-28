"""Measure the installed queue, including its real release and BO handoff order.

The five stand-alone studies in sweep.py compare release rules. This companion
runs rolling and coordinated through the same runtime code. It replays outcome
and timing data at the inference/device boundaries only. No network access.
"""

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import yaml

from app import virtual_series
from experiments.specimen_queue import bo_lookahead
from orchestrator import workcell_scheduler
from orchestrator.state import Stage
from scripts.workcell_clock import sweep
from utils.test_mode_execution_profiles import TestModeExecutionProfileStore


async def advise(peer, facts):
    n = facts["testing"]
    sim = peer.sim
    decision = sweep.DECISIONS[n, 0]
    assert facts["next_specimen"] == decision["next_specimen"]
    assert facts["phase"] == decision["phase"] and facts["choices"]["release"]["measured"] == n - 1
    await sim.event(n + 2, "schedule", decision["inference_s"], "ORC")
    return {**facts, "choice": decision["choice"]}


class Cell(sweep.Cell):
    async def _run_planning_design_stage(self, *, cycle_index, **kwargs):
        if cycle_index == 3 and not self.sim.completed:
            self.sim.ask(3)  # unissued independent LHS, ready before the first result
        return await super()._run_planning_design_stage(cycle_index=cycle_index, **kwargs)

    async def _run_planning_loop_tail(
        self, spec, *, cycle_index, total_cycles, pending_design=None, printer_release=None
    ):
        s, sim, n = self._state, self.sim, cycle_index
        assert int(spec["specimen_id"]) == s.loop_count + 1 == n
        d = sim.draws[n - 1]
        await sim.event(n, "observe", d["observe"], "Checks")
        if printer_release:
            printer_release.before(Stage.MANIPULATION)
        await sim.event(n, "load", d["load"], "Robot")
        await sim.event(n, "verify", d["verify"], "Checks")
        if printer_release:
            printer_release.before(Stage.EQUIPMENT)
        await sim.event(n, "test", sweep.UTM, "UTM")
        await sim.event(n, "readback", d["readback"], "Checks")
        await sim.event(n, "unload", d["unload"], "Robot")
        await sim.event(n, "clear", d["clear"], "Checks")
        if pending_design:
            await pending_design
        await sim.event(n, "analysis", d["analysis"], "Planning")
        if printer_release:
            await printer_release.settle()
        # Charge the same decision service time to both schedulers, even
        # when BO does not need to generate another sample.
        await sim.event(n, "decision", d["decision"], "Planning")
        sim.completed.append(n)
        s.run_metadata.pop("next_design_request", None)
        if slot := bo_lookahead(s):
            sim.ask(slot["ordinal"])
            p = sim.proposals[-1]
            assert p["pending"] == len(slot["pending_specimen_ids"])
            s.run_metadata["next_design_request"] = {
                "status": "ready",
                "constraints": sweep.point((p["cell"], p["wall"])),
                "lookahead": slot,
            }
        await sim.event(n, "guardian", d["guardian"], "Planning")
        return {
            "ok": True,
            "decision": "continue" if n < total_cycles else "stop",
            "planned_final_stop": n == total_cycles,
        }


async def compare(directory, count, profile, comparison=None):
    settings = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "configs/system.yaml").read_text()
    )["system"]["workcell_scheduling"]
    stats = {}
    rows = []
    example_index = comparison["representative"] if comparison else 0
    for policy in ("rolling", "coordinated"):
        for i in range(count):
            sim = sweep.Simulation(i, policy, sweep.draw(i), 0)
            cell = Cell(sim, profile)
            # Keep the published two-policy benchmark reproducible. The adaptive
            # replay in adaptive.py separately models out-of-order receipt events.
            cell._deps.system_config["workcell_scheduling"] = {**settings, "policy": policy, "adaptive": False}
            first = await cell._run_planning_design_stage(cycle_index=1)
            result = await virtual_series.run(cell, first, cell.spec, sweep.N)
            assert result["planned_final_stop"]
            queue = cell._state.run_metadata["specimen_pipeline"]
            assert queue["completed"] == sweep.N
            decisions = cell._state.run_metadata.get("workcell_schedule", {}).get("decisions", [])
            if policy == "coordinated":
                assert len(decisions) == 8
                for choice in decisions:
                    p = sim.proposals[choice["next_specimen"] - 1]
                    assert p["observed"] == choice["choices"][choice["choice"]]["measured"]
            rows.append(sweep.metrics(sim))
            if i == example_index:
                if comparison and policy == "coordinated":
                    comparison["example"][policy] = {
                        "metrics": rows[-1],
                        "events": sorted(sim.events, key=lambda x: x["start_s"]),
                        "proposals": sim.proposals,
                    }
                sweep.write_csv(
                    directory / (policy + "-events.csv"),
                    sorted(sim.events, key=lambda x: x["start_s"]),
                )
                sweep.write_csv(directory / (policy + "-proposals.csv"), sim.proposals)
        stats[policy] = {
            key: [sweep.pct([row[key] for row in rows[-count:]], p) for p in (0.05, 0.5, 0.95)]
            for key in list(rows[0])[2:]
        }
    saved = [a["total_s"] - b["total_s"] for a, b in zip(rows[:count], rows[count:])]
    stats.update(
        samples=count,
        source=sweep.INPUT["source"],
        wins=sum(x > 0 for x in saved),
        saved_s=[sweep.pct(saved, p) for p in (0.05, 0.5, 0.95)],
    )
    sweep.write_csv(directory / "paired.csv", rows)
    (directory / "paired.json").write_text(json.dumps(stats, indent=2))
    if comparison:
        if any(comparison["stats"]["current"][k] != v for k, v in stats["rolling"].items()):
            raise ValueError("The reference schedule changed. Re-run the sweep with these inputs.")
        comparison["stats"]["coordinated"] = {**stats["coordinated"], "saved_s": stats["saved_s"]}
        (directory / "summary.json").write_text(json.dumps(comparison, indent=2))
    print(
        stats["rolling"]["total_s"],
        stats["coordinated"]["total_s"],
        stats["saved_s"],
        stats["wins"],
    )


def main():
    inputs, directory = map(Path, sys.argv[1:3])
    directory.mkdir(exist_ok=True, parents=True)
    sweep.configure(inputs)
    count = int(sys.argv[3])
    comparison = json.loads(Path(sys.argv[4]).read_bytes()) if len(sys.argv) > 4 else None
    if comparison and (
        comparison["source"] != sweep.INPUT["source"] or comparison["samples"] != count
    ):
        raise ValueError("Use the same source history and trial count for the paired comparison")
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(virtual_series, "_routes", return_value=sweep.ROUTES),
        patch.object(workcell_scheduler, "choose", advise),
        asyncio.Runner(loop_factory=sweep.ClockLoop) as runner,
    ):
        profile = TestModeExecutionProfileStore(Path(tmp) / "test.json").resolve("virtual_bridge")
        runner.run(compare(directory, count, profile, comparison))


if __name__ == "__main__":
    main()
