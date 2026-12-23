"""Current printer modes keep simulated work distinct from physical transport."""

from pathlib import Path

import pytest

from device_bridges.printer_fleet.bridge import PrinterDeviceBridgeManager


@pytest.fixture
def fleet(tmp_path: Path, monkeypatch):
    manager = PrinterDeviceBridgeManager.from_devices_config({}, repo_root=tmp_path)

    def forbidden(*args, **kwargs):
        pytest.fail("A virtual or unconfigured request must not reach the network")

    monkeypatch.setattr(manager.mqtt_client, "publish_project_file_command", forbidden)
    monkeypatch.setattr(manager.ftps_client, "upload_file", forbidden)
    monkeypatch.setattr(manager.live_probe, "probe_tls_port", forbidden)
    return manager


@pytest.mark.parametrize(
    "params",
    [
        {"runtime_mode": "test"},
        {
            "runtime_mode": "test",
            "test_printer_transport": "virtual",
            "allow_test_printer_live": True,
        },
        {
            "runtime_mode": "test",
            "test_printer_transport": "real",
            "allow_test_printer_live": False,
        },
    ],
)
def test_test_mode_virtual_cannot_promote_to_print_or_eject(fleet, params):
    result = fleet.prepare(
        {
            **params,
            "specimen_id": "sp-test",
            "print": {"start_immediately": True},
            "ejection": {"enabled": True},
        }
    )
    assert result["ok"] and result["printer_path"] == "virtual_bridge"
    assert result["mode"] == "test" and not result["physical_transport"]
    assert result["operator_messages"] and result["printer_transport"]["transport"] == "virtual"
    assert result["print_result"] == {"status": "virtual_finished", "published": False}
    assert (
        result["ejection_result"]["simulated"] and not result["autoejection"]["physical_actuation"]
    )


@pytest.mark.parametrize(
    "params",
    [
        {"runtime_mode": "live"},
        {"runtime_mode": "test", "test_printer_transport": "real", "allow_test_printer_live": True},
    ],
)
def test_missing_physical_connection_cannot_return_virtual_success(fleet, params):
    result = fleet.prepare(
        {**params, "specimen_id": "sp-live", "print": {"start_immediately": True}}
    )
    assert not result["ok"] and result["physical_transport"]
    assert result["failure_code"] == "BAMBU_CONNECTION_INFO_REQUIRED"
    assert not result.get("published") and not result.get("will_publish")
    assert (result.get("print_result") or {}).get("status") != "virtual_finished"
