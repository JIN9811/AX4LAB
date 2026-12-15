"""Temporary fleet memories only. These tests never open a printer connection."""
import pytest

from app.device_capabilities import reviewed_routes
from app.device_selection import _printers
from app.specimen_pipeline import pin
from device_bridges.printer_fleet import dispatch, management
from device_bridges.printer_fleet.bridge import BambuConnectionMemory, PrinterDeviceBridgeManager
from device_bridges.printer_fleet.instances import LAN, private_json


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    profiles = {}
    for key in ("left", "right"):
        profiles[key] = dict(label=f"Bench {key}", station=f"printer_{key}", camera_key=f"cam_{key}",
                             protocol=LAN, verified=True)
        path = tmp_path / "memory" / "printers" / key / "connection.json"
        BambuConnectionMemory(path).save_from_payload(
            dict(host=f"{key}.invalid", serial=f"S-{key}", printer_name="Studio printer"))
    config = {"printer": {"default_profile_id": "left", "profiles": profiles}}
    monkeypatch.setattr(PrinterDeviceBridgeManager, "prepare",
                        lambda *a, **kw: pytest.fail("unexpected hardware query"))
    return PrinterDeviceBridgeManager.from_devices_config(config, repo_root=tmp_path)


@pytest.mark.parametrize("selection", ["missing", "disabled"])
def test_unavailable_selection_lists_printers_without_implicit_fallback(fleet, selection):
    fleet.save_fleet_selection("right")
    if selection == "missing":
        del fleet.config.profiles["right"]
    else:
        fleet.config.profile("right").enabled = False
    payload = fleet.fleet_payload()
    assert payload["ok"] is False and payload["status"] == "unconfigured"
    group = _printers(payload)
    assert not group["selected"] and group["allowed"] == []
    assert group["options"][0]["profile_id"] == "left"
    with pytest.raises(ValueError):
        dispatch.snapshot(fleet)


def test_device_selection_displays_operator_alias_not_duplicate_studio_name(fleet):
    options = _printers(fleet.fleet_payload())["options"]
    assert [entry["label"] for entry in options] == ["Bench left", "Bench right"]


@pytest.mark.parametrize("field", ["host", "serial", "access_code", "model", "printer_name",
                                   "lan_mode_confirmed", "developer_mode_confirmed"])
def test_details_reject_connection_fields_without_incrementing_revision(fleet, field):
    record = {"profile_id": "left", "revision": 1, field: "not-saved"}
    with pytest.raises(ValueError, match="/api/printer/connection"):
        management.change(fleet, record)
    assert not (fleet.memory_root / "printers" / "instances.json").exists()


def test_verification_rejects_unsaved_connection_before_io(fleet):
    with pytest.raises(ValueError, match="/api/printer/connection"):
        management.change(fleet, dict(profile_id="left", revision=1, camera_key="cam_left",
                                      route_confirmed=True, host="new.invalid"), verify=True)


def test_details_redirect_camera_changes_to_verification(fleet):
    with pytest.raises(ValueError, match="/api/printer/fleet/verify"):
        management.change(fleet, dict(profile_id="left", revision=1, camera_key="new_camera"))


@pytest.mark.parametrize("host,serial", [("other.invalid", "s-right"), ("RIGHT.invalid", "different")])
def test_duplicate_registration_identifies_conflict_without_credentials(fleet, host, serial):
    record = dict(protocol=LAN, host=host, serial=serial, label="Duplicate")
    with pytest.raises(ValueError, match="Bench right") as error:
        management.change(fleet, record)
    assert serial not in str(error.value) and host not in str(error.value)


def test_station_bound_to_trimmed_alias_does_not_invalidate_verification(fleet):
    management.change(fleet, dict(profile_id="left", revision=1, station=" printer_left "))
    fresh = PrinterDeviceBridgeManager.from_devices_config({}, repo_root=fleet.repo_root)
    row = fresh.config.profile("left")
    assert row.station == "printer_left" and row.verified


