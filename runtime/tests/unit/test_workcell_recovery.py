"""Reopening a reviewed queue is not authority to dispatch another print."""
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from app import workcell_review as wc
from experiments import removal
from experiments.resource_claims import ClaimStore
from experiments.specimen_queue import Queue
from orchestrator.state import Mode
from tests.unit.test_device_binding import choose
from tests.unit.test_experiment_library import lab  # noqa: F401


URL = "/api/experiments/workcell/recovery"


@pytest.fixture
def restart(lab, tmp_path, monkeypatch, request):
    from app import main
    from device_bridges.lerobot import saved_runs
    from device_bridges.printer_fleet import dispatch

    client, owner = lab
    monkeypatch.setattr(owner, "_paths", replace(owner._paths, memory_root=tmp_path))
    for attr in ("_run_workcell", "_recovered_workcell", "_recovery_revision"):
        monkeypatch.setattr(owner, attr, None, raising=False)
    choose(tmp_path)
    state = owner._state
    state.mode, state.is_paused = Mode.LIVE, True
    route = dict(printer="p", station="printer_left", camera="wrist", task=dict(
        task_id="printer-scale-utm-left", revision=12, mode="planning", target="physical"))
    task = dict(task_id="clear_utm_to_disposal", revision=2, mode="planning", target="physical")
    plan = dict(width=1, limit=2, routes=[route], removal=task)
    scale = dict(profile_id="cas", session_id="new", revision=3)
    snapshot = dict(revision="rev", roles=dict(robot=dict(selected=wc.RS,policy_matches=True),
        printer=dict(policy="fixed",selected="p",allowed=["p"],options=[
            dict(profile_id="p",enabled=True,verified=True,station="printer_left",camera_key="wrist")]),
        utm=dict(selected="utm")))
    tasks = [dict(id=r["task_id"], revision=r["revision"]) for r in (route["task"], task)]
    async def inventory():
        return "live_index", tasks
    async def verified(revision):
        return revision == 2
    monkeypatch.setattr(main.app.state.experiment_devices, "snapshot", lambda: snapshot)
    monkeypatch.setattr(wc.device_capabilities, "_inventory", inventory)
    monkeypatch.setattr(saved_runs, "reviewed_removal", verified)
    monkeypatch.setattr(wc, "scale_binding", lambda _: dict(scale))
    monkeypatch.setattr(owner, "_bound_printer", lambda assignment: None)
    monkeypatch.setattr(dispatch, "snapshot", lambda manager: {"revisions":{"p":"r"}})
    inputs = dict(experiment_devices={"robot":wc.RS}, size=[50]*3, schedule=plan,
                  mtc_task=route["task"], cas_scale=dict(scale,session_id="old"))
    boundary = state.run_metadata["orchestrator_planning_boundary"] = dict(key="boundary")
    spec = dict(specimen_id="s", specimen_size_mm=[50]*3, experiment_devices=inputs["experiment_devices"],
                cas_scale=inputs["cas_scale"], mtc_task=route["task"], printer_profile_id="p",
                fabrication_route=route, active_cam_camera_key="wrist", printer_selection={"revisions":{"p":"r"}})
    state.current_experiment_spec = spec
    removal.issue(state, task)
    state.run_metadata["specimen_pipeline"] = dict(limit=2,width=1,completed=0)
    queue = Queue(tmp_path, state, plan)
    if getattr(request, "param", None) == "preflight":
        wc.bind_run(owner, boundary, inputs)
        ctx = state.run_metadata["_planning_resume_context"] = dict(kind="planning_cycle_series",
            phase="printer_preflight", current_spec=spec, design_constraints={}, cycle_index=1, total_cycles=2)
        queue.wait_for_printer(1, ctx)
        owner._run_workcell = (None, None)
        owner._state = type(state).model_validate_json(state.model_dump_json())
        return NS(client=client, owner=owner, queue=queue, tasks=tasks, scale=scale, snapshot=snapshot, store=None)
    queue.reserve(spec, route, {})
    action = dict(run_id=state.run_id,cycle=0,specimen_id="s",stage="spc",operation="print",attempt=1,digest="d")
    binding = dict(printer_profile_id="p",station="printer_left",camera_key="wrist",resource="printer:p",revision="r")
    store = ClaimStore(tmp_path)
    store.reserve(action, binding)
    store.record(action, {"task_id":"j"})
    packet = dict(specimen_id="s", print_job_id="j", print_result={"published":True},
                  device_assignment=dict(binding,action=action))
    wc.bind_run(owner, boundary, inputs)
    queue.move(1,"printing",packet=packet)
    # No in-memory approvals or process signing key survive a restart.
    owner._run_workcell = (None,None)
    owner._state = type(state).model_validate_json(state.model_dump_json())
    monkeypatch.setattr(removal, "_KEY", b"new-process")
    return NS(client=client, owner=owner, queue=queue, tasks=tasks, scale=scale, snapshot=snapshot, store=store)


