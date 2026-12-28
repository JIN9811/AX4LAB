"""Process evidence shared by real and virtual workcells, independent of design family."""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from contextlib import closing
from statistics import median

from experiments.workcell_estimates import duration, observed
from utils.printer_wait_timing import positive

log = logging.getLogger(__name__)


def coordinates(spec, contract, *, search_only=False):
    """Project the configured coordinates without assuming names or engineering units."""
    requested = contract.get("requested_parameters") or {}
    request = spec.get("geometry_request") or requested.get("geometry_request") or {}
    nested = request.get("parameters") or {}
    domain = contract.get("catalog_domain") or {}
    space = contract.get("parameter_space") or {}
    if domain.get("parameter"):
        keys = [domain["parameter"]]
    elif nested:
        keys = space or nested
    elif search_only:
        keys = space or requested
    else:
        # Legacy setup providers project fixed coordinates as well as search variables.
        from agents.bo.agent import BOAgent
        keys = dict.fromkeys([*BOAgent.DEFAULT_PARAMETER_SPACE, *(space or requested)])
    values = {**requested, **spec, **nested}
    return {k: values[k] for k in keys if type(values.get(k)) in (bool, str, int, float)}


def profile(spec, contract):
    """Do not pool costs across incompatible geometry revisions, materials or sizes."""
    request = spec.get("geometry_request") or (contract.get("requested_parameters") or {}).get("geometry_request") or {}
    domain = contract.get("catalog_domain") or {}
    parts = [
        spec.get("geometry_type"), request.get("geometry_id"), request.get("family"),
        request.get("module_id"), request.get("provider_version"), request.get("representation"),
        domain.get("family_sha256"), domain.get("provider_sha256"),
        spec.get("specimen_size_mm") or request.get("specimen_size_mm"), spec.get("material"), spec.get("nozzle_diameter_mm"),
        sorted(coordinates(spec, contract, search_only=True)),
    ]
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def history(root, printers, fresh=()):
    """Use small per-printer samples. A read-only Test client cannot train Live."""
    if not root:
        return []
    path = root / "workcell_durations.sqlite3"
    if not fresh and not path.is_file():
        return []
    result = []
    try:
        uri = path.as_uri() + ("?mode=rwc" if fresh else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True, timeout=.15)) as db, db:
            if fresh:
                db.execute("""CREATE TABLE IF NOT EXISTS part_cost (
                    run TEXT, ordinal INTEGER, printer TEXT, body TEXT, PRIMARY KEY(run, ordinal))""")
                db.executemany("INSERT OR IGNORE INTO part_cost VALUES(?,?,?,?)", [
                    (e["run"], e["ordinal"], e["printer"], json.dumps(e, allow_nan=False))
                    for e in fresh
                ])
            elif not db.execute("SELECT 1 FROM sqlite_master WHERE name='part_cost'").fetchone():
                return []
            for printer in sorted(printers):
                if fresh:
                    db.execute("""DELETE FROM part_cost WHERE printer=? AND rowid NOT IN
                        (SELECT rowid FROM part_cost WHERE printer=? ORDER BY rowid DESC LIMIT 128)""",
                        (printer, printer))
                result.extend(json.loads(r[0]) for r in db.execute(
                    "SELECT body FROM part_cost WHERE printer=? ORDER BY rowid DESC LIMIT 128", (printer,)))
    except (sqlite3.Error, OSError, ValueError):
        log.warning("Part history unavailable. Using current campaign evidence.")
    return result


def evidence(state, row, item, contract, live, sliced=None):
    """Pair work and mass by identity even when the later printer finishes first."""
    spec = row["spec"]
    ident = spec["specimen_id"]
    params = coordinates(spec, contract, search_only=True) or row["design"]
    sample = dict(run=state.run_id, ordinal=row["n"], printer=item["printer"],
                  profile=profile(spec, contract), parameters=params, source="live" if live else "virtual")
    seconds = observed(item, ()).get("print_s") if live else None
    sliced = sliced or duration(row.get("packet") or {})
    if sliced:
        sample["slicer_s"] = sliced
    if seconds or sliced:
        sample["print_s"] = seconds or sliced
    packet = row.get("packet") or {}
    revision = (packet.get("device_assignment") or {}).get("revision")
    if revision:
        sample["printer_revision"] = revision
    # FINISH first seen after an outage includes unknown downtime. Keep the
    # receipt but do not teach the slicer that the offline interval was print time.
    if (row.get("completion") or {}).get("finish_after_gap"):
        sample["observed_after_gap"] = True
        if sliced:
            sample["print_s"] = sliced
        else:
            sample.pop("print_s", None)
    elif seconds and sliced:
        sample["duration_ratio"] = seconds / sliced
    slicer = packet.get("slicer_result") or (packet.get("tool_result") or {}).get("slicer_result") or {}
    grams = positive(slicer.get("estimated_material_g") or slicer.get("estimated_mass_g"))
    if grams and slicer.get("ok") is not False:
        sample.update(material_g=grams, mass_source="slicer")
    for entry in reversed(getattr(state, "experiment_evaluations", ())):
        if entry.get("run_id", state.run_id) != state.run_id:
            continue
        if ident not in (entry.get("specimen_id"), entry.get("candidate_id"),
                          (entry.get("bridge_result") or {}).get("specimen_id")):
            continue
        geo = entry.get("specimen_geometry") or {}
        mass = positive(geo.get("mass_g"))
        if mass and (not grams or (live and geo.get("mass_source") != "synthetic_specimen")):
            sample.update(material_g=mass, mass_source=geo.get("mass_source", sample["source"]))
            break
    if item["status"] == "accepted":
        sample["failed"] = False
    elif row.get("fabrication_failed") is True:
        sample["failed"] = True
    return sample


