from fastapi.testclient import TestClient
import pytest
from app import main
from device_bridges.printer_fleet.bridge import PrinterDeviceBridgeManager
from device_bridges.printer_fleet.dispatch import manual_intent


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    def manager():
        return PrinterDeviceBridgeManager.from_devices_config({}, repo_root=tmp_path)
    monkeypatch.setattr(main, "_printer_bridge_manager", manager)
    client = TestClient(main.app)
    return client, manager


def register(client, n):
    response = client.post("/api/printer/fleet/instances", json=dict(
        protocol="bambu_lan_v1", label="Line", serial=f"S{n}", host=f"192.0.2.{n}",
        station="cell", access_code="never-show-this"))
    assert response.status_code == 200
    return response.json()["profile_id"]


def test_public_fleet(fleet):
    client, _ = fleet
    a, b = register(client, 1), register(client, 2)
    payload = client.get("/api/printer/fleet").json()
    assert payload["policy"] == "fixed" and "never-show-this" not in repr(payload)
    assert {a,b} <= {p["profile_id"] for p in payload["available_printers"]}
    assert client.post("/api/printer/fleet", json=dict(profile_id=b, policy="auto", allowed_profile_ids=[a,b])).status_code == 400


def verified(manager):
    target = manager()
    target.fleet_selection()[0].verified = True
    return target


def test_bound_edit_refused(fleet):
    client, manager = fleet
    a = register(client, 1)
    manager().save_fleet_selection(a)
    manual_intent(verified(manager), "publish")
    edit = client.post("/api/printer/fleet/instances", json=dict(profile_id=a, revision=1, enabled=False))
    assert edit.status_code == 409


def test_late_response_discarded(fleet):
    client, manager = fleet
    a, b = register(client, 1), register(client, 2)
    manager().save_fleet_selection(b)
    response = client.post("/api/printer/connection", headers={"X-Printer-Id": a},
                           json=dict(host="192.0.2.8", serial="S1"))
    assert response.status_code == 409
    assert client.get("/api/printer/connection").json()["connection"]["serial"] == "S2"


def test_profile_save_rejects_another_tab_and_claim(fleet):
    client, manager = fleet
    a, b = register(client, 1), register(client, 2)
    manager().save_fleet_selection(b)
    for value in [a, b]:
        if value == b:
            manual_intent(verified(manager), "publish")
        response = client.post("/api/printer/profile", headers={"X-Printer-Id": value}, json={})
        assert response.status_code == 409
    assert not (manager().profile_root() / "printer_profile.json").exists()


def test_manual_clearance_requires_matching_job_and_fresh_evidence(fleet, monkeypatch):
    client, manager = fleet
    a = register(client, 1)
    manager().save_fleet_selection(a)
    bound = manual_intent(verified(manager), "publish")
    main._record_manual_printer(manager(), bound, "123")
    from experiments.resource_claims import ClaimStore
    store = ClaimStore(manager().memory_root)
    observation = {"ok": True, "observed_job_id": "000", "observed_job_state": "FINISH",
                   "selected_printer": {"profile_id": a}, "mqtt_snapshot": {"ok": True, "state_age_sec": 0}}
    def observe(self, payload):
        assert payload["health_only"] and payload["force_mqtt_refresh"]
        return observation
    monkeypatch.setattr(PrinterDeviceBridgeManager, "prepare", observe)
    def clear():
        return client.post("/api/printer/bed-clear", json={"bed_clear_verified": True,
            "bed_clear_required": True, "verification_method":"operator"})
    assert clear().status_code == 409
    assert store.busy(bound["resource"])
    observation["observed_job_id"] = "123"
    assert clear().status_code == 200
    assert not store.busy(bound["resource"])


