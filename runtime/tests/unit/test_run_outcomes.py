"""A replay may end before physical work is done. Show independent owner evidence."""

import hashlib
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.run_review_routes import review_router

URL = "/api/review/trial/outcomes"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def read(path):
    return json.loads(path.read_bytes())


def create_cycle(run, number, *, simulator=False, removal_arm=None, measured=None):
    part = f"p{number}"
    loop = run / "runtime/loops" / f"loop-{number:06d}"
    ref = {"run_id": run.name, "loop_id": number - 1, "specimen_id": part}
    scope = dict(ref, session_id="pickup")
    removal = {"source": "mtc_terminal_disposal", "robot_run_id": "robot", "destination": "TR"}
    if removal_arm:
        removal.update(arm=removal_arm[0], destination=removal_arm[1])
    pickup = dict(scope, state="waiting", removal_evidence=removal, simulated=simulator)
    objective = {"metric_name": "energy_density_50pct_MJ_per_m3", "unit": "MJ/m3", "score": 1.46}
    metrics = {
        "peak_force_N": 9700.0,
        "displacement_at_peak_mm": 3.2,
        "peak_force_limit_mm": 25.0,
        "full_curve_peak_force_N": 11940.0,
        "full_curve_displacement_at_peak_mm": 35.0,
        "specific_energy_absorption_J_per_g": 5.9,
        "energy_density_50pct_MJ_per_m3": 1.46,
    }
    if measured:
        metrics.update(measured)
    artifacts = []
    for key, file, content in (
        ("source.path", "curve.csv", b"force,extension\n"),
        ("analysis_artifacts.metrics", "metrics.json", json.dumps(metrics).encode()),
    ):
        sha = hashlib.sha256(content).hexdigest()
        path = loop / "analysis_agent/attempt-000001/files" / (sha + "_" + file)
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(content)
        artifacts.append(
            {
                "key": "result.analysis." + key,
                "sha256": sha,
                "path": str(path.relative_to(run)),
                "status": "copied",
                "size_bytes": len(content),
                "source_path": "/private/original",
            }
        )
    raw = artifacts[0]["sha256"]
    data = {
        "design": {
            "experiment_spec": {
                "specimen_id": part,
                "geometry_type": "gyroid",
                "existing_specimen": True,
                "geometry_request": {
                    "parameters": {"cell_size_mm": 10.0, "wall_thickness_mm": 0.8}
                },
            }
        },
        "specimen": {"specimen_result": {"specimen_id": part}},
        "equipment": {
            "equipment_handoff": dict(
                ref, ready_for_analysis=True, status="ready_for_analysis", sha256=raw
            ),
            "equipment_result": dict(
                ref,
                identity={"test_no": f"T-{number}"},
                ok=True,
                status="verified_complete",
                mode="simulator" if simulator else "live",
            ),
        },
        "manipulation": {"utm_clear_execution": pickup},
        "vision": {
            "utm_clear_execution": dict(
                pickup, state="done", success=True, visual_clearance_confirmed=not simulator
            ),
            "requested_next_stage": "analysis",
            "utm_verification_2": dict(scope, record={"status": "clear", "confirmed": True}),
        },
        "analysis": {
            "analysis": {
                "ok": True,
                "source": {"fingerprint": {"sha256": raw}},
                "utm_metrics": metrics,
                "objective_score": objective["score"],
                "bo_handoff": {"objective": objective},
                "specimen_geometry": {
                    "mass_source": "cas_received_tare_corrected",
                    "mass_g": 30.77,
                },
            }
        },
        "knowledge": {"knowledge": {"summary": "must not be exposed"}},
        "bo": {"bo_result": {"optimization_phase": "final_report", "next_design_request": None}},
        "guardian": {"guardian": {"decision": "continue"}},
    }
    for i, (stage, content) in enumerate(data.items()):
        name = stage + "_agent"
        folder = loop / name / "attempt-000001"
        path = folder / "manifest.json"
        manifest = {
            "schema": "atr.agent_artifact_execution.v1",
            "run_id": run.name,
            "experiment_id": "internal",
            "loop_index": number - 1,
            "loop_number": number,
            "agent": name,
            "stage": stage,
            "attempt_index": 1,
            "execution_id": f"{i:032d}",
            "specimen_id": "previous" if not i else part,
            "runtime_mode": "test" if not i or simulator else "live",
            "status": "completed",
            "manifest_path": str(path.relative_to(run)),
            "result_path": str((folder / "result.json").relative_to(run)),
            "started_at": f"2026-01-01T01:0{i}:00+00:00",
            "finished_at": f"2026-01-01T01:0{i}:05+00:00",
            "artifacts": artifacts if stage == "analysis" else [],
        }
        write(folder / "result.json", {"status": "completed", "data": content})
        write(path, manifest)
    return loop


