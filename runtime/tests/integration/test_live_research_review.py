"""Exercise Live chat admission through the configured LangGraph module gate."""
import asyncio
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests.integration.test_approval_dispatch_guards import api, evidence_root, isolated_process
from tests.integration.test_orchestrator_setup_loop import actual_controller

GOAL = "Maximize specific energy absorption (J/g) at 50% compression of an airless tire."
SETUP = "Use TPU 68D, 80 x 80 x 20 mm, for airless tire compression."
EDIT = "Change material to TPU 95A."
CONSENT = "Proceed with this reviewed setup and route."


def field(key, value, quote):
    return dict(field=key, value=value, source_quote=quote)


@pytest.fixture
def live(isolated_process, api, tmp_path, monkeypatch):
    return disconnected_live(api, tmp_path, monkeypatch)


def disconnected_live(api, tmp_path, monkeypatch):
    from app.control import dialogue as module
    from workspaces.design import agent_inputs
    client, _, controller, guard = api
    # These tests mutate graph/setup bindings, never provider descriptors. Reuse
    # one real immutable catalog snapshot instead of repeatedly parsing all
    # geometry YAML during every synthetic conversation turn.
    catalog = agent_inputs.DesignCatalog()
    monkeypatch.setattr(agent_inputs, "DesignCatalog", lambda: catalog)
    # Enable a real, supported policy only in the disposable graph configuration.
    root = tmp_path / "graphs"
    shutil.copytree("graphs/modules", root / "modules")
    graph = root / "configs/atr_closed_loop.yaml"
    graph.parent.mkdir()
    shutil.copyfile("graphs/configs/atr_closed_loop.yaml", graph)
    policy = root / "modules/design/module.yaml"
    doc = yaml.safe_load(policy.read_text())
    doc["module"]["safety"]["requires_human_approval"] = True
    policy.write_text(yaml.safe_dump(doc))
    # GET /live is now read-only; initialize the isolated Live session explicitly.
    controller.prepare_live_gui()
    html = client.get("/live")
    assert html.status_code == 200
    monkeypatch.setattr(controller, "_active_graph_config_path", graph)
    calls = []
    async def classify(*args, message, pending_id=None, **kwargs):
        intent = "confirm_pending" if message == CONSENT else "change_setup" if message != GOAL else "start_run"
        return dict(intent=intent, reason="Offline classified turn", pending_id=pending_id)
    async def respond(*, prompt):
        packet = json.loads(prompt)
        message = packet["message"]
        assert packet["operation"] == "research_conversation"
        from utils.research_objective import SEA_METRIC
        cases = {
            GOAL: ("collect", "Which material and specimen dimensions should we use?", [
                field("goal", GOAL, GOAL), field("objective_type", SEA_METRIC, "specific energy absorption (J/g)"),
                field("objective_direction", "maximize", "Maximize")]),
            SETUP: ("review", "Review the TPU 68D setup and the configured route before proceeding.", [
                field("material", "TPU 68D", "TPU 68D"), field("specimen_size_mm", [80,80,20], "80 x 80 x 20 mm"),
                field("experiment_domain", "airless tire compression", "airless tire compression")]),
            EDIT: ("review", "Review the change to TPU 95A.", [field("material","TPU 95A","TPU 95A")]),
            CONSENT: ("execute", "Submitting the reviewed setup.", [])}
        action, answer, updates = cases[message]
        assert action in packet["allowed_actions"]
        return SimpleNamespace(text=json.dumps(dict(action=action, answer=answer, updates=updates, language="en")),
                               model="offline-dialogue-fixture"), "ok"
    from device_bridges.camera_vision import tools as vision_tools
    monkeypatch.setattr(vision_tools, "_VISION_CYCLE_RELOADS", {})
    vision_calls = []
    recorded = {"status": "running", "pid": 101, "managed": True}
    registry = controller._deps.agent_context.tools
    class RecordingVisionManager:
        target = "a" * 64

        def cycle_target_digest(self):
            return self.target

        def status(self, *, managed_only, expected_target):
            assert managed_only and expected_target == self.cycle_target_digest()
            vision_calls.append("status")
            return {"ok": True, **recorded}

        def stop(self, *, managed_only, expected_pid, expected_target):
            assert expected_target == self.cycle_target_digest()
            assert managed_only is True and expected_pid == recorded["pid"]
            vision_calls.append("stop")
            recorded.update(status="stopped", pid=None)
            return {"ok": True, **recorded}

        def start(self, *, managed_only, expected_target):
            assert expected_target == self.cycle_target_digest()
            assert managed_only is True
            vision_calls.append("start")
            recorded.update(status="running", pid=102)
            return {"ok": True, **recorded}

    manager = RecordingVisionManager()
    vision_tools.register_camera_tools(registry, utm_runtime_manager=manager)
    guard.allowed_tools.update("vision.utm_runtime." + op for op in ("status", "stop", "start"))
    async def idle_plc():
        return None
    async def no_chart():
        return None
    monkeypatch.setattr(module, "classify_chat_request", classify)
    monkeypatch.setattr(controller, "_plc_service_start_rejection", idle_plc)
    monkeypatch.setattr(controller, "_publish_initial_lhs_visualization", no_chart)
    monkeypatch.setattr(controller, "_schedule_post_run_vllm_transition", lambda: None)
    monkeypatch.setattr(controller, "_complete_live_planning_prompt", respond)
    from agents.design.agent import DesignAgent
    async def record_boundary(self, state, ctx):
        calls.append((state.run_id, state.stage.value))
        raise AssertionError("Design owner reached recording boundary")
    monkeypatch.setattr(DesignAgent, "run", record_boundary)
    def post(message, **options):
        result = client.post("/api/planning/message", json={"message": message, **options})
        assert result.status_code == 200, result.text[:500]
        return result.json()
    def session():
        return client.get("/api/planning/session").json()
    return SimpleNamespace(client=client, controller=controller, post=post, session=session,
                           html=html.text, graph=graph, calls=calls, vision_calls=vision_calls, vision_manager=manager, guard=guard)


