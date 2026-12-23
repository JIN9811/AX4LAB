"""The printer can accept a job before sending a full AMS report."""

import zipfile
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app import main
from device_bridges.printer_fleet import bridge, dispatch
from experiments.resource_claims import ClaimStore
from utils.bambu_material_priority import save_priority


def now():
    return datetime.now(UTC).isoformat()


@pytest.fixture
def bench(tmp_path, monkeypatch):
    paths = replace(
        main.RUNTIME_PATHS,
        repository_root=tmp_path,
        memory_root=tmp_path / "memory",
        artifact_root=tmp_path / "artifacts",
    )
    monkeypatch.setattr(main, "RUNTIME_PATHS", paths)
    manager = bridge.PrinterDeviceBridgeManager.from_devices_config(
        {
            "printer": {
                "profiles": {
                    "bench": {
                        "provider": "bambulab_x2d",
                        "verified": True,
                        "station": "printer_right",
                    }
                }
            }
        },
        repo_root=tmp_path,
    )
    profile = manager.config.default_profile
    bridge.BambuConnectionMemory(profile.connection_memory_path).save_from_payload(
        {
            "host": "fixture.invalid",
            "serial": "bench",
            "lan_mode_confirmed": True,
            "developer_mode_confirmed": True,
            "auth": {"username": "bblp", "access_code": "offline"},
        }
    )
    manager.save_bed_clear_evidence({"bed_clear_verified": True})
    save_priority(
        {"enabled": True, "slots": ["0:1"]},
        path=manager.profile_root() / "bambu_material_priority.json",
    )
    file = paths.artifact_root / "bambu_http_exports/fixture123/gyroid.gcode.3mf"
    file.parent.mkdir(parents=True)
    with zipfile.ZipFile(file, "w") as z:
        z.writestr(
            "Metadata/plate_1.gcode",
            "; filament: 1\n; filament_type = PLA\nG90\nM83\nG1 X123 Y142 E1\n",
        )
    request = {
        "material": "PLA",
        "subtask_name": "gyroid-l1",
        "operator_confirmed": True,
        "guardian_approved": True,
        "dry_run": False,
        "remote_path": "http://192.0.2.1:7861/printer-artifacts/bambu/fixture123/gyroid.gcode.3mf",
    }
    sends = []
    ams = {
        "tray_exist_bits": "2",
        "ams": [{"id": "0", "tray": [{"id": "1", "tray_type": "PLA", "remain": 40}]}],
    }

    def read(**kw):
        data = {
            "gcode_state": "FINISH",
            "subtask_name": "previous",
            "task_id": "2640",
            "print_error": 0,
            "ams": ams,
        }
        if sends:
            data = {
                "gcode_state": "RUNNING",
                "subtask_name": "gyroid-l1",
                "task_id": "917",
                "print_error": 0,
            }
        return {
            "ok": True,
            "cache_status": "live_subscription",
            "state_age_sec": 0,
            "report": {"print": data},
            "received_at": now(),
        }

    def publish(*, payload, topic, **kw):
        assert not sends
        command = payload["print"]
        sends.append(command)
        return dict(
            ok=True,
            published=True,
            topic=topic,
            published_at=now(),
            **{k: command[k] for k in ("command", "sequence_id", "url")},
        )

    monkeypatch.setattr(manager.live_probe, "probe_tls_port", lambda *a: {"ok": True})
    monkeypatch.setattr(manager.ftps_client, "probe_storage", lambda **kw: {"ok": True})
    monkeypatch.setattr(manager.mqtt_client, "read_snapshot", read)
    monkeypatch.setattr(manager.mqtt_client, "read_monitor_snapshot", read)
    monkeypatch.setattr(manager.mqtt_client, "publish_project_file_command", publish)
    monkeypatch.setattr(main, "_printer_bridge_manager", lambda: manager)
    return manager, request, sends, ams


