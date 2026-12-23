from concurrent.futures import ThreadPoolExecutor

import pytest

from device_bridges.printer_fleet.bridge import PrinterDeviceBridgeManager


def test_same_name_does_not_override_active_id(tmp_path):
    profile = {"protocol": "bambu_lan_v1", "provider": "bambulab_x2d", "label": "Same"}
    bridge = PrinterDeviceBridgeManager.from_devices_config(
        {"printer": {"profiles": {"a": profile, "b": profile}, "default_profile_id": "a"}}, repo_root=tmp_path)
    bridge.save_fleet_selection("b")
    assert bridge._select_profile({"printer_model": "Same X2D"})[0].profile_id == "b"
    assert bridge.config.profile("a").connection_memory_path != bridge.config.profile("b").connection_memory_path


def test_instances(tmp_path):
    from device_bridges.printer_fleet.instances import InstanceStore
    store = InstanceStore(tmp_path / "memory")
    record = dict(protocol="bambu_lan_v1", label="Line", host="192.0.2.1", serial="s1", access_code="xyzsecret")
    a = store.register(record)
    b = store.register(dict(record, host="192.0.2.2", serial="s2"))
    assert a != b and store.get(b)["protocol"] == "bambu_lan_v1"
    assert store.get(a)["label"] == store.get(b)["label"]
    assert not store.get(b)["verified"]
    assert "xyzsecret" not in repr(store.public_profiles())
    manager = PrinterDeviceBridgeManager.from_devices_config({}, repo_root=tmp_path)
    manager.save_fleet_selection(b)
    assert manager.fleet_selection()[0].profile_id == b
    assert manager.bed_clear_memory().path.parent.name == b


def test_duplicate_serial(tmp_path):
    from device_bridges.printer_fleet.instances import InstanceStore
    def add(n):
        try:
            return InstanceStore(tmp_path).register(dict(protocol="bambu_lan_v1", label="Lab", serial="AB123", host=f"192.0.2.{n}"))
        except ValueError:
            return None
    with ThreadPoolExecutor(2) as pool:
        assert sum(bool(x) for x in pool.map(add, [1, 2])) == 1


def test_unknown_protocol():
    from device_bridges.printer_fleet.instances import adapter_for
    with pytest.raises(ValueError):
        adapter_for("mqtt")


def test_repeated_registration_edit_preserves_review_until_station_changes(tmp_path, handoff_no_external):
    from device_bridges.printer_fleet.instances import InstanceStore, private_json
    from device_bridges.printer_fleet.management import Conflict, change

    store = InstanceStore(tmp_path / "memory")
    key = store.register(dict(protocol="bambu_lan_v1", label="Line", station="left",
                              serial="S1", host="192.0.2.1"))
    rows = store.records()
    rows[key].update(verified=True, camera_key="left-cam")
    private_json(store.index, rows)
    manager = PrinterDeviceBridgeManager.from_devices_config({}, repo_root=tmp_path)
    edit = dict(profile_id=key, revision=1, label=" Line ", station=" left ", enabled=True, priority=10)
    assert change(manager, edit) == key
    assert store.records() == rows
    change(manager, dict(edit, station="right"))
    assert store.get(key)["revision"] == 2 and not store.get(key)["verified"]
    with pytest.raises(Conflict, match="revision"):
        change(manager, dict(edit, station="right"))