def _selection(fleet):
    private_json(fleet.config.connection_memory_path, dict(policy="auto", active_profile_id="left",
                                                          allowed_profile_ids=["left", "right"]))
    return dispatch.snapshot(fleet)


def _queue_request(fleet):
    route = reviewed_routes(_printers(fleet.fleet_payload()), [
        {"id": "printer-scale-utm-right", "revision": 7}])[0]
    spec = pin(dict(printer_selection=dispatch.snapshot(fleet), specimen_id="s", specimen_size_mm=[20]*3,
                    workcell_transfer_review=dict(run_id="r", specimen_id="s", size=[20]*3)), route)
    return dict(experiment_spec=spec, runtime_mode="live", run_id="r", specimen_id="s")


def test_verified_left_and_right_use_only_reviewed_pickup(fleet, monkeypatch):
    data = management.save_policy(fleet, "left", "auto", ["left", "right"])
    assert data["allowed_profile_ids"] == ["left", "right"]
    payload = _queue_request(fleet)

    def ready(manager, profile, claims):
        assert profile.profile_id == "right"
        return {**profile.redacted(), "resource": dispatch.resource(profile),
                "revision": dispatch.revision(manager, profile), "age_sec": 0, "ready": True,
                "claimed": False, "volume": [50]*3}

    monkeypatch.setattr(dispatch, "candidate", ready)
    assert dispatch.admission(fleet, payload) == dispatch.resource(fleet.config.profile("right"))
    binding, needs = payload["_selection"]
    assert binding["printer_profile_id"] == "right" and binding["camera_key"] == "cam_right"
    assert binding["station"] == needs["station"] == "printer_right"
    assert fleet.fleet_selection()[0].profile_id == "left"


@pytest.mark.parametrize("field,value", [
    ("station", "table"), ("station", ""), ("verified", False), ("enabled", False),
    ("read_only", True), ("protocol", "unknown"), ("camera_key", ""),
])
def test_mixed_auto_rejects_ineligible_peer(fleet, field, value):
    setattr(fleet.config.profile("right"), field, value)
    with pytest.raises(ValueError):
        management.save_policy(fleet, "left", "auto", ["left", "right"])
    assert not fleet.config.connection_memory_path.exists()


def test_fixed_observer_cannot_overwrite_previous_selection(fleet):
    management.save_policy(fleet, "left", "fixed", [])
    fleet.config.profile("right").read_only = True
    with pytest.raises(ValueError):
        management.save_policy(fleet, "right", "fixed", [])
    assert fleet.fleet_memory().load()["active_profile_id"] == "left"


def test_shared_pickup_still_requires_same_camera(fleet):
    right = fleet.config.profile("right")
    right.station = "printer_left"
    with pytest.raises(ValueError):
        management.save_policy(fleet, "left", "auto", ["left", "right"])
    right.camera_key = "cam_left"
    assert management.save_policy(fleet, "left", "auto", ["left", "right"])["policy"] == "auto"


def test_split_policy_never_guesses_a_station_without_route(fleet):
    policy = _selection(fleet)
    with pytest.raises(ValueError, match="route"):
        dispatch.choose(fleet, {"experiment_spec": {"printer_selection": policy}}, None)


@pytest.mark.parametrize("change", ["run", "specimen", "size", "missing", "revision", "mode", "target"])
def test_cross_station_admission_checks_review_before_printer_io(fleet, change):
    _selection(fleet)
    payload = _queue_request(fleet)
    spec = payload["experiment_spec"]
    if change == "run":
        payload["run_id"] = "other"
    elif change == "specimen":
        payload["specimen_id"] = "other"
    elif change == "size":
        spec["specimen_size_mm"] = [30]*3
    elif change == "missing":
        spec.pop("workcell_transfer_review")
    else:
        spec["mtc_task"][change] = {"revision": 0, "mode": "plan_only", "target": "virtual"}[change]
    with pytest.raises(ValueError):
        dispatch.admission(fleet, payload)
    assert "_selection" not in payload