def test_disabled_selection_can_be_replaced_without_fallback(fleet):
    client, manager = fleet
    a, b = register(client, 1), register(client, 2)
    manager().save_fleet_selection(a)
    assert client.post("/api/printer/fleet/instances", json={"profile_id":a, "revision":1, "enabled":False}).is_success
    assert client.get("/api/printer/fleet").json()["active_profile_id"] == ""
    assert client.post("/api/printer/fleet", json={"profile_id":b}).is_success
    assert manager().fleet_selection()[0].profile_id == b


def test_unknown_state_cannot_start(fleet):
    _, manager = fleet
    assert not manager()._bambu_printer_state_allows_project_start(normalized_report={"state":"UNKNOWN"}, payload={})


def test_stale_at_publish_is_refused_and_never_claims_bed(fleet, monkeypatch):
    client, manager = fleet
    key = register(client, 1)
    manager().save_fleet_selection(key)
    target = verified(manager)
    monkeypatch.setattr(target, "health", lambda _: dict(ok=True, selected_printer={"profile_id":key},
                        observed_job_state="RUNNING", mqtt_snapshot={"ok":True, "state_age_sec":0}))
    from fastapi import HTTPException
    with pytest.raises(HTTPException, match="409"):
        main._reserve_manual_printer(target, "publish")
    from experiments.resource_claims import ClaimStore
    from device_bridges.printer_fleet.dispatch import resource
    assert not ClaimStore(target.memory_root).busy(resource(target.config.profile(key)))


def test_unverified_instance_cannot_be_published(fleet):
    client, manager = fleet
    key = register(client, 1)
    manager().save_fleet_selection(key)
    with pytest.raises(ValueError, match="verified"):
        manual_intent(manager(), "publish")


def test_claimed_upload_probe_cannot_write_a_marker(fleet, monkeypatch):
    client, manager = fleet
    key = register(client, 1)
    manager().save_fleet_selection(key)
    target = manager()
    target.config.profile(key).verified = True
    manual_intent(target, "publish")
    monkeypatch.setattr(type(target.ftps_client), "probe_upload_paths", lambda *a, **k: {"ok": True})
    assert client.post("/api/printer/upload-path-probe", json={"candidate_dirs":["cache"]}).status_code == 409


def test_switch_discards_device_local_artifacts_and_refreshes_controls():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[2] / "web/static/printer.js").read_text()
    switch = script.split("async function saveFleetSelection()",1)[1].split("async function saveAutoejectionConfig",1)[0]
    for name in ("lastHttpArtifactUrl", "lastCameraSnapshotPath", "lastWritableRemoteDir"):
        assert f'{name} = "";' in switch
    for panel in ("refreshBedClearStatus()", "refreshMaterialPriority()", "refreshAutoejectionStatus()"):
        assert panel in switch


def test_selected_tab_conflict_blocks_read(fleet):
    client, manager = fleet
    a, b = register(client, 1), register(client, 2)
    manager().save_fleet_selection(b)
    assert client.get("/api/printer/connection", headers={"X-Printer-Id":a}).status_code == 409


def test_conflicting_workspace_header_and_assigned_camera_are_rejected(fleet, monkeypatch):
    client, manager = fleet
    a, b = register(client, 1), register(client, 2)
    manager().save_fleet_selection(a)
    bound = manager().for_profile(manager().config.profile(b))
    monkeypatch.setattr(main, "_printer_monitor", lambda assigned: bound)
    monkeypatch.setattr(bound, "video_status", lambda *_: pytest.fail("should not query the other camera"))
    assert client.get("/api/printer/video-status", params={"assigned": 1, "profile_id": b},
                      headers={"X-Printer-Id":a}).status_code == 409


def test_assigned_stream_links_follow_the_binding(fleet, monkeypatch):
    client, manager = fleet
    key = register(client, 1)
    bound = manager().for_profile(manager().config.profile(key))
    stream = "/api/printer/video-stream.mjpeg"
    camera = dict(proxy_url=stream, snapshot_url="/api/printer/video-frame.jpg")
    monkeypatch.setattr(main, "_printer_monitor", lambda assigned: bound)
    monkeypatch.setattr(bound, "video_status", lambda payload: dict(video_status=camera, device_screen={
        "camera": camera, "camera_panel":camera}))
    data = client.get("/api/printer/video-status?assigned=1").json()
    assert data["selected_printer"]["profile_id"] == key
    for panel in (data["video_status"], *data["device_screen"].values()):
        assert panel["proxy_url"] == stream + f"?assigned=1&profile_id={key}"
        assert panel["snapshot_url"].endswith(f"?assigned=1&profile_id={key}")
    assert camera["proxy_url"] == stream


