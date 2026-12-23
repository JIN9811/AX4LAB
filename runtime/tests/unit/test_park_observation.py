"""Check the subscribed printer path using local fixture MQTT traffic only."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json
import pytest

from device_bridges.printer_fleet import bridge, monitoring
from tests.unit.test_bambu_existing_specimen import fleet  # noqa: F401
from tests.unit.test_printer_monitoring import FakeClient, cleanup  # noqa: F401


@pytest.fixture
def printer(fleet, cleanup, monkeypatch):
    monkeypatch.setattr(bridge, "mqtt", SimpleNamespace(Client=FakeClient))
    fleet.mqtt_client = bridge.BambuMqttReportClient(fleet.config)
    profile = fleet.config.default_profile
    connection = bridge.BambuConnectionMemory(profile.connection_memory_path).load()
    latest = fleet.mqtt_client.read_monitor_snapshot(
        host=connection["host"],serial=connection["serial"],username=connection["auth"]["username"],
        access_code=connection["auth"]["access_code"],timeout_sec=0)
    assert latest["ok"]
    client = FakeClient.instances[0]
    client.emit({"print":{"task_id":"117","gcode_state":"FINISH","home_flag":-1066969704}})
    assert fleet.mqtt_client.park_session(profile) is not None
    return fleet, profile, client


def reason(manager, profile, **kwargs):
    return manager._standalone_park_clearance_blocker(profile, **kwargs)


def test_elapsed_time_alone_does_not_drop_same_observation(printer, monkeypatch):
    manager, profile, client = printer
    assert reason(manager, profile)
    started = datetime.now(timezone.utc)
    monkeypatch.setattr(bridge, "_utc_now", lambda:(started-timedelta(minutes=12)).isoformat())
    manager.save_bed_clear_evidence({"bed_clear_verified":True,"verification_method":"vision"})
    client.emit({"print":{"gcode_state":"FINISH","task_id":"117","bed_temper":22.0}})
    current = bridge.PrinterDeviceBridgeManager(manager.config,repo_root=manager.repo_root)
    assert not reason(current,profile)
    assert not reason(current,profile,consume=True)
    assert reason(manager,profile)
    assert manager.bed_clear_status()["bed_clear_verified"]


@pytest.mark.parametrize("change",["other_job","disconnect","publish","expired_stream","door","record","lost_home","revoked"])
def test_previous_positive_record_does_not_reauthorize_motion(printer,change):
    manager,profile,client = printer
    manager.save_bed_clear_evidence({"bed_clear_verified": True,"verification_method":"operator"})
    assert not reason(manager,profile)
    if change=="other_job":
        client.emit({"print":{"task_id":"118","gcode_state":"RUNNING"}})
    elif change=="disconnect":
        client.disconnect()
        client.on_connect(client,None,None,0)
    elif change=="publish":
        client.emit({"print":{"command":"project_file"}})
    elif change=="expired_stream":
        manager.mqtt_client.park_session(profile).received -= monitoring.MqttMonitor.MAX_AGE+1
    elif change=="door":
        client.emit({"print":{"door_open":True}})
    elif change=="record":
        memory=manager.bed_clear_memory()
        memory.path.write_text(json.dumps({**memory.load(),"updated_at":""}))
    elif change=="lost_home":
        client.emit({"print":{"home_flag":-1066969697}})
    else:
        manager.save_bed_clear_evidence({"bed_clear_verified":False})
    client.emit({"print":{"task_id":"117","gcode_state":"FINISH","home_flag":-1066969704}})
    assert reason(manager,profile)
    assert all("pushing" in command for command in client.commands)
