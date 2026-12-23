"""Offline coverage of the reviewed empty-bed job through real fleet admission."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from device_bridges.printer_fleet import bridge, dispatch


FINISH = {"post_print_action": "lower_bed", "ejection_bed_c": 40}
REVIEW = ("run", "bench", {}, FINISH)
START = {"start_immediately": True, "physical_intent": True, "confirm_physical_print": True}


class Transport:
    command = None
    home_flag = 7
    active_job_id = "park-1"
    active_state = "RUNNING"
    cache_status = "refreshed"
    retained = False

    def probe_tls_port(self, *args):
        return {"ok": True}

    def read_monitor_snapshot(self, **kwargs):
        job = {"gcode_state": "IDLE"}
        if self.command:
            job.update(gcode_state="FINISH", subtask_name=self.command["subtask_name"], task_id=self.active_job_id)
        return {"ok": True, "state_age_sec": 0, "report": {"print": job}}

    def read_snapshot(self, **kwargs):
        data = {"gcode_state": "IDLE", "home_flag": self.home_flag, "print_error": 0}
        if self.command:
            data.update(gcode_state=self.active_state, task_id=self.active_job_id,
                        subtask_name=self.command["subtask_name"])
        return {"ok": True, "received_at": datetime.now(timezone.utc).isoformat(),
                "cache_status": self.cache_status, "retained": self.retained, "report": {"print": data}}

    def probe_storage(self, **kwargs):
        return {"ok": True, "selected_remote_dir": "cache"}

    def upload_file(self, *, local_path, remote_path, **kwargs):
        return {"ok": True, "remote_path": remote_path, "sha256": hashlib.sha256(local_path.read_bytes()).hexdigest()}

    def publish_project_file_command(self, *, payload, **kwargs):
        self.command = payload["print"]
        return {"ok": True, "published": True, "will_publish": True}


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    manager = bridge.PrinterDeviceBridgeManager.from_devices_config({"printer": {"profiles": {
        "bench": {"verified": True, "station": "printer_left", "capabilities": {
            "model_family": "x2d", "build_volume_main_mm": [256, 256, 260]}}
    }}}, repo_root=tmp_path)
    bridge.BambuConnectionMemory(manager.config.default_profile.connection_memory_path).save_from_payload(
        {"host": "fixture.invalid", "serial": "S-bench", "lan_mode_confirmed": True,
         "developer_mode_confirmed": True, "auth": {"username": "bblp", "access_code": "offline"}})
    manager.save_bed_clear_evidence({"bed_clear_verified": True})
    manager.save_autoejection_config({"post_print_action": "auto_eject", "ejection_bed_c": 100,
                                     "provider": "bambu_gcode_patch", "enable_full_bed_sweep": True})
    manager.live_probe = manager.mqtt_client = manager.ftps_client = Transport()
    manager.slicer_runner = lambda: pytest.fail("No slicing may occur for an existing specimen")
    monkeypatch.setenv("ATR_BAMBU_PUBLIC_BASE_URL", "http://192.0.2.2:7860")
    return manager


def request(fleet):
    return {"runtime_mode": "live", "run_id": "run", "specimen_id": "sample", "printer_profile_id": "bench",
            "existing_specimen": True, "print": dict(START),
            "experiment_spec": {"specimen_id": "sample", "printer_selection": dispatch.snapshot(fleet)}}


def invoke(fleet, payload, review=REVIEW):
    token = bridge._PRINTER_RUN.set(review)
    try:
        dispatch.admission(fleet, payload)
        return dispatch.dispatch(fleet, payload)
    finally:
        bridge._PRINTER_RUN.reset(token)


@pytest.mark.parametrize("error", [{"err": "2705004002"}, {"err2": {"err_code": "2705004002"}}])
def test_park_rejection_is_not_hidden_by_previous_finished_job(fleet, monkeypatch, error):
    read = fleet.mqtt_client.read_snapshot
    def rejected(**kwargs):
        snapshot = read(**kwargs)
        if fleet.mqtt_client.command:
            snapshot["report"]["print"].update(gcode_state="FINISH", task_id="6496",
                                                 subtask_name="old-job", **error)
        return snapshot
    monkeypatch.setattr(fleet.mqtt_client, "read_snapshot", rejected)
    result = invoke(fleet, {**request(fleet), "post_publish_observation_timeout_sec": 0.1})
    assert not result["ok"] and result["print_result"]["published"]
    post = result["print_result"]["post_publish_status"]
    assert post["failure_code"] == "BAMBU_DEVICE_ERROR"
    assert post["device_error"] == "2705004002" and "2705004002" in post["message"]


@pytest.mark.parametrize("http", [True, False])
def test_dispatch_only_the_cold_park_and_bind_the_observed_job(fleet, http):
    result = invoke(fleet, {**request(fleet), "prefer_http_artifact": http})
    assert result["ok"], result
    assert result["status"] == "PRINT_STARTED" and result["existing_specimen"] is True
    assert result["ejection_result"] == {"status": "not_requested", "actuation_performed": False}
    start = result["print_result"]
    assert start["published"] and start["existing_specimen"] and start["print_body_skipped"]
    assert start["post_print_action"] == "lower_bed" and start["park_z_mm"] == 256
    assert start["ejection_bed_c"] is None
    post = start["post_publish_status"]
    assert post["status"] == "running" and post["task_id"] == "park-1"
    command = fleet.mqtt_client.command
    assert command["command"] == "project_file" and command["param"] == "Metadata/plate_1.gcode"
    assert all(command[k] is False for k in
               ("bed_leveling", "flow_cali", "use_ams", "timelapse", "vibration_cali", "layer_inspect"))
    assert "ams_mapping" not in command
    path = Path(result["upload"]["artifact"]["export_path"] if http else result["sliced_path"])
    assert command["url"].endswith(path.name) and post["file_name"] == path.name.removesuffix(".gcode.3mf")
    patch = result["autoejection_patch"]
    assert patch["schema"] == "bambu_lower_bed_only_project_file.v1"
    assert patch["patched_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    with zipfile.ZipFile(path) as archive:
        assert sorted(archive.namelist()) == [
            "3D/3dmodel.model", "Metadata/plate_1.gcode", "Metadata/plate_1.gcode.md5", "Metadata/slice_info.config"]
        body = archive.read(command["param"])
        assert archive.read(command["param"] + ".md5").decode() == hashlib.md5(body).hexdigest()
        commands = [code for line in body.decode().splitlines() if (code := line.partition(";")[0].strip())]
        assert commands == ["G21", "G90", "G1 Z256 F600", "M400 P100", "M73 P100 R0"]
    assert fleet.autoejection_config().finish_action == "auto_eject"
    terminal = fleet.health({"runtime_mode": "live", "force_mqtt_refresh": True})
    assert dispatch.fresh_state(terminal, fleet.config.default_profile)
    assert terminal["observed_job_state"] == "FINISH"
    assert terminal["observed_job_file_name"] == post["file_name"]
    assert terminal["observed_job_id"] == post["task_id"]


@pytest.mark.parametrize("review", [
    None, ("run", "bench", {}, {}), ("run", "bench", {"xy_speed_scale_percent": 50}, FINISH),
    ("run", "bench", {}, {"post_print_action": "auto_eject"}),
    ("run", "bench", {}, {**FINISH, "ejection_bed_c": 100}),
])
def test_no_default_or_mixed_review_can_authorize_park(fleet, review):
    result = invoke(fleet, request(fleet), review)
    assert result["failure_code"] == "BAMBU_EXISTING_SPECIMEN_REVIEW_REQUIRED"
    assert not result["ok"] and not result["published"] and not fleet.mqtt_client.command


@pytest.mark.parametrize("changes", [
    {"existing_specimen": 1}, {"existing_specimen": "true"}, {"test_printer_path": "installed_printer"},
    {"artifact_url": "http://192.0.2.1/full.gcode.3mf"}, {"bambu_artifact_path": "/tmp/print.gcode.3mf"},
    {"ejection": {"enabled": True}}, {"use_ejection_only_project_file": True},
    {"print": {**START, "confirm_physical_print": False}}, {"print": {**START, "stop_after_start": True}},
    {"print": {**START, "flow_cali": True}}, {"bed_leveling": True}, {"use_ams": True},
    {"remote_path": "old.gcode.3mf"}, {"plate_id": 2}, {"stop_requested": True},
    {"ejection_bed_c": 100}, {"print": {**START, "post_print_action": "auto_eject"}},
    {"ejection": {"enable_full_bed_sweep": True}}, {"print": {**START, "use_ams": True}},
])
def test_conflicting_input_fails_before_upload(fleet, changes):
    result = invoke(fleet, {**request(fleet), **changes})
    assert result["failure_code"] == "BAMBU_EXISTING_SPECIMEN_REQUEST_INVALID"
    assert not result["ok"] and not result["published"] and not fleet.mqtt_client.command


@pytest.mark.parametrize("flags", [-1066969697, 0xC067559F])
def test_homed_axes_in_signed_and_unsigned_status_words(fleet, flags):
    fleet.mqtt_client.home_flag = flags
    assert invoke(fleet, request(fleet))["ok"]


@pytest.mark.parametrize("flags", [-1066969704, 0xC0675598])
def test_cold_start_homes_before_lowering_in_one_no_body_job(fleet, flags):
    fleet.mqtt_client.home_flag = flags
    result = invoke(fleet, request(fleet))
    assert result["ok"], result
    assert result["print_result"]["home_before_lower"] is True
    with zipfile.ZipFile(result["sliced_path"]) as archive:
        plate = archive.read("Metadata/plate_1.gcode").decode()
    commands = [cmd for line in plate.splitlines() if (cmd := line.partition(";")[0].strip())]
    assert commands == ["G21", "G90", "G28", "M400", "G1 Z256 F600", "M400 P100", "M73 P100 R0"]
    assert result["ejection_result"]["actuation_performed"] is False


@pytest.mark.parametrize("attr,value", [
    ("home_flag", 0xFFFFFFFF), ("home_flag", 0x100000007),
    ("home_flag", -0x80000001), ("home_flag", "7"),
    ("home_flag", 0), ("home_flag", None), ("home_flag", 3), ("home_flag", -1), ("cache_status", "cache_hit"),
    ("retained", True),
])
def test_homing_must_be_explicit_and_fresh(fleet, attr, value):
    setattr(fleet.mqtt_client, attr, value)
    result = invoke(fleet, request(fleet))
    assert result["failure_code"] == "BAMBU_X2D_HOMING_UNVERIFIED"
    assert not result["ok"] and not fleet.mqtt_client.command


@pytest.mark.parametrize("changes", [None, {"printer_profile_id": "wrong"}, {"updated_at": ""},
                                     {"verification_method": "pending_post_print_verification"},
                                     {"bed_clear_verified": "yes"},
                                     {"updated_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()}])
def test_implicit_or_obsolete_bed_clearance_is_not_evidence(fleet, changes):
    memory = fleet.bed_clear_memory()
    memory.path.write_text(json.dumps({**memory.load(), **changes} if changes else {}))
    result = invoke(fleet, request(fleet))
    assert result["failure_code"] == "BAMBU_X2D_EMPTY_BED_UNVERIFIED"
    assert not result["ok"] and not fleet.mqtt_client.command


def test_no_unbound_park_even_with_review(fleet):
    token = bridge._PRINTER_RUN.set(REVIEW)
    try:
        result = fleet.prepare(request(fleet))
    finally:
        bridge._PRINTER_RUN.reset(token)
    assert result["failure_code"] == "BAMBU_EXISTING_SPECIMEN_REVIEW_REQUIRED"
    assert not result["ok"] and not fleet.mqtt_client.command


def test_lost_top_level_opt_in_cannot_fall_back_to_print(fleet):
    payload = request(fleet)
    del payload["existing_specimen"]
    payload["experiment_spec"]["constraints"] = {"existing_specimen": True}
    payload["stl_path"] = "must-not-slice.stl"
    result = invoke(fleet, payload)
    assert not result["ok"] and not fleet.mqtt_client.command


@pytest.mark.parametrize("before,after", [(7, 3), (7, -1066969704), (-1066969704, 7)])
@pytest.mark.parametrize("http", [True, False])
def test_changed_home_evidence_between_upload_and_publish_blocks_motion(fleet, before, after, http, monkeypatch):
    fleet.mqtt_client.home_flag = before
    owner, method = ((type(fleet), "_prepare_bambu_http_artifact_route") if http
                     else (fleet.ftps_client, "upload_file"))
    transfer = getattr(owner, method)

    def home_lost(*args, **kwargs):
        uploaded = transfer(*args, **kwargs)
        fleet.mqtt_client.home_flag = after
        return uploaded

    monkeypatch.setattr(owner, method, home_lost)
    result = invoke(fleet, {**request(fleet), "prefer_http_artifact": http})
    assert result["failure_code"] == "BAMBU_X2D_HOMING_UNVERIFIED"
    assert not result["ok"] and not fleet.mqtt_client.command


@pytest.mark.parametrize("attr,value", [
    ("active_job_id", ""), ("active_job_id", " "), ("active_state", "PREPARE"), ("active_state", "FINISH"),
])
def test_no_active_job_id_no_handoff(fleet, monkeypatch, attr, value):
    setattr(fleet.mqtt_client, attr, value)
    monkeypatch.setattr(bridge.time, "sleep", lambda _: None)
    result = invoke(fleet, {**request(fleet), "post_publish_observation_timeout_sec": 0.1})
    assert not result["ok"] and result["print_result"]["published"]
    assert result["print_result"]["post_publish_status"]["status"] != "running"


def test_injected_plate_not_accepted_even_if_md5_matches(fleet, monkeypatch):
    write = zipfile.ZipFile.writestr
    def corrupt(self, name, data, **kwargs):
        if name == "Metadata/plate_1.gcode":
            data = b"G90\nM109 S140\nG1 Z256 F600\n"
        if name == "Metadata/plate_1.gcode.md5":
            data = hashlib.md5(b"G90\nM109 S140\nG1 Z256 F600\n").hexdigest()
        return write(self, name, data, **kwargs)
    monkeypatch.setattr(zipfile.ZipFile, "writestr", corrupt)
    result = invoke(fleet, request(fleet))
    assert result["failure_code"] == "BAMBU_X2D_PARK_ARTIFACT_INVALID"
    assert not result["ok"] and not fleet.mqtt_client.command


def test_reviewed_park_without_transport_override_uses_http_and_starts_once(fleet, monkeypatch):
    """The original request omitted prefer_http_artifact. It must not turn into a file:/// command."""
    def unexpected_storage(**kwargs):
        pytest.fail("An HTTP park must not write files or probes over FTPS")

    monkeypatch.setattr(fleet.ftps_client, "probe_storage", unexpected_storage)
    monkeypatch.setattr(fleet.ftps_client, "upload_file", unexpected_storage)
    result = invoke(fleet, request(fleet))
    assert result["ok"]
    command = fleet.mqtt_client.command
    assert command["command"] == "project_file"
    assert command["url"].startswith("http://192.0.2.2:7860/printer-artifacts/bambu/")
    assert result["print_result"]["upload"]["route"] == "http_artifact"
    assert result["print_result"]["post_publish_status"]["task_id"] == "park-1"


