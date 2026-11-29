"""Verify that Live sends only independent contract findings to the author and seals both replies."""
from dataclasses import replace
from hashlib import sha256
import json

import httpx
from httpx import AsyncClient
import pytest

from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import CLARIFY, CONFIRM, REQUESTS, live_route, no_answer_key, pending, proposal, reopen
from tests.unit.test_primary_planning_backend import planning_clients


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


def fixed_plan():
    answer = proposal("fixed")
    answer["design_basis"] = {
        "sampling_mode": "fixed", "initial_observations": "new",
        "handoffs": [{"producer": "equipment", "artifact": "result_file",
                      "consumer": "analysis", "use": "same_trial"}],
    }
    return answer


@pytest.mark.parametrize("revision", ["valid", "same_defect", "unavailable"])
async def test_revision_binds_the_first_provider_reply_and_unchanged_inputs(monkeypatch, tmp_path, revision):
    first = fixed_plan()
    first["design_basis"]["handoffs"][0]["artifact"] = "unpublished_measurement"
    correct = fixed_plan()
    packets = []

    def reply(packet):
        packets.append(packet)
        if len(packets) == 1:
            return first
        assert len(packets) == 2
        if revision == "unavailable":
            raise RuntimeError("offline provider unavailable")
        answer = correct if revision == "valid" else first
        return {"kind": "amend", "changes": [
            {"op": "replace_handoff", "index": 0, "value": answer["design_basis"]["handoffs"][0]}]}

    async with live_route(monkeypatch, tmp_path, reply) as live:
        request = pending(await live.post(REQUESTS["fixed"]))["request"]
        assert len(packets) == 2
        original, correction = packets
        assert original["inputs"] == correction["inputs"]
        assert original["operation"] == "infer_experiment_graph" and correction["operation"] == "amend_experiment_graph"
        assert original["response_schema"] != correction["response_schema"]
        assert original["request"] == correction["request"]
        assert "previous_agent_design" not in original
        assert correction["proposal"] == first and correction["findings"]
        critique = correction["base"]
        assert critique["inputs_digest"] == fingerprint(original["inputs"])
        assert all(set(item) == {"code", "detail", "evidence"} for item in correction["findings"])
        draft = request["draft"]
        review = draft["inverse_design"]["structured_review"]
        stored = review["initial"]
        assert json.loads(stored["provider_text"]) == first
        assert sha256(stored["provider_text"].encode()).hexdigest() == critique["provider_text_sha256"]
        assert stored["packet_digest"] == fingerprint(original)
        assert stored["provider_json_digest"] == fingerprint(first)
        assert stored["findings"] == correction["findings"]
        assert "reviewed_digest" not in request
        assert draft["authored_graph"]["execution_enabled"] is False
        restored = reopen(monkeypatch, live.controller, live.session)
        assert restored._planning_pending_request()["request"]["draft"] == draft
        decision = await live.post(CONFIRM, restored._planning_pending_request())
        if revision == "valid":
            assert review["status"] == "revised" and not review["findings"]
            assert draft["inverse_design"]["input_digest"] == fingerprint(original)
            assert draft["inverse_design"]["provider_json_digest"] == fingerprint(first)
            assert review["amendment"]["packet_digest"] == fingerprint(correction)
            assert draft["inverse_design"]["design_basis"] == correct["design_basis"]
            assert decision["ok"], decision.get("message")
        else:
            assert review["status"] == "held" and review["findings"]
            assert draft["protocol_holds"] and not decision["ok"]
        assert len(packets) == 2 and not restored._state.run_metadata.get("runtime_approvals")


async def test_conforming_fixed_experiment_needs_one_model_design(monkeypatch, tmp_path):
    async with live_route(monkeypatch, tmp_path, lambda _: fixed_plan()) as live:
        draft = pending(await live.post(REQUESTS["fixed"]))["request"]["draft"]
        assert len(live.packets) == 1
        assert draft["inverse_design"]["structured_review"] == {"status": "accepted", "findings": []}
        assert draft["inverse_design"]["design_basis"] == fixed_plan()["design_basis"]
        assert draft["authored_graph"]["execution_enabled"] is False


