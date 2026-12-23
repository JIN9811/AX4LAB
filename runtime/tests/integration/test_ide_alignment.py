"""Runtime IDE launch contracts; isolated module files and no device calls."""
import asyncio
from copy import deepcopy
import pytest
from tests.integration.test_agent_execution_graph_api import module_api as module_api
from tests.integration.test_orchestrator_setup_loop import actual_controller as actual_controller
from graphs.schema import GraphConfig
from orchestrator.state import Mode


def test_revision_conflict_precedes_launch(module_api, monkeypatch):
    client, app, controller, guard, root = module_api
    async def no_start(**kwargs):
        pytest.fail("Stale IDE must not start")
    monkeypatch.setattr(controller, "start", no_start)
    url = "/api/graphs/atr_closed_loop"
    current = client.get(url).json()
    assert current.get("graph_digest")
    assert "design" in current["module_digests"]
    params = {"expected_graph_digest": current["graph_digest"],
              "expected_module_digests": current["module_digests"]}
    assert client.post(url+"/run", json={**params, "expected_graph_digest":"0"*64}).status_code == 409
    path = root / "design/module.yaml"
    path.write_text(path.read_text() + "\n# different revision\n")
    assert client.post(url+"/run", json=params).status_code == 409
    assert guard.physical_call_count == 0


@pytest.mark.asyncio
async def test_start_admission_includes_pending_and_planning(actual_controller, monkeypatch):
    controller, _ = actual_controller
    entered, release = asyncio.Event(), asyncio.Event()
    async def delay():
        if entered.is_set():
            return {"ok":False, "message":"second call reached preflight"}
        entered.set()
        await release.wait()
        return {"ok":False, "message":"fixture"}
    monkeypatch.setattr(controller,"_plc_service_start_rejection",delay)
    first = asyncio.create_task(controller.start(mode=Mode.TEST))
    try:
        await asyncio.wait_for(entered.wait(),2)
        second = await controller.start(mode=Mode.TEST)
        assert second["message"] == "Run already active."
        assert controller.snapshot()["is_running"]
    finally:
        release.set()
        await first
    assert not controller.snapshot()["is_running"]
    monkeypatch.setattr(controller, "_planning_handoff_task", asyncio.current_task())
    assert (await controller.start(mode=Mode.TEST))["message"] == "Run already active."


@pytest.mark.asyncio
async def test_background_handoff_keeps_its_own_reservation(actual_controller, monkeypatch):
    controller, _ = actual_controller
    entered, release = asyncio.Event(), asyncio.Event()

    async def delay():
        entered.set()
        await release.wait()
        return {"ok": False, "message": "fixture preflight"}

    monkeypatch.setattr(controller, "_plc_service_start_rejection", delay)
    monkeypatch.setattr(controller, "planning_snapshot", lambda: {})
    result = await controller._start_planning_handoff_background(goal="check", constraints={})
    assert result["ok"]
    task = controller._planning_handoff_task
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert not controller._run_starting
        assert controller.snapshot()["is_running"]
        assert (await controller.start(mode=Mode.TEST))["message"] == "Run already active."
    finally:
        release.set()
        await task
    assert not controller.snapshot()["is_running"]


def test_stage_attachment_and_duplicate_owner(module_api):
    client, app, _, _, _ = module_api
    data = client.get("/api/graphs/atr_closed_loop").json()["graph"]
    config = GraphConfig.model_validate(data)
    assert not app._runtime_graph_compiler(config).validate()
    design = next(n for n in config.nodes if n.stage == "design")
    config.nodes.append(design.model_copy(update={"stage":"design_2","id":"design_2"}))
    config.stage_dispatch["design_2"]="design_2"
    assert any("duplicate executable handler" in e for e in app._runtime_graph_compiler(config).validate())
    graph = deepcopy(data)
    graph["nodes"] = [n for n in graph["nodes"] if n["id"]!="design"]
    del graph["stage_dispatch"]["design"]
    graph["edges"] = [e for e in graph["edges"] if e.get("metadata",{}).get("runtime_edge")
                      or "design" not in (e["source"],e["target"])]
    url = "/api/graphs/atr_closed_loop/attach-stage"
    body = {"graph":graph,"node":design.model_dump(mode="json")}
    response = client.post(url,json=body)
    assert response.status_code==200, response.text
    draft = GraphConfig.model_validate(response.json()["graph"])
    assert not app._runtime_graph_compiler(draft).validate()
    assert client.post(url,json={**body, "graph":data}).status_code==409


def test_plan_only_does_not_activate_other_edits(module_api):
    client, _, _, _, root = module_api
    url = "/api/modules/knowledge"
    draft = client.get(url).json()["module"]
    label = draft["module"]["label"]
    draft["module"]["label"]="Unrelated local edits"
    response = client.put(url, json={"module":draft, "owner_plan_only":True, "activate":True})
    assert response.json()["ok"]
    assert client.get(url).json()["module"]["module"]["label"]==label

def test_save_does_not_acknowledge_foreign_module_changes(module_api, monkeypatch, tmp_path):
    client, app, controller, guard, root = module_api
    configs = tmp_path / "graphs"
    configs.mkdir()
    graph_id = "atr_closed_loop"
    config = configs / f"{graph_id}.yaml"
    config.write_bytes(app._graph_config_path(graph_id).read_bytes())
    monkeypatch.setattr(app, "RUNTIME_GRAPH_CONFIG_ROOT", configs)
    monkeypatch.setattr(app, "RUNTIME_GRAPH_VERSION_ROOT", tmp_path / "graph-versions")
    url = "/api/graphs/" + graph_id
    before = client.get(url).json()
    payload = {"graph": before["graph"], "expected_graph_digest": before["graph_digest"],
               "expected_module_digests": before["module_digests"]}
    path = root / "design/module.yaml"
    path.write_text(path.read_text() + "\n# changed by another operator\n")
    assert client.put(url, json=payload).status_code == 409
    assert not (tmp_path / "graph-versions").exists()
    assert guard.physical_call_count == 0


@pytest.mark.asyncio
async def test_busy_planning_preserves_handoff_response(actual_controller, monkeypatch):
    controller, _ = actual_controller
    monkeypatch.setattr(controller, "_planning_handoff_task", asyncio.current_task())
    monkeypatch.setattr(controller, "planning_snapshot", lambda: {"status": "in progress"})
    result = await controller._start_planning_handoff_background(goal="check", constraints={})
    assert result["message"] == "Planning handoff already active."
    assert result["session"] == {"status": "in progress"}

@pytest.mark.asyncio
async def test_foreground_handoff_excludes_parallel_start(actual_controller, monkeypatch):
    controller, _ = actual_controller
    entered, release = asyncio.Event(), asyncio.Event()

    async def delay():
        if not entered.is_set():
            entered.set()
            await release.wait()
        return {"ok": False, "message": "fixture preflight"}

    monkeypatch.setattr(controller, "_plc_service_start_rejection", delay)
    first = asyncio.create_task(controller._handoff_planning_to_design(goal="check", constraints={}))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert (await controller.start(mode=Mode.TEST))["message"] == "Run already active."
    finally:
        release.set()
        await first
    assert not controller.snapshot()["is_running"]
