"""Match a manual publish to the bound printer without a second start or a new materials check."""

import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace

from experiments.resource_claims import action_key

from .dispatch import digest, fresh_state
from .monitoring import MqttMonitor


def _match(profile_id, ack, draft, before, observation):
    """Use the job identity and live state, not a broker sequence or a previous FINISH."""
    command = draft["payload"]["print"]
    seq = str(ack["sequence_id"])
    expected = command["subtask_name"]
    if (
        not seq
        or not expected
        or not command["url"]
        or ack.get("ok") is not True
        or ack.get("published") is not True
        or ack["command"] != "project_file"
        or any(ack[key] != command[key] for key in ("sequence_id", "url", "command"))
    ):
        raise ValueError("Expected the acknowledgement of this project_file")
    if (
        observation.get("observation_only") is not True
        or not fresh_state(observation, SimpleNamespace(profile_id=profile_id))
        or observation.get("device_error") not in ("0", "0x0", "0x00000000")
    ):
        raise ValueError("Fresh healthy printer observation required")
    received = datetime.fromisoformat(observation["mqtt_snapshot"]["received_at"])
    published = datetime.fromisoformat(ack["published_at"])
    if not (
        published <= received
        and 0 <= (datetime.now(UTC) - received).total_seconds() <= MqttMonitor.MAX_AGE
    ):
        raise ValueError("Printer report does not follow this publish")
    job = observation["device_screen"]["job"]
    old = before["job"]
    task = str(job["task_id"] or "").strip()
    if (
        job["state"] not in {"RUNNING", "PRINTING", "PREPARE", "PREPARING", "HEATING", "SLICING"}
        or old["state"] not in {"IDLE", "FINISH", "FINISHED", "FAILED"}
        or not task
        or task in {"0", seq, str(old.get("task_id", ""))}
        or job.get("name") != expected
        or observation.get("observed_job_file_name") != expected
        or observation.get("observed_job_state") != job["state"]
        or observation.get("observed_job_id") != task
    ):
        raise ValueError("No new active job matching this printer request")
    return task


def observe_manual_start(manager, ack, draft, before, *, delay=1.0, attempts=6):
    """An acknowledged command must never cause another command on a telemetry gap."""
    profile, _ = manager.fleet_selection()
    last = {}
    for index in range(attempts):
        if index:
            time.sleep(delay)
        try:
            last = manager.prepare(
                {
                    "runtime_mode": "live",
                    "health_only": True,
                    "force_mqtt_refresh": True,
                    "post_publish_observation": True,
                }
            )
            task = _match(profile.profile_id, ack, draft, before, last)
        except (ValueError, KeyError, TypeError, OSError):
            if last.get("device_error") not in (None, "", "0", "0x0", "0x00000000"):
                break
            continue
        return last, {
            "status": "running",
            "task_id": task,
            "failure_code": "",
            "attempts": index + 1,
            "message": "The selected printer reported the new job.",
        }
    if last.get("ok") and last.get("observed_job_state") in ("IDLE", "FINISH", "FINISHED"):
        return last, {
            "status": "idle",
            "failure_code": "BAMBU_PROJECT_FILE_ACCEPTED_BUT_NOT_STARTED",
            "message": "Printer remained idle after the acknowledged command.",
        }
    return last, {
        "status": "unverified",
        "failure_code": last.get("failure_code") or "BAMBU_JOB_START_NOT_OBSERVED",
        "message": "The publish was acknowledged. Reconcile the original job before any further start.",
    }


