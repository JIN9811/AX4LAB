"""Offline checks of the single X2D job-bound cooling synchronization point."""

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from device_bridges.printer_fleet import bridge, monitoring, park_cooling
from device_bridges.printer_fleet.providers.bambu_autoejection import (
    BambuGcodeAutoejectionValidator, PARK_FANS_OFF, PARK_HOLD, PARK_MOVE, PARK_SYNC, PARK_WAIT,
)
from tests.unit.test_bambu_existing_specimen import fleet, START
from tests.unit.test_x2d_first_layer_lower_bed import archive, PLATE


def frame(**overrides):
    data = dict(task_id="park-1", subtask_name="cool", gcode_state="PAUSE", stg_cur=5,
                bed_temper=35., bed_target_temper=0, nozzle_target_temper=0, print_error=0, mc_err=0)
    return dict(ok=True, cache_status="refreshed", received_at=datetime.now(timezone.utc).isoformat(),
                report={"print": {**data, **overrides}})


def test_monitored_park_is_explicit_and_has_only_one_resumable_pause(tmp_path, fleet):
    src = archive(tmp_path)
    finish = bridge.AutoEjectionConfig.from_dict({"post_print_action": "lower_bed"})
    for monitored in (False, True):
        r = fleet._patch_bambu_native_autoejection_for_prepare(
            artifact_path=src, plate_id=1, payload={"monitored_park": monitored}, finish=finish)
        assert r["ok"], r
        with ZipFile(Path(r["patched_artifact_path"])) as z:
            text = z.read(PLATE).decode()
        assert r["validation"]["monitored_park"] is monitored
        if not monitored:
            assert PARK_HOLD not in text and PARK_WAIT in text
            continue
        sequence = ["M106 P2 S255", "M106 P10 S255", PARK_SYNC, PARK_HOLD, *PARK_FANS_OFF, PARK_MOVE]
        positions = [text.index(cmd) for cmd in sequence]
        assert positions == sorted(positions)
        assert PARK_WAIT not in text and text.count(PARK_HOLD) == 1
        assert text.split(PARK_HOLD + "\n", 1)[1].startswith("M104 S0 T0\nM104 S0 T1\n")
        previous = text.replace(PARK_HOLD + "\nM104 S0 T0\nM104 S0 T1", PARK_HOLD)
        assert BambuGcodeAutoejectionValidator().validate(previous, post_print_action="lower_bed")["ok"]
        for invalid in [text.replace(PARK_HOLD, PARK_WAIT), "M400 U1\n" + text, text.replace(PARK_SYNC, "")]:
            assert not BambuGcodeAutoejectionValidator().validate(invalid, post_print_action="lower_bed")["ok"]


@pytest.mark.parametrize("change", [
    {"bed_temper": 45.}, {"bed_temper": 35.1}, {"bed_temper": 0}, {"bed_temper": None},
    {"task_id": "other"}, {"subtask_name": "other"}, {"gcode_state": "FINISH"},
    {"gcode_state": "RUNNING"}, {"stg_cur": 16}, {"stg_cur": None}, {"mc_err": 3},
    {"print_error": 4}, {"bed_target_temper": 60}, {"nozzle_target_temper": 140},
])
def test_never_release_another_pause_or_hot_bed(fleet, change):
    assert park_cooling.decision(fleet, frame(**change), "park-1", "cool") != "release"


