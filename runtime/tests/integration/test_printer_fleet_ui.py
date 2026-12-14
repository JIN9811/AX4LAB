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


def test_assigned_stream_links_follow_the_binding(fleet, monkeypatch):
    client, _ = fleet
    stream = "/api/printer/video-stream.mjpeg"
    camera = dict(proxy_url=stream, snapshot_url="/api/printer/video-frame.jpg")
    monkeypatch.setattr(main, "_printer_monitor", lambda assigned: type("Video", (), {
        "video_status": lambda self, payload: dict(video_status=dict(camera), device_screen={
            "camera": dict(camera), "camera_panel":dict(camera)})})())
    data = client.get("/api/printer/video-status?assigned=1").json()
    for panel in (data["video_status"], *data["device_screen"].values()):
        assert panel["proxy_url"] == stream + "?assigned=1"
        assert panel["snapshot_url"].endswith("?assigned=1")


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
