"""Offline checks for the next-run presentation overlay."""
from copy import deepcopy
import json

import httpx
import pytest

from tests.unit.test_live_presentation import controller, runtime


def draft():
    return {"revision": 0, "name": "Research", "pages": {"design": [
        {"id": "candidate_comparison", "span": 8, "hidden": False, "density": "compact", "label": "Candidates"},
        {"id": "design_space", "span": 4, "hidden": True, "density": "normal", "label": ""},
    ]}}


@pytest.fixture
def client(runtime):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=runtime.app), base_url="http://test")


@pytest.mark.asyncio
async def test_save_validates_without_mutation_and_rejects_lost_updates(client, controller):
    url = "/api/live-canvas"
    async with client:
        result = await client.get(url)
        assert result.status_code == 200
        catalog = result.json()["catalog"]
        assert {"design", "guardian", "orchestrator", "specimen", "vision", "equipment",
                "manipulation", "analysis", "knowledge", "bo"} <= set(catalog)
        monitor = next(row for row in catalog["specimen"] if row["id"] == "print_monitor")
        assert monitor["subscriptions"] == ["printer.monitor"]
        assert monitor["inputs"] == ["specimen.job"]
        assert (await client.post(url + "/validate", json=draft())).status_code == 200
        assert (await client.get(url)).json()["revision"] == 0
        saved = (await client.put(url, json=draft())).json()
        assert saved["active"] == "Research" and saved["revision"] == 1
        assert saved["history"] == [{"name":"Default", "revision":0, "pages":{}}]
        assert (await client.put(url, json=draft())).status_code == 409
        second = dict(draft(), revision=1, pages={})
        assert (await client.put(url, json=second)).status_code == 200
        stored = (await client.get(url)).json()
        assert stored["profiles"]["Research"] == {}
        assert stored["history"][0]["pages"] == draft()["pages"]
        assert "live_presentation" not in controller._state.run_metadata


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"id": "print_monitor"}, {"span": True}, {"span": 13},
    {"span": 0}, {"subscriptions": ["vision.camera"]}, {"label": "<script>"}, {"density": "absolute"},
    {"hidden": 1}, {"action": "approve"}, {"id": "design_space"}])
async def test_illegal_card_never_persists(change, client):
    data = draft()
    data["pages"]["design"][0].update(change)
    async with client:
        assert (await client.put("/api/live-canvas", json=data)).status_code == 422
        assert (await client.get("/api/live-canvas")).json()["revision"] == 0


@pytest.mark.asyncio
async def test_workspace_serves_editor_and_includes_all_assets_in_packages(client):
    from pathlib import Path
    async with client:
        for start in ("/", "/ide"):
            page = await client.get(start)
            assert page.status_code == 200
            assert 'href="/ide/live-canvas"' in page.text, start
        response = await client.get("/ide/live-canvas")
        assert response.status_code == 200
        manifest = json.loads((Path(__file__).parents[2] / "distribution-files.json").read_text())
        for name in ["live_canvas.css", "live_canvas.js", "live_cards.css", "live_cards.js"]:
            assert f"/static/{name}" in response.text
            asset = await client.get(f"/static/{name}")
            assert asset.status_code == 200 and asset.content, name
            assert "web/static/" + name in manifest["bound_resources"]
            assert "web/static/" + name in manifest["sdist"]
        for source in ["app/live_card_registry.py", "app/live_canvas.py"]:
            assert source in manifest["wheel"]
        assert "web/templates/live_canvas.html" in manifest["bound_resources"]
        for name in ("route_review.js", "live_presentation.js", "live_conversation.css"):
            assert "web/static/" + name in manifest["bound_resources"]


@pytest.mark.asyncio
async def test_payload_has_a_byte_budget_even_before_validation(client):
    async with client:
        request = dict(draft(), name="A" * 65536)
        assert (await client.put("/api/live-canvas", json=request)).status_code == 413


@pytest.mark.asyncio
async def test_control_cards_cannot_be_overridden(client):
    row = draft()["pages"]["design"][1]
    async with client:
        for owner, key in (("guardian","decision"), ("equipment","recovery"), ("vision","observation")):
            data = dict(draft(), pages={owner: [dict(row, id=key)]})
            assert (await client.put("/api/live-canvas", json=data)).status_code == 422


@pytest.mark.asyncio
async def test_saved_layout_is_pinned_without_mutating_slots_or_replay(client, runtime, controller):
    from app.live_presentation import build_presentation, valid_layout, pin_presentation
    from orchestrator.approval_binding import fingerprint
    catalog = controller._run_owner_catalog()
    state = controller._state
    old = build_presentation(controller, catalog)
    assert "canvas" not in old and valid_layout(old, state.run_id)
    async with client:
        assert (await client.put("/api/live-canvas", json=draft())).status_code == 200
        pin_presentation(controller)
        frozen = deepcopy(state.run_metadata["live_presentation"])
        assert frozen["canvas"]["pages"] == draft()["pages"]
        assert frozen["owners"] == old["owners"]
        assert (await client.put("/api/live-canvas", json=dict(draft(), pages={}, revision=1))).status_code == 200
        pin_presentation(controller)
        assert state.run_metadata["live_presentation"] == frozen
        assert valid_layout(frozen, state.run_id) and valid_layout(old, state.run_id)
        frozen["canvas"]["pages"]["design"][0]["handler"] = "resume"
        frozen["layout_digest"] = fingerprint({k:v for k,v in frozen.items() if k != "layout_digest"})
        assert not valid_layout(frozen, state.run_id)


def test_unreadable_profile_does_not_break_admission(runtime, controller):
    from app.live_presentation import pin_presentation
    path = controller._paths.memory_root / "live_canvas.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    for garbage in ("{", json.dumps({"revision": True}), "x" * 1_100_000):
        path.write_text(garbage)
        pin_presentation(controller)
        assert "canvas" not in controller._state.run_metadata.pop("live_presentation")


def test_bad_history_rejected_before_writing(tmp_path):
    from app.live_canvas import edit
    path = tmp_path / "live_canvas.json"
    before = json.dumps({"version": 1, "revision": 1, "active": "Default",
                         "profiles": {"Default": {}}, "history": [False]})
    path.write_text(before)
    with pytest.raises(ValueError):
        edit(tmp_path, {}, dict(draft(), revision=1, pages={}), save=True)
    assert path.read_text() == before


def test_replay_serves_the_original_recorded_profile_after_a_new_save(tmp_path, runtime, controller):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.live_canvas import catalog_for, edit
    from app.live_presentation import pin_presentation
    from app.run_review_routes import review_router
    from utils.run_review import RunReviewRecorder
    root = controller._paths.memory_root
    catalog = catalog_for(runtime.RUNTIME_MODULE_ROOT.parent)
    edit(root, catalog, draft(), save=True)
    pin_presentation(controller)
    run = controller._state.run_id
    layout = controller._state.run_metadata["live_presentation"]
    archive = tmp_path / "archive"
    (archive / run).mkdir(parents=True)
    recorder = RunReviewRecorder(archive, "test")
    recorder.record(dict(run_id=run, event_type="agent_result", agent="design",
                         state={"run_id":run,"loop_count":0}, _review_layout=layout))
    edit(root, catalog, dict(draft(), revision=1, pages={}), save=True)
    app = FastAPI()
    app.include_router(review_router(archive, None))
    with TestClient(app) as browser:
        result = browser.get(f"/api/review/{run}/layout/{layout['layout_digest']}")
        assert result.status_code == 200
        recorded = result.json()["presentation"]
        assert recorded["source"] == "recorded"
        assert recorded["canvas"]["pages"] == draft()["pages"]
