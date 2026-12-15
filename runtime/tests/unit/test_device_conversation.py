"""Conversation inventory is local-only, scoped, and never grants tool execution."""
import pytest

from tests.unit.test_live_conversation import live, repo
from tests.unit.test_device_selection import RS, URL

APPLY = "/api/planning/chat/devices/apply"
LOOKUP = {"lookup": {"kind": "device_capabilities"}}


@pytest.fixture
def devices(live, tmp_path):
    from app.device_selection import register
    live.owner._paths.memory_root = tmp_path
    live.owner._state.is_paused = False
    live.owner.snapshot = lambda: {"is_running": False}
    register(live.app, lambda: live.owner, lambda: [
        {"profile_id": "robotis_omx_ai", "display_name": "OMX"},
        {"profile_id": RS, "robot_port": "private-port"}], lambda: {}, lambda: False, lambda _: False)
    return live


@pytest.mark.parametrize("message", ["실험 장비를 RS로 변경해", "Switch the experiment robot to RS"])
def test_chat_only_hands_off(devices, message):
    before = devices.client.get(URL).json()
    devices.context.replies.extend([LOOKUP, {"answer": "Review first.", "handoff":
        {"destination": "system", "draft": message}}])
    result = devices.send(message=message).json()
    assert result["handoff"] == {"destination": "system", "draft": message}
    assert "device_review" not in result
    assert devices.client.get(URL).json() == before
    assert len(devices.context.calls) == 2


def test_read_selection(devices):
    devices.context.replies.extend([LOOKUP, {"answer": "OMX selected."}])
    result = devices.send(message="지금 실험 장비 뭐야?").json()
    assert "OMX" in result["answer"] and "private-port" not in str(result)
    assert "handoff" not in result
    assert devices.context.calls[-1]["evidence"]["selected"]["robot"]["label"] == "OMX"
    assert "private-port" not in str(devices.context.calls)


def test_system_needs_confirmation(devices, repo):
    devices.context.replies.extend([LOOKUP, {"answer": "Check the robot selection.", "confirmed": True}])
    result = devices.send(mode="system", message="실험 로봇을 RS로 바꿔").json()
    draft = result["device_review"]
    assert draft["roles"]["robot"]["selected"] != RS
    body = {**devices.scope, "change": {"role": "robot", "profile_id": RS, "revision": draft["revision"],
                                     "confirmed": False}}
    assert devices.client.post(APPLY, json=body).status_code == 422
    body["change"]["confirmed"] = True
    assert devices.client.post(APPLY, json={**body, "run_id": "stale"}).status_code == 409
    assert devices.client.post(APPLY, json=body).json()["roles"]["robot"]["selected"] == RS
    assert devices.client.post(APPLY, json=body).status_code == 409
    assert len(devices.context.calls) == 2


def test_public_no_inventory(devices):
    devices.context.replies.append({"answer": "Public documentation only"})
    response = devices.send(mode="system", public_question=True, message="Show experiment devices")
    assert response.status_code == 200
    assert "device_review" not in response.json()
    assert "OMX" not in str(devices.context.calls)
    assert "robotis_omx_ai" not in str(devices.context.calls)


def test_no_inventory_over_proxy(devices):
    devices.context.replies.append(LOOKUP)
    devices.client.headers["X-Forwarded-For"] = "127.0.0.1"
    assert devices.send(message="Show experiment devices").status_code == 403


@pytest.fixture
def rs(devices, monkeypatch, tmp_path):
    import json
    import httpx
    from device_bridges.lerobot import task_console

    url = URL + "/capabilities"
    before = devices.client.get(URL).json()
    assert devices.client.post(URL + "/apply", json=dict(role="robot", profile_id=RS,
        revision=before["revision"], confirmed=True)).is_success
    monkeypatch.setenv("REBOT_RUNTIME_ROOT", str(tmp_path))
    folder = tmp_path / ".runtime/task-console/tasks"
    folder.mkdir(parents=True)
    for key, name in [("printer-scale-utm-left", "Left"), ("printer-scale-utm-right", "Right"),
                      ("unrelated", "Teaching_Replay"), ("retired", "clear_utm_to_disposal")]:
        (folder / (key + ".json")).write_text(json.dumps(dict(task=dict(id=key, name=name,
            root={"private": "never share"}), revision=12, archived_at="then" if key == "retired" else None)))
    def respond(req):
        assert req.method == "GET" and req.url.path == "/api/tasks"
        assert req.headers["X-AX4LAB-Target"] == "physical"
        if devices.remote is None:
            raise httpx.ConnectError("offline")
        return httpx.Response(200, json={"tasks": devices.remote})
    monkeypatch.setattr(task_console, "_client", lambda: httpx.AsyncClient(
        base_url="http://test", transport=httpx.MockTransport(respond)))
    devices.remote = None
    devices.url = url
    devices.printer = dict(profile_id="p", device_name="Left", station="", verified=False, enabled=True)
    devices.app.state.experiment_devices.fleet = lambda: dict(active_profile_id="p", policy="fixed",
        available_printers=[devices.printer], allowed_profile_ids=["p"])
    return devices


