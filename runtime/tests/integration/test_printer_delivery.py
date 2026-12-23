"""Test AX4LAB exports and pre-publish rechecks without a LAN or any printer."""

import hashlib
import socket
import zipfile
from dataclasses import replace
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from app import main
from device_bridges.printer_fleet import artifact_delivery as delivery
from device_bridges.printer_fleet.bridge import BambuConnectionMemory, PrinterDeviceBridgeManager
from tests.unit.test_printer_artifact_delivery import request


@pytest.fixture
def enabled(tmp_path, monkeypatch):
    paths = replace(
        main.RUNTIME_PATHS,
        repository_root=tmp_path,
        memory_root=tmp_path / "memory",
        artifact_root=tmp_path / "artifacts",
        runtime_root=tmp_path / "runtime",
    )
    monkeypatch.setattr(main, "RUNTIME_PATHS", paths)
    monkeypatch.setattr(main, "BAMBU_HTTP_EXPORT_ROOT", paths.artifact_root / "bambu_http_exports")
    manager = PrinterDeviceBridgeManager.from_devices_config(
        {
            "printer": {
                "profiles": {
                    "bench": {
                        "provider": "bambulab_x2d",
                        "verified": True,
                        "station": "printer_left",
                    }
                }
            }
        },
        paths=paths,
    )
    BambuConnectionMemory(manager.config.default_profile.connection_memory_path).save_from_payload(
        {
            "serial": "stand",
            "host": "192.168.70.23",
            "auth": {"access_code": "local-test-only", "username": "bblp"},
        }
    )
    monkeypatch.setattr(main, "_printer_bridge_manager", lambda: manager)
    monkeypatch.setattr(main, "_detect_printer_reachable_host", lambda p: "192.168.70.40")
    monkeypatch.setattr(manager, "_detect_printer_reachable_host", lambda p: "192.168.70.40")
    # Map just the network boundary to the isolated loopback device. Keep the
    # actual LAN eligibility checks and the application's real HTTP client.
    register = delivery._register

    def local_register(addr, peer, *args, **kwargs):
        assert addr == ("192.168.70.40", address[1]) and peer == "192.168.70.23"
        return register(address, "127.0.0.2", *args, **kwargs)

    monkeypatch.setattr(delivery, "_register", local_register)
    probe = main._probe_bambu_http_artifact_fetch

    async def local_probe(url, **kwargs):
        return await probe(url.replace("192.168.70.40", "127.0.0.1"), **kwargs)

    monkeypatch.setattr(main, "_probe_bambu_http_artifact_fetch", local_probe)
    monkeypatch.setattr(
        manager.mqtt_client,
        "publish_project_file_command",
        lambda **kw: pytest.fail("No MQTT command expected"),
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = sock.getsockname()
    monkeypatch.setenv("AX4LAB_PORT", str(address[1]))
    monkeypatch.setenv("AX4LAB_HOST", "127.0.0.1")
    source = tmp_path / "sample.gcode.3mf"
    with zipfile.ZipFile(source, "w") as z:
        z.writestr(
            "Metadata/plate_1.gcode",
            "; filament: 1\n; filament_type = PLA\nG90\nM83\nG1 X130 Y120 Z0.2 E1\n",
        )
    try:
        yield manager, source, address
    finally:
        delivery.close_deliveries()


def export(manager, source, address, owner):
    if owner == "manual":
        cli = TestClient(main.app, base_url=f"http://127.0.0.1:{address[1]}")
        return cli.post(
            "/api/printer/http-artifact-route",
            json={"artifact_path": str(source), "verify_fetch": True},
        ).json()
    return manager._prepare_bambu_http_artifact_route(
        artifact_path=source,
        connection={"host": "192.168.70.23"},
        payload={"runtime_mode": "live"},
        plate_id=1,
        expected_artifact_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
    )


@pytest.mark.parametrize("owner", ["manual", "experiment"])
def test_control_server_stays_private_and_revalidates_expired_job_before_publish(enabled, owner):
    manager, source, address = enabled
    result = export(*enabled, owner)
    assert result["ok"] and result["printer_fetch_ready"] and not result["will_publish"], result
    url = result["artifact_url"]
    route = urlsplit(url).path
    assert request(address, route, "127.0.0.1")[:2] == (200, source.read_bytes())
    assert request(address, "/api/state")[0] == 404
    delivery.close_deliveries()
    assert delivery.refresh(manager, url, 1) == ""
    assert request(address, route)[:2] == (200, source.read_bytes())
    delivery.close_deliveries()
    assert delivery.refresh(manager, url, 2) == delivery.FAILURE
    path = manager.artifact_root / "bambu_http_exports" / route.split("/")[-2] / source.name
    path.write_bytes(b"new")
    assert delivery.refresh(manager, url, 1) == delivery.FAILURE
    assert not delivery._SERVERS


@pytest.mark.parametrize("owner", ["manual", "experiment"])
def test_busy_lan_port_reports_blocked_without_claiming_transfer_ready(enabled, owner):
    with socket.socket() as sock:
        sock.bind(enabled[2])
        result = export(*enabled, owner)
        assert not result.get("printer_fetch_ready") and not result.get("will_publish")
        assert (
            result.get("failure_code") == delivery.FAILURE
            or result["server_fetch_probe"]["failure_code"] == delivery.FAILURE
        )
    assert not delivery._SERVERS


def test_configured_external_server_is_never_rebound_locally(enabled):
    manager, source, _address = enabled
    result = manager._prepare_bambu_http_artifact_route(
        artifact_path=source,
        connection={"host": "192.168.70.23"},
        payload={"runtime_mode": "live", "public_base_url": "http://192.0.2.10:8000"},
        plate_id=1,
        expected_artifact_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
    )
    assert result["ok"] and result["artifact_url"].startswith("http://192.0.2.10:8000/")
    assert not delivery._SERVERS
