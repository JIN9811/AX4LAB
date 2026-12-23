"""Late empty-return evidence is a review input, never a physical retry."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
import pytest

from agents.core.orchestrator import error_recovery as errors
from agents.core.orchestrator.agent import OrchestratorAgent
from agents.equipment.agent import LabEquipmentAgent
from app import late_observation as late, scene_recovery as scene, saved_runs
from device_bridges.lerobot import saved_runs as bridge
from tests.unit.test_pre_staged_review_binding import (
    reviewed, position, request_pickup, save_observation_failure, fleet,  # noqa: F401
)
from tests.unit.test_error_review import mock

pytestmark = pytest.mark.usefixtures("handoff_no_external")


async def held(fleet, monkeypatch, tmp_path, action="reobserve"):
    """Reproduce late proof without replacing the archived MAN result."""
    owner = await reviewed(fleet, monkeypatch, "left")
    source = await request_pickup(await position(fleet, owner._state), monkeypatch)
    ident = save_observation_failure(owner, source, tmp_path)
    rid = owner._state.run_id
    checkpoint = tmp_path / rid / "recovery/return_review.json"
    state, _, plan = scene.load(tmp_path, rid, returned=True)
    owner._state = state
    m = state.run_metadata
    checkpoint.unlink()  # only the fixture's first, immediate proof
    receipt = m["mtc_execution"]["receipt"]
    proof = receipt.pop("observation_return_proof")
    receipt["finished_at"] = "2024-01-02T03:04:05"
    console = dict(receipt, observation_return_proof=proof, events=[
        dict(node_id="observe", status="FAILURE", message="no candidate", motion_outcome=dict(phase="empty_home"))])
    receipt["first_failure"] = bridge.first_failure(console)
    gate = m["guardian_gates"][0]
    diagnostics = dict(manipulation_agent=dict(status="FAILED"))
    monkeypatch.setattr(errors, "inspect_owners", AsyncMock(return_value=diagnostics))
    original = await errors.review(mock("reconcile"), state, gate)
    assert original["status"] == "reviewed" and not original["capability"]
    ctx = mock(action)
    ctx.paths = NS(memory_root=tmp_path/"memory")
    owner._deps = NS(run_root=tmp_path, agent_context=ctx, orchestrator_agent_name="orchestrator_agent",
                     agent_registry=NS(get=lambda name: OrchestratorAgent()))
    owner._planning_handoff_active = lambda: False
    owner._planning_request_lock = asyncio.Lock()
    owner._admitting_execution = False
    owner._run_starting = False
    owner._set_planning_handoff_task = Mock(side_effect=AssertionError("No task admission"))
    owner.planning_snapshot = lambda: deepcopy(plan)
    owner.snapshot = lambda: dict(state=state.model_dump(mode="json"), is_running=False)
    latest = Mock(return_value=None)
    monkeypatch.setattr(LabEquipmentAgent, "_runtime_service", staticmethod(lambda ctx: NS(latest=latest)))
    from app import workcell_release
    monkeypatch.setattr(workcell_release, "cell_for", lambda c: NS(closures=lambda: {}))
    history = [dict(id=ident)]
    calls = []

    async def get(method, path, target):
        assert method == "GET" and target == "physical" and path in ("/runs/" + ident, "/runs")
        calls.append(path)
        return dict(runs=history) if path == "/runs" else deepcopy(console)
    monkeypatch.setattr(bridge, "_request", get)
    return NS(owner=owner, record=console, history=history, path=checkpoint, rid=rid, original=original,
              context=ctx, receipt=receipt, calls=calls, latest=latest, meta=m)


async def test_refresh_preserves_failure_rechecks_owners_and_prepares_only(fleet, monkeypatch, tmp_path):
    f = await held(fleet, monkeypatch, tmp_path)
    old = deepcopy(f.receipt)
    result = await late.attach(f.owner, f.rid)
    assert result["status"] == "review_required" and result["actuation_performed"] is False
    assert result["robot_run_id"] == f.record["id"] and f.receipt == old
    assert f.meta["error_reviews"][0] == f.original
    assert f.meta["latest_error_review"]["action"] == "reobserve"
    assert f.meta["return_review_wait"]["placement"]["placement_id"] == result["placement_id"]
    restored, row, _ = scene.load(tmp_path, f.rid, returned=True)
    assert restored.run_metadata["mtc_execution"]["receipt"] == old
    assert row["review"] == f.meta["latest_error_review"] and row["observation_return_proof"] == f.record["observation_return_proof"]
    assert not f.path.with_suffix(".claim").exists() and not f.meta.get("scene_retry")
    assert f.calls == ["/runs/" + f.record["id"], "/runs"] * 2
    assert f.latest.call_count == 2
    with pytest.raises(ValueError):
        await late.attach(f.owner, f.rid)
    f.context.complete.assert_awaited_once()
    f.owner._set_planning_handoff_task.assert_not_called()


@pytest.mark.parametrize("change", [
    "no_proof", "wrong_job", "moved", "events", "proof_changed", "journal_changed", "state_changed",
    "claim", "no_reobserve", "equipment_active", "older_gate", "receipt", "target",
])
async def test_late_proof_cannot_replace_changed_evidence(fleet, monkeypatch, tmp_path, change):
    f = await held(fleet, monkeypatch, tmp_path, "reconcile" if change == "no_reobserve" else "reobserve")
    if change == "no_proof":
        del f.record["observation_return_proof"]
    elif change == "wrong_job":
        f.history[0]["id"] = "1"*32
    elif change == "moved":
        f.record["attachment"] = "sample"
    elif change == "events":
        f.record["events"][0]["message"] = "different trace"
    elif change == "claim":
        f.path.with_suffix(".claim").write_text("used")
    elif change == "equipment_active":
        f.latest.return_value = dict(status="started")
    elif change == "older_gate":
        f.meta["latest_error_review"]["evidence"]["gate_id"] = "prior"
    elif change == "receipt":
        f.record["research"] = dict(f.record["research"], run_id="different")
    elif change == "target":
        f.record["execution_target"] = "isaac"
    elif change in {"proof_changed", "journal_changed", "state_changed"}:
        original = f.context.complete
        async def race(*args, **kwargs):
            if change == "proof_changed":
                f.record["observation_return_proof"] = "b"*64
            elif change == "journal_changed":
                with (tmp_path / f.rid / "guardian_events.jsonl").open("a") as out:
                    out.write("{}\n")
            else:
                f.owner._state.current_experiment_spec["specimen_id"] = "replacement"
            return await original(*args, **kwargs)
        f.context.complete = race
    with pytest.raises(ValueError):
        await late.attach(f.owner, f.rid)
    assert not f.path.exists() and "return_review_wait" not in f.meta
    assert f.meta["latest_error_review"]["action"] == "reconcile"
    f.owner._set_planning_handoff_task.assert_not_called()


async def test_immediate_proof_capture_uses_equipment_owner_and_diagnostics(fleet, monkeypatch, tmp_path):
    f = await held(fleet, monkeypatch, tmp_path)
    f.receipt["observation_return_proof"] = f.record["observation_return_proof"]
    review = await errors.review(f.context, f.owner._state, f.meta["guardian_gates"][0])
    assert review["action"] == "reobserve" and review["evidence"]["device_owners"]
    saved_runs.capture(f.owner)
    assert f.path.exists()
    assert f.meta["return_review_wait"]["review"] == review
    f.latest.assert_called_once_with(run_id=f.rid)
    altered = deepcopy(review)
    altered["evidence"]["device_owners"]["manipulation_agent"]["status"] = "other"
    with pytest.raises(ValueError):
        scene.verify_proposal(f.owner._state, altered)


async def test_retry_reconstructs_diagnostic_from_console_not_arbitrary_field(fleet, monkeypatch, tmp_path):
    f = await held(fleet, monkeypatch, tmp_path)
    record = f.meta["mtc_execution"]
    proof = f.record["observation_return_proof"]
    status = dict(backend=dict(ready=True, busy=False, connected=True, environment="physical",
        mode="planning", recovery_required=False, execution_recovery=dict(state="ready", home_hold=True)))
    original = bridge._request
    async def read(method, path, target):
        return status if path == "/status" else await original(method, path, target)
    monkeypatch.setattr(bridge, "_request", read)
    monkeypatch.setattr(bridge, "_check_pickup_task", AsyncMock())
    await scene.review_console(record, observation=proof)
    f.record["first_failure"] = f.receipt["first_failure"]
    f.record["events"].clear()
    with pytest.raises(ValueError):
        await scene.review_console(record, observation=proof)