def test_offline_tasks_never_imply_readiness_or_cleanup(rs):
    response = rs.client.get(rs.url)
    assert response.status_code == 200
    view = response.json()
    assert view["non_actuating"] is True
    assert view["inventory"] == "offline_index"
    assert view["clearance"]["blocker"] == "RS_CLEARANCE_TASK_REQUIRED"
    assert view["clearance"]["automatic_removal_available"] is False
    assert view["clearance"]["required_operation"] == "clear_utm_to_disposal"
    assert view["clearance"]["after_removal"]["signal"] == "utm_fixture_clear_verified"
    assert view["transfer"]["station"] is None
    assert view["transfer"]["match"] is None
    assert {t["id"] for t in view["tasks"]} == {"printer-scale-utm-left", "printer-scale-utm-right", "unrelated"}
    assert "never share" not in response.text


def test_live_index_replaces_old_revision_and_respects_station(rs):
    rs.remote = [dict(id="printer-scale-utm-right", name="Right", revision=17)]
    rs.printer.update(station="printer_right", verified=True)
    view = rs.client.get(rs.url).json()
    assert view["transfer"]["match"] == {"id":"printer-scale-utm-right", "revision":17}
    assert view["transfer"]["binding"] == "missing"
    assert "printer-scale-utm-left" not in str(view)
    rs.printer.update(read_only=True)
    assert rs.client.get(rs.url).json()["transfer"]["match"] is None
    rs.remote = []
    assert rs.client.get(rs.url).json()["tasks"] == []


def test_follow_up_resolves_again_and_never_replays(rs):
    history = []
    for message, reply in [("505050으로 시험 직전까지", "크기 확인부터 하자."),
                           ("그건 어느 쪽으로 가?", "오른쪽 후보가 있어."),
                           ("끝나면 거긴 누가 비워?", "아직 연결되지 않았어.")]:
        rs.context.replies.extend([LOOKUP, {"answer": reply, "confirmed": True, "execute": True}])
        data = rs.send(message=message, history=history).json()
        assert data == {"answer": reply, "device_summary": True}
        first, second = rs.context.calls[-2:]
        assert first["history"] == history == second["history"]
        assert second["question"] == first["question"] == message
        facts = second["evidence"]
        assert facts["post_test"]["automatic_removal_available"] is False
        assert facts["transfer"]["confirmed_executor"] is None
        assert "station_unverified" in facts["transfer"]["unresolved"]
        assert "no_task_pinned" in facts["transfer"]["unresolved"]
        assert facts["fixture_occupancy"] == "not_observed"
        assert "clear_utm_to_disposal" not in str(facts)
        assert "unrelated" not in str(facts) and "never share" not in str(facts)
        assert "evidence" not in first
        if not history:
            assert facts["inventory"] == "offline_index"
            rs.remote = [dict(id="printer-scale-utm-right", revision=21)]
        else:
            assert facts["transfer"]["candidates"][0]["revision"] == 21
        history.append({"question": message, "answer": reply})


def test_model_can_decline_even_for_same_device_words(rs):
    rs.context.replies.append({"answer": "How do we remove the specimen?"})
    reply = rs.send(message="시편 치우는 건?", history=[{"question":"영어로 번역해줘","answer":"좋아"}])
    assert reply.json() == {"answer":"How do we remove the specimen?"}
    assert len(rs.context.calls) == 1