def review(live):
    collection = live.post(GOAL)
    assert collection["ok"], collection.get("message")
    assert collection["session"]["state"]["pending_request"]["purpose"] == "provide_inputs"
    reviewed = live.post(SETUP)
    assert reviewed["ok"], reviewed.get("message")
    return collection, reviewed


def test_chat_review_reload_and_module_approval(live):
    # Transcript-only constraints from an earlier discussion were never offered for this proposal.
    live.controller._record_planning_message({"role":"operator", "content":"Earlier discussion: what if we used nozzle: 7.13 mm?"})
    initial = live.session()
    collection, reviewed = review(live)
    capture = {"html": live.html, "collection": collection, "reviewed": reviewed,
               "initial": initial,
               "turns": [GOAL, SETUP, EDIT, CONSENT]}
    root = evidence_root()
    (root / "live-before.json").write_text(json.dumps(capture))
    pending = reviewed["session"]["state"]["pending_request"]
    request = pending["request"]
    assert request["agreed_inputs"]["goal"] == GOAL
    assert request["agreed_inputs"]["objective_direction"] == "maximize"
    assert request["agreed_inputs"]["objective_type"] == "specific_energy_absorption_J_per_g"
    assert request["review"]["graph"]["version"] == "0.2.0"
    assert request["review"]["graph"]["transitions"]
    # A device-disconnected rehearsal must not promise an immediate print.
    from orchestrator.state import Mode
    if live.controller._state.mode == Mode.TEST:
        assert "start_print_on_dispatch" not in request["review"]["settings"]
    else:
        assert request["review"]["settings"]["start_print_on_dispatch"] is True
    assert request["review"]["settings"]["nozzle_diameter_mm"] != 7.13
    assert live.session()["state"]["pending_request"] == pending
    edited = live.post(EDIT, expected_pending_id=pending["pending_id"])
    assert edited["ok"]
    replacement = edited["session"]["state"]["pending_request"]
    assert replacement["pending_id"] != pending["pending_id"]
    assert replacement["request"]["agreed_inputs"]["material"] == "TPU 95A"
    assert not live.post(CONSENT, expected_pending_id=pending["pending_id"])["ok"]
    assert live.calls == []
    admitted = live.post(CONSENT, expected_pending_id=replacement["pending_id"])
    assert admitted.get("status") == "awaiting_approval", (admitted.get("message"), admitted.get("failure_code"))
    session = live.session()
    boundary = live.controller._state.run_metadata["orchestrator_planning_boundary"]
    assert boundary["constraints"].get("nozzle_diameter_mm") != 7.13
    gate = session["state"]["module_approval"]
    assert gate["stage"] == "design" and session["state"]["is_paused"]
    base = f"/api/runs/{session['state']['run_id']}/approvals"
    first, = live.client.get(base).json()["pending"]
    assert gate["approval_id"] == first["approval_id"]
    assert first["payload"]["binding"]["graph_digest"] == request["review"]["identity"]["graph_digest"]
    assert live.calls == []
    assert live.vision_calls == []
    assert "vision" in gate["reason"].lower()
    url = base + "/" + gate["approval_id"] + "/resolve"
    resolved = live.client.post(url, json={"decision": "approved"})
    assert resolved.status_code == 200
    after = live.session()
    assert not after["state"].get("module_approval") and not after["state"]["is_paused"]
    assert not live.client.get(base).json()["pending"]
    assert live.client.post(url, json={"decision":"approved"}).status_code == 404
    capture.update(edited=edited, admitted=admitted, gate=session, resolved=resolved.json(), after=after,
                   approval_url=url)
    (root / "live-browser.json").write_text(json.dumps(capture))
    assert live.calls == []
    loop = live.controller._new_execution_run_loop(interval_seconds=0, on_event=None)
    asyncio.run(loop.step())
    assert live.vision_calls == ["status", "stop", "status", "start", "status"]
    assert live.calls == [(session["state"]["run_id"], "design")]
    assert live.guard.physical_call_count == 0


