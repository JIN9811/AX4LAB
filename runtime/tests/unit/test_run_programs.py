import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from app import run_programs as rp
from experiments.workcell import Busy, Workcell, _identity
from orchestrator.state import OrchestratorState


def saved():
    state = OrchestratorState(run_id="old", experiment_id="exp", mode="live", stage="vision",
                              current_experiment_spec={"specimen_id":"p"}, is_paused=True)
    state.run_metadata.update(backend=dict(name="vllm"), models={
        role: dict(primary="endpoint:local-main", endpoint_id="local-main", served_model="model-A")
        for role in ("worker", "orchestrator")})
    return state


def model_set(state):
    seen = set()
    client = NS(refresh_serving=AsyncMock(), is_serving=seen.__contains__)
    async def load(ref):
        seen.add(ref)
        return {"ok": True}
    @asynccontextmanager
    async def lease(op):
        assert op == "load"
        yield
    current = dict(id="local-main", provider="vllm", model="model-A", management_id="main")
    endpoints = NS(lifecycle=lease, public=lambda:{"endpoints":[current]})
    c = NS(_deps=NS(agent_context=NS(active_backend="vllm", primary_backends={"vllm":client})),
           _runtime_profile=lambda: dict(models=state.run_metadata["models"]), load_runtime_model=AsyncMock(side_effect=load))
    return NS(controller=c, _llm_connections=lambda:endpoints), current


@pytest.mark.asyncio
async def test_load_only_missing_once():
    state = saved()
    services, item = model_set(state)
    assert not (await rp.models(services, state, None))["ready"]
    c = services.controller
    c.load_runtime_model.assert_not_awaited()
    assert (await rp.models(services, state, lambda:None))["ready"]
    assert (await rp.models(services, state, lambda:None))["ready"]
    c.load_runtime_model.assert_awaited_once_with("endpoint:local-main")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["role","backend","registration","unmanaged","controller"])
async def test_changed_binding_never_loads(change):
    state = saved()
    services, item = model_set(state)
    c = services.controller
    if change == "role":
        c._runtime_profile = lambda: {"models": {}}
    if change == "backend":
        c._deps.agent_context.active_backend = "other"
    if change == "registration":
        item["model"] = "different"
    if change == "unmanaged":
        item["management_id"] = ""
    def guard():
        if change == "controller":
            raise ValueError("changed")
    try:
        answer = await rp.models(services, state, guard)
        assert not answer["ready"]
    except ValueError:
        pass
    c.load_runtime_model.assert_not_awaited()


@pytest.mark.asyncio
async def test_camera_requires_live_image_and_never_restarts_running():
    calls = []
    bridge = NS(status=lambda:dict(status="running" if calls else "stopped"),
                start=lambda:calls.append("start"), frame=lambda:dict(ok=True, runtime_status="running",
                    frame_available=True, frame_timestamp=125, data_url="data:image/jpeg;base64,a"))
    assert not (await rp.camera(bridge, None))["ready"] and not calls
    assert (await rp.camera(bridge, lambda:None))["ready"]
    bridge.frame = lambda: dict(ok=False)
    assert not (await rp.camera(bridge, None))["ready"]
    assert calls == ["start"]


def devices(connected):
    return dict(controller=dict(connected=connected,enabled=connected,interrupted=False),
                planning=dict(connected=connected,revision_current=connected,bed_revision_current=connected,state="connected"),
                workcell=dict(connected=True),tasks=dict(connected=False),vision=dict(connected=False))


def test_auxiliary_start_never_powers_or_resets_robot():
    rows = devices(False)
    assert rp.missing_service(rows) is None
    rows["workcell"]["connected"] = False
    assert rp.missing_service(rows) == "workcell"
    rows = devices(True)
    assert rp.missing_service(rows) == "tasks"
    rows["tasks"] = dict(connected=True, status={"backend":dict(environment="physical", mode="planning",
                             connected=True, research_binding=1, busy=False, recovery_required=False)})
    assert rp.missing_service(rows) == "vision"
    rows["controller"]["interrupted"] = True
    assert rp.missing_service(rows) is None
    rows["controller"]["interrupted"] = False
    rows["tasks"]["status"]["active_run"] = "busy"
    assert rp.missing_service(rows) is None


def test_no_ownership_bypass_or_release(tmp_path):
    state = saved()
    cell = Workcell(tmp_path)
    owner, key = _identity(state)
    state.run_metadata["workcell"] = dict(**key, id="eqp", operation="measure", status="completed")
    with cell.transaction() as db:
        cell._schema(db)
        db.execute("INSERT INTO cell_steps(id,owner,operation,status,session) VALUES('eqp',?,'measure','completed','flow')", (owner,))
        db.executemany("INSERT INTO cell_owners(resource,owner) VALUES(?,?)", [("utm_platen",owner), ("robot:rs",owner)])
    with pytest.raises(Busy):
        cell.begin_manual("rs.service.start")
    for forbidden in ("planning", "reset", "start", "can", "tasks/../planning"):
        with pytest.raises(Busy):
            cell.begin_support(state, forbidden)
    entry = cell.begin_support(state, "workcell")
    with pytest.raises(Busy):
        cell.begin_support(state, "vision")
    assert cell.record_manual(entry, {"success": True}, synchronous=True)
    assert "utm_platen" in cell.occupied()
    state.run_id="other"
    with pytest.raises(Busy):
        cell.begin_support(state, "workcell")


@pytest.mark.parametrize("changed", ["none","plan","snapshot","backend","roles","bound"])
def test_resume_role_bindings_require_two_matching_snapshots(changed):
    from copy import deepcopy
    state = saved()
    role_map = state.run_metadata.pop("models")
    runtime = dict(backend=dict(name="vllm"),models=role_map)
    snap = dict(runtime=runtime,state=state.model_dump(mode="json"))
    doc = dict(snapshot=snap,plan=deepcopy(snap))
    if changed == "plan":
        doc["plan"]["runtime"]["models"]["worker"]["endpoint_id"]="other"
    if changed == "snapshot":
        snap["state"]["run_id"]="another"
    if changed == "backend":
        runtime["backend"]["name"]="other"
    if changed == "roles":
        doc["plan"].pop("runtime")
    if changed == "bound":
        state.run_metadata["models"]={}
    if changed == "none":
        assert rp.recovered_models(state,doc)==role_map
        assert "models" not in state.run_metadata
    else:
        with pytest.raises((ValueError,KeyError)):
            rp.recovered_models(state,doc)
