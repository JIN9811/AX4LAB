"""No device startup or network transport is used by these route checks."""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes.lerobot import install_lerobot
from app.routes.manipulation import install_manipulation


def test_inference_host_has_no_robot_or_model_binding(tmp_path):
    from device_bridges.lerobot.remote_inference import resolve_endpoint
    app = FastAPI()
    install_lerobot(app, SimpleNamespace(RUNTIME_PATHS=SimpleNamespace(memory_root=tmp_path)))
    client = TestClient(app)
    url = "/api/lerobot/remote-endpoints"
    key = client.post(url, json={"name": "Compute", "endpoint": "127.0.0.1:17447"}).json()["id"]
    for profile, policy in [("robotis_omx_ai", "smolvla"), ("another_arm", "pi05")]:
        host = resolve_endpoint(tmp_path, key, profile, policy)
        assert not host.profile_id and not host.fps and not host.deployment
        assert host.endpoint == "tcp/127.0.0.1:17447"
    assert client.delete(f"{url}/{key}").json()["endpoints"] == {}
    assert client.get(url).json()["endpoints"] == {}


def test_remote_registry_is_shared_but_policy_selections_are_independent(tmp_path):
    app = FastAPI()
    checked = []
    bridge = SimpleNamespace(check_remote_endpoint=lambda entry: checked.append(entry.deployment) or {"ok": True})
    services = SimpleNamespace(RUNTIME_PATHS=SimpleNamespace(memory_root=tmp_path), _lerobot_bridge=lambda: bridge)
    install_lerobot(app, services)
    install_manipulation(app, services)
    client = TestClient(app)
    url = "/api/lerobot/remote-endpoints"
    standalone = "/api/lerobot/rollout/config"
    agent = "/api/lerobot/manipulation-agent/config"
    item = dict(name="Thor", profile_id="robotis_omx_ai", endpoint="127.0.0.1:17447",
                deployment="omx-45000", semantics="omx-v1", fps=15)
    for invalid in ({"endpoint":"http://127.0.0.1"}, {"endpoint":"localhost:99999"},
                    {"deployment":"--policy.path=foo"}, {"expected_artifact":"not-a-hash"}, {"fps":0}):
        assert client.post(url, json={**item, **invalid}).status_code == 422
    key = client.post(url, json=item).json()["id"]
    assert client.get(url).json()["endpoints"][key]["endpoint"] == "tcp/127.0.0.1:17447"
    assert client.post(url, json=item).status_code == 409
    assert not checked
    assert client.post(f"{url}/{key}/check").json()["ok"]
    assert checked == [item["deployment"]]
    remote = dict(profile_id=item["profile_id"], policy_type="smolvla", rollout_inference_type="remote",
                  rollout_remote_endpoint_id=key)
    local = {**remote, "rollout_inference_type":"sync", "rollout_remote_endpoint_id":""}
    for api in (standalone, agent):
        assert client.post(api, json={**remote, "profile_id":"other"}).status_code == 422
    assert client.post(agent, json=remote).json()["ok"]
    tasks = client.get(agent).json()["editor_profile"]["task_profiles"]
    assert tasks["transfer_to_utm"]["rollout_remote_endpoint_id"] == key
    assert not tasks["clear_utm_to_disposal"]["rollout_remote_endpoint_id"]
    assert not client.get(standalone).json()["profile"]["rollout_remote_endpoint_id"]
    assert client.delete(f"{url}/{key}").status_code == 409
    assert client.post(standalone, json=remote).json()["ok"]
    assert client.post(agent, json=local).json()["ok"]
    assert client.get(standalone).json()["profile"]["rollout_remote_endpoint_id"] == key
    assert client.delete(f"{url}/{key}").status_code == 409
    assert client.post(standalone, json=local).json()["ok"]
    assert client.delete(f"{url}/{key}").json()["endpoints"] == {}
    assert client.post(f"{url}/{key}/check").status_code == 404