@pytest.mark.parametrize("changed", ["graph", "setup", "options", "printer_default"])
def test_review_refuses_out_of_band_change(live, changed, monkeypatch):
    _, reviewed = review(live)
    pending = reviewed["session"]["state"]["pending_request"]
    options = {}
    if changed == "graph":
        doc = yaml.safe_load(live.graph.read_text())
        doc["graph"]["version"] = "0.2.1"
        live.graph.write_text(yaml.safe_dump(doc))
    elif changed == "setup":
        store = live.controller._setup_store()
        store.ensure_block("fixture.unrelated_setup", "orchestrator_agent", {"fixture.limit": 5})
    elif changed == "printer_default":
        original = live.controller._validated_printer_defaults
        monkeypatch.setattr(live.controller, "_validated_printer_defaults",
                            lambda **kwargs: {**original(**kwargs), "nozzle_diameter_mm": 0.63})
    else:
        options = {"max_print_time_min": 1}
    rejected = live.post(CONSENT, constraints=options, expected_pending_id=pending["pending_id"])
    assert rejected["ok"] is False
    assert "review" in rejected["message"].lower()
    assert not live.vision_calls and live.calls == [] and live.guard.physical_call_count == 0

def test_recorded_browser_requests_reach_existing_module_gate(live):
    capture = evidence_root() / "live-posts-1280.json"
    if not capture.is_file():
        pytest.skip("Requires the preceding disconnected browser rehearsal")
    posts = json.loads(capture.read_text())
    result = None
    for index, body in enumerate(posts):
        body["session_id"] = live.session()["planning_session_id"]
        if "expected_pending_id" in body:
            body["expected_pending_id"] = result["session"]["state"]["pending_request"]["pending_id"]
        # Browsers may refresh planning-busy state between review and confirmation.
        if index == 3:
            body["constraints"].pop("live_runtime_followup_queue_only", None)
            body["constraints"].pop("live_followup_source", None)
        result = live.post(**body)
        assert result["ok"], result.get("message")
    assert result["status"] == "awaiting_approval"
    assert result["session"]["state"]["module_approval"]["stage"] == "design"
    assert not live.calls and live.guard.physical_call_count == 0