def confirmation(data):
    return dict(confirmed=True,transfer_fit_confirmed=True,empty_pan_confirmed=True,
                removal_confirmed=True,revision=data["revision"])


@pytest.mark.parametrize("restart", ["preflight"], indirect=True)
def test_review_preflight_requires_original_intent_and_printer_revision(restart, monkeypatch):
    from device_bridges.printer_fleet import dispatch
    client, owner = restart.client, restart.owner
    data = client.get(URL).json()
    assert data["status"] == "review_required" and not restart.queue.rows()
    ctx = owner._state.run_metadata["_planning_resume_context"]
    ctx["cycle_index"] = 2
    assert client.post(URL, json=confirmation(data)).status_code == 409
    ctx["cycle_index"] = 1
    monkeypatch.setattr(dispatch, "snapshot", lambda manager: {"revisions":{"p":"changed"}})
    assert client.post(URL, json=confirmation(data)).status_code == 409
    monkeypatch.setattr(dispatch, "snapshot", lambda manager: {"revisions":{"p":"r"}})
    assert client.post(URL, json=confirmation(data)).json()["status"] == "ready"
    assert owner._state.is_paused and not restart.queue.rows()
    owner.start.assert_not_called()


@pytest.mark.asyncio
async def test_explicit_reconfirmation_restores_only_bound_queue_without_dispatch(restart):
    owner, client = restart.owner, restart.client
    review = client.get(URL).json()
    assert review["status"] == "review_required" and not review["issues"]
    assert review["scale_reconnected"] and review["schedule"]["limit"] == 2
    assert not removal.authorized(owner._state)
    with pytest.raises(ValueError):
        wc.run_inputs(owner)
    command = confirmation(review)
    assert client.post(URL,json=command,headers={"origin":"https://other.invalid"}).status_code == 403
    for missing in ("confirmed","transfer_fit_confirmed","empty_pan_confirmed","removal_confirmed"):
        assert client.post(URL,json=dict(command,**{missing:False})).status_code == 409
    assert client.post(URL,json=command).json()["status"] == "ready"
    assert client.get(URL).json() == {"status":"ready", "run_id":owner._state.run_id}
    assert client.post(URL,json=command).status_code == 409
    assert wc.run_inputs(owner)["cas_scale"] == restart.scale
    await wc.verify_restored(owner)
    assert owner._state.is_paused and restart.queue.rows()[0]["status"] == "printing"
    restart.queue.move(1,"ready",completion=dict(status="complete", run_id=owner._state.run_id,
                                                 loop_id=0,specimen_id="s",task_id="j"))
    wc.refresh_removal(owner)
    assert removal.authorized(owner._state)
    assert owner._state.current_experiment_spec["cas_scale"] == restart.scale
    owner.start.assert_not_called()


