"""Real Workspace → registered Design → Specimen, stopping at the fabrication handoff."""
from copy import deepcopy
import hashlib
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from agents.design.module import DESIGN_MODULE
from app.controller import MainController
from orchestrator.state import Mode, OrchestratorState, Stage
from tests.integration.test_design_workspace_agent import context, prepare_to_handoff, request
from tests.integration.test_orchestrator_setup_loop import actual_controller
from workspaces.design.api import create_router
from workspaces.design.service import DesignService


@pytest.mark.asyncio
@pytest.mark.parametrize("geometry", ["simple_cubic", "airless_straight"])
async def test_saved_profile_revision_follows_final_stl_to_specimen(context, geometry, tmp_path):
    service = DesignService(context.paths.memory_root, context.paths.artifact_root)
    app = FastAPI()
    app.include_router(create_router(lambda: service))
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 9090))
    try:
        model_request = request() if geometry == "simple_cubic" else request(
            geometry, module_id="airless_tire_designer")
        saved = client.post("/api/design/profiles", json={"name": "Compression design", "request": model_request})
        assert saved.status_code == 201, saved.text
        profile = saved.json()
        selection = {"design_profile_id": profile["id"], "design_profile_revision": profile["revision"]}
        c = MainController.__new__(MainController)
        c._planning_session_id = None
        c._paths = context.paths
        c._deps = SimpleNamespace(agent_context=context, run_root=context.paths.run_root)
        c._state = OrchestratorState(run_id="profile-run", experiment_id="profile-experiment", mode=Mode.TEST)
        setup = {**selection, "material": "PLA"}
        if geometry == "airless_straight":
            # Fixture capacities only; the default coupon fixture cannot admit a full-size tire.
            with pytest.raises(ValueError, match="envelope"):
                admitted = c._publish_orchestrator_design_contract(setup, cycle_index=1, total_cycles=1)
                c._state.current_experiment_spec = {"constraints": admitted}
                DESIGN_MODULE.factory()._prepare_design_payload(c._state, context)
            setup.update(max_specimen_size_mm=[150,150,40], utm_fixture_limit_mm=[150,150,60])
        constraints = c._publish_orchestrator_design_contract(setup, cycle_index=1, total_cycles=1)
        c._state.current_experiment_spec = {"constraints": constraints}
        result = await DESIGN_MODULE.factory().run(c._state, context)
        assert result.success, result.summary
        spec = result.data["handoff_packet"]["experiment_spec"]
        receipt = spec["geometry_receipt"]
        assert {k:receipt["identity"].get(k) for k in selection} == selection
        artifact = Path(spec["geometry_result"]["stl_path"])
        stl_hash = hashlib.sha256(artifact.read_bytes()).hexdigest()
        assert stl_hash == receipt["artifacts"]["stl"]["sha256"]
        # A later draft revision must neither authorize new work with the old pin nor relabel existing evidence.
        url = "/api/design/profiles/" + profile["id"]
        updated = client.put(url, json={"name": "Renamed design", "request": model_request, "revision": 1})
        assert updated.status_code == 200 and updated.json()["revision"] == 2
        with pytest.raises(ValueError, match="revision"):
            c._publish_orchestrator_design_contract(selection, cycle_index=1, total_cycles=1)
        c._state.stage = Stage.SPECIMEN
        c._state.current_experiment_spec = deepcopy(spec)
        handoff = prepare_to_handoff(c._state, context)
        import json
        (tmp_path / "geometry-proof.json").write_text(json.dumps({
            "request": receipt["request_sha256"], "profile_revision": receipt["identity"]["design_profile_revision"],
            "geometry": geometry, "size_mm": spec["specimen_size_mm"], "stl_sha256": stl_hash,
            "stl_bytes": artifact.stat().st_size, "tools": [name for name, _ in context.tools.calls],
        }))
        assert handoff["geometry_result"]["stl_path"] == str(artifact)
        assert handoff["experiment_spec"]["geometry_receipt"] == receipt
        assert [name for name, _ in context.tools.calls].count("geometry.generate_metamaterial_stl") == 1
        for mutation in ("revision", "stripped", "other_design", "missing_request", "bytes"):
            c._state.current_experiment_spec = deepcopy(spec)
            if mutation == "revision":
                c._state.current_experiment_spec["design_profile_revision"] = 2
            elif mutation == "stripped":
                for k in selection: del c._state.current_experiment_spec[k]
            elif mutation == "other_design":
                from workspaces.design.engine import request_sha256
                altered = c._state.current_experiment_spec
                altered["geometry_request"]["resolution"] = 100
                altered["candidate_fingerprint"] = request_sha256(altered["geometry_request"])
                for k in selection: del altered[k]
            elif mutation == "missing_request":
                del c._state.current_experiment_spec["geometry_request"]
            else:
                artifact.write_bytes(b"changed fixture")
            count = len(context.tools.calls)
            with pytest.raises(ValueError, match="profile|Profile"):
                prepare_to_handoff(c._state, context)
            assert len(context.tools.calls) == count
    finally:
        service.shutdown()


