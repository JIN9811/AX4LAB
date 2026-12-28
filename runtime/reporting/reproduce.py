"""Offline AX4LAB analysis. Extract a research package and run python reproduce.py."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import statistics as stats
from collections import Counter, defaultdict
from copy import deepcopy
from itertools import combinations
from pathlib import Path

if __package__:
    from agents.analysis import loading_curve
    from reporting import paper
else:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import loading_curve
    import paper


def encode(value):
    return (
        json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def _number(v):
    return type(v) in (int, float) and math.isfinite(v)


def _read_curve(path, row, raw):
    columns = row["columns"] if raw else {}
    factors = row["multipliers"] if raw else {}
    force, travel = (columns.get(k, k) for k in ("force_N", "displacement_mm"))
    encoding = row.get("encoding") if raw else None
    codec = encoding if encoding in ("cp949", "euc-kr", "utf-16", "latin-1") else "utf-8-sig"
    with path.open(encoding=codec, newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or not {force, travel}.issubset(reader.fieldnames):
            return []
        points = []
        for record in reader:
            if not record.get(travel) and not record.get(force):
                continue
            try:
                x = float(record[travel]) * factors.get("displacement_mm", 1.0)
                y = float(record[force]) * factors.get("force_N", 1.0)
            except (TypeError, ValueError):
                if raw and reader.line_num == 2 and record[travel] in ("mm", "cm", "m"):
                    continue  # instrument unit header
                return []
            if not math.isfinite(x) or not math.isfinite(y):
                return []
            points.append({"displacement_mm": x, "force_N": abs(y) if raw else y})
    return points


def _curve(row, locate):
    for role in ("raw", "canonical"):
        if role not in row["inputs"]:
            continue
        raw = role == "raw"
        try:
            points = _read_curve(locate(row["inputs"][role]), row, raw)
        except (ValueError, TypeError, OverflowError, csv.Error, KeyError):
            continue
        direction = loading_curve.travel_direction(points)
        if not direction:
            continue
        x0, y0 = points[0]["displacement_mm"], points[0]["force_N"]
        if not raw and (x0 or y0 or direction < 0):
            continue
        for p in points:
            p["displacement_mm"] = round(direction * (p["displacement_mm"] - x0), 9)
            p["force_N"] = round(max(0.0, p["force_N"] - y0), 9)
        return points, role, y0 if raw else None
    return [], "unavailable", None


def _recompute(row, points, offset):
    """Use Analysis clipping and integration. Never extrapolate missing travel."""
    recorded = row["measurement"]
    mass = recorded["mass_g"]
    gauge = row["geometry"].get("gauge_length_mm")
    area = row["geometry"].get("cross_section_area_mm2")
    derived = {}
    if not points:
        return derived
    if offset is not None:
        derived["full_curve_peak_force_N"] = round(max(p["force_N"] for p in points) + offset, 6)
    if not _number(gauge) or gauge <= 0:
        return derived
    limited, reached = loading_curve.curve_through_displacement(points, gauge / 2)
    if not reached:
        return derived
    energy = loading_curve.integrate_loading_work_mj(limited)
    derived["energy_absorption_50pct_mJ"] = round(energy, 6)
    if _number(mass) and mass > 0:
        derived["specific_energy_absorption_J_per_g"] = round(energy / 1000 / mass, 9)
    if _number(area) and area > 0:
        derived["energy_density_50pct_MJ_per_m3"] = round(energy / (gauge * area), 9)
    return derived


def _thin(points):
    # Only the illustration uses a min/max envelope. Integrals use every sample.
    step = max(1, math.ceil(len(points) / 210))
    result = []
    for start in range(0, len(points), step):
        window = points[start : start + step]

        def force(i, block=window):
            return block[i]["force_N"]

        idx = range(len(window))
        for i in sorted({0, min(idx, key=force), max(idx, key=force), len(window) - 1}):
            result.append([window[i]["displacement_mm"], window[i]["force_N"]])
    return result


def _repeat_summary(trials):
    values = [r["measurement"]["score"] for r in trials]
    sd = stats.stdev(values)
    outliers = []
    if len(values) >= 5:
        q1, _, q3 = stats.quantiles(values, method="inclusive")
        fence = 1.5 * (q3 - q1)
        outliers = [r["cycle"] for r, v in zip(trials, values) if v < q1 - fence or v > q3 + fence]
    return {
        "cycles": [r["cycle"] for r in trials],
        "mean": stats.mean(values),
        "sample_sd": sd,
        "standard_error": sd / math.sqrt(len(values)),
        "flagged_cycles": outliers,
    }


def _permutation(a, b):
    """Two-sided exploratory comparison for two replicated measured settings."""
    values = a + b
    n = math.comb(len(values), len(a))
    if n > 100_000:
        return None
    total = math.fsum(values)
    observed = abs(stats.mean(a) - stats.mean(b))
    hits = 0
    for sample in combinations(values, len(a)):
        s = math.fsum(sample)
        delta = abs(s / len(a) - (total - s) / len(b))
        if delta >= observed or math.isclose(delta, observed, rel_tol=1e-12, abs_tol=1e-15):
            hits += 1
    return {"absolute_difference": observed, "permutations": n, "p_two_sided": hits / n}


def _group(rows, counts):
    first = rows[0]
    metric = first["measurement"]
    scores = [r["measurement"]["score"] for r in rows]
    records = defaultdict(list)
    conditions = {encode(r["design"]["settings"]) for r in rows}
    for r in rows:
        if r["origin"] == "measured" and counts[r["measurement"]["csv_sha256"]] == 1:
            design = r["design"]
            static = {
                k: v
                for k, v in design["recipe"].items()
                if k not in ("generation_strategy", "candidate_id", "candidate_fingerprint")
            }
            records[encode([design["parameters"], design["settings"], static])].append(r)
    replicated = [group for group in records.values() if len(group) > 1]
    contrast = None
    if (
        len(conditions) == 1
        and len(records) == len(replicated) == 2
        and sum(map(len, replicated)) == len(rows)
        and all(r["design"]["parameters"] for r in rows)
    ):
        contrast = _permutation(
            *[[r["measurement"]["score"] for r in subset] for subset in replicated]
        )
    return {
        "cycles": [r["cycle"] for r in rows],
        "origin": first["origin"],
        "geometry": first["design"]["geometry"],
        "metric": metric["metric"],
        "unit": metric["unit"],
        "unique_inputs": len({r["measurement"]["csv_sha256"] for r in rows}),
        "minimum": min(scores),
        "maximum": max(scores),
        "median": stats.median(scores),
        "conditions": len(conditions),
        "repeats": [_repeat_summary(group) for group in replicated],
        "contrast": contrast,
    }


def analyze(study, locate):
    """Keep mixed trials separate and never count a copied input as a replicate."""
    rows = deepcopy(study["trials"])
    illustrated = set()
    counts = Counter(r["measurement"]["csv_sha256"] for r in rows if r["measurement"])
    series = defaultdict(list)
    for r in rows:
        m = r["measurement"]
        if not m:
            continue
        if counts[m["csv_sha256"]] > 1:
            r["warnings"].append("reused_input")
        points, source, offset = _curve(r, locate)
        derived = _recompute(r, points, offset)
        mismatches = [
            k
            for k, v in derived.items()
            if _number(m.get(k)) and not math.isclose(v, m[k], rel_tol=1e-6, abs_tol=1e-8)
        ]
        if mismatches:
            r["warnings"].append("recalculation_differs")
            r.setdefault("excluded", "recomputed metrics differ")
        r["replay"] = {
            "source": source,
            "points": len(points),
            "computed": derived,
            "mismatches": mismatches,
        }
        if "excluded" in r:
            continue
        d = r["design"]
        key = encode(
            [
                r["origin"],
                d["geometry"],
                d["provider"],
                r["geometry"],
                {
                    k: d["settings"].get(k)
                    for k in ("material", "specimen_size_mm", "test_protocol_id", "test_type")
                },
                m["metric"],
                m["unit"],
                m["mass_source"],
                m.get("energy_absorption_limit_mm"),
                {k: v for k, v in r["objective"].items() if k != "uncertainty"},
            ]
        )
        cohort = series[key]
        if points and key not in illustrated:
            illustrated.add(key)
            r["curve"] = _thin(points)
        cohort.append(r)
        r["series"] = len(series) if len(cohort) == 1 else cohort[0]["series"]
    return {
        "schema": "ax4lab.research_report.v1",
        "run_id": study["run_id"],
        "read_only": True,
        "preview_cycle": study["preview_cycle"],
        "trials": rows,
        "unique_inputs": len(counts),
        "repeated_inputs": sum(counts.values()) - len(counts),
        "origins": dict(Counter(r["origin"] for r in rows if r["measurement"])),
        "included": sum(map(len, series.values())),
        "groups": [_group(group, counts) for group in series.values()],
    }


def _csv(report):
    target = io.StringIO(newline="")
    columns = [
        "cycle",
        "specimen_id",
        "origin",
        "series",
        "geometry",
        "parameters",
        "settings",
        "generation_strategy",
        "post_trial_phase",
        "metric",
        "unit",
        "score",
        "mass_g",
        "mass_source",
        "energy_absorption_50pct_mJ",
        "specific_energy_absorption_J_per_g",
        "energy_density_50pct_MJ_per_m3",
        "full_curve_peak_force_N",
        "guardian",
        "csv_sha256",
        "recalculated_from",
        "excluded",
        "warnings",
    ]
    writer = csv.writer(target, lineterminator="\n")
    writer.writerow(columns)
    for row in report["trials"]:
        design = row.get("design", {})
        data = {
            **row,
            **(row["measurement"] or {}),
            "geometry": design.get("geometry"),
            "parameters": json.dumps(design.get("parameters", {}), sort_keys=True),
            "settings": json.dumps(design.get("settings", {}), sort_keys=True),
            "generation_strategy": design.get("recipe", {}).get("generation_strategy"),
            "post_trial_phase": row.get("optimization", {}).get("phase"),
            "recalculated_from": row.get("replay", {}).get("source"),
            "warnings": " ".join(row["warnings"]),
        }
        writer.writerow(data.get(col) for col in columns)
    return target.getvalue().encode("utf-8")


def outputs(report):
    document, figures = paper.render(report)
    return {
        "report.html": document.encode(),
        "report.json": encode(report),
        "cycles.csv": _csv(report),
        **{k: v.encode() for k, v in figures.items()},
    }


def main():
    base = Path(__file__).resolve().parent
    manifest = json.loads((base / "manifest.json").read_bytes())
    hashes = manifest["sha256"]

    def locate(name):
        path = (base / name).resolve()
        if name not in hashes or not path.is_relative_to(base):
            raise ValueError("Unknown package member")
        return path

    for name, digest in hashes.items():
        with locate(name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise SystemExit(f"Changed package member: {name}")
    study = json.loads(locate("study.json").read_bytes())
    if study["run_id"] != manifest["run_id"] or study["schema"] != "ax4lab.study.v1":
        raise SystemExit("Run identity mismatch")
    report = analyze(study, locate)
    files = outputs(report)
    for name, data in files.items():
        if hashlib.sha256(data).hexdigest() != hashes.get(name):
            raise SystemExit(f"Output mismatch: {name}")
    destination = base / "rebuilt"
    for name, data in files.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    print(
        f"{study['run_id']} · {len(hashes)} files verified · {len(files)} outputs reproduced in rebuilt/"
    )


if __name__ == "__main__":
    main()
