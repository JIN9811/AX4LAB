"""The local library must select what the runtime actually compiles, not a display alias."""
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from tests.unit.test_experimental_planning import planning_clients, session, submit_review  # noqa: F401
from fastapi.testclient import TestClient
from graphs import load_graph_config

URL = "/api/experiments"
BASE = "atr_closed_loop"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    from app import main, experiment_library
    monkeypatch.setattr(experiment_library, "root", lambda: tmp_path / "library")
    owner = main.controller
    for key in ("_logger_bundle", "_trace", "_owner_catalog_run_id", "_state", "_active_graph_config_path", "_active_graph_id", "_planning_session_id",
                "_experimental_setup_store", "_experimental_setup_session", "_planning_bootstrapped",
                "_planning_messages", "_planning_message_total", "_canonical_planning_transcript_path",
                "_test_input_revision", "_experiment_selection"):
        monkeypatch.setattr(owner, key, getattr(owner, key, None), raising=False)
    owner._state = owner._new_state(owner._state.mode)
    owner._active_graph_id, owner._active_graph_config_path = BASE, None
    owner._planning_session_id = owner._experimental_setup_store = owner._experiment_selection = None
    monkeypatch.setattr(main, "_RUNTIME_GRAPH_DRY_RUN_RECORDS", {})
    monkeypatch.setattr(owner, "start", AsyncMock(return_value={"ok": True}))
    c = TestClient(main.app, base_url="http://127.0.0.1", client=("127.0.0.1", 8000))
    yield c, owner
    c.close()


def catalog(client):
    result = client.get(URL)
    assert result.status_code == 200, result.text[:300]
    return result.json()


def save(client, name="A", source=BASE):
    graph = client.get("/api/graphs/" + source).json()
    graph["graph"]["name"] = "Independent graph"
    response = client.post(URL, json=dict(source_id=source, display_name=name,
        expected_graph_digest=graph["graph_digest"], expected_module_digests=graph["module_digests"],
        graph=graph["graph"]))
    assert response.status_code == 200, response.text[:420]
    return response.json()["experiment"]


def select(c, row):
    return c.post(URL + "/select", json=dict(graph_id=row["id"], revision=row["revision"],
        current=catalog(c)["selection"], confirmed=True))


def test_immutable_experiment_reaches_map_setup_and_run(lab):
    c, owner = lab
    assert catalog(c)["selection"]["id"] == BASE
    first = save(c)
    second = save(c, source=first["id"])
    assert first["id"] != second["id"] and first["version"] != second["version"]
    assert catalog(c)["selection"]["id"] == BASE
    assert c.put("/api/graphs/" + first["id"], json={"graph": {}, "activate": True}).status_code == 409
    assert select(c, first).is_success
    assert c.get("/api/graphs").json()["active_graph_id"] == first["id"]
    assert c.get("/api/graphs/" + BASE).json()["graph"]["name"] != "Independent graph"
    active = owner._active_graph_config()
    assert active.id == first["id"] and active.metadata["experimental_package"]["display_name"] == "A"
    assert owner._active_graph_module_root() == owner._paths.runtime_root / "graphs"
    assert owner._planning_setup_catalog().bindings()
    assert owner._setup_store().snapshot()["blocks"] == []
    assert owner.planning_snapshot()["state"]["run_metadata"]["runtime_graph"]["graph_id"] == first["id"]
    assert owner.planning_snapshot()["state"]["selected_experiment"] == {
        "name":"A", "id":first["id"], "revision":first["revision"]}
    session = owner._planning_session_id
    assert select(c, first).is_success and owner._planning_session_id == session
    assert c.post("/api/run/start", json={"mode":"test"}).status_code == 409
    payload = {"experiment":catalog(c)["selection"], "mode":"test"}
    assert c.post("/api/run/start", json=payload).status_code == 409
    assert c.post("/api/graphs/" + first["id"] + "/dry-run", json={}).json()["ok"]
    assert c.post("/api/run/start", json=payload).json()["ok"]
    args = owner.start.await_args.kwargs
    assert args["graph_id"] == first["id"]
    assert load_graph_config(owner._resolve_graph_config_path(args["graph_config_path"])) == active
    assert args["graph_hash"] == first["graph_digest"]
    assert select(c, second).is_success and owner._planning_session_id != session
    assert owner.planning_snapshot()["state"]["selected_experiment"]["id"] == second["id"]
    assert c.post("/api/run/start", json=payload).status_code == 409
    assert c.post("/api/planning/bootstrap", json={"experiment":payload["experiment"]}).status_code == 409


