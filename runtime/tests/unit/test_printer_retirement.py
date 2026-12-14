"""Portable settings and fail-closed selection on a clean installation."""
import json
import pytest

from scripts.import_printer_profile import import_profile
from device_bridges.printer_fleet.bridge import PrinterDeviceBridgeManager


def test_preserve_supported_profile(tmp_path):
    source = tmp_path / "saved.json"
    dest = tmp_path / "instance" / "printer_profile.json"
    source.write_text(json.dumps({"printer_model": "Bambu Lab X2D",
        "printer_profile": "bambulab_x2d_pla_0p4_nozzle", "storage": "ftps",
        "material": "PLA", "nozzle_diameter_mm": 0.4, "xy_speed_scale_percent": 65}))
    before = source.read_bytes()
    import_profile(source, dest)
    migrated = json.loads(dest.read_text())
    assert source.read_bytes() == before
    assert migrated["xy_speed_scale_percent"] == 65 and migrated["material"] == "PLA"
    assert dest.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        import_profile(source, dest)


def test_reject_unknown_or_existing(tmp_path):
    source = tmp_path / "invalid.json"
    source.write_text('{"printer_profile":"unknown"}')
    dest = tmp_path / "printer_profile.json"
    with pytest.raises(ValueError):
        import_profile(source, dest)
    assert not dest.exists()


def test_no_legacy_adapter(tmp_path):
    with pytest.raises(ValueError):
        PrinterDeviceBridgeManager.from_devices_config(
            {"printer": {"default_profile_id": "missing"}}, repo_root=tmp_path).fleet_selection()
    with pytest.raises(ValueError):
        PrinterDeviceBridgeManager.from_devices_config(
            {"printer": {"profiles": {"a": {"provider": "unknown"}}}}, repo_root=tmp_path).fleet_selection()
