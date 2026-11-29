import json
from types import SimpleNamespace

import pytest

from app.planning_brief import equipment_bindings, update_brief
from tests.unit.test_route_equipment import serial_owner
from agents.core.orchestrator.experiment_route import EquipmentBinding


def test_exact_scoped_equipment_only():
    requirement = EquipmentBinding(ref="device-scope", stage="equipment", operation="read")
    plan = SimpleNamespace(steps=[SimpleNamespace(stage=requirement.stage)], equipment_bindings=[requirement])
    device = {"ref": requirement.ref, "stage": requirement.stage, "connection": "connected", "capabilities": ["read"]}
    assert equipment_bindings(plan, {"devices": [device]}) == [requirement.model_dump()]
    for change in ({"ref": "foreign"}, {"connection": "unknown"}, {"connection": "simulated"},
                   {"stage": None}, {"capabilities": ["other"]}):
        with pytest.raises(ValueError):
            equipment_bindings(plan, {"devices": [{**device, **change}]})


def test_cannot_truncate_an_answer():
    with pytest.raises(ValueError):
        update_brief("1234 mm" * 3000, {"kind": "clarify", "summary": "Which size?"})


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_new_experiment_clarifies_then_designs_without_selecting_a_study(monkeypatch, tmp_path):
    from tests.unit.test_authored_route_flow import fixture_program
    from tests.unit.test_inverse_live import live_route, pending, reopen

    goal = "지금 장비로 준비된 포장 쿠폰 두 종류를 압축 비교하고 싶어."
    question = "두 종류의 차이를 어떤 측정값으로 비교할까요?"
    answer = "최대 압축력(N)을 비교하고, 각 조건 한 번씩 측정해."
    asked = {"kind": "clarify", "language": "ko", "summary": question, "steps": []}
    recorded = iter([asked, fixture_program("fixed")])
    async with live_route(monkeypatch, tmp_path, lambda packet: next(recorded)) as live:
        first = pending(await live.post(goal))
        q = first["request"]["draft"]
        assert q["kind"] == "clarify" and not q.get("authored_graph")
        assert live.packets[0]["inputs"]["planning_brief"] == {"initial_request": goal, "clarifications": []}
        assert not live.packets[0]["inputs"]["studies"]
        assert "equipment" in live.packets[0]["inputs"]
        reopened = reopen(monkeypatch, live.controller, live.session)
        assert reopened._planning_pending_request() == first
        second = pending(await live.post(answer, first))
        draft = second["request"]["draft"]
        assert live.packets[1]["inputs"]["planning_brief"] == {
            "initial_request": goal, "clarifications": [{"question": question, "answer": answer}]}
        assert question in json.dumps(live.packets[1], ensure_ascii=False)
        assert draft["parent_digest"] == q["digest"] and draft["authored_graph"]["execution_enabled"] is False
        assert not draft.get("study_reference") and not draft["knowledge_evidence"]["selected_study_id"]
        assert not reopened._state.run_metadata.get("runtime_approvals")


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_live_packet_and_editor_bind_only_current_instrument(monkeypatch, tmp_path, serial_owner):
    from orchestrator.state import Mode
    from tests.unit.test_authored_route_flow import fixture_program
    from tests.unit.test_inverse_live import live_route, pending

    owner, session = serial_owner

    def model(packet):
        inputs = packet["inputs"]
        connected = [r for r in inputs["equipment"]["devices"] if r["connection"] == "connected"]
        assert len(connected) == 1 and connected[0]["stage"] == "equipment"
        row = connected[0]
        assert row["channels"] == ["weight"] and "read" in row["capabilities"]
        assert not inputs["studies"]
        draft = fixture_program("fixed")
        draft["graph_edit"]["title"] = "시편 질량 비교"
        draft["summary"] = "시편별 질량을 g 단위로 비교합니다."
        draft["protocol"].update(question="두 시편 질량이 다른가?", sampling="시편별 한 번 측정합니다.",
                                 endpoints=[{"metric": "specimen_mass_g", "unit":"g", "stage":"equipment"}])
        draft["equipment_bindings"] = [{"stage":"equipment","ref":row["ref"],"operation":"read"}]
        return draft

    async with live_route(monkeypatch, tmp_path, model) as live:
        live.controller._state.mode = Mode.LIVE
        registry = live.controller._deps.agent_context.tools
        original_resource = registry.resource
        monkeypatch.setattr(registry, "resource",
                            lambda key: (lambda: owner) if key == "serial.existing_owner" else original_resource(key))
        review = pending(await live.post("작업대에 연결된 저울로 준비된 시편 두 개의 질량을 비교할 계획을 세워 줘."))
        draft = review["request"]["draft"]
        assert draft["equipment_review"]["verified_connection_count"] == 1
        assert draft["equipment_review"]["bindings"][0]["operation"] == "read"
        assert (await live.editor(draft["digest"])).status_code == 200
        session.measurement = {**session.measurement, "received_at": 80.0}
        assert (await live.editor(draft["digest"])).status_code == 409
        assert len(live.packets) == 1 and not live.controller._state.run_metadata.get("runtime_approvals")
