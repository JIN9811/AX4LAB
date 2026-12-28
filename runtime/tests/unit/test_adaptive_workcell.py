"""Exercise real queue boundaries with deterministic substitutes for the devices."""

import asyncio
from datetime import UTC, datetime

import pytest

from app import virtual_series
from experiments.pickup_schedule import Lane, plan
from experiments.specimen_queue import PrinterMonitorInterrupted
from experiments.workcell_estimates import print_eta, update_history
from orchestrator import workcell_scheduler as scheduler
from orchestrator.state import Mode, Stage
from tests.unit.test_parallel_virtual_series import Cell
from tests.unit.test_specimen_queue import OutOfOrder
from tests.unit.test_workcell_coordination import ROUTES, SETTINGS

ADAPTIVE = dict(SETTINGS, adaptive=True)


@pytest.mark.parametrize("count", [1, 2, 4])
def test_no_overlap_or_lost_reservations(count):
    lanes = [Lane(str(i), str(i), i + 1, 100 + i * 41, 7200, 120, 100) for i in range(count)]
    rows, solver = plan(lanes, count + 1, 15, busy=0, test=1800, after=335, unload=78)
    assert sorted(r["ordinal"] for r in rows) == list(range(1, 16))
    if count == 2:
        assert solver == "CP-SAT"
    ends = {}
    now = 0
    for r in rows:
        assert r["pickup_s"] >= max(now, r["ready_s"])
        if r["printer"] in ends:
            assert r["ready_s"] >= ends[r["printer"]] + 7200
        assert r["placed_s"] < r["tested_s"] < r["cleared_s"] <= r["end_s"]
        ends[r["printer"]] = r["placed_s"]
        now = r["end_s"]


def test_choose_completion_time_not_input_order():
    a = Lane("a", "a", 1, 0, 4800, 100, 60)
    b = Lane("b", "b", 2, 0, 9000, 100, 60)
    rows, _ = plan([a, b], 3, 4, busy=0, test=1800, after=300, unload=70)
    assert rows[0]["printer"] == "b"  # free the slow lane while the fast part waits
    assert (
        rows[-1]["end_s"]
        < plan([a, b], 3, 4, busy=0, test=1800, after=300, unload=70, horizon=0)[0][-1]["end_s"]
    )


def test_job_eta_and_restart(tmp_path):
    t = 100000
    row = {
        "fabrication_started": datetime.fromtimestamp(t, UTC).isoformat(),
        "print_job_id": "a",
    }
    sample = {"id": "a", "time": t + 300, "minutes": 30, "percent": 10}
    assert print_eta(row, t + 305, 7200, 3600, sample) == (1795, "printer", -1500)
    assert print_eta(row, t + 305, 7200, 3600, dict(sample, id="b")) == (3295, "slicer", 0)
    assert print_eta(row, t + 305, 7200, None, dict(sample, minutes=None)) == (
        2695,
        "progress",
        -4200,
    )
    for v in [6000, 300]:
        update_history(tmp_path, "run", [(1, "p", {"print_s": v})], ["p"])
    assert update_history(tmp_path, "new", [], ["p", "b"]) == {"p": {"print_s": 6000}, "b": {}}


async def test_only_design_can_overlap(monkeypatch, tmp_path):
    cell = Cell(tmp_path)
    s = cell._state
    s.mode = Mode.TEST
    s.run_metadata["specimen_pipeline"] = {"items": [{}, {}], "completed": 0}
    c = scheduler.WorkcellCoordinator(s, ROUTES, ADAPTIVE)
    called = []

    async def advise(worker, facts):
        return {**facts, "choice": "release"}

    async def prepare():
        called.append("draft")
        return "part"

    async def fill():
        assert c.equipment.released == 1
        called.append(await release.prepared_design(prepare))

    monkeypatch.setattr(scheduler, "choose", advise)
    monkeypatch.setattr(c.agents, "resources", dict)
    row = {"n": 1, "route": ROUTES[0]}
    c.equipment.begin(row)
    release = c.offer(cell, row, 3, "LHS", fill)
    release.prepare = prepare
    release.before(Stage.MANIPULATION)
    await release.consult
    await release.prepared
    assert called == ["draft"] and c.equipment.released is None
    release.before(Stage.EQUIPMENT)
    await release.settle()
    await c.close()
    assert called == ["draft", "part"] and not c.agents.active


