"""Exercise queue, out-of-order results and acquisition with a fixture transport."""

import asyncio
from copy import deepcopy
import pytest

from app import specimen_pipeline as pipeline
from app.workcell_review import schedule
from experiments.specimen_queue import Queue
from tests.unit.test_specimen_queue import OutOfOrder
from tests.unit.test_catalog_search import search, publish, analyze, run_owner, PARAMETER


class SearchCell(OutOfOrder):
    def __init__(self, root):
        super().__init__(root)
        self.c, self.inputs, self.domain, _ = search(root, limit=3)
        self._state = self.c._state
        self.measurements = {}
        self.plan = schedule(
            dict(
                stages=[
                    "design",
                    "specimen",
                    "vision",
                    "manipulation",
                    "equipment",
                    "analysis",
                    "bo",
                    "guardian",
                ],
                routes=self.plan["routes"],
                cas_scale={"port": "offline"},
                removal={"task": "remove"},
                catalog_search=dict(domain=self.domain, initial_design_size=2),
            ),
            3,
            2,
            True,
        )

    def design(self, n):
        if n > 2:
            assert self._state.run_metadata["specimen_pipeline"]["completed"] == n - 1
        _, contract = publish(self.c, self.inputs, n, 3)
        fixture = self._state.model_copy(deep=True)
        analyze(fixture, contract, [], score=n / 10)
        self.measurements[n] = fixture
        return dict(fixture.current_experiment_spec, workcell_transfer_review={})

    async def _run_planning_design_stage(self, *, cycle_index, **kwargs):
        self.events.append(("design", cycle_index))
        return self.design(cycle_index)

    async def _await_specimen_printer_completion_before_vision(self, spec, packet):
        result = await super()._await_specimen_printer_completion_before_vision(spec, packet)
        return dict(result, specimen_id=spec["specimen_id"])

    async def _run_planning_loop_tail(self, spec, *, cycle_index, total_cycles):
        s = self._state
        n = s.loop_count + 1
        meta = s.run_metadata
        assert total_cycles == 3 and meta["orchestrator_design_contract"]["cycle_index"] == n
        source = self.measurements[n]
        meta["equipment_handoff"] = deepcopy(source.run_metadata["equipment_handoff"])
        s.latest_analysis = deepcopy(source.latest_analysis)
        outcome = await run_owner(s, self._paths.memory_root / "reports")
        assert outcome.success, outcome.summary
        self.events.append(("test", n, meta["bo_agent"]["optimization_phase"]))
        meta["fixture_release"] = dict(
            released=True, run_id=s.run_id, specimen_id=spec["specimen_id"], loop_id=n - 1
        )
        if n == 2:
            self.first_done.set()
        return dict(ok=True, decision="continue")


async def test_pipeline_routes_lhs_in_parallel_and_reserves_only_once_after_fit(tmp_path):
    cell = SearchCell(tmp_path)
    result = await asyncio.wait_for(pipeline.run(cell, cell.plan, cell.design(1), cell.inputs), 45)
    assert result["decision"] == "complete"
    assert [e for e in cell.events if e[0] == "test"] == [
        ("test", 2, "awaiting_observations"),
        ("test", 1, "propose_design"),
        ("test", 3, "final_report"),
    ]
    rows = Queue(tmp_path, cell._state, cell.plan).rows()
    assert [r["accepted_order"] for r in rows] == [2, 1, 3]
    assert len({r["design"][PARAMETER] for r in rows}) == 3
    assert all(
        r["design"] == {PARAMETER: r["catalog_observation"]["parameters"][PARAMETER]} for r in rows
    )
    assert len({r["route"]["printer"] for r in rows[:2]}) == 2
    assert not cell._state.run_metadata.get("next_design_request")
    rows[-1]["spec"]["geometry_request"]["parameters"][PARAMETER] = 2.5
    with pytest.raises(ValueError):
        Queue(tmp_path, cell._state, cell.plan)._verify_catalog_slot(rows[-1]["spec"], 3)