def duration_ratios(samples, printer, key, revision=None):
    """Filter slicer residuals by machine and process before taking the median."""
    return [value for s in samples if s.get("printer") == printer and s.get("profile") == key
            and not s.get("failed") and not s.get("observed_after_gap")
            and (not revision or s.get("printer_revision") in (None, revision))
            and (value := positive(s.get("duration_ratio"))) is not None]


def predict(route, spec, contract, samples, defaults):
    """Predict from nearby accepted jobs. Use the printer's error ratio on a fresh slice."""
    printer = route["printer"]
    key = profile(spec, contract)
    params = coordinates(spec, contract, search_only=True)
    data = [s for s in samples if s["printer"] == printer and not s.get("failed")
            and s["profile"] == key and positive(s.get("print_s"))]
    def distance(s):
        gap = 0
        for k, v in params.items():
            other = s["parameters"].get(k)
            if type(v) in (int, float) and type(other) in (int, float):
                gap += ((v-other) / max(abs(v), abs(other), 1e-9)) ** 2
            elif v != other:
                gap += 1
        return gap

    nearest = sorted(data, key=distance)[:5]
    exact = [s for s in nearest if distance(s) == 0]
    matching = exact or nearest
    times = [s["print_s"] for s in matching]
    ratios = duration_ratios(data, printer, key, (spec.get("device_assignment") or {}).get("revision"))
    grams = [s["material_g"] for s in matching if s.get("material_g")]
    sliced = positive((spec.get("slicer_result") or {}).get("estimated_print_time_sec"))
    if sliced:
        estimate = sliced * (median(ratios) if ratios else 1)
        source = "calibrated_slice" if ratios else "slicer"
    elif times:
        estimate, source = median(times), "matching_jobs"
    else:
        estimate, source = defaults["print_s"], "station"
    available = positive(route.get("unavailable_s")) or 0
    total = available + estimate + defaults["prepare_s"] + defaults["load_s"]
    return dict(printer=printer, station=route.get("station"), source=source, samples=len(data), print_s=round(estimate),
                material_g=round(median(grams), 3) if grams else None,
                spread_s=round(median(abs(t-median(times)) for t in times)) if len(times)>1 else None,
                prepare_s=defaults["prepare_s"], load_s=defaults["load_s"],
                unavailable_s=available, placed_s=round(total))


def simulate(count, estimates, costs):
    """Simulate independent printers, release on placement and one serial test cell."""
    if not estimates or not count:
        return {}
    ready = [p["unavailable_s"] for p in estimates]
    last, wait, print_work, mass, known = 0, 0, 0, 0, 0
    for _ in range(count):
        i = min(range(len(ready)), key=lambda j: ready[j] + estimates[j].get("prepare_s", costs["prepare_s"])
                + estimates[j]["print_s"])
        item = estimates[i]
        end = ready[i] + item.get("prepare_s", costs["prepare_s"]) + item["print_s"]
        print_work += item["print_s"]
        if item.get("material_g"):
            mass += item["material_g"]
            known += 1
        wait += max(0, last-end)
        ready[i] = max(end, last) + item.get("load_s", costs["load_s"])
        last = ready[i] + costs["test_s"] + costs["after_test_s"]
    return dict(elapsed_s=round(last), pickup_wait_s=round(wait), known_material_g=round(mass, 3),
                unknown_material_count=count-known,
                bottleneck="Printing" if print_work/len(ready) > count*(costs["load_s"]+costs["test_s"]
                                                                       +costs["after_test_s"]) else "Test cell")


def commissioning(count, estimates, costs):
    """Same workload with each printer removed in turn, before any reservations."""
    return dict(basis="repeat_first_design", count=count, routes=estimates,
                estimate=simulate(count, estimates, costs),
                outages={p["printer"]: simulate(count, [r for r in estimates if r is not p], costs)
                         for p in estimates} if len(estimates)>1 else {})
