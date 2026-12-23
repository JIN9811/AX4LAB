"""No device I/O. The native owner and a distinct incident-bound operator must both agree."""
from types import SimpleNamespace as NS
import pytest
from orchestrator.state import Mode, OrchestratorState, Stage


def example():
    state = OrchestratorState(run_id="r", experiment_id="e", stage=Stage.ERROR, mode=Mode.LIVE, is_paused=True,
                              current_experiment_spec=dict(specimen_id="sample"))
    state.run_metadata["mtc_execution"] = {"robot_run_id":"x", "status":"SUCCEEDED"}
    incident = {"fault":"no response", "timestamp":7, "pid":5}
    return state, incident


@pytest.mark.parametrize("change", ["new_fault", "resume", "stopped", "lost", "empty", "hands", "support", "attending", "actor", "dry", "refused", "missing"])
def test_no_physical_recovery_without_same_evidence_and_two_distinct_decisions(change):
    from app import hold_review as hr
    s, fault = example()
    req = dict(version="b"*64, incident=hr.identity(s, "b"*64, fault), empty=True, hands=True, support=True,
               attending=True, restore_hold=True)
    choice = dict(status="accepted", llm_used=True, scope_valid=True, call_id="real-id",
                  owner="manipulation_agent", proposal_id="approved",
                  request=dict(tool="recover_rs_hold", arguments=dict(proposal_id="approved")))
    if change in {"hands","support","empty","attending"}: req[change]=False
    if change=="lost":s.run_metadata["mtc_execution"]["robot_run_id"]="other"
    if change=="new_fault":fault["timestamp"]+=1
    if change=="stopped":s.safe_stop_requested=True
    if change=="resume":s.is_paused=False
    if change=="actor":choice["owner"]="another"
    if change=="dry":choice["llm_used"]=False
    if change=="refused":choice["request"]["tool"]="return_to_owner"
    if change=="missing":choice.pop("call_id")
    assert not hr.authorized(s, hr.Approval(**req), fault, choice)


def test_scoped_operator_confirmation_and_native_decision():
    from app import hold_review as hr
    s, fault = example()
    req = hr.Approval(version="b"*64, incident=hr.identity(s,"b"*64,fault), empty=True, hands=True,
                      support=True, attending=True, restore_hold=True)
    assert hr.authorized(s, req, fault, dict(status="accepted",llm_used=True, scope_valid=True,call_id="ok",
        owner="manipulation_agent",proposal_id="accepted",
        request=dict(tool="recover_rs_hold", arguments=dict(proposal_id="accepted"))))


@pytest.mark.asyncio
@pytest.mark.parametrize("attempted", [[], ["torque-off"]])
async def test_reservation_effects_require_evidence(tmp_path, monkeypatch, attempted):
    from app import hold_review as hr
    from agents.manipulation import decision
    from device_bridges.lerobot import hold_recovery as adapter
    from unittest.mock import AsyncMock, Mock
    s, fault = example()
    s.current_experiment_spec["experiment_devices"] = {"robot": "rebot_b601_rs"}
    req = hr.Approval(version="b"*64, incident=hr.identity(s,"b"*64,fault), empty=True, hands=True,
                      support=True, attending=True, restore_hold=True)
    packet = dict(controller=fault, version=req.version, measurement={}, transfer="x")
    choice = dict(status="accepted",llm_used=True, scope_valid=True,call_id="ok",
        owner="manipulation_agent",proposal_id="accepted",
        request=dict(tool="recover_rs_hold", arguments=dict(proposal_id="accepted")))
    (tmp_path / "r").mkdir()
    cell = Mock()
    cell.reserve_hold_recovery.return_value = "rs-support"
    monkeypatch.setattr(hr, "inspect", AsyncMock(return_value=packet))
    monkeypatch.setattr(hr, "idle", lambda _:True)
    monkeypatch.setattr(hr, "Workcell", lambda _:cell)
    monkeypatch.setattr(decision, "select_manipulation_tool", AsyncMock(return_value=choice))
    monkeypatch.setattr(adapter, "recover", Mock(side_effect=adapter.RecoveryError(dict(
        attempted=attempted, status="unverified" if attempted else "blocked", reason="unavailable", step="test"))))
    paths=NS(memory_root=tmp_path)
    c=NS(_state=s, _execution_context_for_owner=lambda *_:None,
         _deps=NS(run_root=tmp_path, agent_context=NS(paths=paths)))
    services=NS(controller=c, _lerobot_bridge=lambda:NS(rebot_provider=None),
                _plc_bridge_service=lambda:NS(status=lambda:dict(safety_state="normal", connection_state="online")))
    with pytest.raises(adapter.RecoveryError):
        await hr.submit(services, "r", req)
    if attempted:
        cell.record_manual.assert_not_called()
    else:
        cell.record_manual.assert_called_once_with("rs-support", {"not_dispatched":True})
    assert s.is_paused
