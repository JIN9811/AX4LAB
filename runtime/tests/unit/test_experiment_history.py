"""Replay Knowledge intake without a device, a network model or a real measurement."""

import json
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents.core.knowledge.agent import KnowledgeAgent
from knowledge.experiment_db import ExperimentDB
from knowledge.experiment_evidence import capture
from knowledge.experiment_history import history_for, overview
from knowledge.http_api import install_markdown_routes
from knowledge.schemas import ExperimentKnowledgeRecord
from knowledge.stores import JsonlKnowledgeStore
from orchestrator.state import Mode, OrchestratorState, Stage
from utils.runtime_paths import current_paths


@pytest.fixture
def ctx(tmp_path):
    paths = replace(
        current_paths(),
        memory_root=tmp_path / "memory",
        run_root=tmp_path / "runs",
        artifact_root=tmp_path / "artifacts",
    )
    return SimpleNamespace(
        paths=paths,
        force_real_llm_in_test=False,
        experiment_db=ExperimentDB(),
        artifact_run_root=str(paths.run_root),
        tools=None,
    )


def trial(name, value, *, x=2, raw=None, synthetic=False, warnings=(), direction="minimize"):
    raw = raw or name
    digest = sha256(raw.encode()).hexdigest()
    objective = {"metric_name": "peak_force_N", "direction": direction, "unit": "N"}
    spec = {
        "geometry_type": "simple_cubic",
        "specimen_id": "part-" + name,
        "material": "PLA",
        "nozzle_diameter_mm": 0.4,
        "layer_height_mm": 0.2,
        "specimen_size_mm": [30] * 3,
        "design_space": {"strut_diameter_mm": [1, 3]},
        "strut_diameter_mm": x,
    }
    path = name + ".csv"
    return OrchestratorState(
        run_id=name,
        experiment_id="exp",
        mode=Mode.TEST,
        stage=Stage.KNOWLEDGE,
        active_goal="Record the peak force",
        current_experiment_spec=spec,
        current_experiment_objective=objective,
        latest_analysis={
            "ok": True,
            "objective_score": value,
            "utm_metrics": {"peak_force_N": value},
            "failure_tags": list(warnings),
            "bo_observation": dict(
                objective,
                observation_id=name + "-obs",
                ok_for_bo=True,
                feasible=True,
                fidelity="synthetic" if synthetic else "utm_high",
            ),
            "source": {"path": path, "fingerprint": {"sha256": digest}},
            "artifact_refs": [{"kind": "utm_csv", "path": path}],
        },
        run_metadata={
            "equipment_handoff": {
                "run_id": name,
                "loop_id": 0,
                "specimen_id": spec["specimen_id"],
                "validated": True,
                "sha256": digest,
                "path": path,
            }
        },
    )


def add(ctx, state):
    store = JsonlKnowledgeStore(memory_root=ctx.paths.memory_root / "knowledge", run_root=ctx.paths.run_root)
    analysis = state.latest_analysis
    row = ExperimentKnowledgeRecord(
        run_id=state.run_id,
        experiment_id=state.experiment_id,
        record_id=state.run_id + "-ref",
        parameters=state.current_experiment_spec,
        summary="should never reach the prompt",
        metrics=analysis["utm_metrics"],
        quality={"ok_for_bo": True, "warnings": analysis["failure_tags"], "experiment_evidence": capture(state)},
        artifact_refs={"analysis_artifacts": analysis["artifact_refs"]},
        provenance={
            "artifact_fingerprints": {analysis["source"]["path"]: analysis["source"]["fingerprint"]["sha256"]}
        },
    )
    store.append_experiment_record(row)
    return store.memory_root


def test_matching_physical_replicates_only(ctx):
    query = trial("new", 0)
    assert history_for(query, ctx) == {}
    for state in (
        trial("a", 4),
        trial("b", 6),
        trial("b", 6),
        trial("copy", 4, raw="a"),
        trial("c", 12, x=1.5),
        trial("hold", 0, warnings=("curve_error",)),
        trial("sim", 0, synthetic=True),
        trial("new", 0),
        trial("other", 100, direction="maximize"),
    ):
        root = add(ctx, state)
    result = history_for(query, ctx)
    assert result["total"] == 6
    assert result["usable_measurements"] == 3 and result["repeated_raw_data"] == 1
    assert result["by_source"] == {"synthetic": 1, "measured": 5}
    assert [r["value"] for r in result["examples"]] == [5, 12]
    assert result["examples"][0]["parameters"] == {"strut_diameter_mm": 2}
    assert result["examples"][0]["replicates"] == 2
    assert result["measured_issues"][0]["warnings"] == ["curve_error"]
    assert "should never" not in json.dumps(result)
    assert overview(root)["total"] == 8
    for changed in (
        {"material": "TPU"},
        {"specimen_size_mm": [20] * 3},
        {"geometry_type": "gyroid"},
        {"strain_rate": 1},
        {"equipment_profile_id": "another"},
    ):
        assert not history_for(query, ctx, spec={**query.current_experiment_spec, **changed})
    assert not history_for(query, ctx, objective={**query.current_experiment_objective, "unit": "kN"})
    query.run_metadata["project_id"] = "another"
    assert not history_for(query, ctx)


