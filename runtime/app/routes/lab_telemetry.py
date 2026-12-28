"""Bounded, read-only station telemetry for the spatial workcell.

Only project channel values. No connection records, raw frames or transport
credentials are returned. Device owners retain their original session lifetimes.
"""
import asyncio
import logging
import math
import time

from fastapi import Depends, Response

from device_bridges.serial_communication.api import local_only

PRINTERS = ("printer_left", "printer_right")
CHANNELS = {"utm": ("qm_indicator", ("load", "disp1", "disp2", "load_range")),
            "scale": ("cas_mwii_plus", ("weight",))}
log = logging.getLogger(__name__)


def number(value):
    return value if type(value) in (float, int) and math.isfinite(value) else None


def serial_channels(owner):
    """Never trigger a CAS reading, reconnect a session or guess between devices."""
    if not owner:
        return {}
    profiles = owner.profiles()
    result = {}
    for station, (module, channels) in CHANNELS.items():
        matches = [p for p in profiles if p["module_id"] == module]
        if len(matches) != 1:
            result[station] = {"state": "ambiguous" if matches else "unbound"}
            continue
        profile = matches[0]
        try:
            latest = owner.latest(profile["id"])
        except (ValueError, OSError, KeyError):
            result[station] = {"state": "unavailable"}
            continue
        sample = latest.get("measurement") or {}
        row = result[station] = {"state": latest["state"], "profile_id": profile["id"]}
        if not sample or latest["state"] != "connected":
            continue
        if sample.get("valid") is not True or sample.get("checksum_valid") is False:
            row["state"] = "invalid"
            continue
        row.update(sampled_at=number(sample.get("received_at")), stale=bool(latest.get("stale")),
                   ttl_s=profile["settings"].get("stale_after_s", 2),
                   quality=sample.get("quality"), stable=sample.get("stable"),
                   channels={k: {"value": number(sample["values"][k]), "unit": sample["units"][k]}
                             for k in channels if number(sample.get("values", {}).get(k)) is not None
                             and sample.get("units", {}).get(k)})
    return result


def printer_sample(manager, profile):
    """Share the bridge's observation subscription without changing fleet selection."""
    health = manager.for_profile(profile).prepare({
        "runtime_mode": "live", "health_only": True, "status_only": True, "skip_ftps_probe": True,
    })
    mqtt = health.get("mqtt_snapshot") or {}
    row = {"label": profile.label, "state": "unavailable"}
    if ((health.get("selected_printer") or {}).get("profile_id") != profile.profile_id
            or not mqtt.get("ok")):
        return row
    screen = health.get("device_screen") or {}
    job = screen.get("progress_panel") or {}
    temps = screen.get("temperatures") or {}
    age = number(mqtt.get("cache_age_sec"))
    state_age = number(mqtt.get("state_age_sec"))
    now = time.time()
    row.update(state=job.get("state") or "unknown", fault=bool(health.get("failure_code")),
               sampled_at=now-age if age is not None else None, ttl_s=15,
               state_at=now-state_age if state_age is not None else None,
               job=str(job.get("job_name") or "").replace("\\", "/").split("/")[-1][:160],
               **{k: number(job.get(k)) for k in ("progress_percent", "current_layer", "total_layers", "remaining_min")},
               **{k: number(temps.get(k)) for k in ("bed_c", "bed_target_c", "nozzle_c", "nozzle_target_c", "chamber_c")})
    return row


class PrinterFeed:
    """A slow or offline printer never delays the other stations or the serial feed."""
    def __init__(self, fleet):
        self.fleet = fleet
        self.next_read = 0
        self.task = None
        self.rows = {}

    async def _update(self):
        try:
            manager = await asyncio.to_thread(self.fleet)
        except (ValueError, KeyError, OSError, RuntimeError):
            self.rows = {}
            return

        async def sample(station):
            matches = [p for p in manager.config.profiles.values()
                       if p.station == station and p.enabled and not p.read_only]
            if len(matches) != 1:
                self.rows[station] = {"state": "ambiguous" if matches else "unbound"}
                return
            try:
                self.rows[station] = await asyncio.to_thread(printer_sample, manager, matches[0])
            except (ValueError, KeyError, OSError, RuntimeError):
                self.rows[station] = {"state": "unavailable"}

        await asyncio.gather(*(sample(s) for s in PRINTERS))

    def read(self):
        if self.task and self.task.done():
            if not self.task.cancelled() and self.task.exception():
                log.warning("Virtual lab printer telemetry unavailable", exc_info=self.task.exception())
            self.task = None
        if self.task is None and time.monotonic() >= self.next_read:
            self.next_read = time.monotonic() + 4
            self.task = asyncio.create_task(self._update())
        return dict(self.rows)


def install_lab_telemetry(app, services):
    printers = PrinterFeed(services._fleet_editor)

    @app.get("/api/virtual-lab/telemetry", dependencies=[Depends(local_only)])
    async def telemetry(response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        rows = printers.read()
        try:
            rows.update(await asyncio.to_thread(serial_channels, services.existing_serial_owner()))
        except (OSError, ValueError, KeyError):
            pass
        return {"schema": "ax4lab.lab-telemetry.v1", "timestamp": time.time(), "stations": rows}
