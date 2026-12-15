"""Conversation inventory is local-only, scoped, and never grants tool execution."""
import pytest

from tests.unit.test_live_conversation import live
from tests.unit.test_device_selection import RS, URL

APPLY = "/api/planning/chat/devices/apply"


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
    result = devices.send(message=message).json()
    assert result["handoff"] == {"destination": "system", "draft": message}
    assert "device_review" not in result
    assert devices.client.get(URL).json() == before
    assert not devices.context.calls


def test_read_selection(devices):
    result = devices.send(message="지금 실험 장비 뭐야?").json()
    assert "OMX" in result["answer"] and "private-port" not in str(result)
    assert "handoff" not in result
    assert not devices.context.calls


def test_system_needs_confirmation(devices):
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
    assert not devices.context.calls


def test_public_no_inventory(devices):
    devices.context.replies.append({"answer": "Public documentation only"})
    response = devices.send(mode="system", public_question=True, message="Show experiment devices")
    assert response.status_code == 200
    assert "device_review" not in response.json()
    assert "OMX" not in str(devices.context.calls)
    assert "robotis_omx_ai" not in str(devices.context.calls)


def test_no_inventory_over_proxy(devices):
    devices.client.headers["X-Forwarded-For"] = "127.0.0.1"
    assert devices.send(message="Show experiment devices").status_code == 403
