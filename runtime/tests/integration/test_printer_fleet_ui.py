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


def test_bound_edit_refused(fleet):
    client, manager = fleet
    a = register(client, 1)
    manager().save_fleet_selection(a)
    manual_intent(manager(), "publish")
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
            manual_intent(manager(), "publish")
        response = client.post("/api/printer/profile", headers={"X-Printer-Id": value}, json={})
        assert response.status_code == 409
    assert not (manager().profile_root() / "printer_profile.json").exists()


def test_manual_clearance_requires_matching_job_and_fresh_evidence(fleet, monkeypatch):
    client, manager = fleet
    a = register(client, 1)
    manager().save_fleet_selection(a)
    bound = manual_intent(manager(), "publish")
    main._record_manual_printer(manager(), bound, "123")
    from experiments.resource_claims import ClaimStore
    store = ClaimStore(manager().memory_root)
    observation = {"ok": True, "observed_job_id": "000", "observed_job_state": "FINISH",
                   "selected_printer": {"profile_id": a}, "mqtt_snapshot": {"ok": True}}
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