def test_design_workspace_to_live_message_is_a_reviewable_pinned_input(actual_controller, monkeypatch, tmp_path):
    import json
    import re
    from app import bootstrap
    import app.control.dialogue as controller_module
    from app.planning_dialogue import dialogue_for
    from workspaces.design.profile_reference import planning_draft

    controller, guard = actual_controller
    monkeypatch.setattr(bootstrap, "load_runtime", lambda: controller)
    from app import main
    monkeypatch.setattr(main, "controller", controller)
    # Reuse the production route functions, with fixture-owned storage and no app lifespan.
    service = DesignService(controller._paths.memory_root, controller._paths.artifact_root)
    app = FastAPI()
    app.include_router(create_router(lambda: service, main.templates))
    app.include_router(main.live_messages)
    for route in main.app.routes:
        if getattr(route, "path", None) == "/live":
            app.router.routes.append(route)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 9090))
    try:
        assert 'id="profile-to-live"' in client.get("/design").text
        tire = request("airless_straight", module_id="airless_tire_designer")
        saved = client.post("/api/design/profiles", json={"name": "Airless rehearsal", "request": tire}).json()
        pin = {"design_profile_id": saved["id"], "design_profile_revision": saved["revision"]}
        response = client.get(saved["planning_url"])
        assert response.status_code == 200, response.text[:200]
        field = re.search(r'<textarea\s+id="planning-message-input"([^>]*)>([^<]*)</textarea>', response.text)
        assert field and pin["design_profile_id"] in field[1] and field[2] == planning_draft(pin)
        assert client.get("/live", params={**pin, "design_profile_revision": 2}).status_code == 409
        assert not dialogue_for(controller).values()

        calls = []
        async def answer(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(text=json.dumps({"action":"collect", "language":"en",
                        "answer":"What material should we use?", "updates":[]}), model="fixture", raw={}), "ok"
        monkeypatch.setattr(controller, "_complete_live_planning_prompt", answer)
        data = {"message": field[2], "constraints": {"design_workspace_selection": pin}}
        res = client.post("/api/planning/message", json=data)
        assert res.status_code == 200, res.text[:400]
        assert res.json()["ok"], res.json().get("message")
        assert dialogue_for(controller).values() == pin
        assert "execute" not in json.loads(calls[-1]["prompt"])["allowed_actions"]
        assert controller._state.stage != Stage.DESIGN
        controller._state.stop_requested = True
        try:
            assert client.post("/api/planning/message", json=data).status_code == 422
        finally:
            controller._state.stop_requested = False
        assert dialogue_for(controller).values() == pin
        assert client.post("/api/planning/message", json={**data, "message":"execute"}).status_code == 422
        paths = ["/api/design/modules", "/api/design/profiles", "/api/design/jobs", "/api/design/printer-profiles",
                 "/api/design/modules/" + saved["request"]["module_id"] + "/geometries"]
        (tmp_path / "browser-profile.json").write_text(json.dumps({
            "design": client.get("/design").text, "live": response.text, "pin": pin, "message": data,
            "api": {path: client.get(path).json() for path in paths}, "reply": res.json(),
        }))
        # Continue through the same Live message endpoint with explicit synthetic conversation turns.
        # Capture normal admission before the execution supervisor, which owns physical dispatch.
        goal = "Compare the compression response"
        details = goal + " using TPU, specimen envelope 150 x 150 x 40 mm, fixture capacity 150 x 150 x 60 mm."
        updates = [{"field": key, "value": value, "source_quote": quote} for key, value, quote in [
            ("goal", goal, goal), ("material", "TPU", "TPU"),
            ("max_specimen_size_mm", [150,150,40], "150 x 150 x 40 mm"),
            ("utm_fixture_limit_mm", [150,150,60], "150 x 150 x 60 mm"),
        ]]
        async def classify(*args, **kwargs):
            return {"intent":"confirm_pending"}
        async def follow_up(**kwargs):
            packet = json.loads(kwargs["prompt"])
            review = packet["message"] == details
            return SimpleNamespace(text=json.dumps({"action":"review" if review else "execute",
                "language":"en", "answer":"Review the saved tire." if review else "Selection confirmed.",
                "updates":updates if review else []}), model="fixture", raw={}), "ok"
        admission = {}
        async def record_admission(**kwargs):
            admission.update(kwargs)
            return {"ok":True}
        monkeypatch.setattr(controller_module, "classify_chat_request", classify)
        monkeypatch.setattr(controller, "_complete_live_planning_prompt", follow_up)
        monkeypatch.setattr(controller, "_planning_message_locked", record_admission)
        review = client.post("/api/planning/message", json={"message": details}).json()
        assert review["ok"] and not admission, review
        assert dialogue_for(controller).pending["purpose"] == "run_review"
        confirmation = client.post("/api/planning/message", json={"message":"Confirm the reviewed design."}).json()
        assert confirmation["ok"] and admission["goal"] == goal
        assert {key: admission["constraints"][key] for key in pin} == pin
        (tmp_path / "live-design-transfer.json").write_text(json.dumps({
            "run_id": controller._state.run_id, "experiment_id": controller._state.experiment_id,
            "goal": goal, "constraints": admission["constraints"], "profile": service.store.data["profiles"][saved["id"]],
        }))
        url = "/api/design/profiles/" + saved["id"]
        client.put(url, json={"name":"Changed", "request":request(), "revision":1}).raise_for_status()
        assert client.post("/api/planning/message", json=data).status_code == 422
        assert len(calls) == 1 and guard.physical_call_count == 0
    finally:
        service.shutdown()
