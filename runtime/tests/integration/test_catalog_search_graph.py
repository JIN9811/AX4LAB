"""A confirmed Setup profile through the controller's actual owner receipts and graph."""

from copy import deepcopy
from pathlib import Path
import sys

import pytest

from agents.analysis.agent import AnalysisAgent
from app.planning_research_review import research_review
from app.test_bo_settings import with_initial_design
from orchestrator.setup_design_space import approved_bo_space
from orchestrator.state import Mode, Stage
from tests.integration.test_orchestrator_setup_loop import actual_controller as actual_controller
from tests.unit.test_catalog_search import profile, REF, PARAMETER
from utils.compute_pool import configure_compute_pool, close_compute_pool


async def agree(c):
    c._state.mode = Mode.TEST
    domain = profile(c._paths.memory_root, size=20.0, resolution=96)
    snapshot = c.planning_snapshot()["state"]["setup"]
    block = next(b for b in snapshot["blocks"] if b["topic_key"] == "bo.parameter_space")
    store = c._setup_store()
    proposal = store.propose(
        block["block_id"],
        block["revision"],
        {"bo.parameter_space": deepcopy(domain)},
        "create-catalog-domain",
    )
    await c.planning_setup_action(
        dict(
            action="confirm",
            proposal_id=proposal["proposal_id"],
            expected_revision=proposal["block_revision"],
            request_id="confirm-catalog-domain",
            session_id=c._planning_session_id,
            target="next_run",
        )
    )
    agreed = dict(
        goal="Compare volumetric energy density after compression",
        material="PLA",
        **REF,
        initial_design_size=2,
    )
    admitted = with_initial_design({k: v for k, v in agreed.items() if k != "goal"})
    return agreed, admitted, domain


async def activate(c):
    store, proposals = c._capture_pending_setup()
    assert len(proposals) == 1
    c._state = c._new_state(mode=Mode.TEST)
    snapshot = await c._activate_captured_setup(store, proposals)
    assert snapshot["admission"]["status"] == "admitted", snapshot["admission"]
    current, binding = approved_bo_space(
        c._state, c._planning_session_id, c._setup_store, memory_root=c._paths.memory_root
    )
    assert binding
    c._state.run_metadata["orchestrator_planning_boundary"] = dict(
        key=c._state.run_id + ":planning-design:search", bo_setup_binding=binding
    )
    return current


async def test_show_the_confirmed_catalog_coordinate_and_consume_its_owner_readback(
    actual_controller,
):
    c, guard = actual_controller
    agreed, admitted, domain = await agree(c)
    review = research_review(c, agreed, admitted, include_route=True)
    assert review["catalog_search"]["domain"] == domain
    assert review["catalog_search"]["initial_design_size"] == 2
    assert review["settings"]["specimen_size_mm"] == [20.0] * 3
    with pytest.raises(ValueError):
        research_review(c, agreed, dict(admitted, design_profile_revision=1), include_route=True)
    assert await activate(c) == domain
    assert not guard.physical_call_count


async def test_controller_routes_an_approved_family_through_lhs_measurements_and_botorch(
    actual_controller, monkeypatch
):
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
        agreed, inputs, domain = await agree(c)
        constraints = c._planning_start_readiness(
            goal=agreed["goal"], constraints=inputs, include_history=False
        )["constraints"]
        constraints.update(test_mode_autofill=True, test_total_cycles=3)
        prepared = []

        async def fabrication_input(spec):
            prepared.append(spec)
            return dict(pending=True)

        monkeypatch.setattr(c, "_run_planning_specimen_stage", fabrication_input)
        handoff = await c._handoff_planning_to_design(goal=agreed["goal"], constraints=constraints)
        messages = c.planning_snapshot()["messages"]
        assert handoff["ok"] and len(prepared) == 1, (
            handoff.get("message"),
            [m.get("content", "")[:240] for m in messages[-3:]],
        )
        state = c._state
        contract = state.run_metadata["orchestrator_design_contract"]
        assert contract["catalog_domain"] == domain
        assert (
            contract["bo_setup_binding"]
            == state.run_metadata["orchestrator_planning_boundary"]["bo_setup_binding"]
        )
        latest = prepared[0]
        selected = []
        proposed = None
        for ordinal in (1, 2, 3):
            state.loop_count = ordinal - 1
            if ordinal > 1:
                latest = await c._run_planning_design_stage(
                    previous_spec=latest,
                    design_constraints=deepcopy(constraints),
                    cycle_index=ordinal,
                    total_cycles=3,
                    emit_handoff=False,
                )
            request = latest["geometry_request"]
            assert request["geometry_id"] == "simple_cubic"
            assert request["parameters"]["cell_size_mm"] == 10.0
            value = request["parameters"][PARAMETER]
            assert 1.6 <= value <= 2.2 and value not in selected
            assert Path(latest["geometry_result"]["stl_path"]).is_file()
            if proposed is not None:
                assert (
                    proposed["value"] == value
                    and proposed["request_sha256"] == latest["candidate_fingerprint"]
                )
            selected.append(value)
            score = ordinal / 10
            analysis = dict(
                ok=True,
                quality_gate=dict(ok_for_bo=True, ok_for_metrics=True),
                objective_score=score,
                utm_metrics={"energy_density_50pct_MJ_per_m3": score},
                source=dict(source="synthetic", path=f"fixture-{ordinal}.csv"),
            )
            data = AnalysisAgent()._handoff_payloads(
                state=state,
                analysis=analysis,
                metrics=analysis["utm_metrics"],
                source_meta=analysis["source"],
                equipment_result={},
            )
            state.latest_analysis = {**analysis, **data}
            await c._run_planning_langgraph_stage(Stage.BO, emit_runtime_events=False)
            report = state.run_metadata["bo_agent"]
            assert (
                report["optimization_phase"]
                == ["scheduled_design", "propose_design", "final_report"][ordinal - 1]
            )
            assert report["catalog_observation"]["value"] == value
            if ordinal == 2:
                proposed = state.run_metadata["next_design_request"]
        assert report["best_observation"]["ordinal"] == 3 and len(report["observations"]) == 3
        assert all(row["fidelity"] == "synthetic" for row in report["observations"])
        assert not state.run_metadata.get("next_design_request")
        assert not guard.physical_call_count
    finally:
        close_compute_pool()


async def test_campaign_cannot_start_from_a_profile_receipt_without_orchestrator_admission(
    actual_controller,
):
    c, guard = actual_controller
    agreed, inputs, domain = await agree(c)
    constraints = c._planning_start_readiness(
        goal=agreed["goal"], constraints=inputs, include_history=False
    )["constraints"]
    assert await activate(c) == domain
    c._record_cycle_budget(3, mode="test", source="fixture")
    with pytest.raises(ValueError, match="current handoff"):
        await c._run_planning_design_stage(
            previous_spec={},
            design_constraints=constraints,
            cycle_index=1,
            total_cycles=3,
            emit_handoff=False,
        )
    assert not guard.physical_call_count
