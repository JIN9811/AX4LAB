"""A broker acknowledgement is distinct from the bound device's job ID."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from device_bridges.printer_fleet import dispatch
from experiments.resource_claims import ClaimStore


def observation(name="gyroid-l1", task="917", state="RUNNING"):
    job = {"name": name, "task_id": task, "state": state}
    return {
        "ok": True,
        "device_error": "0",
        "observation_only": True,
        "observed_job_state": state,
        "observed_job_file_name": name,
        "observed_job_id": task,
        "selected_printer": {"profile_id": "right"},
        "device_screen": {"job": job},
        "mqtt_snapshot": {
            "ok": True,
            "state_age_sec": 0,
            "received_at": datetime.now(UTC).isoformat(),
        },
    }


def fixture(tmp_path):
    store = ClaimStore(tmp_path)
    identity = {
        "printer_profile_id": "right",
        "revision": "r1",
        "resource": "printer:2",
        "station": "printer_right",
        "protocol": "bambu_lan_v1",
    }
    action = {
        "run_id": "operator",
        "cycle": 0,
        "stage": "manual",
        "operation": "publish",
        "attempt": 1,
        "specimen_id": "unique",
        "digest": dispatch.digest(identity),
    }
    assert store.reserve(action, identity)["dispatch"]
    store.record(action, {})
    url = "http://192.0.2.1:7861/printer-artifacts/bambu/new/gyroid.lower-bed.gcode.3mf"
    bed = {
        "printer_profile_id": "right",
        "remote_path": url,
        "subtask_name": "gyroid-l1",
        "publish_sequence_id": "3138",
        "publish_topic": "topic",
        "patched_artifact_sha256": "a" * 64,
        "bed_clear_required": True,
        "bed_clear_verified": False,
    }
    payload = {
        "command": "project_file",
        "sequence_id": "3138",
        "url": url,
        "subtask_name": "gyroid-l1",
    }
    ack = {
        "ok": True,
        "published": True,
        "command": "project_file",
        "sequence_id": "3138",
        "topic": "topic",
        "url": url,
        "published_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
    }
    receipt = {
        "published": True,
        "publish_result": ack,
        "draft": {"payload": {"print": payload}},
        "bed_clear": bed.copy(),
        "selected_printer": {"profile_id": "right"},
        "device_screen": {"job": {"name": "previous", "task_id": "2640", "state": "FINISH"}},
        "post_publish_state": {
            "status": "failed",
            "failure_code": "BAMBU_MATERIAL_TELEMETRY_REQUIRED",
        },
    }
    return store, {**identity, "action": action}, receipt, bed


@pytest.mark.parametrize(
    "fault",
    [
        "wrong_job",
        "wrong_id",
        "old",
        "seq",
        "empty",
        "other_profile",
        "unpublished",
        "stale",
        "device_fault",
        "finish",
        "changed_revision",
        "wrong_digest",
        "new_bed",
        "cleared",
        "pre_ack",
        "different_command",
        "stopped",
    ],
)
def test_unproven_observation_never_releases_or_binds_a_printer(tmp_path, fault):
    from device_bridges.printer_fleet.job_receipt import bind_observed_manual_job

    store, binding, receipt, bed = fixture(tmp_path)
    obs = observation()
    if fault == "wrong_job":
        obs = observation("not-this-job")
    if fault == "wrong_id":
        obs["observed_job_id"] = "other"
    if fault == "old":
        obs = observation(task="2640")
    if fault == "seq":
        obs = observation(task="3138")
    if fault == "empty":
        obs = observation(task="")
    if fault == "other_profile":
        obs["selected_printer"]["profile_id"] = "left"
    if fault == "unpublished":
        receipt["publish_result"]["published"] = False
    if fault == "stale":
        obs["mqtt_snapshot"]["state_age_sec"] = 50
    if fault == "device_fault":
        obs["device_error"] = "123"
    if fault == "finish":
        obs = observation(state="FINISH")
    if fault == "changed_revision":
        binding["revision"] = "new"
    if fault == "wrong_digest":
        binding["action"]["digest"] = "wrong"
    if fault == "new_bed":
        bed["publish_sequence_id"] = "4321"
    if fault == "cleared":
        bed["bed_clear_verified"] = True
    if fault == "pre_ack":
        obs["mqtt_snapshot"]["received_at"] = "2000-01-01T00:00:00+00:00"
    if fault == "different_command":
        receipt["draft"]["payload"]["print"]["command"] = "other"
    if fault == "stopped":
        obs = observation(state="PAUSE")
    with pytest.raises(ValueError):
        bind_observed_manual_job(store, binding, receipt, bed, obs)
    claim = store.active("printer:2")
    assert claim["status"] == "reconciliation_required" and not claim["task_id"]


def test_matching_observation_joins_only_missing_task_without_clearing(tmp_path):
    from device_bridges.printer_fleet.job_receipt import bind_observed_manual_job

    store, binding, receipt, bed = fixture(tmp_path)
    result = bind_observed_manual_job(store, binding, receipt, bed, observation())
    assert result == {
        "status": "active",
        "task_id": "917",
        "station_released": False,
        "dispatch": False,
    }
    assert store.active("printer:2")["task_id"] == "917"
    assert (
        store.busy("printer:2", "printer_right")
        and bed["bed_clear_required"]
        and not bed["bed_clear_verified"]
    )
    with pytest.raises(ValueError):
        bind_observed_manual_job(store, binding, receipt, bed, observation(task="888"))
    assert store.active("printer:2")["task_id"] == "917"
    with store.transaction() as db:
        evidence = db.execute("SELECT evidence FROM printer_job_receipts").fetchone()[0]
        assert "917" in evidence and "3138" in evidence and "gyroid-l1" in evidence
        assert "http://" not in evidence


def test_observe_only_with_delayed_identity_and_no_resend(tmp_path):
    from device_bridges.printer_fleet.job_receipt import observe_manual_start

    _, _, receipt, _ = fixture(tmp_path)
    states = iter(
        [
            {"ok": False, "failure_code": "BAMBU_MQTT_REPORT_UNAVAILABLE"},
            observation("previous", "2640", "FINISH"),
            observation(),
        ]
    )

    def read(payload):
        assert (
            payload["health_only"]
            and payload["force_mqtt_refresh"]
            and payload["post_publish_observation"]
        )
        assert set(payload) == {
            "runtime_mode",
            "health_only",
            "force_mqtt_refresh",
            "post_publish_observation",
        }
        return next(states)

    manager = SimpleNamespace(
        prepare=read, fleet_selection=lambda: (SimpleNamespace(profile_id="right"), "bound")
    )
    obs, state = observe_manual_start(
        manager, receipt["publish_result"], receipt["draft"], receipt["device_screen"], delay=0
    )
    assert (
        obs["observed_job_id"] == "917"
        and state["task_id"] == "917"
        and state["status"] == "running"
    )
