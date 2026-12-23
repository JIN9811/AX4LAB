"""A queue ticket alone never establishes that a printer received a job."""
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from app import specimen_resume
from orchestrator.state import AgentRuntimeStatus, Stage
from experiments.resource_claims import ClaimStore
from tests.unit.test_bambu_existing_specimen import fleet  # noqa: F401
from tests.unit.test_specimen_queue_receipt import evaluate
from tests.unit.test_scoped_specimen_resume import fixture

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


async def failed(tmp_path, fleet):
    fleet.bed_clear_memory().path.unlink()
    fleet.mqtt_client.home_flag = 3  # Partial axis report still refuses before dispatch.
    evaluation, finish = await evaluate(fleet)
    item = finish().data["specimen_result"]
    bridge = evaluation["bridge_result"]
    from utils.agent_artifact_archive import _file_candidates
    assert not any(".autoejection.runtime_paths" in name for name, _ in _file_candidates(item))
    controller, original, tasks = fixture(tmp_path)
    folder = tmp_path / "run/runtime/loops/loop-000001/specimen_agent/attempt-000001"
    folder.parent.mkdir(parents=True)
    original.rename(folder)
    controller._paths = SimpleNamespace(memory_root=fleet.memory_root)
    state = controller._state
    state.run_id, state.loop_count, state.experiment_id = "run", 0, evaluation["experiment_id"]
    state.agent_status["specimen_agent"] = AgentRuntimeStatus(success=False, run_id="run", loop_id=0)
    state.current_experiment_spec = {"specimen_id":"sample","existing_specimen":True,"printer_profile_id":"bench"}
    state.run_metadata["_planning_resume_context"].update(
        current_spec=deepcopy(state.current_experiment_spec),cycle_index=1,total_cycles=1)
    path = folder / "manifest.json"
    m = json.loads(path.read_text())
    m.update(run_id="run",loop_index=0,specimen_id="sample")
    path.write_text(json.dumps(m))
    def event(kind, name, data):
        return dict(event=kind,payload=dict(tool=name,data=data))
    events = [event("tool_started","experiment.evaluate",{}),
              event("tool_started","printer.prepare",{}),
              event("tool_result","printer.prepare",deepcopy(bridge)),
              event("tool_result","experiment.evaluate",deepcopy(evaluation)),
              dict(event="agent_finished",payload=dict(status="failed"))]
    return controller, folder, events, tasks


@pytest.mark.parametrize("damage",["none","unknown","task","counterfeit","moved","lost","unrecorded","partial"])
async def test_only_durable_no_send_can_reenter_owner(tmp_path, fleet, damage):
    c, folder, events, tasks = await failed(tmp_path, fleet)
    response = events[2]["payload"]["data"]
    if damage == "unknown":
        response["published"] = None
    if damage == "task":
        response["dispatch_receipt"]["task_id"] = "unexpected"
    if damage == "counterfeit":
        response["device_assignment"]["action"]["digest"] = "0"*64
    if damage == "moved":
        c._state.current_experiment_spec["printer_profile_id"] = "different"
    if damage == "lost":
        events.pop(3)
    if damage == "unrecorded":
        with ClaimStore(fleet.memory_root).transaction() as db:
            db.execute("UPDATE claims SET status='reconciliation_required'")
    if damage == "partial":
        response.pop("dispatch_receipt")
    if damage != "lost":
        events[3]["payload"]["data"]["bridge_result"] = deepcopy(response)
    (folder/"events.jsonl").write_text("".join(json.dumps(e)+"\n" for e in events))
    r=await specimen_resume.resume(c)
    assert r["ok"] == (damage=="none"), r
    if tasks:
        await tasks[0]
        assert r["run_id"]=="run" and r["cycle_index"]==1
        c._run_planning_specimen_stage.assert_awaited_once()
    else:
        assert damage!="none"
        c._run_planning_specimen_stage.assert_not_awaited()
    assert not fleet.mqtt_client.command


async def test_live_progress_records_refusal_without_marking_a_job_complete(tmp_path, fleet):
    from orchestrator.step_receipt import StepReceipt
    from tests.integration.test_supplied_workcell import admitted
    fleet.bed_clear_memory().path.unlink()
    fleet.mqtt_client.home_flag = 3  # Partial axis report still refuses before dispatch.
    evaluation, finish = await evaluate(fleet)
    result = finish()
    path = tmp_path / "run"
    receipt = StepReceipt(admitted(fleet), "specimen", None, path)
    receipt.start()
    receipt.end("unknown", result.data)
    record = json.loads((path / "workcell.jsonl").read_text().splitlines()[-1])
    assert record["status"] == "refused" and record["not_dispatched"]
    assert record["printer_profile_id"] == "bench" and record["failure_code"] == result.data["failure_code"]
    assert not fleet.mqtt_client.command