@pytest.mark.parametrize("path", ["status", "video-status", "video-frame.jpg", "video-stream.mjpeg"])
def test_monitor_stale_profile_cannot_query_another_printer(fleet, monkeypatch, path):
    client, manager = fleet
    a, b = register(client, 1), register(client, 2)
    manager().save_fleet_selection(a)
    def unexpected(*args):
        pytest.fail("wrong printer contacted")
    for name in ("prepare", "video_status"):
        monkeypatch.setattr(PrinterDeviceBridgeManager, name, unexpected)
    for name in ("_capture_bambu_video_frame_bytes", "_shared_bambu_video", "_bambu_video_config"):
        monkeypatch.setattr(main, name, unexpected)
    response = client.get(f"/api/printer/{path}", params={"profile_id": b})
    assert response.status_code == 409


@pytest.mark.parametrize("path,method", [("status", "prepare"), ("video-status", "video_status")])
def test_monitor_response_identity_and_cached_urls(fleet, monkeypatch, path, method):
    client, manager = fleet
    a, b = register(client, 1), register(client, 2)
    manager().save_fleet_selection(a)
    url = "/api/printer/video-frame.jpg?quality=2&assigned=1&profile_id=old"
    cached = {"selected_printer": {"profile_id":b}, "device_screen":{"camera":{"snapshot_url":url}}}
    monkeypatch.setattr(PrinterDeviceBridgeManager, method, lambda *_: cached)
    assert client.get(f"/api/printer/{path}?profile_id={a}").status_code == 409
    cached["selected_printer"] = {}
    data = client.get(f"/api/printer/{path}?profile_id={a}").json()
    assert data["selected_printer"]["profile_id"] == a
    assert data["device_screen"]["camera"]["snapshot_url"].endswith(f"?quality=2&profile_id={a}")
    assert cached["device_screen"]["camera"]["snapshot_url"] == url


def test_verify_requires_separate_pickup_confirmation(fleet, monkeypatch):
    client, manager = fleet
    key = register(client, 1)
    monkeypatch.setattr(PrinterDeviceBridgeManager, "prepare", lambda *args: dict(
        ok=True, device_identity="measured", observed_job_state="IDLE", selected_printer={"profile_id":key},
        mqtt_snapshot={"ok":True, "state_age_sec":0}))
    url = "/api/printer/fleet/verify"
    payload = {"profile_id":key, "revision":1}
    assert client.post(url, json=payload).status_code == 400
    assert client.post(url, json=dict(payload, route_confirmed=True, camera_key="cam2")).is_success
    assert manager().config.profile(key).camera_key == "cam2"


def observer(client):
    response = client.post("/api/printer/fleet/instances", json=dict(
        protocol="bambu_lan_v1", label="Monitor", serial="OBS01", host="192.0.2.14",
        access_code="private-key", read_only=True, enabled=True))
    assert response.is_success
    return response.json()["profile_id"]


def test_observer_cannot_be_selected_promoted_or_bound(fleet):
    client, manager = fleet
    before = manager().fleet_selection()[0].profile_id
    key = observer(client)
    fleet_data = client.get("/api/printer/fleet").json()
    row = next(p for p in fleet_data["available_printers"] if p["profile_id"] == key)
    assert row.get("read_only") and not row["enabled"] and not row["verified"]
    assert "private-key" not in repr(fleet_data)
    for payload in [dict(profile_id=key), dict(profile_id=before, policy="auto", allowed_profile_ids=[before, key])]:
        assert client.post("/api/printer/fleet", json=payload).status_code == 400
    for route in ["instances", "verify"]:
        assert client.post("/api/printer/fleet/" + route, json=dict(profile_id=key, revision=1,
            enabled=True, read_only=False, route_confirmed=True, station="cell")).status_code == 409
    target = manager()
    with pytest.raises(ValueError):
        target.for_profile(target.config.profile(key))
    with pytest.raises(ValueError):
        target.prepare({"printer_profile_id": key, "runtime_mode": "test"})
    assert manager().fleet_selection()[0].profile_id == before