@pytest.mark.asyncio
async def test_refuse_removal_seal_for_an_unqueued_specimen(restart):
    owner, client = restart.owner, restart.client
    assert client.post(URL, json=confirmation(client.get(URL).json())).is_success
    await wc.verify_restored(owner)
    restart.queue.move(1,"ready",completion=dict(status="complete", run_id=owner._state.run_id,
                                                 loop_id=0,specimen_id="s",task_id="j"))
    owner._state.current_experiment_spec["specimen_id"] = "foreign"
    with pytest.raises(ValueError):
        wc.refresh_removal(owner)
    assert not removal.authorized(owner._state)


@pytest.mark.parametrize("fault", ["none", "wrong_proof", "wrong_job_owner", "released", "wrong_bed", "scale_changed"])
def test_restore_waiting_approval_checks_pickup_authority_and_scale_session(restart, fault):
    owner, client = restart.owner, restart.client
    state = owner._state
    packet = restart.queue.rows()[0]["packet"]
    binding = packet["device_assignment"]
    restart.scale["session_id"] = "new" if fault == "scale_changed" else "old"
    restart.store.reconcile(binding["action"], dict(resource=binding["resource"], task_id="j", terminal=True,
                            cleared=True, reserve_pickup=fault != "released"))
    proof = dict(status="complete", run_id=state.run_id, loop_id=0, specimen_id="s",
                 task_id="other" if fault == "wrong_proof" else "j")
    restart.queue.move(1, "ready", completion=proof)
    restart.queue.move(1, "testing")
    restart.queue.move(1, "waiting_approval", resume_stage="manipulation")
    if fault == "wrong_job_owner":
        with restart.store.transaction() as db:
            db.execute("UPDATE cell_owners SET owner='other'")
    if fault == "wrong_bed":
        with restart.store.transaction() as db:
            db.execute("UPDATE cell_owners SET resource='pickup:printer_right'")
    data = client.get(URL)
    if fault == "none":
        assert data.status_code == 200
        assert client.post(URL, json=confirmation(data.json())).is_success
    else:
        assert data.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["printer","session","task","claim"])
async def test_resume_revalidates_after_explicit_operator_confirmation(restart, changed):
    owner, client = restart.owner, restart.client
    await wc.verify_restored(owner)
    command = confirmation(client.get(URL).json())
    assert client.post(URL,json=command).is_success
    if changed == "printer":
        restart.snapshot["revision"] = "other"
    elif changed == "session":
        restart.scale["session_id"] = "other"
    elif changed == "task":
        restart.tasks[0]["revision"] += 1
    else:
        with restart.store.transaction() as db:
            db.execute("UPDATE claims SET status='released'")
    with pytest.raises(ValueError):
        await wc.verify_restored(owner)
    with pytest.raises(ValueError):
        wc.run_inputs(owner)


@pytest.mark.parametrize("change", ["task","scale","boundary","run","mode","queue","job","printer","session","released"])
def test_changed_recovery_requires_new_verification(restart, change):
    owner, client = restart.owner, restart.client
    command = confirmation(client.get(URL).json())
    if change == "task":
        restart.tasks[0]["revision"] += 1
    elif change == "scale":
        restart.scale["revision"] += 1
    elif change == "boundary":
        owner._state.run_metadata["orchestrator_planning_boundary"]["key"] = "other"
    elif change == "run":
        owner._state.run_id = "other"
    elif change == "mode":
        owner._state.mode = Mode.TEST
    elif change == "queue":
        restart.queue.move(1,"ready",completion={"task_id":"different"})
    elif change == "job":
        with restart.store.transaction() as db:
            db.execute("UPDATE claims SET task_id='different'")
    elif change == "released":
        with restart.store.transaction() as db:
            db.execute("UPDATE claims SET status='released'")
    elif change == "printer":
        restart.snapshot["revision"] = "different"
    else:
        restart.scale["session_id"] = "changed"
    assert client.post(URL,json=command).status_code == 409
    with pytest.raises(ValueError):
        wc.run_inputs(owner)
    owner.start.assert_not_called()
