"""Dispatch the real virtual queue and BoTorch with controlled release events."""

import asyncio

import pytest

from agents.bo.agent import BOAgent
from app import virtual_series
from experiments.equipment_scheduler import EquipmentScheduler
from orchestrator import workcell_scheduler as coordinator
from orchestrator.state import Mode, Stage
from tests.unit.test_bo_agent import _add_completed_lhs_observations, _CtxStub
from tests.unit.test_parallel_virtual_series import Cell
from tests.unit.test_specimen_queue import initial, owner

SETTINGS = {
    "policy": "coordinated",
    "forecast": {
        "print_s": 7200,
        "test_s": 1800,
        "design_s": 50,
        "prepare_s": 48,
        "bo_s": 53,
        "after_test_s": 335,
    },
}
ROUTES = [{"printer": p, "station": p} for p in ("left", "right")]


def test_transfer_releases_one_printer_but_keeps_utm():
    scheduler = EquipmentScheduler(ROUTES, SETTINGS)
    rows = [{"route": r, "status": "ready", "n": i} for i, r in enumerate(ROUTES, 1)]
    scheduler.begin(rows[0])
    with pytest.raises(RuntimeError):
        scheduler.assign(rows)
    scheduler.placed(1)
    assert scheduler.assign(rows) == ROUTES[0]
    with pytest.raises(RuntimeError):
        scheduler.begin(rows[1])
    scheduler.finish()
    scheduler.begin(rows[1])


@pytest.mark.asyncio
async def test_advance_reservations_keep_pending_separate_from_training(tmp_path, monkeypatch):
    ctx = _CtxStub()
    ctx.artifact_run_root = tmp_path
    designs = []
    transfers = []
    accepted = []

    async def advise(worker, facts):
        assert worker is not cell
        return {**facts, "choice": "release"}

    class Example(Cell):
        async def _run_planning_design_stage(self, *, cycle_index, **kw):
            c = owner(tmp_path)
            c._state = self._state
            spec = c._publish_orchestrator_design_contract(
                initial(), cycle_index=cycle_index, total_cycles=10
            )
            meta = c._state.run_metadata
            params = meta["orchestrator_design_contract"]["requested_parameters"]
            if cycle_index > 2:
                assert transfers[-1] == cycle_index - 2
                assert len(accepted) == cycle_index - 3
            if cycle_index >= 4:
                request = meta["next_design_request"]
                assert request["lookahead"] == {
                    "ordinal": cycle_index,
                    "pending_specimen_ids": [str(cycle_index - 2), str(cycle_index - 1)],
                }
            designs.append((params["cell_size_mm"], params["wall_thickness_mm"]))
            return {
                **self.spec,
                **spec,
                **params,
                "gyroid_parameterization": "wall_cell_v1",
                "specimen_id": str(cycle_index),
            }

        async def _run_planning_specimen_stage(self, spec, *, defer_wait):
            assert defer_wait
            return {
                "specimen": {
                    "printer_path": "virtual_bridge",
                    "specimen_id": spec["specimen_id"],
                    "selected_printer": {"profile_id": spec["printer_profile_id"]},
                }
            }

        async def _run_planning_loop_tail(
            self, spec, *, cycle_index, total_cycles, printer_release=None
        ):
            n = cycle_index
            s = self._state
            if n <= 8:
                assert printer_release
                printer_release.before(Stage.MANIPULATION)
                await asyncio.sleep(0)
                assert len(designs) == n + 1
                transfers.append(n)
                printer_release.before(Stage.EQUIPMENT)
                printer_release.before(Stage.EQUIPMENT)
                await printer_release.settle()
                assert len(designs) == n + 2
            s.stage = Stage.BO
            _add_completed_lhs_observations(s, count=1)
            obs = s.experiment_evaluations[-1]
            obs.update(
                evaluation_id=f"measurement-{n}",
                candidate_id=str(n),
                objective_score=1 + spec["wall_thickness_mm"] / spec["cell_size_mm"],
            )
            obs["objective"]["constraints"] = {
                k: spec[k] for k in BOAgent.DEFAULT_PARAMETER_SPACE if k in spec
            }
            result = await BOAgent()._run_task(s, ctx, settings=s.run_metadata["bo_settings"])
            assert result.success, result.summary
            bo = result.data["bo_result"]
            if 2 <= n <= 7:
                trace = bo["benchmark"]["strategies"]["bo"]["surrogate_trace"][0]
                assert trace["model"]["training_count"] == n
                assert trace["model"]["pending_count"] == 2
                assert trace["next_experiment_step"] == n + 3
            elif 8 <= n < 10:
                assert bo["optimization_phase"] == "awaiting_observations"
            elif n == 10:
                assert bo["optimization_phase"] == "final_report"
            accepted.append(n)
            self.accepted.append(n)
            return {
                "ok": True,
                "decision": "continue" if n < 10 else "stop",
                "planned_final_stop": n == 10,
            }

    cell = Example(tmp_path)
    cell._deps.system_config["virtual_scheduling"] = SETTINGS
    cell._state.mode = Mode.TEST
    cell._state.run_metadata.update(
        planning_cycle_contract={
            "schema": "planning_cycle_contract.v1",
            "total_cycles": 10,
            "mode": "test",
        },
        bo_settings={
            "strategy": "bo",
            "bo_backend": "botorch",
            "acquisition": "expected_improvement",
            "initial_design_size": 4,
            "random_seed": 7,
            "num_restarts": 2,
            "raw_samples": 16,
        },
    )
    monkeypatch.setattr(virtual_series, "_routes", lambda _: ROUTES)
    monkeypatch.setattr(coordinator, "choose", advise)
    first = await cell._run_planning_design_stage(cycle_index=1)
    result = await virtual_series.run(cell, first, {}, 10)
    assert result["planned_final_stop"] and len(set(designs)) == 10
    assert accepted == list(range(1, 11))
    report = cell._state.run_metadata["workcell_schedule"]
    assert [d["phase"] for d in report["decisions"]] == ["LHS"] * 2 + ["BO"] * 6
    assert report["equipment"]["printers"] == {}


