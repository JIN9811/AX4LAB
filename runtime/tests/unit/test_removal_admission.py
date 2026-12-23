"""An unavailable owner must not create a fictitious failed robot execution."""
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock

import pytest

from app import platen_return as resume
from device_bridges.lerobot import saved_runs as bridge
from experiments import task_admission
from orchestrator.state import OrchestratorState, Mode
from orchestrator.step_receipt import StepReceipt
from utils.utm_clear_cycle import TASK_ID, scope


def setup(legacy=False):
    state = OrchestratorState(run_id="r", experiment_id="e", mode=Mode.LIVE)
    task = dict(task_id="utm-pick-auto", revision=2, target="physical", mode="planning")
    state.current_experiment_spec = dict(specimen_id="s", removal=task)
    research = dict(run_id="r", experiment_id="e", specimen_id="s", loop_id="loop-0", print_job_id="12")
    receipt = bridge._planning_refusal(bridge._OWNER_UNAVAILABLE, "console_rejected")
    if legacy:
        receipt = dict(ok=False, status="UNKNOWN", failure_code="MTC_STATUS_REVIEW_REQUIRED",
                       message="409: " + bridge._OWNER_UNAVAILABLE, robot_run_id=None)
    old = dict(research=research, runtime_mode="live", dry_run=False, confirm_live_execute=True,
               mtc_task=task, receipt=receipt, status=receipt["status"])
    clear = dict(**scope(state), task_id=TASK_ID, session_id="clear", state="error",
                 success=False, failure_code="RS_REMOVAL_EVIDENCE_REQUIRED", task_failure=deepcopy(receipt))
    transfer = dict(research=research, robot_run_id="a"*32, mtc_task=dict(task_id="printer-scale-utm-left"),
                    receipt=dict(ok=True, research=dict(research,target="physical"), robot_run_id="a"*32,
                                 status="SUCCEEDED"))
    state.run_metadata.update(mtc_execution=transfer, mtc_clear_execution=old, utm_clear_execution=clear)
    return state, old, clear


@pytest.mark.parametrize("change", ["ok","legacy","timeout","different_409","id","started","command","wrong_scope"])
def test_workcell_only_refuses_a_typed_non_start(tmp_path, change):
    state, old, clear = setup(change in {"legacy","timeout","different_409"})
    if change in {"timeout","different_409"}:
        old["receipt"]["message"] = clear["task_failure"]["message"] = (
            "409: worker busy" if change=="different_409" else "gateway timeout")
    if change == "id": old["robot_run_id"] = "b"*32
    if change == "started": old["receipt"]["started_at"] = "recent"
    if change == "command": old["confirm_live_execute"] = False
    if change == "wrong_scope": clear["specimen_id"] = "other"
    assert task_admission.declined(state, legacy=True) == (change in {"ok","legacy"})
    step = StepReceipt(state, "manipulation", NS(memory_root=None), tmp_path)
    step.ticket = dict(operation="remove")
    step.cell = Mock()
    step._record = Mock()
    step.end("unknown", {"utm_clear_execution":clear})
    status = "refused" if change=="ok" else "unknown"
    assert step.cell.finish.call_args.args[1] == step._record.call_args.args[0] == status


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["refused","legacy","busy","new_run","prior","changed","unresolved","not_ready","no_home"])
async def test_read_only_first_dispatch_review_requires_same_console_and_latest_transfer(monkeypatch, change):
    state, old, clear = setup(change=="legacy")
    transfer = state.run_metadata["mtc_execution"]
    rows = [dict(id="a"*32, status="SUCCEEDED")]
    proof = dict(transfer_id=transfer["robot_run_id"], task=old["mtc_task"], declined_step=dict(id="step"))
    backend = dict(ready=True, busy=False, connected=True, mode="planning", environment="physical",
                   recovery_required=False, execution_recovery=dict(state="ready", home_hold=True))
    actual = deepcopy(transfer["receipt"])
    if change == "new_run": rows.insert(0, dict(id="b"*32, status="SUCCEEDED"))
    if change == "prior": rows.append(dict(research=actual["research"],task_id="utm-pick-auto"))
    if change == "busy": backend["busy"] = True
    if change == "changed": actual["status"] = "FAILED"
    if change == "unresolved": backend["unresolved"] = True
    if change == "not_ready": backend["ready"] = False
    if change == "no_home": backend["execution_recovery"]["home_hold"] = False

    async def read(method, path, target):
        assert method == "GET" and target == "physical"
        return {"/runs":{"runs":rows}, "/status":{"backend":backend}}[path]

    monitor=AsyncMock(return_value=actual)
    monkeypatch.setattr(bridge, "_request", read)
    monkeypatch.setattr(bridge, "_call", monitor)
    if change in {"refused","legacy"}:
        assert await resume.robot_check(state, proof)
    else:
        with pytest.raises(ValueError):
            await resume.robot_check(state, proof)
    assert all(c.args[0]=="status" for c in monitor.await_args_list)


def test_non_start_is_never_a_global_permission():
    s, *_ = setup()
    s.run_metadata["removal_admission"]={"step":"step"}
    with task_admission.admitted(s):
        assert task_admission.active(s)["step"] == "step"
        with pytest.raises(ValueError):
            task_admission.active(s.model_copy(deep=True))
    assert task_admission.active(s) is None