@pytest.mark.parametrize("source", ["direct", "saved", "next_run"])
def test_live_bridge_watch_uses_actual_job_and_never_repeats_resume(tmp_path, fleet, monkeypatch, source):
    fleet.save_autoejection_config({"post_print_action": "lower_bed", "monitored_park": source == "saved"})
    snapshots = iter([frame(bed_temper=45), frame(), frame(), frame()])
    direct = iter([frame(stg_cur=16), frame(bed_temper=35)])
    monitor = SimpleNamespace(stop=SimpleNamespace(is_set=lambda: False, wait=lambda _: None),
                              read=lambda timeout: next(snapshots))
    monkeypatch.setattr(monitoring, "park_monitor", lambda config, key: monitor)
    commands = []
    def send(**kwargs):
        commands.append(kwargs["command"])
        return {"published": True}
    monkeypatch.setattr(fleet.mqtt_client, "publish_print_control_command", send, raising=False)
    previous = fleet.mqtt_client.read_snapshot
    def read(**kwargs):
        if isinstance(park_cooling.threading.current_thread(), park_cooling.CoolingWorker):
            assert kwargs["force_refresh"]
            return next(direct)
        return previous(**kwargs)
    monkeypatch.setattr(fleet.mqtt_client, "read_snapshot", read)
    payload = dict(
        runtime_mode="live", print=START, subtask_name="cool", specimen_id="sample",
        bambu_artifact_path=str(archive(tmp_path)), upload_artifact=True, prefer_http_artifact=False,
        run_id="trial", plate_id=1)
    if source == "direct":
        payload["monitored_park"] = True
    if source == "next_run":
        payload["monitored_park"] = False
        token = bridge._PRINTER_RUN.set(("trial", "bench", {}, {"post_print_action": "lower_bed", "monitored_park": True}))
        try:
            result = fleet.prepare(payload)
        finally:
            bridge._PRINTER_RUN.reset(token)
    else:
        result = fleet._prepare_bambu(fleet.config.default_profile, payload, selection_reason="selected_profile")
    assert result["ok"], result
    assert result["print_result"]["monitored_park"] is True
    assert result["print_result"]["park_bed_c"] == 35
    assert fleet.autoejection_status()["monitored_park"] is (source == "saved")
    receipt = fleet.wait_for_monitored_park(fleet.config.default_profile.profile_id, 1.)
    assert receipt["status"] == "resume_sent"
    assert receipt["bed_c"] == 35
    assert commands == ["resume"]


def test_only_matching_managed_hold_continues_the_run(fleet, monkeypatch):
    from app.controller import MainController

    receipt = {"status": "monitoring"}
    monitor = SimpleNamespace(stop=SimpleNamespace(is_set=lambda: False),
                              park_cooling=(("park-1", "cool"), receipt))
    monkeypatch.setattr(monitoring, "park_monitor", lambda config, key: monitor)
    current = frame(bed_temper=44, stg_cur=0, nozzle_target_temper=40., print_error=50364435,
                    mc_err=32787, mc_print_error_code="32787", err="2303008013", err2={"err_code": "2303008013"})
    monkeypatch.setattr(fleet.mqtt_client, "read_monitor_snapshot", lambda **kw: current)

    def classify(task="park-1"):
        status = fleet.prepare({"runtime_mode": "live", "health_only": True})
        return MainController._classify_specimen_printer_completion_status(
            status, started_seen=True, expected_job_names=("cool",), cooling_task_id=task)["status"]

    assert classify() == "running"
    assert classify("") == classify("another") == "attention"
    current = frame(bed_temper=44)
    assert classify() == "running"
    current = frame(stg_cur=16)
    assert classify() == "attention"
    current = frame(task_id="another")
    assert classify("another") == "attention"
    current = frame()
    receipt["status"] = "monitor_error"
    assert classify() == "attention"
    assert fleet.mqtt_client.command is None


@pytest.mark.parametrize("event", ["2303008013", "4103008013"])
def test_x2d_gcode_pause_at_nozzle_standby(fleet, event):
    pause = dict(stg_cur=0, nozzle_target_temper=40., print_error=50364435,
                 mc_err=32787, mc_print_error_code="32787", err=event,
                 err2={"err_code": event})
    assert park_cooling.decision(fleet, frame(**pause), "park-1", "cool") == "release"
    for delta in (dict(bed_temper=35.1), dict(nozzle_target_temper=140), dict(mc_err=3),
                  dict(print_error=0x03008001), dict(stg_cur=16), dict(err2={"err_code": "1"}),
                  dict(task_id="other"), dict(subtask_name="other"), dict(err="9999999999"),
                  dict(gcode_state="RUNNING"), dict(bed_target_temper=60)):
        assert park_cooling.decision(fleet, frame(**(pause | delta)), "park-1", "cool") != "release"
