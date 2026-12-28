"""Load a Phase 6 ZIP as data using the installed analysis code."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from reporting import reproduce


def read_study(archive):
    """Check package files, replay raw curves and compare stored measurements.

    Only input bytes are staged with generated names. Never import code from a received ZIP.
    """
    with ZipFile(archive) as package, TemporaryDirectory(prefix="ax4lab-inputs-") as tmp:
        manifest = json.loads(package.read("manifest.json"))
        if manifest["schema"] != "ax4lab.reproduction.v1":
            raise ValueError("Expected an AX4LAB reproduction ZIP")
        names = package.namelist()
        if len(set(names)) != len(names) or set(names) != set(manifest["sha256"]) | {
            "manifest.json"
        }:
            raise ValueError("Unexpected or missing package members")
        files = {}
        for name, digest in manifest["sha256"].items():
            with package.open(name) as source:
                if name.startswith(("inputs/raw/", "inputs/canonical/")):
                    path = Path(tmp) / str(len(files))
                    with path.open("wb") as output:
                        shutil.copyfileobj(source, output)
                    files[name] = path
                    with path.open("rb") as stream:
                        actual = hashlib.file_digest(stream, "sha256").hexdigest()
                else:
                    actual = hashlib.file_digest(source, "sha256").hexdigest()
            if actual != digest:
                raise ValueError(f"Changed package member: {name}")
        study = json.loads(package.read("study.json"))
        if study["run_id"] != manifest["run_id"] or study["schema"] != "ax4lab.study.v1":
            raise ValueError("Run identity mismatch")
        report = reproduce.analyze(study, files.__getitem__)
        matches = {
            name: hashlib.sha256(data).hexdigest() == manifest["sha256"].get(name)
            for name, data in reproduce.outputs(report).items()
        }
        return report, matches


def mass_sensitivity(report, factor):
    """Change only the denominator of SEA. Keep every recorded observation intact."""
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError("Mass factor must be finite and positive.")
    rows = []
    for trial in report["trials"]:
        values = trial.get("replay", {}).get("computed", {})
        work = values.get("energy_absorption_50pct_mJ")
        mass = (trial["measurement"] or {}).get("mass_g")
        if trial.get("excluded") or work is None or not mass or mass <= 0:
            continue
        original = work / (1000 * mass)
        rows.append(
            {
                "cycle": trial["cycle"],
                "source": trial["origin"],
                "mass_g": mass,
                "scenario_mass_g": mass * factor,
                "work_mJ": work,
                "original_j_per_g": original,
                "scenario_j_per_g": original / factor,
                "delta_j_per_g": original / factor - original,
            }
        )
    return rows


def replay(archive, destination, factor=1.1):
    report, matches = read_study(archive)
    folder = Path(destination) / ("replay-" + uuid4().hex[:12])
    folder.mkdir(parents=True)
    for name, data in reproduce.outputs(report).items():
        target = folder / name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(data)
    rows = mass_sensitivity(report, factor)
    if rows:
        with (folder / "mass-sensitivity.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    (folder / "comparison.json").write_bytes(
        reproduce.encode(
            {
                "run_id": report["run_id"],
                "exact_outputs": matches,
                "mass_factor": factor,
                "eligible_cycles": len(rows),
                "archived_values_unchanged": True,
            }
        )
    )
    return folder, matches, rows