def test_bad_local_observer_pin_fails_before_any_connection(fleet, monkeypatch):
    from device_bridges.printer_fleet import bridge
    from types import SimpleNamespace
    client, manager = fleet
    key = observer(client)
    pin = manager().config.profile(key).connection_memory_path.with_name("peer.pem")
    pin.write_text("not a certificate")
    def no_network(*a, **kw):
        pytest.fail("bad pin must block the connection")
    monkeypatch.setattr(bridge, "mqtt", SimpleNamespace(Client=no_network))
    result = client.get("/api/printer/fleet/" + key + "/observe")
    assert result.json()["failure_code"] == "INVALID_PRINTER_CERTIFICATE"


def test_registration_name_is_not_device_name_or_dispatch_identity(fleet):
    client, manager = fleet
    result = client.post("/api/printer/fleet/instances", json=dict(
        protocol="bambu_lan_v1", printer_name="Studio desk", serial="TEST2", host="192.0.2.4",
        read_only=True, access_code="private"))
    assert result.is_success
    key = result.json()["profile_id"]
    def get_row():
        return next(p for p in client.get("/api/printer/fleet").json()["available_printers"]
                    if p["profile_id"] == key)
    assert get_row()["label"] == "Studio desk"
    saved_path = manager().config.profile(key).connection_memory_path
    before = saved_path.read_bytes()
    change = dict(profile_id=key, revision=1, label="North")
    assert client.post("/api/printer/fleet/instances", json=change).is_success
    row = get_row()
    assert row["device_name"] == "Studio desk" and row["label"] == "North" and row["read_only"]
    assert saved_path.read_bytes() == before
    assert client.post("/api/printer/fleet/instances", json=change).status_code == 409
    assert client.post("/api/printer/fleet/instances", json={**change,"revision":2,"enabled":True}).status_code == 409


def test_observe_is_passive_redacted_and_does_not_switch(fleet, monkeypatch):
    from types import SimpleNamespace
    from device_bridges.printer_fleet import bridge
    client, manager = fleet
    key = observer(client)
    before = manager().fleet_selection()[0].profile_id
    class Radio:
        def __init__(self, *args, **kwargs): pass
        def username_pw_set(self, *args): pass
        def tls_set(self, **kwargs): pass
        def tls_insecure_set(self, value): pass
        def connect(self, host, port, **kwargs):
            assert host == "192.0.2.14"
        def loop_start(self): self.on_connect(self, None, {}, 0)
        def subscribe(self, topic, **kwargs):
            assert topic == "device/OBS01/report"
            self.on_message(self, None, SimpleNamespace(topic=topic, payload=(
                b'{"print":{"gcode_state":"RUNNING","mc_percent":42,"subtask_name":"private-file"}}')))
        def publish(self, *args, **kwargs): pytest.fail("A read-only observer must never publish")
        def disconnect(self): pass
        def loop_stop(self): pass
    monkeypatch.setattr(bridge, "mqtt", SimpleNamespace(Client=Radio))
    result = client.get("/api/printer/fleet/" + key + "/observe")
    assert result.status_code == 200
    assert result.json()["state"] == "RUNNING" and result.json()["progress_percent"] == 42
    assert not any(word in result.text for word in ["private", "192.0.2.", "OBS01"])
    assert client.get("/api/printer/fleet/" + before + "/observe").status_code == 400
    assert manager().fleet_selection()[0].profile_id == before
