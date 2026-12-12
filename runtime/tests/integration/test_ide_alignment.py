"""Runtime IDE launch contracts; isolated module files and no device calls."""
import asyncio
import pytest
from tests.integration.test_agent_execution_graph_api import module_api as module_api
from tests.integration.test_orchestrator_setup_loop import actual_controller as actual_controller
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
    monkeypatch.setattr(controller,"_planning_handoff_task",asyncio.current_task())
    assert (await controller.start(mode=Mode.TEST))["message"] == "Run already active."