def bind_observed_manual_job(store, binding, receipt, current_bed, observation):
    """Attach a late task id only. This cannot release a claim or mark a bed empty."""
    action = binding["action"]
    identity = {
        k: binding[k] for k in ("printer_profile_id", "revision", "resource", "station", "protocol")
    }
    profile_id = identity["printer_profile_id"]
    ack = receipt["publish_result"]
    draft = receipt["draft"]
    bed = receipt["bed_clear"]
    expected = draft["payload"]["print"]["subtask_name"]
    if (
        action["stage"] != "manual"
        or action["operation"] != "publish"
        or action["run_id"] != "operator"
        or digest(identity) != action["digest"]
        or not identity["station"]
        or receipt.get("published") is not True
        or receipt["selected_printer"]["profile_id"] != profile_id
        or receipt["post_publish_state"].get("task_id")
        or bed != current_bed
        or bed["bed_clear_required"] is not True
        or bed["bed_clear_verified"] is not False
        or bed["printer_profile_id"] != profile_id
        or not bed.get("patched_artifact_sha256")
        or bed["remote_path"] != ack["url"]
        or bed["publish_sequence_id"] != str(ack["sequence_id"])
        or bed["publish_topic"] != ack["topic"]
        or bed["subtask_name"] != expected
    ):
        raise ValueError("No matching outstanding manual publish and bed record")
    task = _match(profile_id, ack, draft, receipt["device_screen"], observation)
    evidence = {
        "task_id": task,
        "subtask_name": expected,
        "sequence_id": ack["sequence_id"],
        "artifact_sha256": bed["patched_artifact_sha256"],
        "published_at": ack["published_at"],
        "observed_at": observation["mqtt_snapshot"]["received_at"],
        "prior_failure": receipt["post_publish_state"].get("failure_code"),
    }
    key = action_key(action)
    with store.transaction() as db:
        changed = db.execute(
            """UPDATE claims SET task_id=?, status='active', updated=CURRENT_TIMESTAMP
                   WHERE action=? AND digest=? AND resource=? AND station=? AND profile_id=? AND revision=?
                   AND task_id='' AND status='reconciliation_required'
                   AND NOT EXISTS (SELECT 1 FROM park_rejections WHERE action=?)""",
            (
                task,
                key,
                action["digest"],
                identity["resource"],
                identity["station"],
                profile_id,
                str(identity["revision"]),
                key,
            ),
        )
        if changed.rowcount != 1:
            raise ValueError("No matching unresolved manual reservation")
        db.execute("""CREATE TABLE IF NOT EXISTS printer_job_receipts (
                   action TEXT PRIMARY KEY, evidence TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
        db.execute(
            "INSERT INTO printer_job_receipts(action,evidence) VALUES(?,?)",
            (key, json.dumps(evidence, sort_keys=True)),
        )
    return {"status": "active", "task_id": task, "station_released": False, "dispatch": False}


def cancelled_manual_job(profile_id, task_id, bed, observation, *, after_clearance=False):
    """A fresh X2D cancellation is terminal. It never makes the printer healthy or clears the bed."""
    import re

    try:
        mqtt = observation["mqtt_snapshot"]
        received = datetime.fromisoformat(mqtt["received_at"])
        screen = observation["device_screen"]
        job = screen["job"]
        temperatures = screen["temperatures"]
        queue = screen["motion"]["queue"]
        expected = bed["subtask_name"]
        # The event byte preceding 0300400C changes between reports. Other
        # failures, in particular a paused AMS feed, have no terminal meaning.
        # After dismissal the current error is zero. fail_reason is the
        # previous job's code in decimal, still bound to its MQTT task id.
        dismissed = (
            observation["ok"] is True
            and not observation["failure_code"]
            and observation["device_error"] == "0"
            and str(screen["health"]["fail_reason"]) == str(0x0300400C)
        )
        notified = (
            not after_clearance
            and observation["ok"] is False
            and observation["failure_code"] == "BAMBU_DEVICE_ERROR"
            and re.fullmatch(r"(?:[0-9a-fA-F]{2})?0300400[Cc]", observation["device_error"])
        )
        return bool(
            (after_clearance or observation["observation_only"] is True)
            and observation["error_fields_observed"] is True
            and (dismissed or notified)
            and mqtt["ok"] is True
            and 0 <= float(mqtt["state_age_sec"]) <= MqttMonitor.MAX_AGE
            and 0 <= (datetime.now(UTC) - received).total_seconds() <= MqttMonitor.MAX_AGE
            and profile_id
            == observation["selected_printer"]["profile_id"]
            == screen["profile_id"]
            == bed["printer_profile_id"]
            and bed["bed_clear_required"] is True
            and bed["bed_clear_verified"] is after_clearance
            and bed["publish_sequence_id"]
            and expected
            and expected == job["name"] == observation["observed_job_file_name"]
            and job["source"] == "mqtt_report"
            and job["state"] == observation["observed_job_state"] == "FAILED"
            and task_id
            and task_id == job["task_id"] == observation["observed_job_id"]
            and all(queue[key] == 0 for key in ("number", "total", "status"))
            and temperatures["bed_target_c"] == temperatures["nozzle_target_c"] == 0
        )
    except (TypeError, ValueError, KeyError, OverflowError):
        return False


def cleared_cancel_before_manual_publish(store, binding, bed, observation):
    """Check a new, separately authorized publish against the last released reservation."""
    with store.transaction() as db:
        previous = db.execute(
            """SELECT action,task_id,profile_id,revision,status,station FROM claims
                  WHERE resource=? AND action<>? AND status<>'aborted' ORDER BY rowid DESC LIMIT 1""",
            (binding["resource"], action_key(binding["action"])),
        ).fetchone()
    if not previous or previous["status"] != "released":
        return False
    if any(previous[key] != binding[key] for key in ("revision", "station")):
        return False
    action = json.loads(previous["action"])
    return (
        previous["profile_id"] == binding["printer_profile_id"]
        and action[0] == "operator"
        and action[3:5] == ["manual", "publish"]
        and cancelled_manual_job(
            previous["profile_id"], previous["task_id"], bed, observation, after_clearance=True
        )
    )
