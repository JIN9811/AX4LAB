"""Real catalog contracts, owner decisions and queue with isolated printer receipts."""
from types import SimpleNamespace

import pytest

from app import specimen_pipeline
from tests.integration.test_catalog_search_queue import SearchCell
from tests.unit import test_catalog_search as catalog
from tests.unit.test_airless_contract import request
from tests.unit.test_workcell_operations import POLICY
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request
from workspaces.design.profiles import Store
from workspaces.design.setup_domain import SCHEMA, reviewed_domain


def wheel(root, **_):
    saved = Store(root / "design_workspace")
    data = saved.data
    req = normalize_request(request(quality="final", resolution=144), DesignCatalog())
    ident = catalog.REF["design_profile_id"]
    data["profiles"][ident] = dict(id=ident, name="Radial", revision=3, request=req)
    saved.save(data)
    return reviewed_domain(dict(schema=SCHEMA, **catalog.REF, parameter="spoke_thickness_mm",
                                bounds=[2.6, 3.1]), root)


@pytest.mark.asyncio
@pytest.mark.parametrize("domain", ["unit_cell", "tire"])
async def test_common_live_queue_and_catalog_owner(tmp_path, monkeypatch, domain):
    if domain == "tire":
        monkeypatch.setattr(catalog, "profile", wheel)
    class GeometryCell(SearchCell):
        def design(self, n):
            # The original measurement fixture supplies the unit cell's bounding box.
            spec = super().design(n)
            spec["specimen_size_mm"] = spec["geometry_request"]["specimen_size_mm"]
            return spec

    cell = GeometryCell(tmp_path)
    cell._deps = SimpleNamespace(system_config={"workcell_scheduling": POLICY})
    if domain == "tire":
        cell.inputs["specimen_size_mm"] = [142., 142., 28.]
    result = await specimen_pipeline.run(cell, cell.plan, cell.design(1), cell.inputs)
    assert result["decision"] == "complete"
    assert [e for e in cell.events if e[0] == "test"] == [
        ("test", 2, "awaiting_observations"), ("test", 1, "propose_design"), ("test", 3, "final_report")]
    meta = cell._state.run_metadata
    schedule = meta["workcell_schedule"]
    assert schedule["cursor"] == dict(accepted=3, reserved=3, pending=[])
    assert schedule["optimization"]["mode"] == "cost_aware"
    samples = schedule["cost_samples"]
    assert len(samples) == 3 and len({s["profile"] for s in samples}) == 1
    assert all(set(s["parameters"]) == {cell.domain["parameter"]} for s in samples)


@pytest.mark.asyncio
@pytest.mark.parametrize("domain", ["unit_cell", "tire"])
async def test_common_virtual_queue_and_catalog_owner(tmp_path, monkeypatch, domain):
    from copy import copy, deepcopy
    from dataclasses import replace

    from app import virtual_series
    from orchestrator.state import Mode
    from tests.unit.test_parallel_virtual_series import Cell
    from tests.unit.test_workcell_coordination import ROUTES

    if domain == "tire":
        monkeypatch.setattr(catalog, "profile", wheel)
    monkeypatch.setattr(virtual_series, "_routes", lambda _: ROUTES)

    class CatalogTransport(Cell):
        async def _run_planning_design_stage(self, *, cycle_index, **kwargs):
            controller = copy(self.controller)
            controller._state = self._state
            _, contract = catalog.publish(controller, self.inputs, cycle_index, 3)
            source = self._state.model_copy(deep=True)
            catalog.analyze(source, contract, [], score=cycle_index / 10)
            self.observations[cycle_index] = source
            req = contract["geometry_request"]
            return dict(source.current_experiment_spec, **self.spec, specimen_size_mm=req["specimen_size_mm"])

        async def _run_planning_specimen_stage(self, spec, *, defer_wait):
            assert defer_wait
            return dict(specimen=dict(printer_path="virtual_bridge", specimen_id=spec["specimen_id"],
                                      selected_printer={"profile_id": spec["printer_profile_id"]}))

        async def _run_planning_loop_tail(self, spec, *, cycle_index, total_cycles, **kwargs):
            s = self._state
            meta = s.run_metadata
            n = meta["orchestrator_design_contract"]["cycle_index"]
            source = self.observations[n]
            meta["equipment_handoff"] = deepcopy(source.run_metadata["equipment_handoff"])
            s.latest_analysis = deepcopy(source.latest_analysis)
            result = await catalog.run_owner(s, tmp_path / "reports")
            assert result.success, result.summary
            self.accepted.append(n)
            return dict(ok=True, decision="continue" if cycle_index < total_cycles else "complete",
                        planned_final_stop=cycle_index == total_cycles)

    cell = CatalogTransport(tmp_path)
    cell.controller, cell.inputs, design, _ = catalog.search(tmp_path, limit=3)
    cell._state = cell.controller._state
    cell._state.mode = Mode.TEST
    cell.observations = {}
    if domain == "tire":
        cell.inputs["specimen_size_mm"] = [142., 142., 28.]
    ctx = replace(cell._deps.agent_context, force_real_llm_in_test=True)
    cell._deps = replace(cell._deps, system_config={"workcell_scheduling": POLICY}, agent_context=ctx)
    first = await cell._run_planning_design_stage(cycle_index=1)
    result = await virtual_series.run(cell, first, cell.inputs, 3)
    assert result["planned_final_stop"]
    meta = cell._state.run_metadata
    assert meta["specimen_pipeline"]["completed"] == 3
    assert meta["bo_agent"]["optimization_phase"] == "final_report"
    costs = meta["workcell_schedule"]["cost_samples"]
    assert len({sample["parameters"][design["parameter"]] for sample in costs}) == 3