def test_invalid_park_http_origin_does_not_publish_a_relative_path(fleet, monkeypatch):
    monkeypatch.setenv("ATR_BAMBU_PUBLIC_BASE_URL", "http://127.0.0.1:7860")
    result = invoke(fleet, {**request(fleet), "prefer_http_artifact": True})
    assert not result["ok"] and not result["published"]
    assert result["failure_code"] == "BAMBU_HTTP_ARTIFACT_ROUTE_FAILED"
    assert fleet.mqtt_client.command is None


def test_previous_unconfirmed_park_identifies_the_owner_without_another_command(fleet, monkeypatch):
    from experiments.resource_claims import ClaimStore
    before = request(fleet)
    fleet.mqtt_client.active_job_id = ""
    monkeypatch.setattr(bridge.time, "sleep", lambda _: None)
    result = invoke(fleet, {**before, "post_publish_observation_timeout_sec": 0.1})
    assert result["published"] and not result["ok"]
    first = fleet.mqtt_client.command
    row = result["device_assignment"]
    retry = invoke(fleet, request(fleet))
    assert not retry["published"] and not retry["will_publish"]
    assert retry["status"] == "waiting" and retry["failure_code"] == "PRINTER_ASSIGNMENT_UNAVAILABLE"
    assert retry["blocking_claim"] == {
        "run_id": "run", "station": "printer_left", "printer_profile_id": "bench",
        "status": "reconciliation_required",
    }
    assert fleet.mqtt_client.command is first
    assert ClaimStore(fleet.memory_root).active(row["resource"])["status"] == "reconciliation_required"