def test_previous_device_findings_are_not_current_evidence(rs):
    previous = [{"question": "우리 랩에서 505050 시험", "answer": "Old station", "source": "device_capabilities"}]
    rs.context.replies.extend([{"needs_device_evidence":True, "current_question":"Which pickup station?"},
                               {"answer": "No verified station."}])
    assert rs.send(message="그럼 어느 쪽이야?", history=previous).is_success
    routing, summary = rs.context.calls
    assert "Old station" not in str(routing)
    assert routing["history"][0]["source"] == "device_capabilities"
    assert "Old station" not in str(summary)
    assert summary["resolved_question"] == "Which pickup station?"
    assert summary["evidence"]["transfer"]["station"] is None
    rs.endpoint["local_recall"] = False
    assert rs.send(message="그럼?", history=previous).status_code == 403
    assert len(rs.context.calls) == 2


def test_topic_change_after_inventory_uses_regular_chat(rs):
    previous = [{"question": "이송?", "answer": "RS", "source": "device_capabilities"}]
    rs.context.replies.extend([{"needs_device_evidence":False}, {"answer":"How do I remove it?"}])
    reply = rs.send(message="영어로 번역: 어떻게 치워?",history=previous)
    assert reply.json() == {"answer":"How do I remove it?"}
    assert "evidence" not in rs.context.calls[-1]


def test_no_private_lookup_on_external_endpoint(rs):
    rs.endpoint["local_recall"] = False
    rs.context.replies.append(LOOKUP)
    assert rs.send(message="등록된 장비는?").status_code == 403
    assert len(rs.context.calls) == 1 and RS not in str(rs.context.calls)


def test_private_capability_questions_and_native_lookup(rs, repo):
    for msg in ("How do we remove the specimen after testing?", "그러면 시편 치우는건 어떻게할건데"):
        rs.context.replies.extend([LOOKUP, {"answer": "RS needs a separate action."}])
        reply = rs.send(mode="system", message=msg).json()
        assert "RS" in reply["answer"] and "device_review" in reply
    rs.context.replies.extend([LOOKUP, {"answer": "r12"}])
    assert "r12" in rs.send(message="What can the cell actually do?").json()["answer"]
    assert len(rs.context.calls) == 6
    rs.context.replies.append(LOOKUP)
    rs.client.headers["X-Forwarded-For"] = "localhost"
    assert rs.client.get(rs.url).status_code == 403
    assert rs.send(message="시편 이송은?").status_code == 403


def test_planning_keeps_task_inventory_private_and_respects_inheritance(rs, monkeypatch):
    from tests.unit.test_route_equipment import environment
    from app import device_selection, device_capabilities
    from app.route_equipment import equipment_for_planning
    ctrl, ctx = environment("live")
    ctrl._paths = rs.owner._paths
    monkeypatch.setattr(device_capabilities, "_saved", lambda: pytest.fail("ORC read private tasks"))
    ctx["experiment_devices"] = {"robot": RS}
    view = equipment_for_planning(ctrl, ctx)["handling"]
    assert view["clearance"]["blocker"] == "RS_CLEARANCE_TASK_REQUIRED"
    assert view["inventory"] == "not_queried" and view["non_actuating"]
    assert "candidates" not in str(view) and "binding" not in view["transfer"]
    monkeypatch.setattr(device_selection, "load_manipulation_agent_profile",
                        lambda **kw: {"profile_id": "rebot_b601_rs_quest"})
    ctx["experiment_devices"] = {}
    assert equipment_for_planning(ctrl, ctx)["handling"] == view
    ctx["experiment_devices"] = {"robot": None}
    assert "handling" not in equipment_for_planning(ctrl, ctx)


@pytest.mark.parametrize("change", ["revision","archive","binding"])
def test_changed_task_evidence_while_model_answers_is_withheld(rs, change):
    rs.remote = [dict(id="printer-scale-utm-right", revision=17)]
    rs.printer.update(station="printer_right", verified=True)
    original = rs.context.complete
    async def update(*args, **kwargs):
        result = await original(*args, **kwargs)
        if len(rs.context.calls) == 2:
            if change == "revision":
                rs.remote[0]["revision"] += 1
            elif change == "archive":
                rs.remote.clear()
            else:
                rs.owner._state.current_experiment_spec = {"mtc_task": {}}
        return result
    rs.context.complete = update
    rs.context.replies.extend([LOOKUP, {"answer": "Outdated statement."}])
    reply=rs.send(message="Which route?")
    assert reply.status_code == 409 and "Outdated" not in reply.text
