"""The supervisor must count owner outputs, not its own previous conclusions."""
from orchestrator.state import OrchestratorState
from orchestrator.supervisor import build_orchestrator_parallel_check


def check(metadata):
    state = OrchestratorState(run_id="current", experiment_id="experiment")
    state.run_metadata.update(metadata)
    return build_orchestrator_parallel_check(state=state, check_id="artifacts.lookup_existing_outputs")


def test_historical_handoffs_and_checks_do_not_prove_an_output_exists():
    previous = {"evidence_refs": ["stale.json"], "report_url": "old.svg"}
    result = check({
        "orchestrator_checkpoints": {"a": {"status": "consumed", "payload": previous}},
        "orchestrator_parallel_checks": [previous],
        "orchestrator_followups": [previous],
        "latest_orchestrator_control_plane": previous,
        "orchestration_plans": [previous],
        "latest_orchestration_plan": previous,
        "guardian_gates": [previous],
        "guardian_contracts": [previous],
    })
    assert result["status"] == "missing"
    assert result["evidence_refs"] == []
    assert result["details"] == {"artifact_ref_count": 0, "artifact_like_value_count": 0}


def test_polling_never_walks_durable_checkpoints_and_keeps_owner_and_extension_outputs():
    class History(dict):
        def items(self):
            raise AssertionError("a status tick traversed durable handoffs")

        values = items

    history = History({"prev": {"status": "consumed", "payload": {"result_file": "historic.csv"}}})
    metadata = {
        "orchestrator_checkpoints": history,
        "analysis_agent_payload": {"artifacts": [{"path": "curve.csv"}]},
        "custom_module": {"mesh_path": "lattice.STL", "details": [{"preview": "nested.svg"}]},
        "guardian_agent_payload": {"report_url": "review.json"},
    }
    result = check(metadata)
    assert result["status"] == "ok"
    assert set(result["evidence_refs"]) == {"curve.csv", "lattice.STL", "review.json"}
    assert result["details"]["artifact_like_value_count"] == 4
    assert history["prev"]["payload"]["result_file"] == "historic.csv"
    metadata["custom_module"]["mesh_path"] = "new.stl"
    assert "new.stl" in check(metadata)["evidence_refs"]