@pytest.fixture
def trial(tmp_path):
    run = tmp_path / "trial"
    write(
        run / "review/index.json",
        {"run_id": "trial", "points": [{"timestamp": "2025-01-01T00:00:00Z"}]},
    )
    loop = create_cycle(run, 1)
    app = FastAPI()
    app.include_router(review_router(tmp_path, None))
    with TestClient(app) as client:
        yield client, run, loop


def test_outcomes_do_not_change_or_relabel_the_last_replay_point(trial):
    client, run, loop = trial
    (loop.parent / "loop-000002/orchestrator_agent/attempt-000001").mkdir(parents=True)
    original = {p: p.read_bytes() for p in run.rglob("*") if p.is_file()}
    response = client.get(URL)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    data = response.json()
    assert data["run_id"] == "trial" and data["read_only"] and data["cycles"] == [1]
    assert data["cycle"] == 1 and data["later_than_replay"] and data["specimen_id"] == "p1"
    assert data["design"]["mode"] == "test" and data["design"]["wall_thickness_mm"] == 0.8
    assert data["design"]["existing_specimen"] and data["measurement"]["mode"] == "live"
    assert data["clearance"] == "terminal_disposal" and data["guardian"] == "continue"
    assert data["bo"] == {"phase": "final_report", "proposal": False}
    assert data["measurement"]["test_no"] == "T-1"
    assert data["measurement"]["mass_g"] == 30.77 and data["measurement"]["score"] == 1.46
    assert (
        data["measurement"]["peak_force_N"] == 9700
        and data["measurement"]["full_curve_peak_force_N"] == 11940
    )
    assert client.get(data["measurement"]["csv_url"]).content == b"force,extension\n"
    assert "/private/" not in response.text and "must not be exposed" not in response.text
    assert client.post(URL).status_code == 405 and client.get(URL + "?cycle=2").status_code == 404
    assert {p: p.read_bytes() for p in run.rglob("*") if p.is_file()} == original


def test_choose_specific_cycle_and_separate_simulator_evidence(trial):
    client, run, _ = trial
    loop = create_cycle(run, 2, simulator=True)
    path = loop / "bo_agent/attempt-000001/result.json"
    write(
        path,
        {
            "status": "completed",
            "data": {
                "bo_result": {
                    "optimization_phase": "acquisition",
                    "next_design_request": {"note": "private"},
                },
                "experiment_spec_update": {"cell_size_mm": 6.25, "wall_thickness_mm": 0.65},
            },
        },
    )
    data = client.get(URL).json()
    assert data["cycle"] == 2 and data["cycles"] == [1, 2]
    assert data["clearance"] == "simulated" and data["measurement"]["mode"] == "simulator"
    assert data["bo"] == {
        "phase": "acquisition",
        "proposal": True,
        "cell_size_mm": 6.25,
        "wall_thickness_mm": 0.65,
    }
    assert client.get(URL + "?cycle=1").json()["measurement"]["test_no"] == "T-1"


@pytest.mark.parametrize(
    "status", ["failed", "cancelled", "running", "incomplete", "missing_manifest"]
)
def test_newer_attempt_does_not_fall_back_to_historical_success(trial, status):
    client, run, loop = trial
    path = loop / "analysis_agent/attempt-000002/manifest.json"
    path.parent.mkdir()
    if status != "missing_manifest":
        m = read(loop / "analysis_agent/attempt-000001/manifest.json")
        write(
            path, dict(m, attempt_index=2, status=status, manifest_path=str(path.relative_to(run)))
        )
    data = client.get(URL).json()
    assert data["measurement"] is None and data["bo"] is None and data["guardian"] is None
    assert data["stages"]["analysis"]["status"] != "completed"


