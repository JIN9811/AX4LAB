"""No hardware: real monitor, dispatch, ownership and operator recovery."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.printer_wait_recovery import inspect_printer_claims, reconcile_operator_receipts
from device_bridges.printer_fleet import bridge, monitoring
from experiments.resource_claims import ClaimStore
from tests.unit.test_bambu_existing_specimen import fleet, invoke, request  # noqa: F401
from tests.unit.test_printer_monitoring import FakeClient, cleanup  # noqa: F401


def park(fleet, monkeypatch, variant="matching"):
    class Wire(FakeClient):
        def publish(self, topic, payload, **kwargs):
            self.emit({"print": {"gcode_state": "FINISH", "task_id": "6496",
                                 "subtask_name": "old-job", "home_flag": 7, "print_error": 0}})

    transport = fleet.mqtt_client
    monkeypatch.setattr(bridge, "mqtt", SimpleNamespace(Client=Wire))
    monkeypatch.setattr(transport, "read_monitor_snapshot",
                        bridge.BambuMqttReportClient(fleet.config).read_monitor_snapshot)
    publish = transport.publish_project_file_command
    read = transport.read_snapshot

    def send(**kwargs):
        published = publish(**kwargs)
        command = transport.command
        client = FakeClient.instances[-1]
        reply = dict(command="project_file", sequence_id=command["sequence_id"],
                     subtask_name=command["subtask_name"], result="FAIL", reason="2705004002")
        if variant == "other-sequence":
            reply["sequence_id"] = "wrong"
        if variant == "other-file":
            reply["subtask_name"] = "other"
        if variant == "job":
            reply["task_id"] = "6497"
        if variant == "other-error":
            reply["reason"] = "busy"
        if variant in ("after-status", "late-queue", "late-job", "late-name"):
            # Two subscriptions can deliver the fresh controller error before
            # the corresponding project_file denial. Release it at the next
            # receive wait rather than relying on a timer or thread scheduling.
            observed = next(m for m in monitoring._mqtt_monitors.values() if m.client is client)
            def deliver(timeout=None):
                changed = {"late-queue": {"queue_total": 1}, "late-job": {"task_id": "7777"},
                           "late-name": {"subtask_name": "another-job"}}.get(variant)
                if changed:
                    client.emit({"print": changed})
                client.emit({"print": reply})
                return True
            monkeypatch.setattr(observed.condition, "wait", deliver)
        elif variant != "silence":
            client.emit({"print": reply}, retain=variant == "retained")
        if variant == "reconnect":
            client.on_connect(client, None, None, 0)
        if variant == "conflict":
            client.emit({"print": dict(reply, result="SUCCESS")})
        return dict(published, sequence_id=command["sequence_id"])

    def status(**kwargs):
        snapshot = read(**kwargs)
        snapshot["report"]["print"].update(gcode_state="FINISH", task_id="6496", queue_total=0,
                                           queue_number=0, queue_sts=0, subtask_name="old-job")
        if transport.command:
            screen = snapshot["report"]["print"]
            screen["err"] = "2705004002"
            if variant == "running":
                screen.update(gcode_state="RUNNING", task_id="6497")
            if variant == "terminal-change":
                screen.update(task_id="6497")
            if variant == "queue":
                screen.update(queue_total=1)
        return snapshot

    monkeypatch.setattr(transport, "publish_project_file_command", send)
    monkeypatch.setattr(transport, "read_snapshot", status)
    return invoke(fleet, {**request(fleet), "prefer_http_artifact": True})


@pytest.mark.parametrize("delivery", ["matching", "after-status"])
def test_matching_negative_reply_keeps_original_binding_until_operator_review(fleet, monkeypatch, delivery):
    result = park(fleet, monkeypatch, delivery)
    assert not result["ok"]
    binding = result["device_assignment"]
    claim = ClaimStore(fleet.memory_root).active(binding["resource"])
    assert claim["status"] == "reconciliation_required" and not claim["task_id"]
    proof = result["print_result"]["post_publish_status"]["rejection"]
    saved, = inspect_printer_claims(fleet.memory_root, "run")
    assert saved["rejection"] == proof
    assert proof["sequence_id"] == fleet.mqtt_client.command["sequence_id"]
    assert proof["subtask_name"] == fleet.mqtt_client.command["subtask_name"]
    assert proof["error"] == "2705004002" and "url" not in proof
    assert "reason" not in fleet.mqtt_client.read_monitor_snapshot(timeout_sec=1, host="fixture.invalid",
        username="bblp", access_code="offline", serial="S-bench")["report"]["print"]


@pytest.mark.parametrize("variant", ["silence", "retained", "other-sequence", "other-file", "job",
                                     "other-error", "conflict", "reconnect", "running", "terminal-change", "queue",
                                     "late-queue", "late-job", "late-name"])
def test_unrelated_or_ambiguous_fault_cannot_be_terminal_evidence(fleet, monkeypatch, variant):
    result = park(fleet, monkeypatch, variant)
    assert not result["ok"] and result["print_result"]["published"]
    assert "rejection" not in result["print_result"]["post_publish_status"]
    assert ClaimStore(fleet.memory_root).busy(result["device_assignment"]["resource"])


def receipts(tmp_path, result):
    binding = result["device_assignment"]
    claim = dict(device_assignment=binding, reason="Local rejection and empty station inspected",
                 outcome="rejected_before_start", task_id=None)
    for kind in ("terminal", "clearance"):
        record = dict(**binding, kind=kind, timestamp=datetime.now(timezone.utc).isoformat(),
                      verified=True, outcome=claim["outcome"], task_id=None,
                      rejection=result["print_result"]["post_publish_status"]["rejection"])
        path = tmp_path / (kind + ".json")
        if kind == "clearance":
            record.update(station_clear=True, pending_jobs=0)
        path.write_text(json.dumps(record))
        claim[kind + "_file"] = path
    return claim


def test_review_retires_exact_rejected_attempt_without_job_or_replay(fleet, monkeypatch, tmp_path):
    result = park(fleet, monkeypatch)
    binding = result["device_assignment"]
    store = ClaimStore(fleet.memory_root)
    doc = receipts(tmp_path, result)
    outcome = reconcile_operator_receipts(fleet.memory_root, "run", doc)
    assert outcome == dict(status="released", station_released=True, dispatch=False,
                           outcome="rejected_before_start")
    assert not store.busy(binding["resource"])
    replay = store.reserve(binding["action"], binding)
    assert replay["dispatch"] is False and not replay["task_id"]
    with pytest.raises(ValueError):
        reconcile_operator_receipts(fleet.memory_root, "run", doc)


@pytest.mark.parametrize("case", ["no-reply", "different-reply", "queue", "missing-clear",
                                  "stale", "wrong-revision", "old-job", "two-terminals"])
def test_ambiguous_or_altered_recovery_stays_locked(fleet, monkeypatch, tmp_path, case):
    result = park(fleet, monkeypatch, "silence" if case == "no-reply" else "matching")
    store = ClaimStore(fleet.memory_root)
    binding = result["device_assignment"]
    post = result["print_result"]["post_publish_status"]
    if case == "no-reply":
        # An operator file cannot retroactively create a reply absent at dispatch.
        post["rejection"] = dict(sequence_id=fleet.mqtt_client.command["sequence_id"],
                                  subtask_name=fleet.mqtt_client.command["subtask_name"],
                                  received_at=datetime.now(timezone.utc).isoformat(),
                                  artifact_sha256="b" * 64, error="2705004002")
    doc = receipts(tmp_path, result)
    if case == "two-terminals":
        doc["clearance_file"] = doc["terminal_file"]
    else:
        for kind in ("terminal", "clearance"):
            path = doc[kind + "_file"]
            row = json.loads(path.read_bytes())
            if case == "old-job":
                row["task_id"] = doc["task_id"] = "6496"
            if case == "different-reply":
                row["rejection"]["artifact_sha256"] = "0" * 64
            if kind == "clearance":
                if case == "queue":
                    row["pending_jobs"] = 1
                if case == "missing-clear":
                    row.pop("station_clear")
                if case == "stale":
                    row["timestamp"] = "2020-01-01T00:00:00+00:00"
                if case == "wrong-revision":
                    row["revision"] = "different"
            path.write_text(json.dumps(row))
    with pytest.raises(ValueError):
        reconcile_operator_receipts(fleet.memory_root, "run", doc)
    assert store.busy(binding["resource"])


def test_operator_inspection_distinguishes_missing_receipt_without_creating_a_database(tmp_path, fleet, monkeypatch):
    from app import printer_wait_recovery
    path = tmp_path / "unused"
    inspect = printer_wait_recovery.inspect_printer_claims
    assert inspect(path, "run") == [] and not path.exists()
    result = park(fleet, monkeypatch, "silence")
    assert inspect(fleet.memory_root, "different") == []
    row, = inspect(fleet.memory_root, "run")
    assert row["status"] == "reconciliation_required" and not row.get("rejection")
    assert row["device_assignment"]["action"] == result["device_assignment"]["action"]
    assert ClaimStore(fleet.memory_root).busy(result["device_assignment"]["resource"])


def test_operator_inspection_shows_dispatch_receipt_not_secrets(fleet, monkeypatch):
    from app import printer_wait_recovery
    result = park(fleet, monkeypatch)
    row, = printer_wait_recovery.inspect_printer_claims(fleet.memory_root, "run")
    assert row["rejection"] == result["print_result"]["post_publish_status"]["rejection"]
    assert "url" not in json.dumps(row) and "offline" not in json.dumps(row)
    assert row["device_assignment"]["revision"] == result["device_assignment"]["revision"]
    assert ClaimStore(fleet.memory_root).busy(result["device_assignment"]["resource"])


def _archive_park(tmp_path, binding, *, http=False, mismatch=False):
    name = "a" * 32 + ".lower-bed"
    file = name + ".gcode.3mf"
    start = dict(ok=True, published=True, status="published", command="project_file",
                 sequence_id="3251", published_at="2026-12-18T15:34:59.819953+00:00")
    result = dict(status="published_not_observed", existing_specimen=True, published=True,
                  post_print_action="lower_bed", print_body_skipped=True, remote_path=file,
                  upload=dict(sha256="c" * 64, remote_path=file), start=start,
                  artifact_integrity_validation=dict(ok=True, actual_sha256="c" * 64, expected_sha256="c" * 64),
                  post_publish_status=dict(status="stale", expected_subtask_name=name))
    response = dict(tool="printer.prepare", mode="live", ok=False, run_id="run",
                    specimen_id=binding["action"]["specimen_id"], device_assignment=binding,
                    device_screen=dict(job=dict(task_id="6496", name="jig")),
                    project_file_draft=dict(payload=dict(print=dict(sequence_id="3251", subtask_name=name))),
                    print_result=result, connection={"secret": "do-not-export"})
    if http:
        url = "http://fixture.invalid:7861/printer-artifacts/bambu/" + "d" * 32 + "/" + file
        result["remote_path"] = url
        result["upload"].update(route="http_artifact", remote_path=url, url=url, filename=file)
        start["url"] = url
        response["project_file_draft"]["payload"]["print"]["url"] = url + (".other" if mismatch else "")
    log = tmp_path / "runs" / "run" / "structured.jsonl"
    log.parent.mkdir(parents=True)
    event = dict(run_id="run", event_type="exception",
                 payload={"stack_trace": "RuntimeError: printer.prepare failed: " + repr(response)})
    log.write_text(json.dumps(event) + "\n")
    return log


@pytest.mark.parametrize("http", [False, True])
def test_review_recovers_posted_identity_not_a_receipt(tmp_path, fleet, monkeypatch, http):
    from app import printer_wait_recovery as recovery
    binding = park(fleet, monkeypatch, "silence")["device_assignment"]
    _archive_park(tmp_path, binding, http=http)
    row, = recovery.inspect_printer_claims(fleet.memory_root, "run", run_root=tmp_path / "runs")
    attempt = row["park_attempt"]
    assert attempt["sequence_id"] == "3251"
    assert attempt["subtask_name"] == "a" * 32 + ".lower-bed"
    assert attempt["previous_task_id"] == "6496"
    assert attempt["artifact_sha256"] == "c" * 64
    assert "do-not-export" not in json.dumps(row)
    assert "fixture.invalid" not in json.dumps(row) and "d" * 32 not in json.dumps(row)
    assert row["task_id"] is None and not row.get("rejection")
    assert row["status"] == "reconciliation_required"
    assert ClaimStore(fleet.memory_root).busy(binding["resource"])


def test_archived_http_export_must_match_published_url(tmp_path, fleet, monkeypatch):
    binding = park(fleet, monkeypatch, "matching")["device_assignment"]
    _archive_park(tmp_path, binding, http=True, mismatch=True)
    row, = inspect_printer_claims(fleet.memory_root, "run", run_root=tmp_path / "runs")
    assert "park_attempt" not in row
    assert ClaimStore(fleet.memory_root).busy(binding["resource"])


@pytest.mark.parametrize("http", [False, True])
@pytest.mark.parametrize("alias", ["6496", "3251", "", " 6496 "])
def test_operator_cannot_confirm_prior_job_or_sequence_as_park(tmp_path, fleet, monkeypatch, alias, http):
    binding = park(fleet, monkeypatch, "silence")["device_assignment"]
    _archive_park(tmp_path, binding, http=http)
    doc = dict(device_assignment=binding, reason="Inspect reported job", task_id=alias)
    for kind in ("terminal", "clearance"):
        file = tmp_path / f"{kind}.json"
        file.write_text(json.dumps(dict(**binding, kind=kind, verified=True,
                                        timestamp=datetime.now(timezone.utc).isoformat(), task_id=alias)))
        doc[kind + "_file"] = str(file)
    with pytest.raises(ValueError, match="original printer job"):
        reconcile_operator_receipts(fleet.memory_root, "run", doc, run_root=tmp_path / "runs")
    assert ClaimStore(fleet.memory_root).busy(binding["resource"])


@pytest.mark.parametrize("change, expected", [
    ("", "matching_finish"), ("previous", "previous_job"), ("sequence", "unrelated_job"),
    ("previous_pending", "queue_not_empty"), ("previous_active", "not_terminal"),
    ("previous_missing", "queue_unknown"),
    ("filename", "unrelated_job"), ("active", "not_terminal"), ("pending", "queue_not_empty"),
    ("stale", "not_fresh"), ("error", "not_fresh"), ("retained", "not_fresh"),
    ("missing_queue", "queue_unknown"), ("binding", "binding_changed"),
])
def test_park_inspection_contacts_only_original_device_and_never_dispatches(
        tmp_path, fleet, monkeypatch, change, expected):
    from app import printer_wait_recovery as recovery
    binding = park(fleet, monkeypatch, "silence")["device_assignment"]
    _archive_park(tmp_path, binding)
    if change == "binding":
        fleet.save_autoejection_config({"post_print_action": "default"})
    seen = []
    def read(**kw):
        assert kw["force_refresh"] is True and kw["serial"] == "S-bench"
        seen.append("read")
        job = dict(gcode_state="FINISH", task_id="park-2", print_error=0, queue_total=0,
                   queue_number=0, queue_sts=0, subtask_name="a" * 32 + ".lower-bed.gcode.3mf")
        job.update({
            "previous": {"task_id":"6496", "subtask_name":"jig"},
            "previous_pending": {"task_id":"6496", "queue_number":1},
            "previous_active": {"task_id":"6496", "gcode_state":"RUNNING"},
            "previous_missing": {"task_id":"6496", "queue_sts":None},
            "sequence": {"task_id":"3251"}, "filename": {"subtask_name":"other"},
            "active": {"gcode_state":"RUNNING"}, "pending": {"queue_number":1},
            "error": {"print_error":50}, "missing_queue": {"queue_sts":None},
        }.get(change, {}))
        return dict(ok=True, state_age_sec=99 if change == "stale" else 0.1,
                    retained=change == "retained", received_at=datetime.now(timezone.utc).isoformat(),
                    report={"print":job})
    def forbidden(**kw):
        pytest.fail("Review must not send a command, touch storage or record a recovery")
    monkeypatch.setattr(fleet.mqtt_client, "read_monitor_snapshot", read)
    monkeypatch.setattr(fleet.mqtt_client, "publish_project_file_command", forbidden)
    monkeypatch.setattr(fleet.ftps_client, "upload_file", forbidden)
    monkeypatch.setattr(fleet.ftps_client, "probe_storage", forbidden)
    row, = recovery.inspect_printer_claims(fleet.memory_root, "run", run_root=tmp_path/"runs", manager=fleet)
    assert seen == ([] if change == "binding" else ["read"])
    assert row["observation"]["comparison"] == expected
    if change == "previous":
        assert row["observation"]["queue_empty"] is True
        assert row["recovery_review"]["needs"] == ["attempt_terminal", "station_clearance"]
    assert row["status"] == "reconciliation_required" and row["task_id"] is None
    assert "offline" not in json.dumps(row) and "fixture.invalid" not in json.dumps(row)
    assert ClaimStore(fleet.memory_root).busy(binding["resource"])


def test_report_no_motion_links_only_to_the_archived_park_and_is_not_a_receipt(tmp_path, fleet, monkeypatch):
    binding = park(fleet, monkeypatch, "silence")["device_assignment"]
    _archive_park(tmp_path, binding)
    root = tmp_path / "runs"
    def read(**kw):
        job = dict(gcode_state="FINISH", task_id="6496", print_error=0, queue_total=0,
                   queue_number=0, queue_sts=0, subtask_name="jig")
        return dict(ok=True, state_age_sec=0.1, retained=False,
                    received_at=datetime.now(timezone.utc).isoformat(), report={"print":job})
    monkeypatch.setattr(fleet.mqtt_client, "read_monitor_snapshot", read)
    def review(name):
        return inspect_printer_claims(fleet.memory_root, "run", run_root=root, manager=fleet,
                                      reported_no_motion=name)[0]
    with pytest.raises(ValueError):
        review("b" * 32 + ".lower-bed")
    row = review("a" * 32 + ".lower-bed")
    saved, = inspect_printer_claims(fleet.memory_root, "run", run_root=root)
    assert saved["recovery_review"]["operator_report"] == row["recovery_review"]["operator_report"]
    assert saved["recovery_review"]["operator_report"]["motion_observed"] is False
    assert saved["recovery_review"]["operator_report"]["at_recording"]["queue_empty"] is True
    assert saved["recovery_review"]["needs"] == ["attempt_terminal", "station_clearance"]
    assert saved["status"] == "reconciliation_required" and not saved.get("rejection")
    assert ClaimStore(fleet.memory_root).busy(binding["resource"])
    assert "offline" not in json.dumps(saved) and "fixture.invalid" not in json.dumps(saved)
    assert review("a" * 32 + ".lower-bed")["recovery_review"] == saved["recovery_review"]


@pytest.mark.parametrize("case", ["finish", "previous", "unrelated", "busy", "wrong_attempt", "not_clear",
                                  "cancelled", "occupied", "expired", "retained"])
def test_live_park_recovery_needs_the_actual_finished_request_and_clear_station(tmp_path, fleet, monkeypatch, case):
    binding = park(fleet, monkeypatch, "silence")["device_assignment"]
    _archive_park(tmp_path, binding)
    root = tmp_path / "runs"
    row, = inspect_printer_claims(fleet.memory_root, "run", run_root=root)
    attempt = row["park_attempt"]
    doc = dict(device_assignment=binding, reason="Operator reviewed the original empty-bed job",
               task_id=None, outcome="observed_park_terminal", park_attempt=attempt)
    for kind in ("terminal", "clearance"):
        record = dict(**binding, kind=kind, verified=True, timestamp=datetime.now(timezone.utc).isoformat(),
                      task_id=None, park_attempt=attempt, outcome="observed_park_terminal")
        if kind == "clearance":
            record.update(station_clear=case != "not_clear", pending_jobs=0)
            if case == "expired":
                record["timestamp"] = "2020-10-10T10:10:10+00:00"
            if case == "wrong_attempt":
                record["park_attempt"] = dict(attempt, sequence_id="1234")
        path = tmp_path / (kind + ".json")
        path.write_text(json.dumps(record))
        doc[kind + "_file"] = str(path)
    def read(**kw):
        job = dict(gcode_state="CANCELLED" if case == "cancelled" else "FINISH",
                   task_id="6496" if case == "previous" else "6497",
                   print_error=0, queue_total=0, queue_number=int(case == "busy"), queue_sts=0,
                   subtask_name="jig" if case == "unrelated" else "a" * 32 + ".lower-bed")
        return dict(ok=True, state_age_sec=0.1, retained=case == "retained",
                    received_at=datetime.now(timezone.utc).isoformat(), report={"print":job})
    monkeypatch.setattr(fleet.mqtt_client, "read_monitor_snapshot", read)
    monkeypatch.setattr(fleet.mqtt_client, "publish_project_file_command", lambda **kw: pytest.fail("redispatch"))
    def reconcile():
        return reconcile_operator_receipts(fleet.memory_root, "run", doc, run_root=root, manager=fleet)
    store = ClaimStore(fleet.memory_root)
    if case == "occupied":
        with store.transaction() as db:
            db.execute("INSERT INTO cell_owners(resource,owner) VALUES (?,?)", ("pickup:printer_left", "occupied"))
    if case in {"finish", "cancelled"}:
        result = reconcile()
        assert result["station_released"] and not result["dispatch"]
        assert not store.busy(binding["resource"])
        replay = store.reserve(binding["action"], binding)
        assert not replay["dispatch"] and replay["task_id"] == "6497"
    else:
        with pytest.raises(ValueError):
            reconcile()
        assert store.busy(binding["resource"])


@pytest.mark.parametrize("case", [
    "idle", "previous", "active", "paused", "queue", "unknown_queue", "retained", "error",
    "stale", "wrong_station", "owner_alive", "cell_busy", "other_request", "changed_claim",
])
def test_release_idle_park_only_retires_the_orphaned_allocation(tmp_path, fleet, monkeypatch, case):
    from app import printer_wait_recovery as recovery
    from experiments.resource_claims import action_key
    binding = park(fleet, monkeypatch, "silence")["device_assignment"]
    _archive_park(tmp_path, binding)
    original = binding["action"]
    key = action_key(original)
    store = ClaimStore(fleet.memory_root)
    name = "a" * 32 + ".lower-bed"

    def health(**kw):
        assert kw["force_refresh"] and kw["serial"] == "S-bench"
        job = dict(gcode_state="FINISH", task_id="6496", subtask_name="old-job", print_error=0,
                   queue_total=0, queue_number=0, queue_sts=0)
        job.update({
            "idle": {"gcode_state": "IDLE"}, "active": {"gcode_state": "RUNNING"},
            "paused": {"gcode_state": "PAUSE"}, "queue": {"queue_number": 1},
            "unknown_queue": {"queue_sts": None}, "error": {"print_error": 50},
        }.get(case, {}))
        if case == "changed_claim":
            with store.transaction() as db:
                db.execute("UPDATE claims SET status='active', task_id='new' WHERE action=?", (key,))
        return dict(ok=True, state_age_sec=90 if case == "stale" else 0.1,
                    retained=case == "retained", received_at=datetime.now(timezone.utc).isoformat(),
                    report={"print": job})

    def forbidden(**kw):
        pytest.fail("Release cannot upload, publish or approve a placement")

    monkeypatch.setattr(fleet.mqtt_client, "read_monitor_snapshot", health)
    for method in ("publish_project_file_command", "probe_storage", "upload_file"):
        monkeypatch.setattr(fleet.mqtt_client, method, forbidden)
    with store.transaction() as db:
        if case != "owner_alive":
            db.execute("UPDATE owners SET pid=? WHERE action=?", (2147483646, key))
        if case == "cell_busy":
            db.execute("INSERT INTO cell_owners(resource, owner) VALUES (?, 'other')", ("pickup:printer_left",))
    if case == "wrong_station":
        fleet.save_autoejection_config({"post_print_action": "default"})
    if case == "other_request":
        name = "b" * 32 + ".lower-bed"
    def release():
        return recovery.release_idle_park(fleet.memory_root, "run", name, run_root=tmp_path / "runs", manager=fleet)

    if case not in ("idle", "previous"):
        with pytest.raises(ValueError):
            release()
        assert store.busy(binding["resource"])
        return
    result = release()
    assert result["status"] == "released" and result["dispatch"] is False
    assert not store.busy(binding["resource"], "printer_left")
    assert not store.reserve(original, binding)["dispatch"]
    with store.transaction() as db:
        saved = db.execute("SELECT * FROM claims WHERE action=?", (key,)).fetchone()
        audit = json.loads(db.execute("SELECT evidence FROM operator_recoveries WHERE action=?", (key,)).fetchone()[0])
    assert not saved["task_id"] and saved["status"] == "released"
    assert audit["outcome"] == "idle_park_released" and audit["dispatch_outcome"] == "unknown"
    assert audit["observation"]["queue_empty"] is True and audit["park_attempt"]["subtask_name"] == name
    assert not audit.get("terminal") and not audit.get("cleared") and not audit.get("task_id")
    with pytest.raises(ValueError):
        release()


@pytest.mark.parametrize("path", ["reject", "finish"])
def test_elapsed_time_alone_does_not_strand_the_same_park_claim(tmp_path, fleet, monkeypatch, path):
    # Age the two verified receipts relative to the recovery reader, preserving
    # their ordering after the dispatch and the actual immutable receipt.
    import datetime as dt
    import sys
    from app import printer_wait_recovery as recovery
    real_reconcile = recovery.reconcile_operator_receipts

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + dt.timedelta(hours=12)

    def delayed(*args, **kwargs):
        with monkeypatch.context() as scoped:
            scoped.setattr(dt, "datetime", Later)
            return real_reconcile(*args, **kwargs)

    monkeypatch.setattr(sys.modules[__name__], "reconcile_operator_receipts", delayed)
    if path == "reject":
        test_review_retires_exact_rejected_attempt_without_job_or_replay(fleet, monkeypatch, tmp_path)
    else:
        test_live_park_recovery_needs_the_actual_finished_request_and_clear_station(
            tmp_path, fleet, monkeypatch, "finish")
