"""The standalone alignment panel uses the canonical Virtual Lab layout writer."""
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from device_bridges.lerobot import manipulation_api, task_console, workcell_alignment

PATH = "/api/lerobot/b601/workcell-alignment"


@pytest.fixture
def alignment(monkeypatch):
    responses = {
        ("GET", "/api/scene"): (200, {
            "schema": "ax4lab.scene.v1", "frame": "world", "revision": 39, "entities": [
                {"id": "scale", "world_transform": [[1, 0, 0, 1], [0, 1, 0, 2], [0, 0, 1, 3], [0, 0, 0, 1]]},
                {"id": "utm"},
            ],
        }),
        ("GET", "/api/layout"): (200, {
            "layout": {"revision": 39, "entities": [
                {"id": "scale", "xyz_mm": [104, 291, 0]},
                {"id": "utm", "xyz_mm": [0, 0, 0]},
            ]},
            "etag": "scene-etag",
        }),
        ("GET", "/api/position-update"): (200, {
            "job": {"id": "old", "revision": 33, "status": "partial", "results": {
                "printer_left": {"pose_accepted": False, "bed": {"accepted": True}},
            }},
        }),
        ("GET", "/api/environments"): (200, {
            "moveit": {"connected": True, "state": "connected", "revision": 39},
            "isaac": {"connected": False, "state": "standby", "revision": 39},
        }),
        ("POST", "/api/position-update"): (202, {"job": {"id": "new", "status": "queued"}}),
    }
    requests = []

    def owner(request):
        requests.append(request)
        code, data = responses[request.method, request.url.path]
        if code is None:
            raise httpx.ReadTimeout("ambiguous response")
        return httpx.Response(code, json=data)

    monkeypatch.setattr(workcell_alignment, "_client", lambda: httpx.AsyncClient(
        base_url=workcell_alignment.SCENE_URL, transport=httpx.MockTransport(owner)))
    app = FastAPI()
    app.include_router(task_console.router)
    app.include_router(manipulation_api.router)
    with TestClient(app, base_url="http://127.0.0.1:7861", client=("127.0.0.1", 60000)) as client:
        yield client, responses, requests


def test_isaac_lab_export_reads_one_snapshot_from_the_workcell(alignment, monkeypatch):
    from types import SimpleNamespace
    client, responses, requests = alignment
    snapshot = responses["GET", "/api/scene"][1]
    snapshot["bed_revision"] = 314
    observed = []
    def build(value):
        observed.append(value)
        return {"stage_path": "workcell-r39-b314.usda"}
    monkeypatch.setattr(manipulation_api, "_provider", lambda: SimpleNamespace(export_isaac_lab=build))
    route = "/api/manipulation/workcell/isaac-lab"
    assert client.post(route, json={}, headers={"origin": "https://example.org"}).status_code == 403
    assert client.post(route, json={}).json()["stage_path"] == "workcell-r39-b314.usda"
    assert observed == [snapshot]
    assert [(r.method, r.url.path) for r in requests] == [("GET", "/api/scene")]


def test_review_distinguishes_saved_measurement_and_environment_revisions(alignment):
    client, _, requests = alignment
    result = client.get(PATH)
    assert result.status_code == 200
    value = result.json()
    assert value["revision"] == 39 and value["job"]["revision"] == 33
    assert list(value["devices"]) == ["scale"]
    assert value["devices"]["scale"]["world_transform"][0][3] == 1
    assert value["environments"]["moveit"]["current"] is True
    assert value["environments"]["isaac"]["current"] is False
    assert all(request.method == "GET" for request in requests)


def test_measure_uses_selected_targets_and_canonical_etag(alignment):
    client, _, requests = alignment
    result = client.post(PATH, json={"revision": 39, "targets": ["printer_right"]})
    assert result.status_code == 202
    assert result.json()["job"]["id"] == "new"
    assert [(r.method, r.url.path) for r in requests] == [
        ("GET", "/api/layout"), ("POST", "/api/position-update"),
    ]
    assert json.loads(requests[-1].content) == {"etag": "scene-etag", "targets": ["printer_right"]}