async def test_correction_uses_compiler_and_source_feedback_without_reference_route(monkeypatch, tmp_path):
    bad = fixed_plan()
    bad["evidence_ids"] = ["unretrieved-fixture"]
    bad["equipment_bindings"] = [{"stage": "equipment", "ref": "foreign-device", "operation": "measure"}]
    missing = bad["graph_edit"]["actions"].pop()
    amendment = {"kind": "amend", "changes": [
        {"op": "set_evidence_ids", "value": []}, {"op": "set_equipment_bindings", "value": []},
        {"op": "insert_action", "index": len(bad["graph_edit"]["actions"]), "value": missing}]}
    change = "같은 압축 시험의 측정 조건만 바꿔 줘. 종류별 두 시편을 한 번씩 측정하고 단회 제한을 수정해 줘."
    edits = {"kind": "revise", "changes": [
        {"op": "protocol", "field": "replicates", "value": 2},
        {"op": "protocol", "field": "sampling", "value": "종류별 두 시편을 한 번씩 측정한다."},
        {"op": "protocol", "field": "limitations", "value": ["종류별 독립 시편 두 개로 비교한다."]}],
        "goals": [{"quote": "종류별 두 시편을 한 번씩", "changes": [0, 1], "reason": "반복 수와 측정 방법을 맞춘다."},
                  {"quote": "단회 제한을 수정", "changes": [2], "reason": "두 독립 시편의 비교 한계를 명시한다."}]}
    seq = iter((bad, amendment, edits))
    async with live_route(monkeypatch, tmp_path, lambda _: next(seq), scoped_edit=change) as live:
        first = pending(await live.post(REQUESTS["fixed"]))
        record = first["request"]["draft"]["inverse_design"]
        assert record["structured_review"]["status"] == "revised"
        previous = live.packets[1]
        assert previous["proposal"] == bad
        assert {"invalid_graph", "unverified_equipment", "unverified_citation"} <= {
            issue["code"] for issue in previous["findings"]}
        assert first["request"]["draft"]["knowledge_evidence"]["cited_source_ids"] == []
        assert first["request"]["draft"]["equipment_review"]["bindings"] == []
        next_review = pending(await live.post(change, first))
        route = next_review["request"]["draft"]
        operator = live.packets[2]
        assert [p["operation"] for p in live.packets] == [
            "infer_experiment_graph", "amend_experiment_graph", "revise_experiment_graph"]
        assert operator["request"] == change
        assert operator["answer_to"] == {"kind":"proposal","text":first["request"]["draft"]["summary"]}
        assert operator["goal_link_version"] == 1
        assert operator["base"]["parent_digest"] == route["parent_digest"] == first["request"]["draft"]["digest"]
        effective = {**fixed_plan(), "evidence_ids": [], "equipment_bindings": []}
        assert operator["previous"] == effective
        assert operator["base"]["effective_digest"] == record["response_digest"] == fingerprint(effective)
        serialized = json.dumps(operator)
        assert "foreign-device" not in serialized and "unretrieved-fixture" not in serialized
        assert route["revision"] == 2 and "reviewed_digest" not in next_review["request"]
        updated = route["inverse_design"]
        assert updated["response_composition"] == "operator_edit"
        assert updated["operator_edit"]["operations"] == edits["changes"]
        assert updated["operator_edit"]["answer_digest"] == fingerprint(change)
        assert updated["program"] == effective["graph_edit"] and updated["design_basis"] == effective["design_basis"]
        protocol_changes = {op["field"]: op["value"] for op in edits["changes"]}
        assert updated["proposed_protocol"] == {**effective["protocol"], **protocol_changes}