def test_conflicting_reuse_and_incomplete_evidence_never_rank(ctx):
    add(ctx, trial("abc", 8))
    add(ctx, trial("clone", 3, x=1.2, raw="abc"))
    wrong = trial("wrong", 100)
    wrong.run_metadata["equipment_handoff"]["loop_id"] = 33
    add(ctx, wrong)
    sim = trial("sim", 12)
    sim.run_metadata["equipment_result"] = {"simulated": True}
    add(ctx, sim)
    query = history_for(trial("new", 1), ctx)
    assert query["by_source"] == {"measured": 2, "unverified": 1, "synthetic": 1}
    assert not query["examples"] and query["usable_measurements"] == 0


def test_summary_uses_legacy_ledger_and_handles_rotation(ctx):
    root = add(ctx, trial("x", 8))
    path = root / JsonlKnowledgeStore.FILE_MAP["experiment_records"]
    row = json.loads(path.read_text())
    del row["quality"]["experiment_evidence"]
    assert overview(root)["total"] == 1
    path.write_text(json.dumps(row) + "\ninvalid\n")
    assert overview(root)["by_source"] == {"unverified": 1}
    row["record_id"] = "other"
    row["parameters"]["test_mode_profile"] = {"profile_id": "virtual_bridge"}
    with path.open("a") as handle:
        handle.write(json.dumps(row))
    assert overview(root)["total"] == 1
    with path.open("a") as handle:
        handle.write("\n")
    app = FastAPI()
    install_markdown_routes(
        app,
        store_factory=lambda: None,
        run_root_factory=lambda: ctx.paths.run_root,
        memory_root_factory=lambda: root,
    )
    response = TestClient(app).get("/api/knowledge/experiments/summary?run_id=x")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    summary = response.json()
    assert summary["by_source"] == {"synthetic": 1, "unverified": 1}
    assert summary["repeated_raw_data"] == 1 and summary["skipped_rows"] == 1
    assert "should never" not in response.text and "x.csv" not in response.text


@pytest.mark.asyncio
async def test_restart_does_not_need_hot_database_and_prior_is_in_intake(ctx):
    first = trial("first", 8, synthetic=True)
    second = trial("second", 6, synthetic=True)
    for state in (first, second):
        ctx.experiment_db = ExperimentDB()
        result = await KnowledgeAgent()._run_task(state, ctx)
        assert result.success, result.summary
    report = result.data["knowledge"]["knowledge_report"]
    assert report["experiment_history"]["by_source"] == {"synthetic": 2}
    assert not report["experiment_history"]["examples"]
    intake = next((ctx.paths.run_root / "second" / "knowledge").glob("intake*.json"))
    evidence = json.loads(intake.read_text())["inspected_evidence"]
    assert evidence["experiment_history"]["total"] == 1 and evidence["current_source"] == "synthetic"
    assert (
        report["experiment_memory"]["quality"]["experiment_evidence"]["domain_label"] == "Metamaterial unit cell"
    )


@pytest.mark.asyncio
async def test_bo_gets_prior_reference_without_importing_training_rows(ctx, monkeypatch):
    from agents.bo import agent as module
    from mcp_tools.experiment_tools import register_experiment_tools
    from mcp_tools.tool_registry import ToolRegistry

    ctx.tools = ToolRegistry()
    register_experiment_tools(ctx.tools)
    add(ctx, trial("prior", 5))
    query = trial("new", 1)
    query.latest_analysis = {}
    query.stage = Stage.BO
    context = {}

    async def stop_at_decision(**kwargs):
        context.update(kwargs["context"])
        return {"status": "returned", "reason": "Inspect the optimizer input without running it"}

    monkeypatch.setattr(module, "run_bo_decision", stop_at_decision)
    await module.BOAgent()._run_task(query, ctx, {"budget": 8})
    assert context["knowledge"]["experiment_history"]["examples"][0]["value"] == 5
    assert context["observations"] == []


@pytest.mark.parametrize(
    "geometry,module,key,x",
    [
        ("simple_cubic", "metamaterial_unit_cell_designer", "strut_diameter_mm", 1.7),
        ("airless_straight", "airless_tire_designer", "endpoint_offset_deg", -5),
    ],
)
def test_catalog_revision_and_active_coordinate(ctx, geometry, module, key, x):
    old = trial("catalog-1", 9)
    spec = old.current_experiment_spec
    spec["geometry_request"] = {
        "module_id": module,
        "geometry_id": geometry,
        "provider_version": "1.0.0",
        "parameters": {key: x},
        "specimen_size_mm": spec["specimen_size_mm"],
    }
    old.run_metadata["orchestrator_design_contract"] = {
        "catalog_domain": {"parameter": key, "family_sha256": "a" * 64, "provider_sha256": "b" * 64}
    }
    add(ctx, old)
    new = old.model_copy(deep=True)
    new.run_id = "catalog-2"
    new.current_experiment_spec["geometry_request"]["parameters"][key] = x + 1
    assert history_for(new, ctx)["examples"][0]["parameters"] == {key: x}
    new.run_metadata["orchestrator_design_contract"]["catalog_domain"]["family_sha256"] = "c" * 64
    assert not history_for(new, ctx)
