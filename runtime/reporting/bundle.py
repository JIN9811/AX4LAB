"""Storage-independent writer for the Phase 6 reproduction format."""

import hashlib
import platform
import zipfile
from pathlib import Path

from reporting import reproduce

README = """# AX4LAB research package

Open report.html locally. For a fresh copy, extract this ZIP to a new directory
and run the following command there with Python 3.11 or newer.

    python reproduce.py

The included standard-library scripts check SHA-256 file digests, recompute
supported compression metrics and compare the rebuilt tables, SVGs and report
with the exported versions. New files go to rebuilt/. No network, hardware,
installed AX4LAB environment or application credentials are needed.

study.json records the selected run, latest owner attempts, design settings,
source classification, parser mappings and objective receipts. inputs/ contains
the copied raw CSVs, recorded metrics and available canonical curves. The optional
STL export includes meshes in inputs/mesh/. Match each trial by its mesh digest.
A reference mesh describes the design only. It cannot establish as-built geometry.
Identical files share a digest-based path. report.json includes the statistical groups and
per-cycle comparisons. cycles.csv is the flat table for further analysis.

A workshop study uses synthetic teaching data. See study.json for its method.
The package reproduces the evidence analysis. Geometry generation, model
sampling, motion, fabrication and instrument operation are outside its scope.
Custom objective scores remain recorded values. Unsupported or missing
measurements are marked in the report. The manifest detects accidental changes.
It does not authenticate the publisher. Review original CSV contents before sharing.
"""


def write_study(study, sources, destination):
    """Create one offline snapshot from archived or classroom evidence."""
    run_id = study["run_id"]
    result = reproduce.analyze(study, sources.__getitem__)
    assets = reproduce.outputs(result)
    assets.update({"study.json": reproduce.encode(study), "README.md": README.encode()})
    for p in (
        Path(reproduce.__file__),
        Path(reproduce.paper.__file__),
        Path(reproduce.loading_curve.__file__),
    ):
        assets[p.name] = p.read_bytes()
    hashes = {}

    def entry(name):
        info = zipfile.ZipInfo(name)
        info.compress_type = zipfile.ZIP_STORED if name.endswith(".stl") else zipfile.ZIP_DEFLATED
        info.external_attr = 0o100644 << 16
        return info

    with zipfile.ZipFile(destination, "w") as archive:
        for name, path in sorted(sources.items()):
            digest = hashlib.sha256()
            with (
                path.open("rb") as source,
                archive.open(entry(name), "w", force_zip64=path.stat().st_size >= 2**31) as target,
            ):
                while block := source.read(1024 * 1024):
                    digest.update(block)
                    target.write(block)
            if digest.hexdigest() != Path(name).stem:
                raise ValueError("Source changed during export")
            hashes[name] = digest.hexdigest()
        for name, data in sorted(assets.items()):
            archive.writestr(entry(name), data)
            hashes[name] = hashlib.sha256(data).hexdigest()
        manifest = {
            "schema": "ax4lab.reproduction.v1",
            "run_id": run_id,
            "exporter_python": platform.python_version(),
            "sha256": hashes,
        }
        archive.writestr(entry("manifest.json"), reproduce.encode(manifest))
    return result