async def test_guardian_can_repeat_read_but_not_publication(tmp_path):
    class LostOnce(OutOfOrder):
        async def _await_specimen_printer_completion_before_vision(self, spec, packet):
            job = packet["print_job_id"]
            if job == "job-1" and job not in self.events:
                self.events.append(job)
                self._state.run_metadata["printer_wait_recovery"] = {
                    "status": "ready",
                    "reason": "printer_observation_lost",
                    "task_id": job,
                    "run_id": self._state.run_id,
                    "loop_id": 0,
                    "specimen_id": spec["specimen_id"],
                }
                self._state.is_paused = True
                raise PrinterMonitorInterrupted("test")
            return await super()._await_specimen_printer_completion_before_vision(spec, packet)

    cell = LostOnce(tmp_path, phase="acquisition", count=3)
    from types import SimpleNamespace

    cell._deps = SimpleNamespace(system_config={"workcell_scheduling": ADAPTIVE})
    result = await cell.execute()
    assert result["decision"] == "complete" and cell.events.count(("send", 1, "425")) == 1
    assert cell._state.run_metadata["workcell_schedule"]["recovery"][0]["action"] == "reobserve_job"


async def test_virtual_takes_first_finished_station(monkeypatch, tmp_path):
    class Two(Cell):
        async def _run_planning_specimen_stage(self, spec, *, defer_wait):
            if spec["specimen_id"] == "1":
                await self.waits[2].wait()
            return {
                "specimen": {
                    "printer_path": "virtual_bridge",
                    "specimen_id": spec["specimen_id"],
                    "selected_printer": {"profile_id": spec["printer_profile_id"]},
                }
            }

        async def _run_planning_loop_tail(self, spec, *, cycle_index, total_cycles, **opts):
            self.accepted.append(int(spec["specimen_id"]))
            self.waits[2].set()
            return {
                "ok": True,
                "decision": "continue",
                "planned_final_stop": cycle_index == total_cycles,
            }

    c = Two(tmp_path)
    c._state.mode = Mode.TEST
    c._deps.system_config["workcell_scheduling"] = ADAPTIVE
    from dataclasses import replace

    c._deps = replace(
        c._deps, agent_context=replace(c._deps.agent_context, force_real_llm_in_test=True)
    )
    monkeypatch.setattr(virtual_series, "_routes", lambda _: ROUTES)
    first = await c._run_planning_design_stage(cycle_index=1)
    await asyncio.wait_for(virtual_series.run(c, first, {}, 3), 5)
    assert c.accepted == [2, 1, 3]
    assert [r["accepted_order"] for r in c._state.run_metadata["specimen_pipeline"]["items"]] == [
        2,
        1,
        3,
    ]


async def test_no_status_retry_for_wrong_owner(tmp_path):
    from policies.guardian_condition import can_reobserve_print

    c = Cell(tmp_path)
    record = {
        "status": "ready",
        "reason": "printer_observation_lost",
        "task_id": "first",
        "run_id": c._state.run_id,
        "loop_id": 0,
        "specimen_id": "one",
    }
    row = {"packet": {"print_job_id": "first"}, "n": 1, "spec": {"specimen_id": "one"}}
    assert can_reobserve_print(c._state, record, row)
    for change in (
        {"run_id": "other"},
        {"reason": "printer_attention_required"},
        {"task_id": "other"},
    ):
        assert not can_reobserve_print(c._state, record | change, row)
    c._state.run_metadata["guardian_gates"] = [{"decision": "block"}]
    assert not can_reobserve_print(c._state, record, row)


