"""Scheduled catalog specimens are observations, never implicit Gyroid proposals."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from agents.bo.agent import BOAgent
from tests.unit.test_qm_final_cycle import report, supplied
from workspaces.design.engine import request_sha256


def measured(ordinal=1, family="simple_cubic", *, limit=1, previous=(), score=1.3):
    state = supplied()
    state.loop_count = ordinal - 1
    meta = state.run_metadata
    dimensions = [50.0] * 3
    params = (
        {"cell_size_mm": 10.0, "strut_diameter_mm": 1.6}
        if family == "simple_cubic"
        else {"cell_size_mm": 10.0, "wall_thickness_mm": 1.4}
    )
    request = dict(
        module_id="metamaterial_unit_cell_designer",
        provider_version="1.0.0",
        geometry_id=family,
        parameters=params,
        quality="final",
        resolution=144,
        representation="strut" if family == "simple_cubic" else "sheet",
        specimen_size_mm=dimensions,
    )
    sha = request_sha256(request)
    specimen = "specimen-" + sha[:16] + (f"-s{ordinal:03d}" if ordinal != 1 else "")
    candidate = "geometry-" + sha[:16]
    meta["planning_cycle_contract"]["total_cycles"] = limit
    meta["orchestrator_design_contract"].update(
        phase="catalog_request",
        cycle_index=ordinal,
        total_cycles=limit,
        source="design_workspace_input_contract",
        optimization=dict(status="not_requested", scope="fixed_catalog_geometry"),
        geometry_request=deepcopy(request),
    )
    del meta["orchestrator_design_contract"]["geometry_role"]
    source = "c" * 64
    receipt = dict(
        schema="ax4lab.geometry_receipt.v1",
        ok=True,
        quality="final",
        final_geometry_valid=True,
        request=deepcopy(request),
        request_sha256=sha,
        source_fingerprint=source,
        identity=dict(
            run_id="run", experiment_id="exp", candidate_id=candidate, specimen_id=specimen
        ),
        artifacts=dict(stl={"sha256": "a" * 64}),
    )
    state.current_experiment_spec = dict(
        candidate_id=candidate,
        specimen_id=specimen,
        geometry_type=family,
        geometry_request=request,
        specimen_size_mm=dimensions,
        geometry_receipt=receipt,
        source_fingerprint=source,
        candidate_fingerprint=sha,
        test_type="compression",
    )
    evidence = f"{ordinal:064x}"
    path = f"/test-{ordinal}.csv"
    meta["equipment_handoff"].update(
        specimen_id=specimen, loop_id=ordinal - 1, sha256=evidence, path=path
    )
    analysis = state.latest_analysis
    analysis.update(
        objective_score=score, source={"path": path, "fingerprint": {"sha256": evidence}}
    )
    handoff = analysis["bo_handoff"]
    analysis["utm_metrics"][handoff["objective"]["metric_name"]] = score
    handoff["objective"]["score"] = score
    handoff.update(
        candidate_id=specimen,
        observation_id=f"run:exp:loop-{ordinal - 1}:analysis",
        provenance_refs=[path],
        parameters=dict(geometry_type=family, geometry_request=deepcopy(request)),
    )
    if limit > 1:
        metadata = [
            dict(
                status="accepted",
                ordinal=obs["ordinal"],
                specimen_id=obs["specimen_id"],
                accepted_order=index,
                catalog_observation=deepcopy(obs),
            )
            for index, obs in enumerate(previous, 1)
        ]
        metadata.append(dict(status="testing", ordinal=ordinal, specimen_id=specimen))
        meta["specimen_pipeline"] = dict(completed=len(previous), items=metadata, limit=limit)
    return state


async def test_catalog_observation_does_not_become_a_default_gyroid(tmp_path, monkeypatch):
    monkeypatch.setattr(
        BOAgent,
        "_project_priors_to_space",
        Mock(side_effect=AssertionError("unexpected projection")),
    )
    result = await report(measured(), tmp_path)
    assert result.success, result.summary
    data = result.data["bo_result"]
    assert data["optimization_phase"] == "final_report" and data["budget"] == 1
    assert not data["parameter_space"] and not data["model"] and not data["recommendation"]
    row = data["best_observation"]
    assert row["parameters"]["strut_diameter_mm"] == 1.6
    assert row["geometry_type"] == "simple_cubic"
    assert row["score"] == 1.3 and row["sha256"] == f"{1:064x}"
    assert data["observation_integrity"]["accepted_count"] == 1
    assert data["decision"]["assessment"] == "catalog_measurements"


async def test_fixed_series_keep_replicates_and_reverse_completion_by_ordinal(tmp_path):
    accepted = []
    for n, f, score in [(2, "schwarz_p", 2.0), (1, "simple_cubic", 1.1), (3, "schwarz_p", 1.6)]:
        state = measured(n, f, limit=3, previous=accepted, score=score)
        result = await report(state, tmp_path)
        assert result.success, result.summary
        data = result.data["bo_result"]
        assert not data["recommendation"] and not data["next_design_request"]
        assert data["backend_active"] == "none"
        assert data["optimization_phase"] == ("scheduled_design" if n != 3 else "final_report")
        accepted.append(data["catalog_observation"])
        assert data["observation_integrity"]["accepted_count"] == len(accepted)
        assert data["best_observation"]["ordinal"] == 2
    assert [row["ordinal"] for row in data["observations"]] == [2, 1, 3]
    assert len({row["specimen_id"] for row in accepted}) == 3
    assert len({row["request_sha256"] for row in accepted}) == 2
    assert accepted[0]["geometry_type"] == "schwarz_p"
    assert accepted[1]["geometry_type"] == "simple_cubic"
    assert accepted[0]["score"] == 2.0


@pytest.mark.parametrize(
    "fault",
    [
        "wrong_receipt",
        "invalid_stl",
        "unknown_design",
        "wrong_ordinal",
        "wrong_score",
        "stale_file",
        "wrong_handoff",
        "unverified",
        "synthetic",
        "missing_prior",
        "prior_specimen",
        "old_objective",
        "blocked",
        "tampered_prior",
        "different_units",
        "reused_csv",
    ],
)
async def test_reject_untraceable_or_mixed_catalog_evidence(tmp_path, fault):
    prior = (await report(measured(limit=2), tmp_path)).data["bo_result"]["catalog_observation"]
    state = measured(2, "schwarz_p", limit=2, previous=[prior])
    meta = state.run_metadata
    spec = state.current_experiment_spec
    analysis = state.latest_analysis
    row = meta["specimen_pipeline"]["items"][0]
    if fault == "wrong_receipt":
        spec["geometry_receipt"]["identity"]["specimen_id"] = "other"
    if fault == "invalid_stl":
        spec["geometry_receipt"]["final_geometry_valid"] = False
    if fault == "unknown_design":
        spec["geometry_request"]["geometry_id"] = "other"
    if fault == "wrong_ordinal":
        meta["orchestrator_design_contract"]["cycle_index"] = 1
    if fault == "wrong_score":
        analysis["bo_handoff"]["objective"]["score"] = 4.0
    if fault == "stale_file":
        meta["equipment_handoff"]["sha256"] = "f" * 64
    if fault == "wrong_handoff":
        analysis["bo_handoff"]["candidate_id"] = "other"
    if fault == "unverified":
        meta["equipment_handoff"]["validated"] = False
    if fault == "synthetic":
        analysis["bo_handoff"]["fidelity"] = "synthetic"
    if fault == "blocked":
        analysis["bo_handoff"]["trust_gate"] = "block"
    if fault == "missing_prior":
        row.pop("catalog_observation")
    if fault == "prior_specimen":
        row["specimen_id"] = "other"
    if fault == "old_objective":
        row["catalog_observation"]["objective_hash"] = "f" * 64
    if fault == "tampered_prior":
        row["catalog_observation"]["score"] = 42.0
    if fault == "different_units":
        analysis["bo_handoff"]["objective"]["unit"] = "J"
    if fault == "reused_csv":
        meta["equipment_handoff"]["sha256"] = analysis["source"]["fingerprint"]["sha256"] = prior[
            "sha256"
        ]
    result = await report(state, tmp_path)
    assert not result.success, fault


async def test_analysis_keeps_catalog_coordinates_through_registered_handoff(tmp_path):
    from agents.analysis.agent import AnalysisAgent
    from app.controller import MainController
    from orchestrator.route_projection import purpose

    state = measured(2, "schwarz_p", limit=2)
    analysis = state.latest_analysis
    analysis["quality_gate"]["ok_for_metrics"] = True
    analysis.pop("bo_handoff")
    handoff = AnalysisAgent()._handoff_payloads(
        state=state,
        analysis=analysis,
        metrics=analysis["utm_metrics"],
        source_meta=analysis["source"],
        equipment_result={},
    )
    assert (
        handoff["bo_handoff"]["parameters"]["geometry_request"]
        == state.current_experiment_spec["geometry_request"]
    )
    analysis.update(handoff)
    assert purpose(state, "bo") == "scheduled_design"
    result = await report(state, tmp_path)
    assert result.success, result.summary
    text = MainController._format_planning_bo_message(object.__new__(MainController), result.data)
    assert "schwarz_p" in text and "1.3" in text and "1/2" in text and "GP" not in text


def test_pipeline_carries_only_accepted_catalog_observations():
    from app.specimen_pipeline import project

    state = measured()
    row = dict(
        n=1,
        status="testing",
        spec=state.current_experiment_spec,
        changed=0,
        design={},
        route=dict(printer="450", station="printer_right"),
        catalog_observation={"score": 1.3},
    )
    plan = dict(limit=2, width=2)
    project(state, plan, [row])
    assert not state.run_metadata["specimen_pipeline"]["items"][0].get("catalog_observation")
    row.update(status="accepted", accepted_order=1)
    project(state, plan, [row])
    actual = state.run_metadata["specimen_pipeline"]["items"][0]["catalog_observation"]
    assert actual == {"score": 1.3} and actual is not row["catalog_observation"]


async def test_live_card_compaction_preserves_decision_and_scientific_history(tmp_path):
    from app.controller import MainController

    controller = MainController.__new__(MainController)
    state = measured(2, "schwarz_p", limit=2)
    controller._state = state
    raw = (await report(state, tmp_path)).data["bo_result"]
    current = raw["catalog_observation"]
    state.run_metadata["catalog_observations"] = [current]
    state.experiment_evaluations = [
        dict(evaluation_id=f"evaluation-{i}", metrics={"score": i}) for i in range(201)
    ]
    for _ in range(2):
        controller._compact_planning_runtime_state()
        assert [r["evaluation_id"] for r in state.experiment_evaluations] == [
            f"evaluation-{i}" for i in range(201)
        ]
        assert state.run_metadata["catalog_observations"] == [current]
        assert state.run_metadata["bo_agent"]["catalog_observation"] == current
        view = controller._planning_display_bo_result(state.run_metadata["bo_agent"])
        assert view["decision"]["assessment"] == "catalog_measurements"
        assert view["observations"][0]["score"] == 1.3
        assert view["best_observation"]["geometry_type"] == "schwarz_p"
        assert view["ok"] and view["observation_integrity"]["accepted_count"] == 1
        assert (
            "source" not in view["observations"][0]
            and "geometry_request" not in view["observations"][0]
        )


def test_pending_and_final_assessments_do_not_lose_their_meaning_in_live_summaries():
    from app.controller import MainController

    for phase in ("awaiting_observations", "final_report"):
        data = dict(
            ok=True,
            optimization_phase=phase,
            run_id="abc",
            budget=3,
            status="completed",
            decision={
                "decision": phase,
                "pending_specimens": ["r1"],
                "reason": "Verify measurement",
            },
            observation_integrity=dict(accepted_count=2),
        )
        view = MainController._planning_display_bo_result(data)
        assert view["ok"] and view["run_id"] == "abc" and view["decision"]["decision"] == phase
        assert view["decision"]["pending_specimens"] == ["r1"]
        assert view["observation_integrity"]["accepted_count"] == 2


def test_repeats_keep_distinct_instance_ids_before_queue_enters_live_mode():
    from agents.design.geometry_adapter import instance_id

    state = measured(3, limit=3)
    state.run_metadata.pop("specimen_pipeline")
    spec = state.current_experiment_spec
    assert instance_id(state, spec) == spec["specimen_id"]


async def test_all_one_hundred_catalog_rows_survive_runtime_events_and_repeated_gui_refresh(
    tmp_path,
):
    from app.controller import MainController
    from orchestrator.runtime_payload import compact_runtime_payload

    data = (await report(measured(), tmp_path)).data
    original = data["bo_result"]["catalog_observation"]
    rows = [
        dict(original, ordinal=i, score=i / 100, specimen_id=f"copy-{i}") for i in range(1, 101)
    ]
    data["bo_result"].update(
        budget=100, observations=rows, catalog_observation=rows[-1], best_observation=rows[-1]
    )
    data["bo_result"]["observation_integrity"]["accepted_count"] = 100
    data["bo_result"]["decision"]["observations"] = rows
    emitted = compact_runtime_payload({"result": data})
    controller = MainController.__new__(MainController)
    controller._state = state = measured(100, limit=100)
    state.run_metadata["bo_agent"] = compact_runtime_payload(emitted["result"]["bo_result"])
    for _ in range(2):
        controller._compact_planning_runtime_state()
        view = controller._planning_display_bo_result(state.run_metadata["bo_agent"])
        assert [v.get("ordinal") for v in view["observations"]] == list(range(1, 101))
        assert view["observations"][-1]["score"] == 1
        assert not any("geometry_request" in row or "source" in row for row in view["observations"])
    # Generic oversized lists must still use the established UI budget.
    assert compact_runtime_payload(list(range(100)))[-1] == {"_truncated_items": 20}
