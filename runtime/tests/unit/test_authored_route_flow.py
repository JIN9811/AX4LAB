"""Use synthetic provider replies solely to exercise the registered author's Live contract."""
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path

import httpx
import pytest
from httpx import AsyncClient

from agents.core.orchestrator.agent import OrchestratorAgent
from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import REQUESTS, no_answer_key, proposal, reopen
from tests.unit.test_primary_planning_backend import planning_clients


def fixture_program(case):
    draft = proposal(case)
    if case == "gyroid":
        # A small independently specified test graph, including its own stop and repeat edges.
        visits = ["idle", "design", "specimen", "equipment", "analysis", "bo", "guardian", "complete"]
        selected = {step["stage"]: step for step in draft["steps"]}
        actions = [{"op": "add_node", **selected[stage]} for stage in visits if stage not in ("idle", "guardian", "complete")]
        actions.extend({"op": "connect", "source": a, "target": b, "reason": selected[b]["purpose"]}
                       for a, b in zip(visits, visits[1:]))
        actions.append({"op": "connect", "source": "guardian", "target": "design", "when": "requested",
                        "reason": "If a further evaluation is approved, review the next geometry."})
        draft["graph_edit"]["actions"] = actions
        draft["steps"] = [selected[stage] for stage in visits]
    return draft


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("provider,intent,case,invalid", [
    ("vllm", "design_experiment_route", "gyroid", False),
    ("openai", "infer_experiment_route", "fixed", False),
    ("vllm", "design_experiment_route", "fixed", True),
])
async def test_live_renders_only_first_authored_topology(monkeypatch, tmp_path, planning_clients,
                                                         provider, intent, case, invalid):
    from app import main
    from app.controller import MainController

    deps = main.controller._deps
    providers, _, _ = planning_clients
    ctx = replace(deps.agent_context, primary_backends=providers.primary_backends,
                  model_routers=providers.model_routers, llm_lease=providers.llm_lease)
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    controller = MainController(replace(deps, agent_context=ctx, paths=paths, run_root=paths.run_root))
    monkeypatch.setattr(main, "controller", controller)
    controller.prepare_live_gui()
    session = controller._planning_session_id
    owner = controller._deps.agent_registry.get(controller._deps.orchestrator_agent_name)
    assert type(owner) is OrchestratorAgent
    authored = fixture_program(case)
    if invalid:
        authored["graph_edit"]["actions"][-1]["target"] = "not_a_registered_stage"
    first_text = json.dumps(authored, ensure_ascii=False, indent=2)
    calls = []

    async def record(request):
        assert (request.method, request.url.host, request.url.path) == (
            "POST", provider + ".invalid", "/v1/chat/completions")
        packet = json.loads(json.loads(request.content)["messages"][-1]["content"])
        calls.append(packet["operation"])
        if packet["operation"] == "classify_chat_request":
            answer = json.dumps({"intent": intent, "pending_id": None, "reason": "Synthetic Live intent."})
        else:
            no_answer_key(packet)
            assert ctx.llm_lease.owners[-1] == owner.name
            answer = first_text
        return httpx.Response(200, json={"id": "fixture-" + packet["operation"], "model": "offline-fixture",
                                          "choices": [{"message": {"content": answer}}]})

    def no_execution(*args, **kwargs):
        pytest.fail("A route proposal used a generic model helper or started execution.")

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: AsyncClient(transport=httpx.MockTransport(record), **kw))
    for name in ("_complete_live_planning_prompt", "_handoff_planning_to_design", "_run_test_mode_planning"):
        monkeypatch.setattr(controller, name, no_execution)
    monkeypatch.setattr(owner, "run", no_execution)
    async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        graphs = (await client.get("/api/graphs")).json()
        assert graphs["ok"] and graphs["graphs"]
        files = [Path(item["path"]) for item in graphs["graphs"]]
        before = [sha256(path.read_bytes()).hexdigest() for path in files]
        response = await client.post("/api/planning/message",
                                     json={"message": REQUESTS[case], "backend": provider, "session_id": session})
        assert response.status_code == 200, response.text
        body = response.json()
        assert calls == ["classify_chat_request", "infer_experiment_graph"]
        assert ctx.llm_lease.owners.count(owner.name) == 1
        assert (await client.get("/api/graphs")).json() == graphs
        assert [sha256(path.read_bytes()).hexdigest() for path in files] == before
        assert not controller._state.run_metadata.get("runtime_approvals")
        assert not controller._run_task and not controller._planning_handoff_task
        pending = controller._planning_pending_request()
        if invalid and not body["ok"]:
            assert not pending and body["message"]
            return
        assert body["ok"], body.get("message")
        assert pending == body["session"]["state"]["pending_request"]
        draft = pending["request"]["draft"]
        assert "reviewed_digest" not in pending["request"]
        trace = draft["inverse_design"]
        assert trace["author_agent"] == owner.name
        assert trace["provider_text_sha256"] == sha256(first_text.encode()).hexdigest()
        assert trace["provider_json_digest"] == fingerprint(authored)
        assert trace["program"] == authored["graph_edit"]
        assert draft["delivery"]["provider"] == provider
        assert draft["delivery"]["response_id"] == "fixture-infer_experiment_graph"
        params = {"session_id": session, "route_review": draft["digest"]}
        url = "/api/planning/route-design/ide"
        review = await client.get(url, params=params)
        if invalid:
            assert not draft.get("authored_graph") and draft["protocol_holds"]
            assert review.status_code == 409
            return

        assert trace["status"] == "divergent" and not draft.get("ide_edit")
        graph = draft["authored_graph"]
        assert graph["compiler"] == "langgraph.StateGraph" and graph["execution_enabled"] is False
        actions = authored["graph_edit"]["actions"]
        assert graph["program_digest"] == fingerprint(authored["graph_edit"])
        expected = [{k: v for k, v in action.items() if k != "op"}
                    for action in actions if action["op"] == "connect"]
        assert graph["edges"] == expected
        assert {node["id"] for node in graph["nodes"]} == {s for e in expected for s in (e["source"], e["target"])}
        assert graph["itinerary"] == [step["stage"] for step in authored["steps"]]
        assert review.status_code == 200, review.text
        assert review.json()["authored_graph"] == graph and review.json()["actions"] == actions
        capture = os.environ.get("AX4LAB_ROUTE_CAPTURE")
        if capture:
            (Path(capture).parent / f"{case}.json").write_text(json.dumps({
                "source": "Recorded provider fixture; actual AX4LAB Live and Runtime IDE HTTP responses",
                "session": body["session"], "state": body["session"]["state"], "endpoint": review.json()
            }, ensure_ascii=False))
        assert (await client.get(url, params={**params, "session_id": "foreign-session"})).status_code == 409
        restored = reopen(monkeypatch, controller, session)
        restored_review = await client.get(url, params=params)
        assert restored_review.status_code == 200 and restored_review.json()["authored_graph"] == graph
        assert restored._planning_pending_request() == pending
        with monkeypatch.context() as scoped:
            scoped.setattr(restored._state, "device_health", {"fixture-equipment": "offline"})
            assert (await client.get(url, params=params)).status_code == 409
        assert len(calls) == 2 and not restored._state.run_metadata.get("runtime_approvals")


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_capability_loss_invalidates_review_and_reauthors_from_current_inputs(monkeypatch, tmp_path):
    from tests.unit.test_inverse_live import CONFIRM, live_route, pending

    def recording(packet):
        case = "gyroid" if "bo" in packet["inputs"]["capabilities"] else "fixed"
        return fixture_program(case)

    async with live_route(monkeypatch, tmp_path, recording) as live:
        first = pending(await live.post(REQUESTS["gyroid"]))
        original = first["request"]["draft"]
        registry = live.controller._deps.agent_registry
        enabled = set(registry.active_names())
        assert "bo_agent" in enabled
        monkeypatch.setattr(registry, "active_names", lambda: sorted(enabled - {"bo_agent"}))
        assert live.controller.planning_snapshot()["state"]["route_design_stale"]
        assert (await live.editor(original["digest"])).status_code == 409
        assert not (await live.post(CONFIRM, first))["ok"]
        second = pending(await live.post("반복 최적화 기능을 쓸 수 없으면 준비된 시편을 한 번만 비교해 줘.", first))
        draft = second["request"]["draft"]
        assert draft["trigger"] == "environment_changed" and draft["parent_digest"] == original["digest"]
        assert "bo" in original["authored_graph"]["itinerary"] and "bo" not in draft["authored_graph"]["itinerary"]
        assert live.packets[1]["previous_agent_design"]["graph_edit"] == original["inverse_design"]["program"]
        assert len(live.packets) == 2 and not live.controller._state.run_metadata.get("runtime_approvals")
