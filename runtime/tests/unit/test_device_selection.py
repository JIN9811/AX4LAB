"""No device transports: real registry, selection persistence and HTTP boundary."""
import asyncio
from types import SimpleNamespace as NS

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from utils.equipment_profiles import EquipmentProfileStore

URL = "/api/experiment/devices"
RS = "rebot_b601_rs"


def local_client(root):
    from app.device_selection import register
    owner = NS(_paths=NS(memory_root=root), _state=NS(is_paused=False), _run_starting=False,
               _admitting_execution=False, _planning_handoff_active=lambda: False, _run_task=None,
               _planning_request_lock=asyncio.Lock(), snapshot=lambda: {"is_running": False})
    profiles = [{"profile_id": key, "display_name": key, "robot_port": "private-port"}
                for key in ["robotis_omx_ai", RS, RS + "_quest"]]
    profiles[0]["test_fixture"] = "fake"
    profiles.append({"profile_id": "fake", "test_fixture": "fake"})
    app = FastAPI()
    fleet = {"active_profile_id": "one", "policy": "fixed", "available_printers": [
        {"profile_id": "one", "enabled": True}, {"profile_id": "two", "read_only": True}]}
    register(app, lambda: owner, lambda: profiles, lambda: fleet, lambda: False,
             lambda key: key != "utm_windows_v1")
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 5170),
                        headers={"Origin": "http://127.0.0.1"})
    return client, owner


def change(client, role, key, **extra):
    body = {"role": role, "profile_id": key, "revision": client.get(URL).json()["revision"], "confirmed": True}
    return client.post(URL + "/apply", json={**body, **extra})


def test_disabled_survives_reload(tmp_path):
    client, _ = local_client(tmp_path)
    for role in ("robot", "utm"):
        assert change(client, role, None).status_code == 200
    client, _ = local_client(tmp_path)
    view = client.get(URL).json()
    assert view["roles"]["robot"]["selected"] is None
    assert view["roles"]["utm"]["selected"] is None
    assert EquipmentProfileStore(tmp_path).selected_id() == "utm_windows_v1"


def test_rs_variants(tmp_path):
    client, _ = local_client(tmp_path)
    view = change(client, "robot", RS).json()
    robots = view["roles"]["robot"]
    assert robots["selected"] == RS
    assert [row["profile_id"] for row in robots["options"]] == ["robotis_omx_ai", RS]
    assert robots["options"][1]["variants"] == [RS, RS + "_quest"]
    assert "private-port" not in str(view)
    assert view["roles"]["printer"]["options"][1]["read_only"]
    assert change(client, "robot", "unknown").status_code == 422
    assert change(client, "robot", RS + "_quest").status_code == 422


def test_real_robot_with_fixture_reference_remains_selectable(tmp_path):
    client, _ = local_client(tmp_path)
    from app.device_selection import saved_robot
    paths = NS(memory_root=tmp_path)
    old = saved_robot(paths)
    assert change(client, "robot", RS).json()["roles"]["robot"]["policy_matches"]
    assert saved_robot(paths) == old
    assert change(client, "robot", "robotis_omx_ai").status_code == 200
    assert change(client, "robot", "fake").status_code == 422


def test_inherited_quest_is_rs_until_explicitly_pinned(tmp_path):
    from utils.manipulation_profile import save_manipulation_agent_profile
    save_manipulation_agent_profile({"profile_id": RS + "_quest"}, paths=NS(memory_root=tmp_path))
    client, _ = local_client(tmp_path)
    robot = client.get(URL).json()["roles"]["robot"]
    assert robot["selected"] == RS and robot["requires_task_binding"] and robot["inherited"]
    assert not change(client, "robot", RS).json()["roles"]["robot"]["inherited"]


def test_stale_or_busy(tmp_path):
    client, owner = local_client(tmp_path)
    prior = client.get(URL).json()["revision"]
    assert change(client, "robot", RS).status_code == 200
    assert change(client, "robot", None, revision=prior).status_code == 409
    owner._state.is_paused = True
    assert change(client, "robot", None).status_code == 409
    owner._state.is_paused = False
    owner._run_starting = True
    assert change(client, "robot", None).status_code == 409
    assert client.get(URL).json()["roles"]["robot"]["selected"] == RS


def test_specimen_wait_blocks_reassignment_even_when_idle(tmp_path):
    client, owner = local_client(tmp_path)
    owner._state.run_metadata = {"pending_specimen_input": {"specimen_id": "sample"}}
    assert change(client, "robot", RS).status_code == 409
    assert change(client, "utm", None).status_code == 409
    assert not EquipmentProfileStore(tmp_path).path.exists()


def test_utm_requires_paired_worker(tmp_path):
    catalog = EquipmentProfileStore(tmp_path)
    qm = catalog.create("Press B")
    client, _ = local_client(tmp_path)
    assert change(client, "utm", qm.profile_id).status_code == 200
    assert catalog.selected_id() == qm.profile_id
    assert change(client, "utm", "utm_windows_v1").status_code == 409
    assert catalog.selected_id() == qm.profile_id


def test_local_review_required(tmp_path):
    client, _ = local_client(tmp_path)
    assert change(client, "robot", RS, confirmed=False).status_code == 422
    assert client.get(URL, headers={"Origin": "https://elsewhere.test"}).status_code == 403
    assert client.get(URL, headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403
    assert client.post(URL + "/apply", headers={"Origin": "https://elsewhere.test"}, json={
        "role": "robot", "profile_id": RS, "revision": "f"*64, "confirmed": True}).status_code == 403