async def test_pressure_defers_only_speculation(monkeypatch, tmp_path):
    c = Cell(tmp_path)
    s = c._state
    s.mode = Mode.TEST
    s.run_metadata["specimen_pipeline"] = {"items": [{}, {}], "completed": 0}
    cc = scheduler.WorkcellCoordinator(s, ROUTES, ADAPTIVE)

    async def yes(_, facts):
        return {**facts, "choice": "release"}

    monkeypatch.setattr(scheduler, "choose", yes)
    monkeypatch.setattr(cc.agents, "resources", lambda: {"conserve": True, "gpu_busy": True})
    events = []

    async def prepare():
        events.append("design")

    async def fill():
        await release.prepared_design(prepare)
        events.append("publication")

    row = {"n": 1, "route": ROUTES[0]}
    cc.equipment.begin(row)
    release = cc.offer(c, row, 3, "LHS", fill)
    release.prepare = prepare
    release.before(Stage.MANIPULATION)
    decision = await release.consult
    assert decision["deferred_for"] == ["gpu_busy"] and not events
    release.before(Stage.EQUIPMENT)
    await release.settle()
    assert events == ["design", "publication"]
    await cc.close()


def test_finish_window_compares_full_tail_and_accounts_for_idle_time():
    lanes = [Lane("left", "a", 8, 0, 5628, 135, 48),
             Lane("right", "b", 7, 14, 9233, 135, 48)]
    params = dict(busy=0, test=1800, after=335, unload=78)
    original, _ = plan(lanes, 9, 10, **params)
    revised, _ = plan(lanes, 9, 10, pickup_window_s=60, **params)
    assert original[0]["ordinal"] == 8
    assert revised[0]["ordinal"] == 7 and revised[0]["pickup_s"] == 14
    gain = original[-1]["end_s"] - revised[-1]["end_s"]
    assert gain == revised[0]["saving_s"] >= 300
    for limit in ({"pickup_window_s": 10}, {"min_saving_s": gain+1},
                  {"horizon": 3}, {"horizon": 0}):
        options = {"pickup_window_s": 60, **limit}
        assert plan(lanes, 9, 10, **params, **options)[0][0]["ordinal"] == 8


def test_only_recent_bound_eta_can_delay_an_idle_pickup():
    from orchestrator.adaptive_schedule import project
    now = 500000
    rows = [dict(ROUTES[0], ordinal=8, status="ready"),
            dict(ROUTES[1], ordinal=7, status="printing", print_job_id="active",
                 fabrication_started=datetime.fromtimestamp(now-9219, UTC).isoformat())]
    args = dict(rows=rows, active=None, routes=ROUTES, limit=10, width=2, next_n=9,
                now=now, defaults=dict(SETTINGS["forecast"], load_s=135, unload_s=78),
                history={"left": {"print_s": 5628}, "right": {"print_s": 9233}},
                probes={}, slicer={}, horizon=6, released=None, pickup_window_s=60)
    assert project(samples={}, **args)["pickup_delay_s"] == 0
    latest = dict(id="active", time=now, minutes=1)
    assert project(samples={7: latest}, **args)["pickup_delay_s"] == 60
    for stale in (dict(latest, id="old"), dict(latest, time=now-50)):
        assert project(samples={7: stale}, **args)["pickup_delay_s"] == 0


async def test_pickup_window_is_one_shot_and_does_not_authorize_motion(tmp_path):
    cell = Cell(tmp_path)
    c = scheduler.WorkcellCoordinator(cell._state, ROUTES, dict(ADAPTIVE, pickup_window_s=60))
    c.report["forecast"] = {"next_pickup": 7, "pickup_delay_s": 14}
    ready = [{"n": 8, "changed": 1}]
    assert await c.pickup_window(ready, {7: object()}) == (7, 14)
    assert await c.pickup_window(ready, {7: object()}) is None
    assert await c.pickup(ready) is ready[0]
    assert c.equipment.active is None
    await c.close()


def test_two_minute_window_requires_a_proportionate_gain_and_respects_prior_wait():
    from dataclasses import replace

    first = Lane("left", "a", 8, 0, 5194, 135, 48)
    peer = Lane("right", "b", 7, 66, 8384, 135, 48)
    def recommend(a, b):
        return plan([a, b], 9, 10, busy=0, test=1800, after=335,
                    unload=78, pickup_window_s=120)[0][0]

    decision = recommend(first, peer)
    assert decision["ordinal"] == 7 and decision["saving_s"] >= 5 * 66
    assert recommend(replace(first, wait=55), peer)["ordinal"] == 8
    assert recommend(first, replace(peer, ready=121))["ordinal"] == 8
    assert recommend(first, replace(peer, ready=120, print_s=8010))["ordinal"] == 8