def test_no_selection_under_pause_or_stale_modules(lab, monkeypatch):
    from app import main
    c, owner = lab
    row = save(c)
    owner._state.is_paused = True
    assert select(c, row).status_code == 409
    owner._state.is_paused = False
    monkeypatch.setattr(main, "_module_file_digest", lambda key: "changed")
    assert select(c, row).status_code == 409
    assert owner._active_graph_id == BASE
    owner.start.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_short_sealed_orc_route_is_not_replaced_by_full_loop(monkeypatch, tmp_path, planning_clients):
    from app import main, experiment_library
    monkeypatch.setattr(experiment_library, "root", lambda: tmp_path / "library")
    from tests.unit import test_experimental_planning as fixture
    plan = fixture.fixed_plan()
    for signal, target in (("stop","complete"),("error","error")):
        plan["graph_edit"]["actions"].append({"op":"connect","source":"guardian","target":target,
            "when":"guardian_decision:"+signal,"reason":"Resolve the Guardian decision."})
    monkeypatch.setattr(fixture, "fixed_plan", lambda: plan)
    async with session(monkeypatch, tmp_path, planning_clients) as (live, body, client):
        ref = await submit_review(client, body)
        before = live.controller._active_graph_config()
        from app.reviewed_run import reviewed_route, ReviewedPlanRequest
        native = reviewed_route(live.controller, ReviewedPlanRequest(session_id=ref["session_id"],
            review_digest=ref["review_digest"]), draft_only=True, package_draft=True)[2]
        assert native["graph"]["transitions"]["idle"] == "equipment"
        async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://127.0.0.1") as c:
            response = await c.post(URL, json={"display_name":"Short trial", "review":ref})
            assert response.status_code == 200, response.text[:450]
            row = response.json()["experiment"]
            assert row["review_only"] and not row["live_enabled"]
            assert "equipment" in row["stages"] and "design" not in row["stages"]
            path = "/api/graphs/" + row["id"]
            graph = (await c.get(path)).json()["graph"]
            assert graph["transitions"]["idle"] == "equipment"
            assert (await c.post(path + "/dry-run", json={})).json()["ok"]
            matched = reviewed_route(live.controller, ReviewedPlanRequest(session_id=ref["session_id"],
                review_digest=ref["review_digest"], package_id=row["id"]), draft_only=True)[2]
            assert matched["graph"]["id"] == row["id"] and matched["graph"]["transitions"]["idle"] == "equipment"
            from app.experimental_planning import review_summary
            assert review_summary(live.controller, experiment_library.ReviewRef(**ref))["holds"] == []
            for mode in ("test","live"):
                assert (await c.post(path + "/run", json={"mode":mode})).status_code == 409
            request = await c.post(URL + "/" + row["id"] + "/review", json={"revision":row["revision"]})
            assert request.status_code == 409 and "disconnected" in request.text.lower()
            assert live.controller._active_graph_config() == before


def test_clean_completion_can_switch_but_pending_or_safety_cannot(lab):
    from orchestrator.state import Stage
    client, owner = lab
    row = save(client)
    old = owner._state
    old.stage = Stage.COMPLETE
    old.loop_count = 3
    old.run_metadata["runtime_approvals"] = {"reviewed_run":{"status":"pending"}}
    assert select(client, row).status_code == 409
    old.run_metadata.pop("runtime_approvals")
    old.emergency_stop_requested = True
    assert select(client, row).status_code == 409
    old.emergency_stop_requested = False
    assert select(client, row).is_success
    assert owner._state is not old and owner._state.stage == Stage.IDLE
    assert owner._state.loop_count == 0


