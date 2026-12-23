"""Consolidate BO scores in the physical queue with non-actuating effect adapters."""

from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest

from app import specimen_pipeline as pipeline
from app import workcell_review
from experiments.specimen_queue import Queue
from tests.unit.test_catalog_measurements import measured, report
from tests.unit.test_specimen_queue import OutOfOrder


class CatalogCell(OutOfOrder):
    """Use the registered catalog assessor and the normal admission transaction."""

    def __init__(self, tmp_path, fault=None):
        super().__init__(tmp_path)
        self.fault = fault
        self._cases = [
            measured(i, family, limit=3, score=value)
            for i, family, value in (
                (1, "simple_cubic", 0.25),
                (2, "schwarz_p", 0.59),
                (3, "simple_cubic", 0.29),
            )
        ]
        self._state = self._cases[0].model_copy(deep=True)
        self._state.run_metadata.pop("specimen_pipeline")
        specs = [s.current_experiment_spec for s in self._cases]
        items = [
            dict(
                ordinal=i,
                request_sha256=s["candidate_fingerprint"],
                source_fingerprint=s["source_fingerprint"],
            )
            for i, s in enumerate(specs, 1)
        ]
        view = dict(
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
            cas_scale={"port": "fixture"},
            removal={"task": "remove"},
            routes=self.plan["routes"],
            specimen_series=dict(sha256="2" * 64, items=items),
        )
        self.plan = workcell_review.schedule(view, 3, 2, True)

    def design(self, ordinal):
        case = self._cases[ordinal - 1]
        self._state.run_metadata["orchestrator_design_contract"] = deepcopy(
            case.run_metadata["orchestrator_design_contract"]
        )
        return dict(deepcopy(case.current_experiment_spec), workcell_transfer_review={})

    async def _run_planning_design_stage(self, *, cycle_index, **kw):
        self.events.append(("design", cycle_index))
        return self.design(cycle_index)

    async def _await_specimen_printer_completion_before_vision(self, spec, packet):
        done = await super()._await_specimen_printer_completion_before_vision(spec, packet)
        return dict(done, specimen_id=spec["specimen_id"])

    async def _run_planning_loop_tail(self, spec, *, cycle_index, total_cycles):
        s = self._state
        meta = s.run_metadata
        ordinal = s.loop_count + 1
        case = self._cases[ordinal - 1]
        assert case.current_experiment_spec["specimen_id"] == spec["specimen_id"]
        meta["equipment_handoff"] = deepcopy(case.run_metadata["equipment_handoff"])
        s.latest_analysis = deepcopy(case.latest_analysis)
        response = await report(s, self._paths.memory_root / "reports")
        assert response.success, response.summary
        observation = meta["bo_agent"]["catalog_observation"]
        assert observation["ordinal"] == ordinal
        self.events.append(("test", ordinal, cycle_index))
        if self.fault == "missing":
            meta.pop("bo_agent")
        if self.fault == "changed":
            observation["score"] += 42
        meta["fixture_release"] = dict(
            released=True, run_id=s.run_id, specimen_id=spec["specimen_id"], loop_id=s.loop_count
        )
        if ordinal == 2:
            self.first_done.set()
        return dict(ok=True, decision="continue")

    async def execute(self):
        return await asyncio.wait_for(pipeline.run(self, self.plan, self.design(1), {}), 12)


async def test_catalog_queue_retains_every_assessment_if_the_second_printer_finishes_first(
    tmp_path,
):
    owner = CatalogCell(tmp_path)
    result = await owner.execute()
    assert result["decision"] == "complete"
    rows = Queue(tmp_path, owner._state, owner.plan).rows()
    # The second station is also free to finish specimen 3 before 1.
    assert rows[1]["accepted_order"] == 1 and rows[0]["accepted_order"] > 1
    assert sorted(r["accepted_order"] for r in rows) == [1, 2, 3]
    assert [r["n"] for r in sorted(rows, key=lambda r: r["accepted_order"])] == [
        e[1] for e in owner.events if e[0] == "test"
    ]
    assert [r["catalog_observation"]["score"] for r in rows] == [0.25, 0.59, 0.29]
    assert [r["catalog_observation"]["ordinal"] for r in rows] == [1, 2, 3]
    assert owner._state.run_metadata["bo_agent"]["best_observation"]["ordinal"] == 2
    assert len({r["catalog_observation"]["specimen_id"] for r in rows}) == 3


@pytest.mark.parametrize("fault", ["missing", "changed"])
async def test_missing_or_changed_assessment_cannot_accept_a_slot(tmp_path, fault):
    owner = CatalogCell(tmp_path, fault=fault)
    with pytest.raises(ValueError, match="catalog observation"):
        await owner.execute()
    rows = Queue(tmp_path, owner._state, owner.plan).rows()
    assert not any(r["status"] == "accepted" for r in rows)
    assert owner._state.run_metadata["specimen_pipeline"]["completed"] == 0
    assert len([e for e in owner.events if e[0] == "test"]) == 1
