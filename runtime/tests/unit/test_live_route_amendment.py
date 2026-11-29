"""Exercise the normal Live request and the registered provider's distinct amendment operation."""
from dataclasses import replace
from hashlib import sha256
import json

import httpx
from httpx import AsyncClient
import pytest

from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import REQUESTS, no_answer_key, pending, reopen
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


@pytest.mark.parametrize("provider,answer", [
    ("vllm", "amend"), ("openai", "amend"), ("vllm", "clarify"), ("vllm", "unconfirmed"),
    ("vllm", "stale"), ("vllm", "invalid_base"),
])
async def test_sparse_amendment_is_bound_to_the_initial_response(monkeypatch, tmp_path, planning_clients, provider, answer):
    from app import main
    from app.controller import MainController

    deps = main.controller._deps
    backends, _, _ = planning_clients
    context = replace(deps.agent_context, primary_backends=backends.primary_backends,
                      model_routers=backends.model_routers, llm_lease=backends.llm_lease)
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    controller = MainController(replace(deps, agent_context=context, paths=paths, run_root=paths.run_root))
    monkeypatch.setattr(main, "controller", controller)
    controller.prepare_live_gui()
    session = controller._planning_session_id
    initial = fixed_plan()
    initial["design_basis"]["initial_observations"] = "available_rows"
    initial["protocol"]["sampling"] = "Seed the comparison with previously measured rows."
    initial_text = json.dumps(initial, ensure_ascii=False)
    amendment = ({"kind": "clarify", "changes": [], "question": "검증 가능한 기존 측정 자료가 있나요?"}
                 if answer == "clarify" else {"kind": "amend", "changes": [
                     {"op": "set_initial_observations", "value": "new"},
                     {"op": "set_sampling", "value": "Independently measure each specimen in this experiment."},
                 ]})
    amendment_text = json.dumps(amendment, ensure_ascii=False)
    if answer == "invalid_base":
        owner = deps.agent_registry.get(deps.orchestrator_agent_name)
        amend = owner.amend_experiment_route
        async def mismatched(*args, **kwargs):
            received = await amend(*args, **kwargs)
            return replace(received, base_sha256="0" * 64)
        monkeypatch.setattr(owner, "amend_experiment_route", mismatched)
    packets = []
    async def record(request):
        assert (request.method, request.url.host, request.url.path) == (
            "POST", provider + ".invalid", "/v1/chat/completions")
        packet = json.loads(json.loads(request.content)["messages"][-1]["content"])
        packets.append(packet)
        if packet["operation"] == "classify_chat_request":
            text = json.dumps({"intent": "infer_experiment_route", "pending_id": None, "reason": "offline route fixture"})
        elif packet["operation"] == "infer_experiment_graph":
            no_answer_key(packet)
            assert "previous_agent_design" not in packet
            text = initial_text
        else:
            assert packet["operation"] == "amend_experiment_graph"
            assert len(packets) == 3 and packet["proposal"] == initial
            assert packet["base"]["provider_text_sha256"] == sha256(initial_text.encode()).hexdigest()
            assert packet["base"]["inputs_digest"] == fingerprint(packets[1]["inputs"])
            assert packet["inputs"] == packets[1]["inputs"]
            assert packet["base"]["packet_digest"] == fingerprint(packets[1])
            assert "initial_rows_unavailable" in {finding["code"] for finding in packet["findings"]}
            if answer == "unconfirmed":
                raise httpx.ReadTimeout("offline loss after admission", request=request)
            if answer == "stale":
                controller._state.safe_stop_requested = True
            text = amendment_text
        return httpx.Response(200, json={"id": f"wire-{len(packets)}", "model": "fixture",
            "choices": [{"message": {"content": text}, "finish_reason": "stop"}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: AsyncClient(transport=httpx.MockTransport(record), **kw))
    async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        response = await client.post("/api/planning/message", json={"session_id": session,
                                     "message": REQUESTS["fixed"], "backend": provider})
        response.raise_for_status()
        assert [item["operation"] for item in packets] == [
            "classify_chat_request", "infer_experiment_graph", "amend_experiment_graph"]
        if answer == "stale":
            assert not response.json()["ok"] and controller._planning_pending_request() is None
            return
        saved = pending(response.json())["request"]
        draft = saved["draft"]
        record = draft["inverse_design"]
        review = record["structured_review"]
        assert draft["delivery"]["response_id"] == "wire-2"
        assert record["provider_text_sha256"] == sha256(initial_text.encode()).hexdigest()
        assert record["provider_json_digest"] == fingerprint(initial)
        assert review["initial"]["provider_text"] == initial_text
        if answer in {"clarify", "amend"}:
            receipt = review["amendment"]
            assert receipt["delivery"]["response_id"] == "wire-3"
            assert receipt["provider_text"] == amendment_text and receipt["provider_json_digest"] == fingerprint(amendment)
            assert receipt["provider_text_sha256"] == sha256(amendment_text.encode()).hexdigest()
            assert receipt["applied"] and receipt["merged_response_digest"] == record["response_digest"]
            assert review["amendment_outcome"] == "applied" and record["response_composition"] == "original_with_amendment"
            if answer == "clarify":
                assert draft["kind"] == "clarify" and "authored_graph" not in draft
            else:
                assert review["status"] == "revised" and not review["findings"]
                assert record["design_basis"]["initial_observations"] == "new" and record["program"] == initial["graph_edit"]
                assert record["proposed_protocol"]["sampling"] == amendment["changes"][1]["value"]
                assert draft["authored_graph"]["execution_enabled"] is False
        else:
            assert review["status"] == "held" and draft["protocol_holds"] and "response_composition" not in record
            assert record["design_basis"]["initial_observations"] == "available_rows"
            if answer == "invalid_base":
                assert review["amendment_outcome"] == "invalid" and "amendment" not in review
            else:
                assert review["amendment_outcome"] == "unconfirmed" and "amendment" not in review
        restored = reopen(monkeypatch, controller, session)
        assert restored._planning_pending_request()["request"] == saved
        assert "reviewed_digest" not in saved and not restored._state.run_metadata.get("runtime_approvals")
        assert len(packets) == 3