def test_start_publish_matches_fresh_job_when_first_report_lacks_material(bench):
    manager, request, sends, _ = bench
    response = TestClient(main.app).post("/api/printer/start-publish", json=request)
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(sends) == 1 and sends[0]["ams_mapping"] == [1]
    assert result["published"] and result["post_publish_status"] == "running", result.get(
        "post_publish_state"
    )
    assert result["post_publish_state"]["task_id"] == "917"
    assert result["post_publish_observation"]["observation_only"]
    row = ClaimStore(manager.memory_root).active(dispatch.resource(manager.config.default_profile))
    assert row["task_id"] == "917" and row["status"] == "active"


def test_pre_start_missing_material_still_blocks(bench):
    manager, request, sends, ams = bench
    ams.clear()
    result = TestClient(main.app).post("/api/printer/start-publish", json=request).json()
    assert not sends and not result["published"]
    assert "BAMBU_MATERIAL_TELEMETRY_REQUIRED" in result["blockers"]
    assert not ClaimStore(manager.memory_root).active(
        dispatch.resource(manager.config.default_profile)
    )


@pytest.fixture
def cancelled(bench, monkeypatch):
    manager, _, sends, _ = bench
    profile, _ = manager.fleet_selection()
    bound = dispatch.manual_intent(manager, "publish")
    main._record_manual_printer(manager, bound, "5172")
    manager.save_bed_clear_evidence(
        {
            "bed_clear_required": True,
            "bed_clear_verified": False,
            "subtask_name": "gyroid-l1",
            "publish_sequence_id": "8151",
            "verification_method": "pending_post_print_verification",
        }
    )
    report = {
        "ok": False,
        "observation_only": True,
        "failure_code": "BAMBU_DEVICE_ERROR",
        "error_fields_observed": True,
        "device_error": "320300400C",
        "selected_printer": {"profile_id": profile.profile_id},
        "mqtt_snapshot": {"ok": True, "state_age_sec": 0, "received_at": now()},
        "observed_job_state": "FAILED",
        "observed_job_file_name": "gyroid-l1",
        "observed_job_id": "5172",
        "device_screen": {
            "profile_id": profile.profile_id,
            "job": {
                "source": "mqtt_report",
                "state": "FAILED",
                "task_id": "5172",
                "name": "gyroid-l1",
            },
            "temperatures": {"nozzle_target_c": 0, "bed_target_c": 0},
            "motion": {"queue": {"number": 0, "total": 0, "status": 0}},
        },
    }

    def read(payload):
        assert payload["health_only"] and payload["force_mqtt_refresh"]
        return report

    monkeypatch.setattr(manager, "prepare", read)
    return manager, sends, report, ClaimStore(manager.memory_root), bound


def clear_manually():
    return TestClient(main.app).post(
        "/api/printer/bed-clear",
        json={
            "bed_clear_verified": True,
            "bed_clear_required": True,
            "verification_method": "operator",
        },
    )


def test_confirmed_cancel_releases_only_after_manual_bed_check(cancelled):
    m, sends, report, store, bound = cancelled
    assert not dispatch.fresh_state(report, m.fleet_selection()[0])
    assert store.busy(bound["resource"]) and not m.bed_clear_status()["bed_clear_verified"]
    response = clear_manually()
    assert response.status_code == 200, response.text
    assert not store.busy(bound["resource"]) and m.bed_clear_status()["bed_clear_verified"]
    assert not sends
    assert not dispatch.fresh_state(report, m.fleet_selection()[0])


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("device_error", "2E07008006"),
        ("device_error", "NOT0300400C"),
        ("device_error", "0"),
        ("failure_code", "OFFLINE"),
        ("device_screen.job.task_id", "917"),
        ("observed_job_id", "917"),
        ("selected_printer.profile_id", "elsewhere"),
        ("device_screen.profile_id", "other"),
        ("observed_job_file_name", "other"),
        ("device_screen.job.name", "another"),
        ("observed_job_state", "PAUSE"),
        ("device_screen.job.state", "RUNNING"),
        ("device_screen.temperatures.bed_target_c", 60),
        ("device_screen.motion.queue.total", 1),
        ("device_screen.motion.queue", {}),
        ("mqtt_snapshot.state_age_sec", 9999),
        ("mqtt_snapshot.ok", False),
        ("mqtt_snapshot.received_at", "2021-12-21T00:00:01+00:00"),
        ("observation_only", False),
        ("error_fields_observed", False),
    ],
)
def test_unknown_or_inconsistent_failure_retains_reservation(cancelled, path, value):
    manager, sends, report, store, bound = cancelled
    item = report
    *fields, name = path.split(".")
    for field in fields:
        item = item[field]
    item[name] = value
    assert clear_manually().status_code == 409
    assert not sends and store.busy(bound["resource"])
    assert not manager.bed_clear_status()["bed_clear_verified"]


