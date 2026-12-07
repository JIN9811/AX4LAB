"""Exercise duplicate delivery, retained blockers, and scoped corrective evidence."""
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from agents.core.guardian.agent import GuardianAgent
from app.guardian_review_recovery import reconciled_gates
from orchestrator.langgraph_runtime import LangGraphRunLoop
from orchestrator.state import OrchestratorState
from tests.unit.test_guardian_retry_completion import records


def loop_fixture():
    loop = object.__new__(LangGraphRunLoop)
    loop._state = OrchestratorState(run_id="run", experiment_id="exp")
    loop._emit = AsyncMock()
    loop._append_guardian_event = Mock()
    return loop


def gate(index, decision):
    return dict(gate_id=f"test-{index}", stage="vision", run_id="run", experiment_id="exp",
                loop_id=0, phase="post", decision=decision, reason_code=decision,
                created_at=(datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=index)).isoformat(),
                audit_log={}, guardian_contract={"status": decision}, corrective_actions=[])


@pytest.mark.asyncio
async def test_projection_and_async_replay_do_not_multiply_a_condition():
    loop = loop_fixture()
    hold = gate(1, "block")
    hold["corrective_actions"] = [{"action_id": "correct-1"}]
    await loop._record_guardian_gate_result(deepcopy(hold))
    loop._record_guardian_gate_snapshot(deepcopy(hold))
    await loop._record_guardian_gate_result(deepcopy(hold))
    meta = loop._state.run_metadata
    assert [len(meta[k]) for k in ("guardian_gates", "guardian_contracts", "corrective_actions")] == [1, 1, 1]
    loop._emit.assert_awaited_once()
    assert GuardianAgent._resolve_graph_gate_pressure(loop._state)["active_gate_count"] == 1


@pytest.mark.parametrize("normal_count", [30, 205])
def test_open_holds_survive_recent_history_and_serialized_restart(normal_count):
    loop = loop_fixture()
    loop._record_guardian_gate_snapshot(gate(1, "safe_stop"))
    for i in range(2, normal_count + 2):
        loop._record_guardian_gate_snapshot(gate(i, "allow"))
    state = OrchestratorState.model_validate_json(loop._state.model_dump_json())
    pressure = GuardianAgent._resolve_graph_gate_pressure(state)
    assert pressure["status"] == "fail" and pressure["recommended_action"] == "safe_stop"
    assert pressure["active_gate_count"] == 1


def test_late_old_projection_does_not_replace_latest_evaluation():
    loop = loop_fixture()
    loop._record_guardian_gate_snapshot(gate(7, "block"))
    loop._record_guardian_gate_snapshot(gate(5, "allow"))
    assert loop._state.run_metadata["latest_guardian_gate"]["gate_id"] == "test-7"


@pytest.mark.parametrize("bad", [False, True])
def test_recovery_checks_actual_validated_software_completion(tmp_path, bad):
    rows = records("analysis")
    if bad:
        rows[-1]["audit_log"]["agent_completion"]["work_id"] = "another-job"
    state = OrchestratorState(run_id="run", experiment_id="exp", run_metadata={"guardian_gates": rows})
    log = tmp_path / "events.jsonl"
    log.write_text("\n".join(json.dumps({"payload":{"guardian_gate": r}}) for r in rows))
    if bad:
        with pytest.raises(ValueError):
            reconciled_gates(state, log)
    else:
        gates, _ = reconciled_gates(state, log)
        assert gates[0]["audit_log"]["resolved_by"] == "passed"


def test_changed_evaluation_under_same_id_fails_closed():
    loop = loop_fixture()
    loop._record_guardian_gate_snapshot(gate(1, "allow"))
    with pytest.raises(ValueError, match="Conflicting"):
        loop._record_guardian_gate_snapshot(gate(1, "block"))
    assert loop._state.safe_stop_requested and loop._state.is_paused


@pytest.mark.parametrize("receipt", ["missing", "unknown", "known", "other_specimen"])
def test_persisted_transport_receipt_blocks_equipment_rewind(tmp_path, receipt):
    from app.equipment_selection_recovery import validate_dispatch_boundary
    from utils.equipment_runtime_service import EquipmentRuntimeService
    root = tmp_path / "equipment_runtime"
    store = EquipmentRuntimeService(root)
    if receipt != "missing":
        state, _ = store.claim_dispatch(run_id="run", specimen_id="other" if receipt == "other_specimen" else "s",
            sequence_id="actual-sequence", profile_id="fixture", mode="virtual", command={"program_id": "test"})
        if receipt == "known":
            store.transition(state["execution_id"], "VERIFYING")
            store.transition(state["execution_id"], "COMPLETED", completion={"status":"worker_acknowledged"})
    if receipt in ("missing", "other_specimen"):
        validate_dispatch_boundary(root, "run", "s")
    else:
        with pytest.raises(ValueError, match="dispatch"):
            validate_dispatch_boundary(root, "run", "s")


def test_policy_reevaluation_deduplicates_only_identical_open_evidence():
    from policies.guardian_gate import guardian_gate
    loop = loop_fixture()
    cause = {"safe_stop_recommended": True, "evidence_refs": ["observation-7"]}
    def evaluate(payload):
        return guardian_gate(state=loop._state, stage="vision", phase="post", agent="vision_agent", payload=payload)
    for _ in range(3):
        loop._record_guardian_gate_snapshot(evaluate(cause))
    assert GuardianAgent._resolve_graph_gate_pressure(loop._state)["active_gate_count"] == 1
    loop._record_guardian_gate_snapshot(evaluate({**cause, "evidence_refs": ["observation-8"]}))
    assert GuardianAgent._resolve_graph_gate_pressure(loop._state)["active_gate_count"] == 2


def test_older_evaluation_of_another_specimen_cannot_correct_an_image_hold():
    from tests.unit.test_guardian_image_recheck import records
    rows = records()
    rows[0]["audit_log"]["specimen_id"], rows[1]["audit_log"]["specimen_id"] = "one", "two"
    state = OrchestratorState(run_id="run", experiment_id="exp", run_metadata={"guardian_gates":rows})
    assert GuardianAgent._resolve_graph_gate_pressure(state)["recommended_action"] == "safe_stop"


@pytest.mark.asyncio
async def test_wait_revision_replay_changed_route_and_policy_recheck(tmp_path):
    from types import SimpleNamespace
    from orchestrator.state import Stage
    from tests.unit.test_runtime_recovery_and_manipulation_status import runtime_fixture
    loop, *_ = runtime_fixture(tmp_path)
    loop._emit = AsyncMock()
    state = loop._state
    status = SimpleNamespace()
    async def deliver(action):
        return await loop._pause_for_guardian_recovery(stage=Stage.GUARDIAN, status=status,
                result_data={"guardian":{"decision":"continue", "action":action}})
    assert await deliver("recover")
    first = dict(state.run_metadata["guardian_recovery_wait"])
    assert await deliver("recover") and loop._emit.await_count == 1
    state.run_metadata["experimental_setup_snapshot"] = {"revision":2}
    assert await deliver("continue") and state.is_paused
    assert await deliver("recover")
    new = state.run_metadata["guardian_recovery_wait"]
    assert first["condition_id"] == new["condition_id"] and first["revision"] != new["revision"]
    loop._record_guardian_gate_snapshot(gate(1, "safe_stop"))
    assert await deliver("continue") and new["status"] == "waiting"
