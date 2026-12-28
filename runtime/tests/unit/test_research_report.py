"""Research exports must replay from retained evidence alone."""

import json
import subprocess
import sys
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.run_review_routes import review_router
from reporting import reproduce
from tests.unit.test_run_outcomes import create_cycle, read, write


@pytest.fixture
def study(tmp_path):
    folder = tmp_path / "runs" / "study"
    loop = create_cycle(folder, 1, simulator=True)
    app = FastAPI()
    app.include_router(review_router(folder.parent, None))
    with TestClient(app) as client:
        yield client, folder, loop


def test_headless_report_preserves_synthetic_inputs_and_rebuilds_offline(study, tmp_path):
    client, folder, _ = study
    create_cycle(folder, 2, simulator=True)
    original = {p: p.stat().st_mtime_ns for p in folder.rglob("*")}
    assert client.get("/api/review/reports").json()["runs"] == ["study"]
    response = client.get("/api/review/study/report")
    assert "2 cycles share raw data" in response.text and "performance gain" in response.text
    assert "default-src 'none'" in response.headers["content-security-policy"]
    data = client.get("/api/review/study/report.json").json()
    assert data["unique_inputs"] == 1 and data["origins"] == {"synthetic": 2}
    assert not data["groups"][0]["repeats"]
    archive = client.get("/api/review/study/reproduction.zip")
    assert archive.content == client.get("/api/review/study/reproduction.zip").content
    with ZipFile(BytesIO(archive.content)) as bundle:
        (raw,) = [p for p in bundle.namelist() if p.startswith("inputs/raw/")]
        assert json.loads(bundle.read("report.json")) == data
        for name in bundle.namelist():
            assert b"/private/original" not in bundle.read(name)
            assert b"must not be exposed" not in bundle.read(name)
        bundle.extractall(tmp_path / "package")
    root = tmp_path / "package"
    cmd = [sys.executable, "-I", "-S", str(root / "reproduce.py")]
    subprocess.run(cmd, cwd=tmp_path, check=True)
    for name in ("report.html", "report.json", "cycles.csv", "figures/01-objective.svg"):
        assert (root / "rebuilt" / name).read_bytes() == (root / name).read_bytes()
    (root / raw).write_bytes(b"changed")
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    assert {p: p.stat().st_mtime_ns for p in folder.rglob("*")} == original


def test_superseded_or_corrupt_measurement_is_only_a_gap(study):
    client, folder, loop = study
    (loop / "analysis_agent/attempt-000002").mkdir()
    bad = create_cycle(folder, 2, simulator=True)
    next(bad.glob("analysis_agent/*/files/*.csv")).write_text("tampered")
    create_cycle(folder, 3)
    data = client.get("/api/review/study/report.json").json()
    assert data["included"] == 1
    assert data["origins"] == {"unverified": 1}
    assert [t["cycle"] for t in data["trials"] if t.get("excluded")] == [1, 2]
    assert "tampered" not in client.get("/api/review/study/report").text


def test_report_rejects_run_aliases_and_does_not_dispatch(study):
    client, folder, _ = study
    (folder.parent / "alias").symlink_to(folder)
    assert client.get("/api/review/reports").json()["runs"] == ["study"]
    for ext in ("report", "report.json", "reproduction.zip"):
        assert client.get("/api/review/alias/" + ext).status_code == 404
        assert client.post("/api/review/study/" + ext).status_code == 405


def test_raw_curve_replays_kgf_reversed_travel_and_interpolated_endpoint(tmp_path):
    path = tmp_path / "utm.csv"
    path.write_text("Load,Disp\nkgf,mm\n1,10\n2,9\n3,8\n")
    row = {
        "columns": {"force_N": "Load", "displacement_mm": "Disp"},
        "inputs": {"raw": "file"},
        "multipliers": {"force_N": 9.80665},
        "measurement": {"mass_g": 2.0},
        "geometry": {"gauge_length_mm": 3.0},
    }
    points, source, offset = reproduce._curve(row, lambda _: path)
    assert source == "raw"
    result = reproduce._recompute(row, points, offset)
    assert result["full_curve_peak_force_N"] == pytest.approx(3 * 9.80665)
    assert result["energy_absorption_50pct_mJ"] == pytest.approx(1.125 * 9.80665)
    assert result["specific_energy_absorption_J_per_g"] == pytest.approx(1.125 * 9.80665 / 2000)
    row["geometry"]["gauge_length_mm"] = 5
    assert "energy_absorption_50pct_mJ" not in reproduce._recompute(row, points, offset)


def test_only_unique_measured_inputs_count_as_repeats():
    rows = [
        {
            "cycle": i,
            "origin": "measured",
            "design": {
                "geometry": "custom",
                "parameters": {"pitch": i // 3},
                "settings": {},
                "recipe": {},
            },
            "measurement": {"csv_sha256": str(i), "score": i, "metric": "custom", "unit": "N"},
        }
        for i in range(6)
    ]
    counts = {str(i): 1 for i in range(6)}
    group = reproduce._group(rows, counts)
    assert [t["sample_sd"] for t in group["repeats"]] == [1, 1]
    assert group["contrast"]["p_two_sided"] == pytest.approx(0.1)
    counts["0"] = 2
    assert reproduce._group(rows, counts)["contrast"] is None
    rows[0]["origin"] = "synthetic"
    assert reproduce._group(rows, counts)["repeats"][0]["cycles"] == [1, 2]


def test_mesh_option_verifies_owner_bytes_and_deduplicates(study):
    import hashlib

    client, folder, loop = study
    blob = b"solid test\nendsolid test\n"
    sha = hashlib.sha256(blob).hexdigest()
    for current in (loop, create_cycle(folder, 2, simulator=True)):
        design = current / "design_agent/attempt-000001"
        mesh = design / "files" / (sha + "_specimen.stl")
        mesh.parent.mkdir(exist_ok=True)
        mesh.write_bytes(blob)
        path = design / "manifest.json"
        doc = read(path)
        doc["artifacts"].append(
            {
                "key": "result.stl_path",
                "sha256": sha,
                "size_bytes": len(blob),
                "status": "copied",
                "path": str(mesh.relative_to(folder)),
            }
        )
        write(path, doc)
    prefix = "/api/review/study/reproduction.zip"
    with ZipFile(BytesIO(client.get(prefix).content)) as compact:
        assert all(not k.endswith(".stl") for k in compact.namelist())
    with ZipFile(BytesIO(client.get(prefix + "?meshes=true").content)) as full:
        (name,) = [k for k in full.namelist() if k.endswith(".stl")]
        assert full.read(name) == blob
        assert all(
            row["inputs"]["mesh"] == name for row in json.loads(full.read("study.json"))["trials"]
        )
    mesh.write_bytes(b"!" * len(blob))
    assert client.get(prefix + "?meshes=true").status_code == 404