@pytest.mark.parametrize("outcome", ["wait", "late", "failed", "cancelled"])
@pytest.mark.asyncio
async def test_optional_advice_never_blocks_or_double_fills(outcome, monkeypatch, tmp_path):
    cell = Cell(tmp_path)
    s = cell._state
    q = s.run_metadata["specimen_pipeline"] = {"items": [{}, {}], "completed": 0}
    c = coordinator.WorkcellCoordinator(s, ROUTES, SETTINGS)

    async def offer(worker, facts):
        if outcome == "late":
            await asyncio.Event().wait()
        if outcome == "failed":
            raise ValueError("Unavailable")
        if outcome == "cancelled":
            raise asyncio.CancelledError()
        return {**facts, "choice": "await_result"}

    async def fill():
        pytest.fail("No draft when ORC waits or is unavailable")

    monkeypatch.setattr(coordinator, "choose", offer)
    row = {"n": 1, "route": ROUTES[0]}
    c.equipment.begin(row)
    r = c.offer(cell, row, 3, "LHS", fill)
    r.before(Stage.MANIPULATION)
    await asyncio.sleep(0)
    assert c.equipment.released is None
    r.before(Stage.EQUIPMENT)
    await r.settle()
    r.before(Stage.MANIPULATION)
    r.before(Stage.EQUIPMENT)
    await r.settle()
    assert q["completed"] == 0
    assert c.equipment.released == 1
    (decision,) = c.report["decisions"]
    assert decision["choice"] == "await_result"
    assert ("fallback" in decision) == (outcome != "wait")
    assert not c.agents.active


@pytest.mark.asyncio
async def test_inference_priority_is_scoped_and_work_is_drained():
    from backends.llm_lease import GUARDIAN_PRIORITY, WORKFLOW_PRIORITY, LLMLeaseCoordinator
    from orchestrator.agent_scheduler import AgentScheduler

    pool = LLMLeaseCoordinator(max_concurrency=1)
    schedule = AgentScheduler({"agents": []})
    order = []

    async def call(name, priority=WORKFLOW_PRIORITY):
        async with pool.acquire(priority, name):
            order.append(name)

    async with pool.acquire(10, "hold"):
        jobs = [
            schedule.start("design", 3, lambda: call("next"), background=True),
            schedule.start("shared_tail", 1, lambda: call("current")),
            schedule.start("guardian", 1, lambda: call("guardian", GUARDIAN_PRIORITY)),
        ]
        await asyncio.sleep(0)
    for job in jobs:
        await schedule.join(job)
    assert order == ["guardian", "current", "next"]
    assert all(
        s["calls"] == 1 and s["lease_held_s"] >= 0 and s["lease_wait_s"] >= 0
        for s in schedule.report["agents"]
    )
    orphan = schedule.start("design", 4, asyncio.Event().wait, background=True)
    await asyncio.sleep(0)
    await schedule.close()
    assert (
        orphan.cancelled()
        and not schedule.active
        and schedule.report["agents"][-1]["status"] == "cancelled"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("stale", [False, True])
async def test_compact_decision_reuses_forecast_and_never_retries_a_stale_owner(
    monkeypatch, tmp_path, stale
):
    from types import SimpleNamespace

    cell = Cell(tmp_path)
    calls = []

    class Proposal:
        native = True

        def __init__(self, *args, **kwargs):
            pass

        def verify(self):
            pass

        async def complete(self, prompt, offered, **kw):
            calls.append(offered)
            assert "refs" not in kw
            assert offered == {
                "propose_workcell_schedule": {"candidate_id": ["release", "await_result"]}
            }
            if stale:
                raise coordinator.OwnerInputsChanged("stopped")
            if len(calls) == 1:
                raise ValueError("Malformed tool response")
            return SimpleNamespace(text='{"arguments":{"candidate_id":"release"}}')

    monkeypatch.setattr(coordinator, "OwnerDecision", Proposal)
    scheduler = EquipmentScheduler(ROUTES, SETTINGS)
    facts = {"choices": scheduler.forecast.choices(measured=2, pending=2, adaptive=False)}
    if stale:
        with pytest.raises(coordinator.OwnerInputsChanged):
            await coordinator.choose(cell, facts)
        assert len(calls) == 1
        return
    result = await coordinator.choose(cell, facts)
    assert result["choice"] == "release" and result["attempts"] == len(calls) == 2
    assert result["evidence_refs"] == ["forecast"] and "7298s" in result["reason"]