def test_recorded_cancel_never_implies_clearance_or_success(cancelled):
    manager, sends, _, store, bound = cancelled
    _, action, evidence = dispatch.manual_terminal(manager)
    assert action == bound["action"]
    assert evidence["outcome"] == "cancelled" and not evidence["cleared"]
    assert store.reconcile(action, evidence) == {"status": "terminal", "station_released": False}
    assert store.busy(bound["resource"]) and not manager.bed_clear_status()["bed_clear_verified"]
    assert not sends
    assert clear_manually().status_code == 200
    assert not store.busy(bound["resource"])


@pytest.mark.parametrize(
    "fault", ["", "other_task", "other_failure", "active_error", "hot", "moving", "missing"]
)
def test_retry_is_new_manual_publish_only_after_cleared_previous_cancellation(
    cancelled, monkeypatch, fault
):
    manager, sends, report, store, bound = cancelled
    report.update(ok=True, failure_code="", device_error="0")
    report["device_screen"]["health"] = {"fail_reason": str(0x0300400C)}
    assert clear_manually().status_code == 200
    assert not store.busy(bound["resource"])
    new = dispatch.manual_intent(manager, "publish")
    assert new["action"] != bound["action"]
    if fault == "other_task":
        report["observed_job_id"] = report["device_screen"]["job"]["task_id"] = "9999"
    if fault == "other_failure":
        report["device_screen"]["health"]["fail_reason"] = str(0x07008006)
    if fault == "active_error":
        report.update(ok=False, failure_code="BAMBU_DEVICE_ERROR", device_error="2A07008006")
    if fault == "hot":
        report["device_screen"]["temperatures"]["nozzle_target_c"] = 225
    if fault == "moving":
        report["device_screen"]["motion"]["queue"]["status"] = 1
    if fault == "missing":
        report["error_fields_observed"] = False
    monkeypatch.setattr(
        manager, "health", lambda p: {k: v for k, v in report.items() if k != "observation_only"}
    )
    assert dispatch.ready_before_effect(manager, new) is (not fault)
    assert not sends


@pytest.mark.parametrize("unavailable", [False, True])
def test_print_start_is_independent_of_bed_observation(bench, monkeypatch, unavailable):
    manager, request, sends, _ = bench
    manager.save_bed_clear_evidence({"bed_clear_required": True, "bed_clear_verified": False})
    if unavailable:
        def missing():
            raise OSError("Historical bed observation unavailable")
        monkeypatch.setattr(manager, "bed_clear_status", missing)
    result = TestClient(main.app).post("/api/printer/start-publish", json=request).json()
    assert result["published"] and result["start_observed"] and len(sends) == 1
    assert manager.bed_clear_memory().load()["bed_clear_verified"] is False


def test_manual_finish_releases_only_matching_print_without_marking_clear(bench):
    manager, _, _, _ = bench
    manager.save_bed_clear_evidence({"bed_clear_required": True, "bed_clear_verified": False})
    binding = dispatch.manual_intent(manager, "publish")
    claims = ClaimStore(manager.memory_root)
    claims.record(binding["action"], {"task_id": "917"})
    observed = dict(ok=True, selected_printer={"profile_id": binding["printer_profile_id"]},
                    mqtt_snapshot={"ok": True, "state_age_sec": 0},
                    observed_job_state="FINISH", observed_job_id="917")
    for changed in ({"observed_job_state": "RUNNING"}, {"observed_job_id": "123"}, {"ok": False}):
        dispatch.release_finished_print(manager, {**observed, **changed})
        assert claims.busy(binding["resource"])
    dispatch.release_finished_print(manager, observed)
    assert not claims.busy(binding["resource"])
    assert manager.bed_clear_status()["bed_clear_verified"] is False
