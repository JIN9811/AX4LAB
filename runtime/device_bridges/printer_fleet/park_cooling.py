"""Automatic release of a single bridge-authored X2D cooling hold."""

from __future__ import annotations

import logging
import threading

from .providers.bambu_autoejection import PARK_BED_C


def _x2d_file_pause(report):
    """X2D reports its M400 U1 as 03008013 with a 40 °C nozzle standby."""
    control, health = report["control"], report["health"]
    # The two-digit event prefix varies, even between printers on the same file.
    event = health["error"]
    return (control["print_error"] == 0x03008013
            and control["mc_error"] == 0x8013
            and control["mc_print_error_code"] == str(0x8013)
            and len(event) == 10 and event.isdigit() and event.endswith("03008013")
            and health["err2"].get("err_code") == event
            and report["temperatures"]["nozzle_target_c"] == 40)


def _cooling_pause(manager, report, stage):
    temperatures = report["temperatures"]
    if temperatures["bed_target_c"] != 0 or not temperatures["bed_c"]:
        return False
    if str(stage) == "0":
        return _x2d_file_pause(report)
    return (str(stage) == "5" and temperatures["nozzle_target_c"] == 0
            and not manager._park_device_error(report) and report["control"]["print_error"] is not None)


def managed_hold(manager, connection, snapshot, report):
    """Identify a hold owned by this subscription, even when the polling manager is new."""
    from .monitoring import MqttMonitor, park_monitor

    monitor = park_monitor(manager.config.mqtt, connection)
    active = getattr(monitor, "park_cooling", None)
    if not active or monitor.stop.is_set() or snapshot.get("retained"):
        return False
    identity, receipt = active
    job = report["job"]
    if identity != (job["task_id"], job["file_name"]):
        return False
    if receipt["status"] != "monitoring" and not (
        receipt["status"] == "resume_sent" and manager._recent_observation(receipt["observed_at"], MqttMonitor.MAX_AGE)
    ):
        return False
    raw = (snapshot.get("report") or {}).get("print") or {}
    return _cooling_pause(manager, report, raw.get("stg_cur"))


def decision(manager, snapshot, task_id, name):
    """A front panel pause, another job or a terminal job never authorizes motion."""
    from .bridge import normalize_bambu_report

    if not snapshot.get("ok") or snapshot.get("retained"):
        return "waiting"
    raw = (snapshot.get("report") or {}).get("print") or {}
    report = normalize_bambu_report({"print": raw})
    job, state = report["job"], report["state"].upper()
    if not job["task_id"] or not job["file_name"]:
        return "waiting"
    if (job["task_id"], job["file_name"]) != (task_id, name):
        return "job_changed"
    if state in {"IDLE", "FINISH", "FINISHED", "FAILED", "FAIL", "CANCELLED", "CANCELED", "ABORTED"}:
        return "ended"
    if state not in {"PAUSE", "PAUSED"}:
        return "waiting"
    bed = report["temperatures"]["bed_c"]
    if bed is not None and 0 < bed <= PARK_BED_C and _cooling_pause(manager, report, raw.get("stg_cur")):
        return "release"
    return "waiting"


class CoolingWorker(threading.Thread):
    """Reuse the existing subscription. One fresh direct read precedes one resume."""

    def __init__(self, manager, observed, connection, raw_connection, raw_auth):
        super().__init__(name="x2d-park-cooling", daemon=True)
        self.manager = manager
        self.binding = dict(connection=connection, raw_connection=raw_connection, raw_auth=raw_auth)
        self.key = dict(host=raw_connection["host"], serial=connection["serial"],
                        username=connection.get("username") or manager.config.mqtt.username,
                        access_code=raw_auth["access_code"])
        self.identity = (str(observed["task_id"]), observed["file_name"])
        self.receipt = dict(status="monitoring", task_id=self.identity[0], target_c=PARK_BED_C)

    def run(self):
        try:
            self.receipt.update(status=self.watch())
        except Exception:
            logging.getLogger(__name__).error("X2D cooling worker stopped for task %s", self.identity[0])
            self.receipt.update(status="monitor_error")
        finally:
            self.key.clear()
            self.binding.clear()

    def watch(self):
        from .monitoring import park_monitor

        manager = self.manager
        mqtt = manager.mqtt_client
        settings = manager.config.mqtt
        # Bind to this subscription. Closing AX4LAB monitors must stop the
        # worker rather than creating a new connection during shutdown.
        mqtt.read_monitor_snapshot(**self.key, timeout_sec=settings.timeout_sec, force_refresh=True)
        monitor = park_monitor(settings, self.key)
        if monitor is None:
            return "monitor_unavailable"
        monitor.park_cooling = (self.identity, self.receipt)
        while not monitor.stop.is_set():
            current = monitor.read(settings.timeout_sec)
            action = decision(manager, current, *self.identity)
            if action == "release":
                # The monitor merges deltas. Require an independent fresh
                # report containing the job, pause reason and actual bed
                # reading together before sending anything.
                fresh = mqtt.read_snapshot(**self.key, timeout_sec=settings.timeout_sec, force_refresh=True)
                if manager._fresh_park_snapshot(fresh) and decision(manager, fresh, *self.identity) == "release":
                    # The independent read can take a moment. Reject an
                    # intervening operator action on the shared subscription.
                    if monitor.stop.is_set():
                        return "closed"
                    if decision(manager, monitor.read(0), *self.identity) != "release":
                        continue
                    from .bridge import normalize_bambu_report
                    self.receipt.update(bed_c=normalize_bambu_report(fresh["report"])["temperatures"]["bed_c"],
                                        observed_at=fresh["received_at"])
                    result = manager._publish_bambu_print_control(**self.binding, command="resume")
                    return "resume_sent" if result.get("published") else "resume_unconfirmed"
            elif action != "waiting":
                return action
            monitor.stop.wait(1.)
        return "closed"


def start_cooling(manager, profile_id, observed, **binding):
    if (observed.get("status") != "running" or not observed.get("task_id") or str(observed["task_id"]) == "0"
            or not observed.get("file_name")):
        return {"status": "job_unconfirmed"}
    worker = CoolingWorker(manager, observed, **binding)
    manager._park_cooling[profile_id] = worker
    worker.start()
    return dict(worker.receipt)