@pytest.mark.asyncio
async def test_revision_is_checked_after_final_admission_await(lab, monkeypatch):
    from app import main
    from orchestrator.state import Mode
    c, owner = lab
    row = save(c)
    assert select(c, row).is_success
    assert c.post("/api/graphs/" + row["id"] + "/dry-run", json={}).json()["ok"]
    async def changed(**kw):
        monkeypatch.setattr(main, "_module_file_digest", lambda key: "changed")
    monkeypatch.setattr(owner, "emit_runtime_event", changed)
    monkeypatch.setattr(owner, "_run_task", None)
    monkeypatch.setattr(owner, "_plc_service_start_rejection", AsyncMock(return_value=None))
    monkeypatch.setattr(owner, "_apply_inference_backend", lambda backend: None)
    monkeypatch.setattr(owner, "_run_live_or_test", AsyncMock())
    result = await type(owner).start(owner, mode=Mode.TEST, goal="Measure specimen stiffness",
        graph_id=row["id"], graph_config_path=str(owner._active_graph_config_path), graph_hash=row["graph_digest"])
    assert result.get("failure_code") == "EXPERIMENT_CHANGED", result
    assert owner._run_task is None


def test_handoff_obeys_real_graph_and_stable_inventory(lab, monkeypatch):
    from app import experiment_library, route_equipment
    from orchestrator.state import Mode
    c, owner = lab
    monkeypatch.setattr(route_equipment, "skill_references", lambda current, installed_only=False:
        {"skills": ["stable" if installed_only else current._active_graph_id]})
    row = save(c)
    pick = next(r for r in catalog(c)["experiments"] if r["id"] == "lerobot_pick_place")
    assert select(c, pick).is_success
    assert c.post("/api/graphs/lerobot_pick_place/dry-run", json={}).json()["ok"]
    assert experiment_library.handoff_hold(owner)["status"] == "blocked"
    assert select(c, row).is_success
    assert c.post("/api/graphs/" + row["id"] + "/dry-run", json={}).json()["ok"]
    owner._state.mode = Mode.LIVE
    assert not experiment_library.handoff_hold(owner)
    assert c.post("/api/planning/bootstrap", json={}).status_code == 409
    assert c.post("/api/planning/message", json={"message":"yes", "session_id":"old"}).status_code == 409
    graph = owner._active_graph_config()
    graph.transitions["design"] = "complete"
    monkeypatch.setattr(experiment_library, "admission_hold", lambda *a, **kw: None)
    monkeypatch.setattr(owner, "_active_graph_config", lambda: graph)
    assert experiment_library.handoff_hold(owner)["failure_code"] == "EXPERIMENT_ROUTE_MISMATCH"


def test_pending_research_cannot_restore_under_another_selection(lab, monkeypatch):
    from app import planning_recovery
    c, owner = lab
    row = save(c)
    monkeypatch.setattr(owner, "_research_checkpoint_token", None, raising=False)
    monkeypatch.setattr(owner, "_planning_messages", [])
    monkeypatch.setattr(planning_recovery, "_read", lambda path: {
        "status":"ready", "session_id":"previous", "experiment_selection":{"id":row["id"], "revision":row["revision"]}})
    with pytest.raises(planning_recovery.ResearchRecoveryConflict, match="selected experiment"):
        planning_recovery.restore_review(owner, "previous", limit=1)


def test_no_implicit_promotion_or_foreign_write(lab):
    c, owner = lab
    assert c.post(URL, json={"source_id":BASE,"display_name":"A"},
                  headers={"Origin":"http://example.org"}).status_code == 403
    base = c.get("/api/graphs/lerobot_pick_place").json()
    base["graph"]["metadata"]["executable_from_runtime_ide"] = True
    res = c.post(URL, json=dict(source_id="lerobot_pick_place", display_name="Unsafe", graph=base["graph"],
        expected_graph_digest=base["graph_digest"], expected_module_digests=base["module_digests"]))
    assert res.status_code in (409, 422) or res.json()["experiment"]["live_enabled"] is False
    assert c.post(URL, json={"display_name":"Stale", "review":{
        "session_id":"old", "run_id":"old", "pending_id":"old", "review_digest":"0"*64}}).status_code == 409
    assert owner._active_graph_id == BASE
    owner.start.assert_not_called()
