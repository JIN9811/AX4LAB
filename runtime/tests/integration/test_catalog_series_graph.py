"""Controller, registered Design, Workspace and Analysis/BO for an ordered schedule."""

from copy import deepcopy
from pathlib import Path
import sys

import pytest

from agents.analysis.agent import AnalysisAgent
from orchestrator.state import Mode, Stage
from tests.integration.test_orchestrator_setup_loop import actual_controller as actual_controller
from tests.unit.test_catalog_series import series
from utils.compute_pool import configure_compute_pool, close_compute_pool


@pytest.mark.asyncio
async def test_ordered_request_publishes_one_artifact_and_assessment_per_instance(actual_controller):
    c, guard = actual_controller
    guard.discovery_command = [sys.executable, "-m", "utils.compute_worker"]
    guard.allowed_tools.update(
        {
            "geometry.generate_metamaterial_stl",
            "geometry.check_mesh_quality",
            "geometry.check_manufacturability",
        }
    )
    configure_compute_pool(1)
    try:
        c._state.mode = Mode.TEST
        c._planning_session_id = c._state.active_session_id
        values = series()
        values.update(specimen_size_mm=[20.0, 20.0, 20.0], max_specimen_size_mm=[20.0, 20.0, 20.0])
        for item in values["specimen_series"]:
            item["resolution"] = 96
        constraints = c._planning_start_readiness(
            goal="Compare volumetric energy density in compression",
            constraints=values,
            include_history=False,
        )["constraints"]
        c._record_cycle_budget(3, mode="test", source="fixture")
        latest = {}
        specs = []
        metric = "energy_density_50pct_MJ_per_m3"
        for ordinal, kind in enumerate(("simple_cubic", "schwarz_p", "simple_cubic"), 1):
            c._state.loop_count = ordinal - 1
            inputs = deepcopy(constraints)
            latest = await c._run_planning_design_stage(
                previous_spec=latest,
                design_constraints=inputs,
                cycle_index=ordinal,
                total_cycles=3,
                emit_handoff=False,
            )
            assert latest["geometry_request"]["geometry_id"] == kind
            assert latest["geometry_receipt"]["request"] == latest["geometry_request"]
            assert latest["geometry_receipt"]["identity"]["specimen_id"] == latest["specimen_id"]
            assert Path(latest["geometry_result"]["stl_path"]).is_file()
            assert not latest.get("print", {}).get("physical_intent")
            specs.append(latest)
            score = ordinal / 10
            analysis = dict(
                ok=True,
                quality_gate=dict(ok_for_bo=True, ok_for_metrics=True),
                objective_score=score,
                utm_metrics={metric: score},
                source=dict(source="synthetic", path=f"fixture-{ordinal}.csv"),
            )
            data = AnalysisAgent()._handoff_payloads(
                state=c._state,
                analysis=analysis,
                metrics=analysis["utm_metrics"],
                source_meta=analysis["source"],
                equipment_result={},
            )
            c._state.latest_analysis = {**analysis, **data}
            await c._run_planning_langgraph_stage(Stage.BO, emit_runtime_events=False)
            report = c._state.run_metadata["bo_agent"]
            assert report["ok"] and report["catalog_observation"]["ordinal"] == ordinal
            assert report["observation_integrity"]["accepted_count"] == ordinal
            assert report["optimization_phase"] == ("final_report" if ordinal == 3 else "scheduled_design")
        assert [p["geometry_type"] for p in specs] == ["simple_cubic", "schwarz_p", "simple_cubic"]
        assert len({p["specimen_id"] for p in specs}) == 3
        assert len({p["geometry_result"]["stl_path"] for p in specs}) == 3
        assert specs[0]["candidate_fingerprint"] == specs[2]["candidate_fingerprint"]
        assert specs[1]["candidate_fingerprint"] != specs[2]["candidate_fingerprint"]
        assert all(obs["fidelity"] == "synthetic" for obs in report["observations"])
        assert not guard.physical_call_count
    finally:
        close_compute_pool()