def test_simulation_scene_preserves_full_world_snapshot_and_checks_revision(alignment):
    client, responses, requests = alignment
    result = client.get(f"{PATH}/scene?revision=39")
    assert result.status_code == 200
    assert result.json() == responses["GET", "/api/scene"][1]
    assert client.get(f"{PATH}/scene?revision=38").status_code == 409
    assert [request.url.path for request in requests] == ["/api/scene", "/api/scene"]


def test_bed_revision_changes_independently_and_exposes_hold_state(alignment):
    client, responses, requests = alignment
    scene = responses["GET", "/api/scene"][1]
    scene["bed_revision"] = 2
    scene["entities"].append({"id": "printer_right", "asset": "printer", "world_transform": [],
                              "bed_offset_m": .15, "state": {"bed_down_mm": 110}})
    scene["bed_tracking"] = {"printer_right": {"state": "holding", "observed_down_mm": None}}
    moveit = responses["GET", "/api/environments"][1]["moveit"]
    moveit.update(connected=False, state="pending", message="Applying printer beds", bed_revision=1)
    assert client.get(f"{PATH}/scene?revision=39&bed_revision=1").status_code == 409
    assert client.get(f"{PATH}/beds").json() == {
        "bed_revision": 2, "beds": {"printer_right": {
            "bed_down_mm": 110, "bed_offset_m": .15, "state": "holding", "observed_down_mm": None,
        }},
    }
    value = client.get(PATH).json()
    assert value["environments"]["moveit"]["current"]
    assert not value["environments"]["moveit"]["beds_current"]
    assert client.post(PATH, json={"revision": 39, "bed_revision": 1, "targets": ["printer_right"]}).status_code == 409
    assert all(request.method == "GET" for request in requests)


@pytest.mark.parametrize(("changes", "code"), [
    ({"revision": 38}, 409),
    ({"targets": ["utm"]}, 422),
    ({"targets": ["scale", "scale"]}, 422),
])
def test_invalid_or_stale_request_never_captures(alignment, changes, code):
    client, _, requests = alignment
    payload = {"revision": 39, "targets": ["scale"]}
    assert client.post(PATH, json=payload | changes).status_code == code
    assert all(request.method == "GET" for request in requests)


def test_remote_caller_and_duplicate_capture_attempt_are_blocked(alignment):
    client, responses, requests = alignment
    payload = {"revision": 39, "targets": ["scale"]}
    assert client.post(PATH, json=payload, headers={"origin": "http://outside"}).status_code == 403
    assert not requests
    responses["POST", "/api/position-update"] = 409, {"error": "이미 진행 중"}
    assert client.post(PATH, json=payload).json()["detail"] == "이미 진행 중"
    count = len(requests)
    responses["POST", "/api/position-update"] = None, None
    assert client.post(PATH, json=payload).status_code == 504
    assert len(requests) - count == 2


def test_workcell_joints_share_live_measurements_and_drop_stale_positions(alignment):
    import time

    client, responses, requests = alignment
    sample = dict(timestamp=time.time(), names=[f"left_joint{i}" for i in range(1, 7)] + ["left_gripper_joint1"],
                  positions=[0, 0, 0, 0, 0, 0, 0.05])
    responses["GET", "/api/live"] = 200, {"joints": sample, "utm": {"unrelated": True}}
    view = client.get(PATH + "/joints").json()
    assert view["arms"] == {"left": {"angles_rad": [0] * 6, "jaw_travel_m": [0.05, None]}}
    assert "utm" not in view
    sample["timestamp"] -= 10
    assert client.get(PATH + "/joints").json() == {"state": "stale"}
    assert [(r.method, r.url.path) for r in requests] == [("GET", "/api/live")] * 2