@pytest.mark.parametrize(
    "corrupt",
    [
        "csv",
        "metrics",
        "size",
        "escape",
        "identity",
        "hash",
        "score",
        "nan",
        "symlink",
        "alias",
        "stale",
        "wrong_loop",
        "unready",
        "source",
        "specimen",
    ],
)
def test_unsupported_measures_are_withheld_without_leaking_artifacts(trial, corrupt):
    client, run, loop = trial
    base = loop / "analysis_agent/attempt-000001"
    p = base / "manifest.json"
    m = read(p)
    item = m["artifacts"][0]
    csv = run / item["path"]
    result = read(base / "result.json")
    analysis = result["data"]["analysis"]
    if corrupt == "csv":
        csv.write_bytes(b"x" * item["size_bytes"])
    if corrupt == "metrics":
        (run / m["artifacts"][1]["path"]).write_bytes(b"{}")
    if corrupt == "size":
        item["size_bytes"] += 1
    if corrupt == "identity":
        m["experiment_id"] = "another"
    if corrupt == "wrong_loop":
        m["loop_number"] = 2
    if corrupt == "hash":
        item["sha256"] = "0" * 64
    if corrupt == "score":
        analysis["bo_handoff"]["objective"]["score"] = 90
    if corrupt == "nan":
        analysis["specimen_geometry"]["mass_g"] = float("nan")
    if corrupt == "stale":
        m["finished_at"] = "2023-01-01T00:00:00Z"
    if corrupt == "source":
        analysis["source"]["fingerprint"]["sha256"] = "0" * 64
    if corrupt in {"escape", "symlink", "alias"}:
        other = run / "other.csv"
        other.write_bytes(csv.read_bytes())
        if corrupt == "escape":
            item["path"] = "other.csv"
        if corrupt == "symlink":
            csv.unlink()
            csv.symlink_to(other)
        if corrupt == "alias":
            m["artifacts"].append(item.copy())
    if corrupt == "unready":
        path = loop / "equipment_agent/attempt-000001/result.json"
        e = read(path)
        e["data"]["equipment_handoff"]["status"] = "pending"
        write(path, e)
    if corrupt == "specimen":
        path = loop / "design_agent/attempt-000001/result.json"
        e = read(path)
        e["data"]["experiment_spec"]["specimen_id"] = "old"
        write(path, e)
    write(p, m)
    write(base / "result.json", result)
    data = client.get(URL).json()
    assert data["measurement"] is None and data["bo"] is None and data["guardian"] is None


def test_clearance_requires_two_owners_and_proposal_is_not_execution(trial):
    client, _, loop = trial
    p = loop / "vision_agent/attempt-000001/result.json"
    d = read(p)
    d["data"]["utm_verification_2"]["session_id"] = "other"
    write(p, d)
    data = client.get(URL).json()
    assert data["clearance"] == "unconfirmed"
    assert data["measurement"] is not None and "next_cycle" not in data


def test_refuse_missing_review_and_cross_run_aliases(trial):
    client, run, _ = trial
    (run.parent / "other").symlink_to(run)
    assert client.get("/api/review/other/outcomes").status_code == 404
    (run / "review/index.json").unlink()
    assert client.get(URL).status_code == 404


@pytest.mark.parametrize(
    "arm,target,expected",
    [
        ("left", "TR", "terminal_disposal"),
        ("right", "TR_R", "terminal_disposal"),
        ("right", "TR", "clear"),
        ("left", "TR_R", "clear"),
        ("other", "TR_R", "clear"),
    ],
)
def test_disposal_label_follows_the_arm_specific_destination(trial, arm, target, expected):
    client, run, _ = trial
    create_cycle(run, 2, removal_arm=(arm, target))
    assert client.get(URL).json()["clearance"] == expected


def design_only(run):
    folder = run / "runtime/loops/loop-000002/design_agent/attempt-000001"
    folder.mkdir(parents=True)
    previous = run / "runtime/loops/loop-000001/design_agent/attempt-000001"
    spec = dict(
        specimen_id="p2",
        candidate_id="g2",
        geometry_type="gyroid",
        geometry_request={"parameters": dict(cell_size_mm=8.25, wall_thickness_mm=0.82)},
    )
    record = dict(
        status="completed", data=dict(experiment_spec=spec, design_decision=dict(status="accepted"))
    )
    manifest = dict(
        read(previous / "manifest.json"),
        loop_index=1,
        loop_number=2,
        execution_id="8" * 32,
        manifest_path=(folder / "manifest.json").relative_to(run).as_posix(),
        result_path=(folder / "result.json").relative_to(run).as_posix(),
    )
    write(folder / "manifest.json", manifest)
    write(folder / "result.json", record)
    path = run / "next_design/result.json"
    write(
        path,
        dict(
            status="ready",
            run_id=run.name,
            agent="design_agent",
            manifest=manifest["manifest_path"],
            execution_id=manifest["execution_id"],
            specimen_id="p2",
            candidate_id="g2",
            decision="accepted",
            print_scheduled=False,
        ),
    )
    return path


def test_default_selection_resolves_last_actual_specimen_and_labels_the_separate_preview(trial):
    client, run, _ = trial
    design_only(run)
    data = client.get(URL).json()
    assert data["cycles"] == [1] and data["cycle"] == 1 and data["preview_cycle"] == 2
    assert data["measurement"]["test_no"] == "T-1" and data["specimen_id"] == "p1"
    selected = client.get(URL + "?cycle=2").json()
    assert selected["preview_cycle"] == selected["cycle"] == 2
    assert selected["specimen_id"] == "p2" and selected["design"]["cell_size_mm"] == 8.25
    assert selected["measurement"] is None and selected["clearance"] == "not_started"