def test_review_revision_reads_current_durable_state_without_copying_blocks(tmp_path):
    import tracemalloc
    from orchestrator.experimental_setup import SetupStore

    store = SetupStore(tmp_path, "allocation-fixture")
    peer = SetupStore(tmp_path, "allocation-fixture")
    for index in range(16):
        store.ensure_block(f"limits.{index}", "operator", {"range":list(range(256))})
    measurements = {}
    for name, read in [("snapshot", lambda: peer.snapshot()["revision"]), ("revision", peer.revision)]:
        peaks = []
        for _ in range(3):
            tracemalloc.start()
            try:
                assert read() == 16
                peaks.append(tracemalloc.get_traced_memory()[1])
            finally:
                tracemalloc.stop()
        measurements[name] = peaks
    store.ensure_block("limits.more", "operator", {"range":[1, 2]})
    assert peer.revision() == 17
    output = evidence_root()
    if output.is_dir():
        (output / "live-review-allocation.json").write_text(json.dumps(measurements))


@pytest.mark.parametrize("decision", ["rejected", "cancelled", "target_changed"])
def test_default_design_policy_still_requires_current_vision_approval(live, decision):
    policy = live.graph.parent.parent / "modules/design/module.yaml"
    module = yaml.safe_load(policy.read_text())
    module["module"]["safety"].pop("requires_human_approval")
    policy.write_text(yaml.safe_dump(module))
    _, reviewed = review(live)
    pending = reviewed["session"]["state"]["pending_request"]
    result = live.post(CONSENT, expected_pending_id=pending["pending_id"])
    assert result["status"] == "awaiting_approval"
    state = live.controller._state
    base = f"/api/runs/{state.run_id}/approvals"
    gate, = live.client.get(base).json()["pending"]
    assert gate["payload"]["binding"]["vision_preparation"]["operation"] == "utm_vision.restart.v1"
    old = f"{base}/{gate['approval_id']}/resolve"
    if decision == "target_changed":
        live.vision_manager.target = "b" * 64
        stale = live.client.post(old, json={"decision":"approved"})
        assert stale.status_code == 409 and "Vision target changed" in stale.json()["detail"]
        assert live.client.post(old, json={"decision":"cancelled"}).status_code == 200
        assert not live.vision_calls and not live.calls
        return
    state.active_goal = "Edited after the gate was displayed"
    assert live.client.post(old, json={"decision":"approved"}).status_code == 409
    replacement, = live.client.get(base).json()["pending"]
    assert replacement["approval_id"] != gate["approval_id"]
    assert live.client.post(f"{base}/{replacement['approval_id']}/resolve", json={"decision":decision}).status_code == 200
    assert state.stage.value == "error"
    assert not live.vision_calls and not live.calls and live.guard.physical_call_count == 0


def test_preflight_route_cannot_hide_interrupted_vision_claim(live):
    from utils.vision_cycle_runtime import VisionPreparationHold

    controller = live.controller
    path = controller._logger_bundle.run_dir / "runtime/vision_preparation/cycle-1.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"status": "outcome_unknown", "approval_id": "earlier-approval"}))
    # Simulate a restored controller that only has its durable claim from the prior dispatch.
    with pytest.raises(VisionPreparationHold, match="Reconciliation required"):
        asyncio.run(controller._run_planning_design_stage(
            previous_spec={}, design_constraints={"execution_policy": {"vision": "preflight_only"}},
            cycle_index=1, total_cycles=1, emit_handoff=False))
    assert controller._state.is_paused and not live.vision_calls and not live.calls
    assert json.loads(path.read_text())["status"] == "outcome_unknown"
