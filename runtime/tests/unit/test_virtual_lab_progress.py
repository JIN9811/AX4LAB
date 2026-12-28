"""Exercise the same receipt and manifest boundary used by archived and live workcells."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.virtual_lab_progress import install, trace


def record(root, op, status, *, data=None, rid="run-1", loop=0, sid="S", mode="live", **extra):
    run = root / rid
    run.mkdir(exist_ok=True)
    file = run / "workcell.jsonl"
    count = len(file.read_text().splitlines()) if file.exists() else 0
    stage = {"transfer": "manipulation", "remove": "manipulation", "measure": "equipment"}.get(
        op, op
    )
    row = dict(
        run_id=rid,
        loop_id=str(loop),
        specimen_id=sid,
        id=str(count),
        stage=stage,
        operation=op,
        status=status,
        mode=mode,
        at=(datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=count)).isoformat(),
        **extra,
    )
    if data is not None:
        attempt = f"runtime/loops/loop-{loop + 1:06}/{stage}_agent/attempt-{count + 1:06}"
        (run / attempt).mkdir(parents=True)
        row.update(execution_id=f"E-{count}", manifest=attempt + "/manifest.json")
        manifest = dict(
            loop_index=loop,
            stage=stage,
            experiment_id="E",
            agent=stage + "_agent",
            specimen_id=sid,
            run_id=rid,
            runtime_mode=mode,
            execution_id=row["execution_id"],
            manifest_path=row["manifest"],
            result_path=attempt + "/result.json",
        )
        (run / row["manifest"]).write_text(json.dumps(manifest))
        (run / manifest["result_path"]).write_text(json.dumps(dict(status="completed", data=data)))
    with file.open("a") as stream:
        stream.write(json.dumps(row) + "\n")
    return row


def measurement(sid="S", digest="a" * 64):
    raw = dict(run_id="run-1", specimen_id=sid, loop_id="0", sha256=digest, validated=True)
    return dict(
        raw_data_export=raw,
        equipment_handoff=dict(raw, ready_for_analysis=True),
        equipment_result=dict(mode="live"),
        verified=True,
    )


def analysis(digest="a" * 64):
    return dict(
        analysis=dict(
            ok=True,
            source=dict(sha256=digest),
            utm_metrics=dict(
                peak_force_N=25.4, full_curve_peak_force_N=1225.6, peak_force_limit_mm=25
            ),
            utm_curve=dict(
                preview=[
                    dict(displacement_mm=1, force_N=2),
                    dict(displacement_mm=35, force_N=1225.6),
                ]
            ),
        )
    )


def _redesign(root, *, mismatch=""):
    record(root, "analysis", "completed", sid="old", mode="test")
    start = record(root, "design", "running", sid="old", loop=1)
    end = record(root, "design", "completed", sid="new", loop=1,
                 data=dict(experiment_spec=dict(specimen_id="other" if mismatch == "result" else "new",
                                                geometry_type="gyroid")))
    # The owner archives its input identity. It returns the next identity.
    run = root / "run-1"
    path = run / end["manifest"]
    manifest = json.loads(path.read_text())
    manifest["specimen_id"] = "other" if mismatch == "manifest" else start["specimen_id"]
    path.write_text(json.dumps(manifest))
    log = run / "workcell.jsonl"
    rows = log.read_text().splitlines()
    if mismatch != "receipt":
        end["id"] = start["id"]
    if mismatch == "graph":
        end["graph_hash"] = "f" * 64
    log.write_text("\n".join([*rows[:-1], json.dumps(end)]) + "\n")
    record(root, "vision", "running", loop=1, mode="test", sid="wrong" if mismatch == "tail" else "new")


def _simulated_run(root, *, bad="", loop=1):
    digest = "a" * 64
    identity = dict(run_id="run-1", specimen_id="new")
    equipment = dict(**identity, mode="simulator", loop_id=loop, ok=True, simulated=True,
                     synthetic=True, actuation_performed=bad == "actuation")
    raw = dict(**identity, validated=True, sha256=digest)
    if bad == "specimen":
        equipment["specimen_id"] = "wrong"
    handoff = dict(**identity, sha256="c" * 64 if bad == "handoff" else digest, ready_for_analysis=True)
    record(root, "equipment", "completed", sid="new", loop=loop, mode="test",
           data=dict(verified=True, equipment_result=equipment, raw_data_export=raw,
                     equipment_handoff=handoff))
    record(root, "analysis", "completed", sid="new", loop=loop, mode="test",
           data=analysis("b" * 64 if bad == "curve" else digest))


@pytest.mark.parametrize("bad", [
    "", "unverified", "cross_session", "replay_session", "other_run", "other_specimen", "other_loop",
    "no_start", "retried", "not_clear", "unmatched_observation", "actuation", "review", "untrusted_task",
    "replayed", "wrong_verification", "failure", "stale", "out_of_order",
])
def test_virtual_removal_requires_a_bound_pair_and_never_releases_live_equipment(tmp_path, bad):
    from copy import deepcopy

    args = dict(mode="test", loop=1, sid="new")
    identity = dict(run_id="run-1", loop_id=1, specimen_id="new", session_id="utm-clear-abc")
    sim = dict(simulated=True, actuation_performed=False)
    start = dict(**identity, **sim, state="waiting", success=None, task_id="clear_utm_to_disposal",
                 replay_execution_verified=False, replay_evidence=sim)
    _simulated_run(tmp_path, bad="handoff" if bad == "unverified" else "")
    # Put the clearance between the archived export and its later analysis.
    ledger = tmp_path / "run-1/workcell.jsonl"
    ledger.write_text(ledger.read_text().splitlines(keepends=True)[0])
    if bad != "no_start":
        record(tmp_path, "manipulation", "running", **args)
        record(tmp_path, "manipulation", "waiting", data={
            "utm_clear_execution": start, "requested_next_stage": "vision"}, **args)
    if bad == "retried":
        record(tmp_path, "manipulation", "running", **args)
    if bad == "out_of_order":
        record(tmp_path, "analysis", "running", **args)
    if bad == "stale":
        record(tmp_path, "equipment", "running", **args)
    capture = dict(**sim, ok=True, status="clear", detected=False, clear_confirmed=True,
                   captured_at="2026-01-01T00:00:03+00:00")
    verification = dict(**identity, record=dict(verification_index=2, confirmed=True, status="clear",
                                               captured_at=capture["captured_at"], evidence=deepcopy(capture)))
    result = dict(start, state="done", success=True,
                  manipulation_result_decision=dict(schema="manipulation_decision.v1", owner="manipulation_agent",
                      checkpoint="result_review", status="accepted", scope_valid=True, run_id="run-1", loop_id=1))
    if bad == "cross_session":
        verification["session_id"] = "other"
    if bad == "replay_session":
        verification["session_id"] = result["session_id"] = "utm-clear-other"
    if bad == "other_run":
        result["run_id"] = "other"
    if bad == "other_specimen":
        verification["specimen_id"] = "other"
    if bad == "other_loop":
        result["loop_id"] = 0
    if bad == "not_clear":
        capture["detected"] = verification["record"]["evidence"]["detected"] = True
    if bad == "unmatched_observation":
        capture["captured_at"] = "2025-01-01T00:00:03+00:00"
    if bad == "actuation":
        result["actuation_performed"] = True
    if bad == "review":
        result["manipulation_result_decision"]["scope_valid"] = False
    if bad == "untrusted_task":
        result["task_id"] = "other"
    if bad == "replayed":
        result["replay_execution_verified"] = True
    if bad == "wrong_verification":
        verification["record"]["verification_index"] = 1
    if bad == "failure":
        result["failure_code"] = "blocked"
    record(tmp_path, "vision", "running", **args)
    record(tmp_path, "vision", "completed", data=dict(
        utm_clear_execution=result, utm_verification_2=verification,
        requested_next_stage="analysis", observation=dict(specimen_id="new", utm_clear_verification=capture)
    ), **args)
    c = trace(tmp_path, "run-1")["cycles"][0]
    assert c["released"] is False
    assert all(not e["released"] for e in c["events"])
    assert (c["events"][-1].get("simulated_clearance") == "confirmed") is (not bad)
    if not bad:
        assert c["events"][2]["simulated_clearance"] == "pending"
        assert "utm-clear-abc" not in json.dumps(c)


@pytest.mark.parametrize("bad", ["", "different", "handoff", "curve", "actuation"])
def test_repeated_virtual_curves_are_disclosed_only_after_a_verified_analysis(tmp_path, bad):
    _simulated_run(tmp_path, loop=0)
    _simulated_run(tmp_path, loop=1, bad=bad)
    if bad == "different":
        for result in (tmp_path / "run-1/runtime/loops/loop-000002").rglob("result.json"):
            result.write_text(result.read_text().replace("a" * 64, "c" * 64))
    oldest, latest = trace(tmp_path, "run-1")["cycles"]
    assert not oldest.get("virtual_curve_reused")
    assert bool(latest.get("virtual_curve_reused")) is (not bad)
    assert "_virtual_sha256" not in latest
    record(tmp_path, "equipment", "running", sid="new", loop=1, mode="test")
    assert not trace(tmp_path, "run-1")["cycles"][1].get("virtual_curve_reused")


def test_redesign_input_and_output_and_virtual_test_execution_are_bound_separately(tmp_path):
    _redesign(tmp_path)
    _simulated_run(tmp_path)
    result = trace(tmp_path, "run-1")
    assert not result["incomplete"]
    first, next_cycle = result["cycles"]
    assert first["specimen_id"] == "old"
    assert next_cycle["specimen_id"] == "new" and next_cycle["geometry"] == "gyroid"
    assert next_cycle["mode"] == "test" and next_cycle["source"] == "virtual"
    assert next_cycle["curve"][-1] == [35, 1225.6]
    assert "raw_sha256" not in next_cycle
    assert [e["operation"] for e in next_cycle["events"]] == [
        "design", "design", "vision", "equipment", "analysis"
    ]


@pytest.mark.parametrize("mismatch", ["result", "manifest", "receipt", "graph", "tail"])
def test_redesign_requires_exact_pair_of_inputs_outputs_and_receipts(tmp_path, mismatch):
    _redesign(tmp_path, mismatch=mismatch)
    result = trace(tmp_path, "run-1")
    assert result["incomplete"]
    cycle = result["cycles"][1]
    assert "curve" not in cycle
    assert all(e["operation"] == "design" for e in cycle["events"])
    if mismatch != "tail":
        assert not cycle.get("geometry")


@pytest.mark.parametrize("bad", ["", "actuation", "specimen", "handoff", "curve"])
def test_simulator_uses_its_own_verified_export_even_without_design_event(tmp_path, bad):
    _simulated_run(tmp_path, bad=bad, loop=0)
    cycle = trace(tmp_path, "run-1")["cycles"][0]
    if not bad:
        assert cycle["source"] == "virtual" and cycle["curve"][-1] == [35, 1225.6]
    else:
        assert "curve" not in cycle
    assert cycle["source"] != "measured" and "raw_sha256" not in cycle


def test_ledger_separates_next_design_from_a_second_physical_run(tmp_path):
    record(tmp_path, "design", "running", sid="")
    record(
        tmp_path,
        "design",
        "completed",
        data=dict(
            experiment_spec=dict(specimen_id="S", geometry_type="gyroid", existing_specimen=True)
        ),
    )
    record(
        tmp_path,
        "specimen",
        "waiting",
        data=dict(
            specimen_result=dict(
                run_id="run-1",
                specimen_id="S",
                loop_id="0",
                print_result=dict(
                    print_body_skipped=True,
                    post_print_action="lower_bed",
                    post_publish_status=dict(task_id=3656),
                ),
            )
        ),
        station="printer_right",
    )
    record(tmp_path, "vision", "waiting")
    record(tmp_path, "vision", "completed")
    record(tmp_path, "remove", "waiting")
    record(tmp_path, "vision", "completed", released=True)
    record(tmp_path, "design", "completed", loop=1, sid="next")
    (tmp_path / "run-1/next_design").mkdir()
    (tmp_path / "run-1/next_design/result.json").write_text(
        json.dumps(
            dict(
                run_id="run-1",
                specimen_id="next",
                status="ready",
                print_scheduled=False,
                used_as_training_point=False,
            )
        )
    )
    d = trace(tmp_path, "run-1")
    a, b = d["cycles"]
    assert a["specimen_id"] == "S" and b["specimen_id"] == "next"
    assert a["printer"]["job"] == "3656" and a["printer"]["action"] == "lower_only"
    assert a["released"] and a["events"][-1]["released"] is True
    assert b["preview"] and not b.get("printer") and not b.get("released")
    assert len(a["events"]) == 7 and d["active"] is False


@pytest.mark.parametrize(
    "variant", ["ok", "crossed_csv", "other_specimen", "wrong_manifest", "test", "replay"]
)
def test_analysis_requires_the_same_verified_raw_source(tmp_path, variant):
    mode = variant if variant in ("test", "replay") else "live"
    record(
        tmp_path,
        "measure",
        "completed",
        data=measurement("X" if variant == "other_specimen" else "S"),
        mode=mode,
    )
    row = record(
        tmp_path,
        "analysis",
        "completed",
        data=analysis("b" * 64 if variant == "crossed_csv" else "a" * 64),
        mode=mode,
    )
    if variant == "wrong_manifest":
        file = tmp_path / "run-1" / row["manifest"]
        file.write_text(json.dumps(dict(json.loads(file.read_text()), loop_index=1)))
    c = trace(tmp_path, "run-1")["cycles"][0]
    if variant == "ok":
        assert (
            c["metrics"]["peak_force_N"] == 25.4
            and c["metrics"]["full_curve_peak_force_N"] == 1225.6
        )
        assert c["curve"][-1] == [35, 1225.6] and c["source"] == "measured"
    else:
        assert c["source"] != "measured" and not c.get("metrics")


def test_virtual_receipt_keeps_provenance_and_does_not_claim_measurement(tmp_path):
    record(
        tmp_path,
        "equipment",
        "completed",
        mode="test",
        data=dict(equipment_result=dict(mode="virtual")),
    )
    record(tmp_path, "analysis", "completed", mode="test", data=analysis())
    c = trace(tmp_path, "run-1")["cycles"][0]
    assert c["source"] == "virtual" and not c.get("raw_sha256") and not c.get("mass_g")


def test_only_the_corresponding_transfer_can_supply_stable_mass(tmp_path):
    m = dict(
        weight_g=31.31,
        unit="g",
        source="mtc_transfer",
        measurement_state="measured",
        measurement_at=10,
        weight_samples=[dict(sequence=i, grams=31.31, received_at=i) for i in range(1, 4)],
    )
    for i, job in enumerate(("11", "12")):
        record(
            tmp_path,
            "specimen",
            "waiting",
            loop=i,
            data=dict(
                specimen_result=dict(
                    run_id="run-1",
                    specimen_id="S",
                    loop_id=str(i),
                    print_result=dict(post_publish_status=dict(task_id="11")),
                )
            ),
        )
        record(
            tmp_path,
            "transfer",
            "completed",
            loop=i,
            data=dict(
                manipulation=dict(
                    research=dict(
                        run_id="run-1", specimen_id="S", loop_id=f"loop-{i}", print_job_id=job
                    ),
                    measurements={"m": m},
                )
            ),
        )
    a, b = trace(tmp_path, "run-1")["cycles"]
    assert a["mass_g"] == 31.31 and not b.get("mass_g")


def test_partial_record_other_run_and_symlinks_never_forge_evidence(tmp_path):
    record(tmp_path, "design", "completed")
    log = tmp_path / "run-1/workcell.jsonl"
    with log.open("a") as stream:
        stream.write(
            json.dumps(dict(run_id="other", stage="vision", operation="vision", released=True))
            + '\n{"partial":'
        )
    d = trace(tmp_path, "run-1")
    assert len(d["cycles"][0]["events"]) == 1 and d["incomplete"]
    assert not d["cycles"][0].get("released")
    (tmp_path / "run-alias").symlink_to(tmp_path / "run-1")
    for rid in ["../run-1", "run-alias", "run-missing"]:
        with pytest.raises((ValueError, FileNotFoundError)):
            trace(tmp_path, rid)


def test_only_get_routes_archives_and_active_state_do_not_mix(tmp_path):
    record(tmp_path, "transfer", "running")
    record(tmp_path, "design", "completed", rid="run-2", mode="test")
    state = SimpleNamespace(
        run_id="run-1",
        stage="manipulation",
        is_paused=True,
        loop_count=0,
        current_experiment_spec={"specimen_id": "S"},
        run_metadata={},
    )
    controller = SimpleNamespace(_deps=SimpleNamespace(run_root=tmp_path), _state=state)
    app = FastAPI()
    install(app, SimpleNamespace(controller=controller))
    with TestClient(app) as client:
        url = "/api/virtual-lab/progress"
        assert client.post(url).status_code == 405
        assert client.get(url + "?run_id=../run-1").status_code in (400, 404, 422)
        current = client.get(url)
        assert "no-store" in current.headers["cache-control"]
        assert current.json()["active"] and current.json()["paused"]
        saved = client.get(url + "?run_id=run-2").json()
        assert saved["run_id"] == "run-2" and not saved["active"] and not saved["paused"]
        assert "run-1" in saved["available"]


def test_conflicting_identity_in_one_loop_and_missing_evidence(tmp_path):
    record(tmp_path, "design", "completed")
    record(tmp_path, "measure", "completed", sid="other", data=measurement("other"))
    record(tmp_path, "analysis", "completed", data=analysis())
    d = trace(tmp_path, "run-1")
    assert d["incomplete"] and not d["cycles"][0].get("metrics")


def test_verified_compression_series_keeps_short_peaks_and_rejects_modified_bytes(tmp_path):
    import hashlib

    root = tmp_path / "runs"
    root.mkdir()
    raw = tmp_path / "artifacts/equipment/test/run-1/utm/first/pressure.csv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(
        b"Time,Load,Disp,Table\r\nsec,N,mm,mm\r\n"
        + b"".join(
            f"{i / 1000},{1225.6 if i == 371 else 2},{i / 100},0\r\n".encode() for i in range(1200)
        )
    )
    digest = hashlib.sha256(raw.read_bytes()).hexdigest()
    eq = measurement(digest=digest)
    eq["raw_data_export"]["path"] = str(raw)
    record(root, "measure", "completed", data=eq)
    record(root, "analysis", "completed", data=analysis(digest))
    c = trace(root, "run-1")["cycles"][0]
    assert c["point_count"] == 1200 and c["curve_source"] == "csv" and 2 < len(c["curve"]) <= 520
    assert [3.71, 1225.6] in c["curve"] and str(tmp_path) not in json.dumps(c)
    raw.write_bytes(b"changed")
    c = trace(root, "run-1")["cycles"][0]
    assert c["curve_source"] == "preview" and len(c["curve"]) == 2 and c["raw_changed"]


def test_disconnected_projection_consumes_only_verified_synthetic_receipts(tmp_path, monkeypatch):
    from app.virtual_lab_progress import rehearsal
    from experiments.disconnected_lab import trace as verified

    snapshot = dict(
        specimen="S",
        cycle=3,
        digest="d",
        status="complete",
        history_note="",
        events=[],
        stages=[
            {"id": str(i), "action": action, "status": "Completed", "receipt": str(i)}
            for i, action in enumerate(
                ["x2d.prepare", "b601.transfer", "cas.mass", "qm100te.compression"]
            )
        ],
    )

    def read(*args, on_receipt):
        on_receipt(
            {
                "action": "qm100te.compression",
                "data": {"utm": {"force_n": [2, 4, 3], "displacement_mm": [0, 1, 2]}},
            },
            "3",
        )
        return snapshot

    monkeypatch.setattr(verified, "read_trace", read)
    proof = dict(
        specimen_id="S",
        cycle=3,
        route_digest="d",
        run_id="run-1",
        mass=dict(kg=0.031, source="synthetic_cas"),
        utm=dict(source="synthetic_qmesys_csv", receipt="3"),
    )
    monkeypatch.setattr(verified, "specimen_evidence", lambda *args: proof)
    c = rehearsal(tmp_path, "run-1", tmp_path / "log")["cycles"][0]
    assert c["source"] == "synthetic" and c["loop"] == 3 and c["mass_g"] == 31
    assert c["curve"][-1] == [2, 3] and c["metrics"]["full_curve_peak_force_N"] == 4
    assert c["events"][2]["operation"] == "mass" and not c["released"]
    for field in ("cycle", "specimen_id", "route_digest", "run_id"):
        good = proof[field]
        proof[field] = "stale"
        with pytest.raises(ValueError):
            rehearsal(tmp_path, "run-1", tmp_path / "log")
        proof[field] = good


def test_disconnected_projection_does_not_bypass_the_existing_boundary(tmp_path, monkeypatch):
    from app import disconnected_lab

    def reject():
        raise RuntimeError("no namespace")

    monkeypatch.setattr(disconnected_lab, "require_boundary", reject)
    app = FastAPI()
    app.include_router(disconnected_lab.make_router(lambda: None, None))
    with TestClient(app) as client:
        assert client.get("/api/runs/run-1/disconnected-lab/progress").status_code == 403


def _render(root, *, role="final"):
    import hashlib
    from workspaces.design.engine import request_sha256

    folder = root / "run-1" / "planning" / "S"
    folder.mkdir(parents=True)
    png = folder / "specimen_preview.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"receipt")
    identity = dict(run_id="run-1", specimen_id="S", experiment_id="exp", candidate_id="shape")
    sha = hashlib.sha256(png.read_bytes()).hexdigest()
    request = dict(
        module_id="metamaterial_unit_cell_designer",
        geometry_id="simple_cubic",
        provider_version="1.0.0",
        parameters=dict(
            cell_size_mm=10, strut_diameter_mm=1.65, private_field=1234, note="private"
        ),
    )
    spec = dict(
        specimen_id="S",
        candidate_id="shape",
        geometry_type="simple_cubic",
        specimen_size_mm=[50] * 3,
        geometry_role=role,
        geometry_request=request,
        geometry_receipt=dict(
            ok=True,
            final_geometry_valid=True,
            identity=identity,
            request=request,
            request_sha256=request_sha256(request),
        ),
        geometry_result=dict(render_receipt=dict(identity=identity, image_sha256=sha)),
    )
    return png, sha, spec


def test_design_preview_bound_to_the_correct_specimen_and_registered_parameters(tmp_path):
    png, sha, spec = _render(tmp_path)
    record(tmp_path, "design", "running", sid="")
    record(tmp_path, "design", "completed", data=dict(experiment_spec=spec))
    view = trace(tmp_path, "run-1")["cycles"][0]
    assert view["parameters"] == {"cell_size_mm": 10, "strut_diameter_mm": 1.65}
    assert view["dimensions_mm"] == [50] * 3 and view["image_sha256"] == sha
    assert view["evidence_at"]["design"] == 1
    assert str(tmp_path) not in json.dumps(view) and "private" not in json.dumps(view)
    png.write_bytes(b"changed")
    assert not trace(tmp_path, "run-1")["cycles"][0].get("image_sha256")


def test_another_run_cannot_supply_the_image_or_replace_a_missing_render(tmp_path):
    png, sha, spec = _render(tmp_path)
    spec["geometry_result"]["render_receipt"]["identity"] = dict(
        run_id="other", specimen_id="S", candidate_id="shape"
    )
    record(tmp_path, "design", "completed", data=dict(experiment_spec=spec))
    view = trace(tmp_path, "run-1")["cycles"][0]
    assert view.get("geometry") == "simple_cubic" and not view.get("image_sha256")
    assert "other" not in json.dumps(view)


@pytest.mark.parametrize("bad", ["", "raw", "run", "digest", "shape", "fidelity"])
def test_bo_evidence_is_run_bound_and_belongs_to_a_measured_coordinate(tmp_path, bad):
    from orchestrator.approval_binding import fingerprint

    _, _, spec = _render(tmp_path)
    record(tmp_path, "design", "completed", data=dict(experiment_spec=spec))
    record(tmp_path, "equipment", "completed", data=measurement())
    record(tmp_path, "analysis", "completed", data=analysis())
    domain = "d" * 64
    p = "strut_diameter_mm"
    observation = dict(
        run_id="run-1",
        experiment_id="exp",
        specimen_id="S",
        ordinal=1,
        score=0.46,
        metric_name="energy_density_50pct_MJ_per_m3",
        unit="MJ/m³",
        value=1.65,
        variable=p,
        sha256="a" * 64,
        catalog_search_id=domain,
        fidelity="measured",
        request_sha256=spec["geometry_receipt"]["request_sha256"],
    )
    if bad == "raw":
        observation["sha256"] = "b" * 64
    if bad == "shape":
        observation["value"] = 1.7
    if bad == "fidelity":
        observation["fidelity"] = "synthetic"
    observation["digest"] = fingerprint(observation) if bad != "digest" else "c" * 64
    report = dict(
        run_id="other" if bad == "run" else "run-1",
        experiment_id="exp",
        ok=True,
        catalog_search=dict(
            search_id=domain,
            phase="initial_design",
            parameter=p,
            unit="mm",
            bounds=[1.6, 2.2],
            index=1,
        ),
        optimization_phase="scheduled_design",
        budget=4,
        catalog_observation=observation,
    )
    record(tmp_path, "bo", "completed", data=dict(bo_result=report))
    view = trace(tmp_path, "run-1")["cycles"][0]
    if bad:
        assert not view.get("search")
    else:
        assert view["search"]["parameter"] == p and view["search"]["score"] == 0.46
        assert view["search"]["value"] == 1.65 and view["evidence_at"]["bo"] == 3
        assert "sha256" not in json.dumps(view["search"])
        record(tmp_path, "analysis", "running")
        after = trace(tmp_path, "run-1")["cycles"][0]
        assert not after.get("search") and not after.get("curve")


@pytest.mark.parametrize("reached", [True, False])
def test_qualified_energy_keeps_original_range_distinct_from_full_raw_work(tmp_path, reached):
    data = analysis()
    data["analysis"]["utm_metrics"].update(
        peak_force_limit_reached=reached,
        energy_absorption_limit_reached=reached,
        energy_absorption_limit_mm=25,
        energy_absorption_limit_strain=0.5,
        energy_absorption_50pct_mJ=10.473502,
        energy_density_limit_reached=reached,
        energy_density_50pct_MJ_per_m3=0.000083788,
        specific_energy_absorption_J_per_g=0.00033451,
        energy_absorption_mJ=4841.425425,
    )
    record(tmp_path, "measure", "completed", data=measurement())
    record(tmp_path, "analysis", "completed", data=data)
    metrics = trace(tmp_path, "run-1")["cycles"][0]["metrics"]
    assert metrics["energy_absorption_mJ"] == 4841.425425
    assert metrics["energy_absorption_limit_reached"] is reached
    assert metrics["peak_force_limit_reached"] is reached
    assert metrics["full_curve_peak_force_N"] == 1225.6
    if reached:
        assert metrics["energy_absorption_limit_strain"] == 0.5
        assert metrics["energy_absorption_50pct_mJ"] == 10.473502
        assert metrics["specific_energy_absorption_J_per_g"] == 0.00033451
        assert metrics["energy_density_50pct_MJ_per_m3"] == 0.000083788
    else:
        for field in (
            "peak_force_N",
            "energy_absorption_50pct_mJ",
            "specific_energy_absorption_J_per_g",
            "energy_density_50pct_MJ_per_m3",
        ):
            assert field not in metrics


@pytest.mark.parametrize("bad", ["", "path", "digest", "identity", "candidate", "source", "duplicate"])
def test_candidate_archive_preview_belongs_to_design_result(tmp_path, bad):
    import hashlib

    spec = dict(specimen_id="S", geometry_type="gyroid", cell_size_mm=6.3, wall_thickness_mm=0.72,
                candidate_id="cand-1-01", candidate_fingerprint="abc123", candidate_receipt_sha256="3" * 64)
    candidate = dict(schema="design_candidate.v1", run_id="run-1", experiment_id="exp", status="ready",
                     loop_index=1, producer_agent="design_agent", specimen_id="S", candidate_id="cand-1-01",
                     candidate_fingerprint="abc123", experiment_spec=dict(spec))
    if bad == "candidate":
        candidate["candidate_id"] = "cand-1-02"
    if bad == "identity":
        candidate["run_id"] = "run-2"
    receipt = record(tmp_path, "design", "completed", mode="test",
                     data={"design_candidate": candidate, "experiment_spec": spec})
    root = tmp_path / "run-1"
    file = root / receipt["manifest"]
    m = json.loads(file.read_text())
    png = b"\x89PNG\r\n\x1a\n" + b"recorded"
    digest = hashlib.sha256(png).hexdigest()
    path = Path(receipt["manifest"]).parent / "files" / (digest + "_viewer_capture.png")
    if bad == "path":
        path = Path("runtime/loops/loop-000002") / path.name
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(png if bad != "digest" else b"changed")
    run = "other" if bad == "source" else "run-1"
    item = dict(key="result.viewer_capture_path", status="copied", path=str(path), sha256=digest,
                source_path=f"/snapshot/runs/{run}/design_candidates/cand-1-01/viewer_capture.png")
    m.update(experiment_id="exp", status="completed", artifacts=[item] * (2 if bad == "duplicate" else 1))
    file.write_text(json.dumps(m))
    view = trace(tmp_path, "run-1")["cycles"][0]
    if bad:
        assert "image_sha256" not in view
    else:
        assert view["parameters"] == {"cell_size_mm": 6.3, "wall_thickness_mm": 0.72}
        assert view["image_sha256"] == digest and view["design_attempt"] == 1
    assert "/snapshot" not in json.dumps(view)


@pytest.mark.parametrize("bad", ["", "wrong_id", "prior", "real", "ineligible", "different_csv", "phase", "unaccepted"])
def test_project_only_current_verified_virtual_search_observations(tmp_path, bad):
    identity = dict(run_id="run-1", specimen_id="S", loop_id=0)
    sim = dict(**identity, simulated=True, actuation_performed=False)
    readiness = dict(**sim, clearance_restored=True, next_test_completed=True, ready=True)
    raw = dict(**sim, path="run/output.csv", validated=True, sha256="a" * 64)
    equipment = dict(**sim, status="verified_complete", ok=True, synthetic=True, mode="simulator")
    handoff = dict(schema="utm_data_ready.v1", status="ready_for_analysis", result_file=raw["path"])
    data = dict(equipment_result=equipment, raw_data_export=raw, equipment_handoff=handoff,
                next_specimen_readiness=readiness, handoff_eligibility=dict(**sim, eligible=bad != "ineligible"))
    record(tmp_path, "equipment", "completed", mode="test", data=data)
    point = dict(schema="bo_observation.v1", run_id="run-1", experiment_id="E", candidate_id="S",
                 producer_agent="analysis_agent", consumer_agent="bo_agent", ok_for_bo=True, status="ready",
                 fidelity="synthetic", objective_score=0.47, metric_name="specific_energy_absorption_J_per_g",
                 unit="J/g", observation_id="run-1:E:loop-0:analysis", source=dict(sha256="a" * 64),
                 parameters={"cell_size_mm": 6.5, "wall_thickness_mm": 0.8})
    if bad == "wrong_id":
        point["candidate_id"] = "wrong"
    if bad == "prior":
        point["observation_id"] = "run-1:E:loop-1:analysis"
    if bad == "real":
        point["fidelity"] = "measured"
    if bad == "different_csv":
        point["source"]["sha256"] = "b" * 64
    record(tmp_path, "analysis", "completed", mode="test", data=dict(analysis(), bo_observation=point))
    result = dict(ok=True, run_id="run-1", experiment_id="E", strategy="bo",
                  optimization_phase="invented" if bad == "phase" else "acquisition",
                  observation_integrity=dict(accepted_observation_ids=[] if bad == "unaccepted" else [point["observation_id"]]))
    record(tmp_path, "bo", "completed", mode="test", data=dict(bo_result=result))
    view = trace(tmp_path, "run-1")["cycles"][0]
    if bad:
        assert not view.get("search")
    else:
        assert view["source"] == "virtual" and view["search"]["score"] == 0.47
        assert view["search"]["coordinates"]["cell_size_mm"] == 6.5
        assert view["evidence_at"]["bo"] == 2
        record(tmp_path, "equipment", "running", mode="test")
        assert not trace(tmp_path, "run-1")["cycles"][0].get("search")
    assert all(not k.startswith("_") for k in view)


def test_live_trace_only_resolves_evidence_in_the_requested_loop(tmp_path, monkeypatch):
    from app import virtual_lab_progress as progress

    for i in range(3):
        record(tmp_path, "specimen", "running", loop=i, sid=f"S{i}")
    full = trace(tmp_path, "run-1")["cycles"]
    seen = []
    original = progress._evidence

    def track(run, row, idx, *args, **kwargs):
        seen.append(idx)
        return original(run, row, idx, *args, **kwargs)

    monkeypatch.setattr(progress, "_evidence", track)
    assert trace(tmp_path, "run-1", 1)["cycles"] == [full[1]]
    assert seen == [1]


def test_progress_tracks_active_representation_fields_and_axis_labels(tmp_path):
    request = {
        "module_id": "airless_tire_designer",
        "geometry_id": "airless_straight",
        "provider_version": "1.0.0",
        "representation": "planar_extruded",
        "specimen_size_mm": [142, 142, 28],
        "parameters": {
            "outer_diameter_mm": 142,
            "width_mm": 28,
            "phase_deg": -8,
            "placement_mode": "counts",
            "spoke_count": 38,
            "circumferential_cell_size_mm": 7,
            "inner_ring": False,
            "inner_ring_thickness_mm": 5,
            "wall_radial_gradient": 0,
            "private_value": 42,
        },
    }
    for loop, parameters in enumerate(
        [
            request["parameters"],
            dict(request["parameters"], placement_mode="cell_size", inner_ring=True),
        ]
    ):
        spec = {"specimen_id": "S", "geometry_request": dict(request, parameters=parameters)}
        record(tmp_path, "design", "completed", data={"experiment_spec": spec}, loop=loop)
    first, second = trace(tmp_path, "run-1")["cycles"]
    domain = first["domain"]
    assert domain["geometry_label"] == "Straight spokes"
    assert domain["axes"]["z"] == "Axial width"
    assert domain["units"]["length"] == "mm"
    assert first["dimensions_mm"] == [142, 142, 28]
    assert first["parameters"] == {
        "outer_diameter_mm": 142,
        "width_mm": 28,
        "phase_deg": -8,
        "spoke_count": 38,
        "wall_radial_gradient": 0,
    }
    assert first["options"] == {"inner_ring": False, "placement_mode": "counts"}
    assert second["parameters"]["circumferential_cell_size_mm"] == 7
    assert second["parameters"]["inner_ring_thickness_mm"] == 5
    assert "spoke_count" not in second["parameters"] and "private_value" not in json.dumps(first)
    assert any(f["key"] == "phase_deg" and f["unit"] == "deg" for f in domain["variables"])
    assert any(m["metric_id"] == "initial_stiffness_n_per_mm" for m in domain["objectives"])


def test_representation_specific_parameters_and_vectors_are_projected_separately(tmp_path):
    for loop, (geometry, representation, parameters) in enumerate(
        [
            (
                "gyroid",
                "network_positive",
                {"cell_size_mm": 12, "iso_level": -0.5, "wall_thickness_mm": 1},
            ),
            (
                "spinodoid",
                "grf",
                {"wavelength_mm": 12, "cone_angles_deg": [0, 30, 90], "solid_fraction": 0.3},
            ),
        ]
    ):
        request = {
            "module_id": "metamaterial_unit_cell_designer",
            "provider_version": "1.0.0",
            "geometry_id": geometry,
            "representation": representation,
            "parameters": parameters,
        }
        spec = {"specimen_id": "S", "geometry_request": request}
        record(tmp_path, "design", "completed", data={"experiment_spec": spec}, loop=loop)
    network, grf = trace(tmp_path, "run-1")["cycles"]
    assert network["parameters"] == {"cell_size_mm": 12, "iso_level": -0.5}
    assert network["domain"]["axes"]["z"] == "Height"
    assert grf["options"] == {"cone_angles_deg": [0, 30, 90]}
    assert "cone_angles_deg" not in grf["parameters"]


@pytest.mark.parametrize("accepted", [True, False])
def test_scheduled_catalog_objective_has_no_invented_search_parameter(tmp_path, accepted):
    from orchestrator.approval_binding import fingerprint

    _, _, spec = _render(tmp_path)
    record(tmp_path, "design", "completed", data={"experiment_spec": spec})
    record(tmp_path, "equipment", "completed", data=measurement())
    record(tmp_path, "analysis", "completed", data=analysis())
    row = {
        "run_id": "run-1",
        "experiment_id": "exp",
        "specimen_id": "S",
        "ordinal": 1,
        "observation_id": "run-1:exp:loop-0:analysis",
        "metric_name": "peak_force_N",
        "unit": "N",
        "fidelity": "measured",
        "score": 25.4,
        "sha256": "a" * 64,
        "request_sha256": spec["geometry_receipt"]["request_sha256"],
    }
    row["digest"] = fingerprint(row)
    report = {
        "run_id": "run-1",
        "experiment_id": "exp",
        "ok": True,
        "strategy": "scheduled_design",
        "optimization_phase": "final_report",
        "catalog_observation": row,
        "observation_integrity": {
            "accepted_observation_ids": [row["observation_id"]] if accepted else []
        },
    }
    record(tmp_path, "bo", "completed", data={"bo_result": report})
    cycle = trace(tmp_path, "run-1")["cycles"][0]
    assert ("search" in cycle) is accepted
    if accepted:
        assert cycle["search"]["scheduled"] is True and "parameter" not in cycle["search"]
        assert cycle["search"]["metric"] == "peak_force_N" and cycle["search"]["score_unit"] == "N"


def test_campaign_fields_follow_registered_representation_without_exposing_other_values():
    from app.virtual_lab_evidence import _coordinates

    request = {
        "module_id": "airless_tire_designer",
        "geometry_id": "airless_straight",
        "provider_version": "1.0.0",
        "parameters": {
            "placement_mode": "cell_size",
            "circumferential_cell_size_mm": 7.5,
            "phase_deg": -10,
            "wall_radial_gradient": 0,
            "spoke_count": 40,
            "other": 123,
        },
    }
    assert _coordinates({"geometry_request": request}) == {
        "circumferential_cell_size_mm": 7.5,
        "phase_deg": -10,
        "wall_radial_gradient": 0,
    }
    request["provider_version"] = "obsolete"
    assert _coordinates({"geometry_request": request}) == {}
    assert _coordinates({"cell_size_mm": 7, "wall_thickness_mm": None}) == {}


def test_geometry_with_no_domain_manifest_retains_registered_values(tmp_path, monkeypatch):
    from app import virtual_lab_evidence as archive

    _, _, spec = _render(tmp_path)
    monkeypatch.setattr(archive._registry(), "for_spec", lambda spec: {})
    record(tmp_path, "design", "completed", data={"experiment_spec": spec})
    cycle = trace(tmp_path, "run-1")["cycles"][0]
    assert cycle["parameters"] == {"cell_size_mm": 10, "strut_diameter_mm": 1.65}
    assert "id" not in cycle["domain"]