@pytest.mark.parametrize(
    "case",
    [
        "another_run",
        "another_specimen",
        "scheduled",
        "changed_attempt",
        "started",
        "other_experiment",
        "unaccepted",
    ],
)
def test_preview_cannot_hide_new_or_unmatched_work(trial, case):
    client, run, _ = trial
    path = design_only(run)
    r = read(path)
    if case == "another_run":
        r.update(run_id="another")
    if case == "another_specimen":
        r.update(specimen_id="p1")
    if case == "scheduled":
        r.update(print_scheduled=True)
    if case == "changed_attempt":
        r.update(execution_id="a" * 32)
    if case == "unaccepted":
        r.update(decision="rejected")
    m = run / r["manifest"]
    if case == "started":
        (m.parents[2] / "specimen_agent/attempt-000001").mkdir(parents=True)
    if case == "other_experiment":
        write(m, dict(read(m), experiment_id="other"))
    write(path, r)
    data = client.get(URL).json()
    assert data["cycle"] == 2 and not data.get("preview_cycle") and data["measurement"] is None


@pytest.mark.parametrize("completed", [False, True])
def test_saved_result_contract_qualifies_partial_windows(trial, completed):
    client, run, _ = trial
    metrics = dict(
        peak_force_limit_reached=completed,
        energy_absorption_limit_reached=completed,
        energy_absorption_limit_strain=0.5,
        energy_absorption_limit_mm=25,
        energy_absorption_mJ=4841.425425,
        energy_absorption_50pct_mJ=10.473502,
        specific_energy_absorption_J_per_g=0.00033451,
    )
    create_cycle(run, 2, measured=metrics)
    m = client.get(URL).json()["measurement"]
    assert m["energy_absorption_mJ"] == 4841.425425
    assert m["energy_absorption_limit_reached"] is completed
    assert m["energy_absorption_50pct_mJ"] == (10.473502 if completed else None)
    assert m["peak_force_N"] == (9700 if completed else None)
    assert m["specific_energy_absorption_J_per_g"] == (0.00033451 if completed else None)

@pytest.mark.parametrize("case", ["bound", "stale_workflow", "early_motion", "early_vision", "no_proof"])
def test_overlapping_owners_require_the_same_physical_return(trial, case):
    client, _, loop = trial
    eq = loop / "equipment_agent/attempt-000001"
    man = loop / "manipulation_agent/attempt-000001"
    result = read(eq / "result.json")
    result["data"]["equipment_workflow_execution_id"] = "trial-workflow"
    write(eq / "result.json", result)
    end = "04:02" if case == "early_vision" else "03:35"
    write(eq / "manifest.json", dict(read(eq / "manifest.json"), finished_at=f"2026-01-01T01:{end}+00:00"))
    proof = dict(physical_contact=True, run_id="trial", specimen_id="p1", loop_id=0,
                 workflow_id="trial-workflow", test_no="T-1", at="2026-01-01T01:02:20+00:00")
    if case == "stale_workflow":
        proof["workflow_id"] = "unrelated"
    if case == "early_motion":
        proof["at"] = "2026-01-01T01:03:01+00:00"
    if case != "no_proof":
        result = read(man / "result.json")
        result["data"]["utm_clear_execution"]["qm_platen_return"] = proof
        write(man / "result.json", result)
    data = client.get(URL).json()
    assert data["clearance"] == ("terminal_disposal" if case == "bound" else "unconfirmed")


def test_verified_frame_survives_restart_without_changing_the_timeline(trial):
    client, run, loop = trial
    folder = loop / "vision_agent/attempt-000001"
    image = b"example"
    sha = hashlib.sha256(image).hexdigest()
    filename = folder / "files" / (sha + "_verified.png")
    filename.parent.mkdir()
    filename.write_bytes(image)
    manifest = read(folder / "manifest.json")
    manifest["artifacts"].append(dict(key="result.annotated_frame_path", status="copied",
        sha256=sha, path=str(filename.relative_to(run)), source_path="/old/verified.png", size_bytes=len(image)))
    write(folder / "manifest.json", manifest)
    result = read(folder / "result.json")
    result["data"]["utm_verification_2"]["record"].update(
        artifact={"annotated_frame_path": "/old/verified.png"}, captured_at="2026-01-01T01:04:00+00:00")
    write(folder / "result.json", result)
    frame = client.get(URL).json()["clear_frame"]
    assert frame["sha256"] == sha and client.get(frame["url"]).content == image
    filename.write_bytes(b"changed")
    data = client.get(URL).json()
    assert "clear_frame" not in data and data["clearance"] == "terminal_disposal"
