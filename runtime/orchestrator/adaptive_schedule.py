"""Recompute the workcell forecast at queue events, outside the device loop."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict, replace

from experiments.pickup_schedule import Lane, plan
from experiments.workcell_estimates import duration, epoch, observed, print_eta, update_history
from utils.printer_wait_timing import positive

log = logging.getLogger(__name__)


class AdaptiveSchedule:
    def __init__(self, state, equipment, report, settings, root=None):
        self.state, self.equipment, self.report = state, equipment, report
        self.root = root
        self.horizon = max(1, min(10, int(settings.get("horizon", 6))))
        self.pickup_window = max(0, min(120, int(settings.get("pickup_window_s", 0))))
        self.min_saving = max(1, int(settings.get("min_saving_s", 300)))
        self.defaults = dict(
            asdict(equipment.forecast),
            load_s=settings.get("load_s", 135),
            unload_s=settings.get("unload_s", 78),
        )
        self.history = {}
        self.probes = {}
        self.telemetry = {}
        self.slicer = {}
        self.calibration = {}
        self.packets = {}
        self.learned = set()
        self.version = 0
        self.task = None
        self.closed = False
        self.last_read = 0
        self.timer = None
        self.last_key = None
        self.report["recovery"] = []

    def costs(self, printer):
        values = self.history.get(printer, {})
        return replace(
            self.equipment.forecast,
            **{k: v for k, v in values.items() if k in ("print_s", "test_s", "after_test_s")},
        )

    def availability(self, route, available):
        p = route["printer"]
        if self.probes.get(p, True) == available:
            return
        self.probes[p] = available
        actions = self.report["recovery"]
        actions.append(
            {
                "printer": p,
                "at": time.time(),
                "action": "available" if available else "reroute_unassigned",
            }
        )
        del actions[:-24]
        self.request()

    def reobserve(self, entry):
        actions = self.report["recovery"]
        actions.append(
            {
                "printer": entry["route"]["printer"],
                "at": time.time(),
                "action": "reobserve_job",
                "ordinal": entry["n"],
            }
        )
        del actions[:-24]
        self.telemetry.pop(entry["n"], None)
        self.request()

    def progress(self, n, data):
        view = self.state.run_metadata.get("specimen_pipeline") or {}
        row = next((r for r in view.get("items", []) if r["ordinal"] == n), None)
        if (
            not row
            or row["status"] != "printing"
            or not data.get("task_id")
            or row.get("print_job_id") != data["task_id"]
        ):
            return
        now = time.time()
        previous = self.telemetry.get(n, {})
        if now - previous.get("time", 0) < 15:
            return
        self.telemetry[n] = {
            "id": data["task_id"],
            "time": now,
            "minutes": positive(data.get("remaining_min")),
            "percent": positive(data.get("progress_percent")),
        }
        # The presentation layer consumes the same job-bound monitor sample.
        # Keep at most one sample per station, even on long campaigns.
        station = row.get("station")
        if station in ("printer_left", "printer_right"):
            self.report.setdefault("station_progress", {})[station] = {
                **self.telemetry[n], "ordinal": n,
            }
        self.request()

    def retire(self, ordinal):
        for cache in (self.packets, self.telemetry, self.slicer, self.calibration):
            cache.pop(ordinal, None)
        for station, progress in list(self.report.get("station_progress", {}).items()):
            if progress.get("ordinal") == ordinal:
                del self.report["station_progress"][station]

    def update(self, view, rows):
        key = tuple((r["ordinal"], r["status"]) for r in view["items"]), self.equipment.released
        if key == self.last_key:
            return
        self.last_key = key
        for r in rows:
            if r["status"] == "printing" and r["n"] not in self.slicer:
                self.packets[r["n"]] = r.get("packet")
        self.request()

    def request(self):
        if self.closed:
            return
        self.version += 1
        if self.timer:
            self.timer.cancel()
            self.timer = None
        view = self.state.run_metadata.get("specimen_pipeline", {})
        if self.root and view.get("remaining"):
            self.timer = asyncio.get_running_loop().call_later(30, self.request)
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._refresh(), name="workcell-forecast")

    async def settle(self):
        if self.task:
            await self.task

    async def close(self):
        self.closed = True
        if self.timer:
            self.timer.cancel()
        await self.settle()

    async def _refresh(self):
        while True:
            revision = self.version
            try:
                meta = self.state.run_metadata
                view = meta["specimen_pipeline"]
                while self.packets:
                    n, packet = self.packets.popitem()
                    self.slicer[n] = await asyncio.to_thread(duration, packet)
                record = meta.get("workcell_stage_times") or {}
                spans = record.get("rows", {}) if record.get("run_id") == self.state.run_id else {}
                if self.root:
                    samples = [
                        (r["ordinal"], r["printer"], observed(r, spans.get(r["specimen_id"], ())))
                        for r in view["items"]
                        if r["status"] == "accepted" and r["ordinal"] not in self.learned
                    ]
                    if samples or not self.last_read:
                        printers = {r["printer"] for r in self.equipment.routes}
                        history = await asyncio.to_thread(
                            update_history, self.root, self.state.run_id, samples, printers
                        )
                        if history:
                            self.history = history
                            self.learned.update(n for n, _, _ in samples)
                        self.last_read = time.time()
                if revision != self.version:
                    continue
                data = self._snapshot(view, spans, time.time())
                forecast = await asyncio.to_thread(project, **data)
                if revision == self.version:
                    self.report["forecast"] = dict(forecast, revision=revision)
            except Exception:
                # An estimate never owns a reservation. Keep the existing dispatch path.
                log.exception("Could not refresh the workcell forecast")
                self.report.pop("forecast", None)
            if revision == self.version:
                return

    def _snapshot(self, view, spans, now):
        pending = [r for r in view["items"] if r["status"] != "accepted"]
        current = next((r for r in pending if r["status"] == "testing"), None)
        active = None
        if current:
            entries = spans.get(current["specimen_id"], ())
            active = dict(current, spans=[dict(s) for s in entries])
        return {
            "rows": pending,
            "active": active,
            "routes": self.equipment.routes,
            "limit": view["limit"],
            "width": view["width"],
            "next_n": len(view["items"]) + 1,
            "now": now,
            "defaults": self.defaults,
            "history": self.history,
            "probes": dict(self.probes),
            "samples": dict(self.telemetry),
            "slicer": {
                r["ordinal"]: self.slicer[r["ordinal"]] * self.calibration.get(r["ordinal"], 1)
                for r in pending if self.slicer.get(r["ordinal"])
            },
            "horizon": self.horizon,
            "pickup_window_s": self.pickup_window,
            "min_saving_s": self.min_saving,
            "released": self.equipment.released,
            "overlap": not (self.report.get("capacity") or {}).get("conserve"),
        }


def project(
    *,
    rows,
    active,
    routes,
    limit,
    width,
    next_n,
    now,
    defaults,
    history,
    probes,
    samples,
    slicer,
    horizon,
    released,
    overlap=True,
    pickup_window_s=0,
    min_saving_s=300,
):
    """Read an immutable snapshot. Never predict a physical finish from a Test run."""

    def costs(p):
        return {k: max(1, round(v)) for k, v in (defaults | history.get(p, {})).items()}

    def lane(r, n, ready, source, wait=0):
        c = costs(r["printer"])
        return Lane(
            r["station"],
            r["printer"],
            n,
            ready,
            c["print_s"],
            c["load_s"],
            c["prepare_s"] + (0 if overlap else c["design_s"]),
            source,
            wait,
        )

    def add(stage, station, n, start, end, source="estimate", drift=0):
        if end > start:
            events.append(
                {
                    "stage": stage,
                    "station": station,
                    "n": n,
                    "start_s": now + start,
                    "end_s": now + end,
                    "source": source,
                    "drift_s": drift,
                }
            )

    events, lanes, busy, placement = [], [], 0, 0
    if active:
        n, p = active["ordinal"], active["printer"]
        c = costs(p)
        elapsed = max(0, round(now - epoch(active.get("testing_started"), now)))
        placement = max(0, c["load_s"] - elapsed)
        test = next((e for e in active["spans"] if e["stage"] == "test"), {})
        if released == n or test:
            placement = 0
        done = placement + c["test_s"]
        if test:
            done = max(0, round(epoch(test.get("end"), epoch(test["start"]) + c["test_s"]) - now))
        after = max(0, c["after_test_s"] - max(0, round(now - epoch(test.get("end"), now))))
        busy = done + after
        add("load", "Robot", n, 0, placement)
        add("test", "UTM", n, placement, done)
        if not any(e["stage"] == "unload" and e.get("end") for e in active["spans"]):
            add("unload", "Robot", n, done, min(busy, done + c["unload_s"]))
        add("analysis", "Planning", n, min(busy, done + c["unload_s"]), busy)
    for r in rows:
        n = r["ordinal"]
        if r["status"] in ("accepted", "testing"):
            continue
        c = costs(r["printer"])
        ready = r["status"] == "ready"
        remaining, source, drift = print_eta(r, now, c["print_s"], slicer.get(n), samples.get(n))
        age = max(0, round(now - epoch(r.get("fabrication_finished"), now)))
        if not ready:
            add("print", r["station"], n, 0, remaining, source, drift)
        lanes.append(lane(r, n, 0 if ready else remaining, source, age))
    # Existing reservations are pinned. Fill only independent reviewed capacity.
    for r in routes:
        if len(lanes) >= width or next_n > limit:
            break
        if not probes.get(r["printer"], True) or any(
            x.printer == r["printer"] or x.station == r["station"] for x in lanes
        ):
            continue
        head = lane(r, next_n, 0, "estimate")
        free = placement if active and r["printer"] == active["printer"] else 0
        # Initial (non-overlapped) jobs still need their design.
        design = costs(r["printer"])["design_s"] if overlap and not active else 0
        lanes.append(replace(head, ready=free + head.prep_s + design + head.print_s))
        next_n += 1
    c = costs((active or {}).get("printer") or (lanes[0].printer if lanes else ""))
    # Never pause on defaults, history, or a stale heartbeat. Only a job-
    # bound estimate may influence the order while a peer is still printing.
    eligible = any(
        lane.source in {"progress", "printer"}
        and now - samples[lane.ordinal]["time"] <= 45
        and probes.get(lane.printer, True)
        for lane in lanes if lane.ready
    )
    schedule, engine = plan(
        lanes,
        next_n,
        limit,
        busy=busy,
        test=c["test_s"],
        after=c["after_test_s"],
        unload=c["unload_s"],
        horizon=horizon,
        pickup_window_s=pickup_window_s if eligible and not active else 0,
        min_saving_s=min_saving_s,
    )
    assigned = {r["ordinal"] for r in rows}
    for job in schedule:
        n, station = job["ordinal"], job["station"]
        pickup, ready = job["pickup_s"], job["ready_s"]
        if n not in assigned:
            cost = costs(job["printer"])
            start = ready - cost["print_s"]
            prep = max(0, start - cost["prepare_s"])
            add("design", "Design", n, max(0, prep - cost["design_s"]), prep)
            add("prepare", station, n, prep, start)
            add("print", station, n, start, ready)
        add("waiting", station, n, ready, pickup)
        add("load", "Robot", n, pickup, job["placed_s"])
        add("test", "UTM", n, job["placed_s"], job["tested_s"])
        add("unload", "Robot", n, job["tested_s"], job["cleared_s"])
        add("analysis", "Planning", n, job["cleared_s"], job["end_s"])
    print_load = sum(e["end_s"] - e["start_s"] for e in events if e["stage"] == "print")
    test_load = sum(e["end_s"] - e["start_s"] for e in events if e["stage"] == "test")
    return {
        "at": now,
        "engine": engine,
        "bottleneck": "Printing" if print_load > test_load * max(1, len(lanes)) else "Test cell",
        "horizon": min(horizon, len(schedule)),
        "events": events,
        "next_pickup": schedule[0]["ordinal"] if schedule else None,
        "pickup_delay_s": schedule[0]["pickup_s"] if schedule and schedule[0].get("saving_s") else 0,
        "estimated_gain_s": schedule[0].get("saving_s", 0) if schedule else 0,
        "pickup_wait_s": sum(j["pickup_s"] - j["ready_s"] for j in schedule),
        "finish_s": now + schedule[-1]["end_s"] if schedule else now + busy if busy else None,
        "unavailable": [k for k, v in probes.items() if not v],
        "learned": history,
    }