async def test_model_cannot_hide_an_adaptive_defect_by_changing_to_fixed_sampling(monkeypatch, tmp_path):
    first = fixed_plan()
    first["design_basis"]["sampling_mode"] = "adaptive"
    amendment = {"kind": "amend", "changes": [{"op": "set_design_basis", "value": fixed_plan()["design_basis"]}]}
    seq = iter((first, amendment))
    async with live_route(monkeypatch, tmp_path, lambda _: next(seq)) as live:
        result = pending(await live.post(REQUESTS["gyroid"]))
        review = result["request"]["draft"]["inverse_design"]["structured_review"]
        assert review["status"] == "held"
        assert "amendment_invalid" in {issue["code"] for issue in review["findings"]}
        assert result["request"]["draft"]["inverse_design"]["design_basis"]["sampling_mode"] == "adaptive"
        assert not (await live.post(CONFIRM, result))["ok"]
        assert not live.controller._state.run_metadata.get("runtime_approvals")


async def test_changed_session_cannot_receive_a_correction(monkeypatch, tmp_path):
    bad = fixed_plan()
    bad["design_basis"]["handoffs"].clear()
    bad["design_basis"]["sampling_mode"] = "adaptive"
    def reply(packet):
        if packet["operation"] == "infer_experiment_graph":
            return bad
        live.controller._state.safe_stop_requested = True
        return {"kind": "clarify", "changes": [], "question": CLARIFY["summary"]}
    async with live_route(monkeypatch, tmp_path, reply) as live:
        result = await live.post(REQUESTS["fixed"])
        assert len(live.packets) == 2
        assert not result["ok"] and "changed" in result["message"]
        assert live.controller._planning_pending_request() is None
        assert not live.controller._state.run_metadata.get("runtime_approvals")


@pytest.mark.parametrize("provider", ["openai", "vllm"])
async def test_provider_adapter_can_request_clarification_on_revision(monkeypatch, tmp_path, planning_clients, provider):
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
    requests = []
    initial = fixed_plan()
    initial["design_basis"]["handoffs"][0]["artifact"] = "unavailable"
    async def record_transport(request):
        assert (request.method, request.url.host, request.url.path) == (
            "POST", provider + ".invalid", "/v1/chat/completions")
        packet = json.loads(json.loads(request.content)["messages"][-1]["content"])
        requests.append(packet)
        if packet["operation"] == "classify_chat_request":
            reply = {"intent": "infer_experiment_route", "pending_id": None, "reason": "offline routing fixture"}
        else:
            no_answer_key(packet)
            assert context.llm_lease.owners[-1] == controller._deps.orchestrator_agent_name
            reply = ({"kind": "clarify", "changes": [], "question": CLARIFY["summary"]}
                     if packet["operation"] == "amend_experiment_graph" else initial)
        return httpx.Response(200, json={"id": f"offline-{len(requests)}", "model": "fixture",
            "choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}, "finish_reason": "stop"}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: AsyncClient(transport=httpx.MockTransport(record_transport), **kw))
    async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        response = await client.post("/api/planning/message", json={"session_id": controller._planning_session_id,
                                     "message": REQUESTS["fixed"], "backend": provider})
        response.raise_for_status()
        record = pending(response.json())["request"]
    assert [r["operation"] for r in requests] == ["classify_chat_request", "infer_experiment_graph", "amend_experiment_graph"]
    assert requests[1]["inputs"] == requests[2]["inputs"]
    draft = record["draft"]
    assert draft["kind"] == "clarify" and "authored_graph" not in draft
    assert draft["delivery"]["provider"] == provider
    assert draft["inverse_design"]["structured_review"]["status"] == "clarify"
    assert draft["inverse_design"]["structured_review"]["initial"]["delivery"]["response_id"] == "offline-2"
    assert draft["delivery"]["response_id"] == "offline-2"
    assert draft["inverse_design"]["structured_review"]["amendment"]["delivery"]["response_id"] == "offline-3"
    assert "reviewed_digest" not in record and not controller._state.run_metadata.get("runtime_approvals")