def test_manual_park_does_not_misreport_a_profile_conflict_as_hash_failure(fleet):
    result = invoke(fleet, {**request(fleet), "prefer_http_artifact": True})
    url = result["print_result"]["remote_path"]
    assert fleet.manual_finish_blocker(url, 1) == "BAMBU_POST_PRINT_ACTION_MISMATCH"
    export = Path(result["upload"]["artifact"]["export_path"])
    export.write_bytes(b"changed")
    assert fleet.manual_finish_blocker(url, 1) == "BAMBU_FINISH_EXPORT_MISMATCH"


@pytest.mark.parametrize("state", ["FINISH", "CANCELLED", "PREPARE"])
def test_unverified_start_can_still_be_reviewed_against_the_requested_file(fleet, monkeypatch, state):
    from experiments.resource_claims import ClaimStore
    fleet.mqtt_client.active_state = state
    monkeypatch.setattr(bridge.time, "sleep", lambda _: None)
    result = invoke(fleet, {**request(fleet), "post_publish_observation_timeout_sec": 0.1})
    assert not result["ok"] and result["published"]
    row = ClaimStore(fleet.memory_root).active(result["device_assignment"]["resource"])
    assert row["status"] == "reconciliation_required" and not row["task_id"]
    post = result["print_result"]["post_publish_status"]
    assert post["expected_subtask_name"] == fleet.mqtt_client.command["subtask_name"]
