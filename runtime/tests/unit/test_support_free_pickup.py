"""Contract for retained FDM prints. All printer transports in this suite are fixtures."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from agents.specimen.agent import SpecimenMakingAgent as Specimen
from app import workcell_review as wc
from device_bridges.printer_fleet.bridge import printer_run_inputs, printer_run_scope
from tests.integration.test_supplied_workcell import admitted
from tests.unit import test_bambu_existing_specimen as bench

pytest_plugins = (bench.__name__,)

KEY = "support_free_pickup"


def setup(fleet):
    state = admitted(fleet)
    s = state.current_experiment_spec
    s.pop("existing_specimen")
    s.pop("stl_path", None)
    s["experiment_devices"]["utm"] = "press"
    from experiments import removal

    removal.issue(state, s["removal"])
    s.update(
        geometry_type="gyroid",
        geometry_request={
            "geometry_id": "gyroid",
            "representation": "sheet",
            "specimen_size_mm": [50.0] * 3,
            "parameters": {
                "cell_size_mm": 10.0,
                "wall_thickness_mm": 0.8,
                "bottom_cap_enabled": False,
                "top_cap_enabled": False,
            },
        },
        material="PLA",
        nozzle_diameter_mm=0.4,
        layer_height_mm=0.2,
        geometry_receipt={"checks": {"stl_sha256": "b" * 64}},
        geometry_result={"stl_path": "/virtual/live.stl"},
        print={"start_immediately": True, "physical_intent": True, "confirm_physical_print": True},
    )
    view = {
        "utm": "press",
        "devices": s["experiment_devices"],
        "task": s["mtc_task"],
        "removal": s["removal"],
        "cas_scale": s["cas_scale"],
        "routes": [s["fabrication_route"]],
        "size": [50, 50, 50],
        "stages": [
            "design",
            "specimen",
            "vision",
            "manipulation",
            "equipment",
            "analysis",
            "knowledge",
            "bo",
            "guardian",
        ],
        "device_revision": "device-v1",
        "pending_id": "pending",
        "revision": "f" * 64,
        "issues": [],
        "preparation_required": False,
    }
    cell = {
        "mtc_task": s["mtc_task"],
        "cas_scale": s["cas_scale"],
        "experiment_devices": s["experiment_devices"],
        "size": view["size"],
        "device_revision": "device-v1",
        "schedule": wc.schedule(view, 1, 1, True),
        "qm100t_trial": {k: v for k, v in s["qm100t_trial"].items() if k != "test_no"},
    }
    return state, deepcopy(view), deepcopy(cell)


def test_print_keeps_legacy_hold_without_review(fleet):
    state, _, cell = setup(fleet)
    with pytest.raises(ValueError, match="pickup review"):
        Specimen.reviewed_inputs(state, {}, workcell=cell)
    with pytest.raises(ValueError, match="pickup review"):
        Specimen.reviewed_inputs(state, state.current_experiment_spec)


def authorize(state, view, cell):
    from experiments import support_free as sf

    sf.offer(view, "bench")
    cell[KEY] = sf.review(view, cell)
    boundary = {"key": "run:planning-design:case", "workcell_review_required": True}
    state.run_metadata["orchestrator_planning_boundary"] = boundary
    wc.bind_run(SimpleNamespace(_state=state), boundary, deepcopy(cell))
    return sf


def test_review_is_scoped_and_allows_only_a_real_print(fleet):
    state, v, cell = setup(fleet)
    sf = authorize(state, v, cell)
    assert Specimen.reviewed_inputs(state, {}, workcell=cell)["printer_profile_id"] == "bench"
    s = state.current_experiment_spec
    assert Specimen.reviewed_inputs(state, s) == s
    assert "support_removal_verified" not in s
    with printer_run_scope(state, printer_run_inputs(state)):
        assert sf.matches(s)
        assert not sf.matches(dict(s, specimen_id="other"))
        assert not sf.matches(dict(s, geometry_receipt={}))
    assert not sf.matches(s)


@pytest.mark.parametrize(
    "mutation",
    [
        "manual",
        "wrong_job",
        "old_review",
        "other_target",
        "wrong_scale",
        "no_utm",
        "wrong_task",
        "ejection",
        "unconfirmed",
        "extra_profile",
        "other_loop",
        "empty",
        "auto_orient",
    ],
)
def test_print_scope_rejects_stale_and_mixed_routes(fleet, mutation):
    state, v, cell = setup(fleet)
    authorize(state, v, cell)
    s = state.current_experiment_spec
    if mutation == "manual":
        s["existing_specimen"] = True
    if mutation == "wrong_job":
        s["specimen_id"] = "other"
    if mutation == "old_review":
        state.run_metadata["orchestrator_planning_boundary"]["key"] = "other"
    if mutation == "other_target":
        s["fabrication_route"]["printer"] = "other"
    if mutation == "wrong_scale":
        s["cas_scale"]["profile_id"] = "other"
    if mutation == "no_utm":
        del s["qm100t_trial"]
    if mutation == "wrong_task":
        s["mtc_task"]["revision"] += 1
    if mutation == "ejection":
        s["ejection"] = {"enabled": True}
    if mutation == "unconfirmed":
        s["print"]["start_immediately"] = False
    if mutation == "extra_profile":
        s["print"]["load_settings"] = "unreviewed"
    if mutation == "other_loop":
        state.loop_count += 1
    if mutation == "empty":
        s["print"]["use_ejection_only_project_file"] = True
    if mutation == "auto_orient":
        s["print"]["auto_orient"] = True
    with pytest.raises(ValueError):
        Specimen.reviewed_inputs(state, s)


@pytest.mark.parametrize(
    "change",
    ["existing", "without_scale", "missing_removal", "wrong_printer", "parallel", "unbound", "no_graph"],
)
def test_review_requires_single_pinned_pickup_route(fleet, change):
    from experiments import support_free as sf

    _state, view, cell = setup(fleet)
    sf.offer(view, "bench")
    if change == "existing":
        view["existing_specimen"] = True
    if change == "without_scale":
        cell.pop("cas_scale")
    if change == "missing_removal":
        cell["schedule"]["removal"] = None
    if change == "wrong_printer":
        cell["schedule"]["routes"][0]["printer"] = "unreviewed"
    if change == "parallel":
        cell["schedule"]["width"] = 2
    if change == "unbound":
        view.pop(KEY)
    if change == "no_graph":
        view["stages"].remove("vision")
    with pytest.raises(ValueError):
        sf.review(view, cell)


def plate(tmp_path, layers=3, *, support=False, empty=False, wrong_height=False, brim=False):
    import json
    import zipfile

    path = tmp_path / "model.gcode.3mf"
    cfg = {
        "enable_support": "1" if support else "0",
        "brim_type": "no_brim" if not brim else "outer_only",
        "raft_layers": "0",
    }
    body = [
        "; BambuStudio 02.07.01",
        f"; total layer number: {layers}",
        "; enable_support = " + cfg["enable_support"],
        "G90",
        "M83",
    ]
    for i in range(1, layers + 1):
        body.extend(
            [
                "; CHANGE_LAYER",
                "; Z_HEIGHT: " + str(i * 0.2 + (0.2 if wrong_height else 0)),
                "; FEATURE: " + ("Support" if support else "Outer wall"),
                "G1 X10 Y20",
            ]
        )
        if not empty or i != 2:
            body.append("G1 X12 Y25 E0.012")
    body.extend(["; FEATURE: Custom", "M140 S0"])
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Metadata/plate_1.gcode", "\n".join(body))
        z.writestr("Metadata/project_settings.config", json.dumps(cfg))
        z.writestr("Metadata/plate_1.json", json.dumps({"bbox_objects": [{"name": "model"}]}))
    return path


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "support",
        "empty",
        "brim",
        "wrong_height",
        "wrong_stl",
        "mesh_failed",
        "wall_failed",
        "unassessed",
        "simulated",
        "wrong_process",
    ],
)
def test_sliced_trial_is_not_a_support_removal_certificate(fleet, tmp_path, fault):
    from utils.printing_requirements import finalize_print_check, initial_requirements

    stl = tmp_path / "model.stl"
    stl.write_bytes(b"offline geometry")
    state, view, cell = setup(fleet)
    spec = state.current_experiment_spec
    sf = authorize(state, view, cell)
    req = initial_requirements(stl)
    spec["geometry_receipt"]["checks"]["stl_sha256"] = req["geometry_sha256"]
    spec["specimen_size_mm"][2] = 0.6
    spec["geometry_request"]["specimen_size_mm"][2] = 0.6
    # The nominal 3-layer plate is used directly to test the local checker only.
    req.update(
        support_required=True,
        support_reason=["downward_faces_exceed_process_angle"],
        stage="preflight",
        checks={"mesh": {"ok": True, "watertight": True}, "wall": {"status": "pass"}},
        process={"nozzle_diameter_mm": 0.4, "layer_height_mm": 0.2, "material": "PLA"},
    )
    artifact = plate(
        tmp_path, **({fault: True} if fault in ("support", "empty", "brim", "wrong_height") else {})
    )
    if fault == "wrong_stl":
        spec["geometry_receipt"]["checks"]["stl_sha256"] = "0" * 64
    if fault == "mesh_failed":
        req["checks"]["mesh"]["ok"] = False
    if fault == "wall_failed":
        req["checks"]["wall"]["status"] = "fail"
    if fault == "unassessed":
        req["support_required"] = None
    if fault == "wrong_process":
        req["process"]["nozzle_diameter_mm"] = 0.6
    check = finalize_print_check(req, stl, artifact, {}, simulated=fault == "simulated")
    assert check["printable"] is not True
    if fault:
        with pytest.raises(ValueError):
            sf.toolpath(check, artifact, spec)
    else:
        report = sf.toolpath(check, artifact, spec)
        assert report["layers"] == 3 and report["support"] is False and report["overhang_risk"]
        assert check["printable"] is not True and not check["process"].get("support_removal_verified")
        assert check["support_required"] is True
        assert not sf.matches(spec)


def test_agent_approval_is_not_available_from_the_request_alone(fleet):
    state, view, cell = setup(fleet)
    sf = authorize(state, view, cell)
    s = state.current_experiment_spec
    with printer_run_scope(state, printer_run_inputs(state)):
        assert sf.matches(deepcopy(s))
        for k in ("printer_profile_id", "mtc_task", "experiment_devices", "geometry_request", "print"):
            assert not sf.matches({**s, k: None})
        assert not sf.matches({**s, "support_free_pickup": True})
    state.run_metadata["orchestrator_planning_boundary"][KEY]["body"]["size"] = [10] * 3
    with pytest.raises(ValueError), printer_run_scope(state, printer_run_inputs(state)):
        pass


def test_explicit_workcell_print_starts_only_after_review(fleet):
    state, v, cell = setup(fleet)
    authorize(state, v, cell)
    result = Specimen.reviewed_inputs(state, {"print": {"bed_leveling": True}}, workcell=cell)
    assert result["print"] == {"bed_leveling": True, "start_immediately": True}
    assert result["ejection"] == {"enabled": False, "allow_ejection": False}
    for conflict in (
        {"start_immediately_live": False},
        {"print": {"start_immediately": False}},
        {"print": {"stop_after_start": True}},
        {"print": {"confirm_physical_print": False}},
        {"test_mode_autofill": True},
        {"ejection": {"enabled": True}},
    ):
        with pytest.raises(ValueError):
            Specimen.reviewed_inputs(state, conflict, workcell=cell)


def test_retained_print_must_use_the_approved_payload(fleet):
    state, v, cell = setup(fleet)
    authorize(state, v, cell)
    s = state.current_experiment_spec
    s["printing_requirements"] = {"geometry_sha256": "b" * 64}
    packet = {
        "runtime_mode": "live",
        "printer_profile_id": "bench",
        "run_id": "run",
        "specimen_id": "sample",
        "cycle": 0,
        "experiment_spec": s,
        "stl_path": s["geometry_result"]["stl_path"],
        "print": s["print"],
        "printing_requirements": s["printing_requirements"],
    }
    with printer_run_scope(state, printer_run_inputs(state)):
        for fault in (
            {"experiment_spec": dict(s, material="PETG")},
            {"print": dict(s["print"], stop_after_start=True)},
            {"specimen_id": "new"},
            {"existing_specimen": True},
            {"artifact_url": "http://invalid.example"},
            {"stl_path": "/other.stl"},
            {"ejection": {"enabled": True}},
            {"cycle": 2},
            {"allow_test_printer_live": True},
        ):
            with pytest.raises(ValueError, match="support-free"):
                fleet.prepare({**packet, **fault})
    assert not fleet.mqtt_client.command


def test_native_macro_comment_is_not_a_second_end_block(fleet, tmp_path):
    import zipfile

    from device_bridges.printer_fleet.bridge import AutoEjectionConfig
    from tests.unit.test_x2d_first_layer_lower_bed import FULL, PLATE, archive
    from utils.printing_requirements import file_digest

    state, v, cell = setup(fleet)
    sf = authorize(state, v, cell)
    s = state.current_experiment_spec
    source = archive(tmp_path, "; machine_end_gcode = ;======== X2D end gcode ==========\\nM400\n" + FULL)
    patch = fleet.patch_bambu_autoejection_artifact(
        source_path=source,
        specimen_id="sample",
        run_id="run",
        finish_config=AutoEjectionConfig.from_dict({"post_print_action": "lower_bed", "ejection_bed_c": 40}),
    )
    assert patch["ok"]
    trial = {"artifact_sha256": file_digest(source), "support": False, "geometry_sha256": "b" * 64}
    result = {"sliced_artifact_path": str(source), "support_free_trial": trial}
    with printer_run_scope(state, printer_run_inputs(state)):
        path = patch["patched_artifact_path"]
        proof = sf.verify_finish(result, patch, s, path)
        assert proof["final_sha256"] == file_digest(path)
        changed = tmp_path / "edited.3mf"
        with zipfile.ZipFile(path) as z, zipfile.ZipFile(changed, "w") as out:
            out.writestr(PLATE, z.read(PLATE).replace(b"X110", b"X121"))
        with pytest.raises(ValueError):
            sf.verify_finish(result, dict(patch, patched_sha256=file_digest(changed)), s, changed)


def trial_slice(fleet, tmp_path, *, max_minutes=30.0, seconds=1500):
    """Exercise the real fleet, patcher and wait with a synthetic local slicer and fixture transport."""
    import json
    import zipfile
    from pathlib import Path

    from tests.unit.test_x2d_first_layer_lower_bed import archive
    from tests.unit.test_x2d_pre_eject_cleanup import END
    from utils.printer_wait_timing import sliced_duration_seconds
    from utils.printing_requirements import finalize_print_check, initial_requirements

    stl = tmp_path / "source.stl"
    stl.write_bytes(b"offline specimen")
    req = initial_requirements(stl)
    req.update(
        support_required=True,
        support_reason=["downward_faces_exceed_process_angle"],
        stage="preflight",
        checks={"mesh": {"ok": True, "watertight": True}, "wall": {"status": "pass"}},
        process={"nozzle_diameter_mm": 0.4, "layer_height_mm": 0.2, "material": "PLA"},
    )
    state, v, cell = setup(fleet)
    sf = authorize(state, v, cell)
    s = state.current_experiment_spec
    s.update(
        stl_path=str(stl),
        geometry_result={"stl_path": str(stl), "ok": True},
        geometry_receipt={"checks": {"stl_sha256": req["geometry_sha256"]}},
        printing_requirements=req,
        constraints={"max_print_time_min": max_minutes} if max_minutes is not None else {},
        ejection={"enabled": False, "allow_ejection": False},
    )
    s["print"].update(bed_leveling=True, flow_cali=True, storage="ftps")
    s["print"].update(prefer_http_artifact=True)
    text = "; BambuStudio 02.07.01\n; total layer number: 250\nG90\nM83\n"
    for i in range(1, 251):
        text += f"; CHANGE_LAYER\n; Z_HEIGHT: {i / 5}\n; FEATURE: Outer wall\nG1 X110 Y110 Z{i / 5} E1 F1200\nG1 X120 Y130 E1 F1200\n"
    text += END.replace("Z40 F900", "Z60 F900")
    xml = f'<config><plate><metadata key="index" value="1"/><metadata key="prediction" value="{seconds}"/><metadata key="support_used" value="false"/></plate></config>'
    profile = {
        "printer_model": "Bambu Lab X2D",
        "enable_support": "0",
        "brim_type": "no_brim",
        "raft_layers": "0",
        "filament_type": ["PLA"],
    }
    path = archive(tmp_path, text, profile=profile, xml=xml.encode())
    with zipfile.ZipFile(path, "a") as z:
        z.writestr("Metadata/plate_1.json", json.dumps({"bbox_objects": [{"name": "sample"}]}))
    assert sliced_duration_seconds(path) == seconds

    def sliced(**kwargs):
        assert Path(kwargs["source_path"]) == stl and sf.matches(kwargs["experiment_spec"])
        final = finalize_print_check(req, stl, path, profile)
        return {
            "ok": True,
            "status": "sliced_not_published",
            "sliced_artifact_path": str(path),
            "printing_requirements": final,
            "estimated_print_time_sec": seconds,
            "sha256": final["slice_evidence"]["artifact_sha256"],
            "support_free_trial": sf.toolpath(final, path, s),
        }

    fleet.slicer_runner = lambda: SimpleNamespace(slice=sliced)
    packet = {
        "runtime_mode": "live",
        "printer_profile_id": "bench",
        "run_id": "run",
        "specimen_id": "sample",
        "cycle": 0,
        "experiment_spec": s,
        "stl_path": str(stl),
        "material": "PLA",
        "print": s["print"],
        "ejection": s["ejection"],
        "printing_requirements": s["printing_requirements"],
    }
    return state, packet


def send_local(fleet, state, packet):
    from device_bridges.printer_fleet import dispatch
    from utils.printing_requirements import bind_requirements

    with printer_run_scope(state, printer_run_inputs(state)):
        dispatch.admission(fleet, packet)
        return dispatch.dispatch(fleet, bind_requirements(packet))


def test_reviewed_duration_cannot_be_replaced_with_a_shorter_design_guess(fleet, tmp_path):
    state, packet = trial_slice(fleet, tmp_path, seconds=1801)
    state.current_experiment_spec["expected_print_time_min"] = 15.0
    result = send_local(fleet, state, packet)
    assert not result["ok"] and result["failure_code"] == "PRINT_TIME_BUDGET_EXCEEDED", str(result)[:300]
    assert not fleet.mqtt_client.command and not result.get("published")


@pytest.mark.parametrize("minutes, seconds", [(30.0, 1500), (None, 14492), (None, 25200), (None, None)])
async def test_real_job_report_is_bound_before_automatic_pickup(fleet, tmp_path, monkeypatch, minutes, seconds):
    from unittest.mock import AsyncMock

    from agents.vision import pickup
    from orchestrator.state import Stage
    from tests.integration.test_supplied_workcell import FixtureCell

    state, packet = trial_slice(fleet, tmp_path, max_minutes=minutes, seconds=seconds)
    response = send_local(fleet, state, packet)
    assert response["ok"], (
        response.get("failure_code"),
        response.get("message"),
        str(response.get("preprint_gate"))[:500],
    )
    assert fleet.mqtt_client.command and response["print_result"]["published"]
    spec = state.current_experiment_spec
    result = response["print_result"]
    assert (
        not result["print_body_skipped"]
        and result["post_print_action"] == "lower_bed"
        and result["park_z_mm"] == 256
    )
    assert result["support_free_trial"]["layers"] == 250
    assert result["support_free_trial"]["estimated_print_time_sec"] == seconds
    assert response["slicer_result"]["printing_requirements"]["printable"] is False
    cell = FixtureCell(state, fleet)
    payload = dict(
        response, printer_path="live", specimen_id="sample", printer_prepare_status=response["status"]
    )
    state.run_metadata["specimen_result"] = payload
    complete = await cell._await_specimen_printer_completion_before_vision(spec, payload)
    assert complete["task_id"] == "park-1"
    sp = state.run_metadata["specimen_result"] = cell._apply_printer_completion_wait_to_specimen(
        payload, complete
    )
    state.stage = Stage.VISION
    ctx = SimpleNamespace(tools=SimpleNamespace(has_saved_transfer=lambda: True))
    review = AsyncMock(return_value={"status": "accepted"})
    monkeypatch.setattr(pickup, "select_vision_tool", review)
    ready = await pickup.delegate(state, ctx, 180_000)
    assert (
        ready.success and ready.next_hint == "manipulation" and not ready.data.get("pending_operator_input")
    ), ready.summary
    assert pickup._scope(state)["expected_location"] == "printer_bed"
    review.assert_awaited_once()
    for mutate in (
        lambda x: x["print_result"].pop("support_free_trial"),
        lambda x: x["print_result"].update(print_body_skipped=True),
        lambda x: x["print_result"]["support_free_trial"].update(geometry_sha256="0" * 64),
        lambda x: x["print_result"]["support_free_trial"].update(final_sha256="0" * 64),
        lambda x: x["print_result"]["support_free_trial"].update(support=True),
        lambda x: x["printer_completion_wait"]["last_status"].update(state="IDLE"),
        lambda x: x["printer_completion_wait"]["last_status"].update(task_id="other"),
        lambda x: x["printer_completion_wait"].update(printer_profile_id="wrong"),
        lambda x: x["ejection_result"].update(actuation_performed=True),
        lambda x: x["print_result"].update(park_z_mm=128),
    ):
        record = state.run_metadata["specimen_result"] = deepcopy(sp)
        mutate(record)
        assert pickup._scope(state) is None


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "failed",
        "no_result",
        "missing_plate",
        "second_plate",
        "other_gcode",
        "damaged",
        "other_source",
        "different_directory",
    ],
)
def test_finished_native_project_survives_a_late_cli_error(tmp_path, fault):
    import json
    import zipfile

    from device_bridges.printer_fleet.print_checks import completed_export
    from tests.unit.test_x2d_first_layer_lower_bed import FULL, archive

    source = tmp_path / "gyroid.stl"
    source.write_bytes(b"offline")
    out = tmp_path / "slice-new"
    out.mkdir()
    path = archive(out, FULL)
    (out / "plate_1.gcode").write_text(FULL if fault != "other_gcode" else "G0")
    if fault == "damaged":
        path.write_bytes(b"corrupt")
    if fault == "second_plate":
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("Metadata/plate_2.gcode", FULL)
    if fault != "missing_plate":
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("Metadata/plate_1.json", json.dumps({"bbox_objects": [{"name": "gyroid.stl"}]}))
    report = {
        "return_code": int(fault == "failed"),
        "plate_index": 0,
        "sliced_plates": [
            {
                "objects": [{"name": "other.stl" if fault == "other_source" else source.name}],
                "total_predication": 50.0,
            }
        ],
    }
    if fault != "no_result":
        (out / "result.json").write_text(json.dumps(report))
    data = completed_export(path, source, out if fault != "different_directory" else tmp_path)
    if fault:
        assert not data
    else:
        assert data["ok"] and data["artifact_path"] == str(path) and data["native_archive_preserved"]


@pytest.mark.parametrize(
    "family,key,mm,resolution,hint",
    [
        ("simple_cubic", "strut_diameter_mm", 1.6, 96, "minimum resolution 126"),
        ("schwarz_p", "wall_thickness_mm", 1.2, 144, "required resolution 168 exceeds 160"),
    ],
)
def test_planning_returns_actionable_sampling_limit(family, key, mm, resolution, hint):
    from workspaces.design.agent_inputs import resolve_agent_inputs

    source = {
        "geometry_type": family,
        "geometry_parameters": {"cell_size_mm": 10, key: mm},
        "specimen_size_mm": [50] * 3,
        "resolution": resolution,
    }
    original = deepcopy(source)
    with pytest.raises(ValueError, match=hint):
        resolve_agent_inputs(source)
    assert original == source


def test_scope_preserves_fixture_and_time_limits(fleet):
    state, v, cell = setup(fleet)
    authorize(state, v, cell)
    values = {
        "start_immediately_live": False,
        "print": {"start_immediately": True},
        "max_print_time_min": 300.0,
    }
    spec = Specimen.reviewed_inputs(state, values, workcell=cell)
    assert spec["utm_fixture_limit_mm"] == [50, 50, 50]
    assert spec["max_print_time_min"] == 300.0
    for change in (
        {"utm_fixture_limit_mm": [40, 40, 60]},
        {"max_specimen_size_mm": [50, 20, 20]},
        {"execution_policy": {"printer": "preflight_only"}},
        {"manufacturing_constraints": {"utm_fixture_limit_mm": [20] * 3}},
        {"manufacturing_constraints": {"max_print_time_min": 600.0}},
    ):
        with pytest.raises(ValueError):
            Specimen.reviewed_inputs(state, {**values, **change}, workcell=cell)
    assert values.get("utm_fixture_limit_mm") is None


def test_recovery_renews_only_the_bound_scale_session(fleet):
    from experiments import support_free as sf

    state, v, cell = setup(fleet)
    authorize(state, v, cell)
    scale = dict(cell["cas_scale"], session_id="another")
    restored = sf.reconnected(cell, scale)
    assert sf.admitted(restored, "bench") and restored["cas_scale"] == scale
    assert sf.admitted(cell, "bench") and cell["cas_scale"] != scale
    for changed in ({"revision": 4}, {"profile_id": "other"}, {"session_id": ""}):
        with pytest.raises(ValueError):
            sf.reconnected(cell, {**scale, **changed})
    stale = deepcopy(cell)
    stale["schedule"]["routes"][0]["camera"] = "wrong"
    with pytest.raises(ValueError):
        sf.reconnected(stale, scale)


def workcell_controller(fleet, monkeypatch, *, route=None):

    from app import device_selection, main
    from tests.integration.test_supplied_workcell import FixtureCell

    state, v, cell = setup(fleet)
    if route:
        v["routes"].insert(0, route)
    approval = {
        "pending_id": "case",
        "purpose": "run_review",
        "request": {
            "review": {"identity": "design-a", "settings": {"max_print_time_min": 120}},
            "agreed_inputs": {"specimen_size_mm": v["size"], "max_print_time_min": 300},
        },
    }
    owner = FixtureCell(state, fleet)
    owner._bound_printer = lambda assignment: fleet
    owner._planning_session_id = "fixture"
    owner._planning_pending_request = lambda: deepcopy(approval)
    owner._paths = SimpleNamespace(memory_root=fleet.memory_root)
    owner._setup_store = lambda: SimpleNamespace(
        snapshot=lambda: deepcopy(state.run_metadata["experimental_setup_snapshot"])
    )
    owner._planning_handoff_task = None
    owner.planning_snapshot = lambda: {"run_id": state.run_id}
    monkeypatch.setattr(wc, "selection", lambda root: v["devices"])
    monkeypatch.setattr(wc, "requirements", lambda obj: (True, True))
    monkeypatch.setattr(wc.workcell_camera, "choice", lambda obj: None)
    # Starlette stores State attributes outside its instance dictionary.
    # Patching the registered service directly keeps it intact after teardown.
    monkeypatch.setattr(
        main.app.state.experiment_devices, "snapshot", lambda: {"revision": v["device_revision"]}
    )
    monkeypatch.setattr(device_selection, "ensure_idle", lambda obj: None)

    async def inspect(obj, view, *args):
        for key in ("task", "routes", "stages", "cas_scale", "removal", "utm", "preparation_required"):
            view[key] = deepcopy(v[key])
        view["flow_digest"] = cell["qm100t_trial"]["flow_digest"]

    monkeypatch.setattr(wc, "_inspect", inspect)
    return owner, approval


def test_workcell_fixture_preserves_registered_devices(fleet, monkeypatch):
    from app import main

    devices = main.app.state.experiment_devices
    original = devices.snapshot
    with monkeypatch.context() as scoped:
        workcell_controller(fleet, scoped)
        assert main.app.state.experiment_devices.snapshot() == {"revision": "device-v1"}
    assert main.app.state.experiment_devices is devices
    assert devices.snapshot == original


async def test_confirm_print_review_and_keep_it_owned_by_the_run(fleet, monkeypatch):
    import asyncio
    owner, approval = workcell_controller(fleet, monkeypatch)
    state = owner._state
    shown = await wc.preview(owner, "case")
    assert shown[KEY]["max_print_time_min"] == 300
    confirm = wc.Confirmation(
        pending_id="case",
        revision=shown["revision"],
        confirmed=True,
        parameters=wc.Parameters(speed_mm_min=50.0, load_range_kgf=2000, end_displacement_mm=35.0),
        transfer_fit_confirmed=True,
        removal_confirmed=True,
        empty_pan_confirmed=True,
    )
    with pytest.raises(ValueError, match="support-free"):
        await wc.confirm(owner, confirm)
    confirm.support_free_pickup_confirmed = True
    assert (await wc.confirm(owner, confirm))["reviewed"]
    inputs = await wc.for_execution(owner, approval, approval["request"]["agreed_inputs"])
    with pytest.raises(ValueError):
        Specimen.reviewed_inputs(state, {"max_print_time_min": 450.0}, workcell=inputs)
    constraints = Specimen.reviewed_inputs(state, {"max_print_time_min": 300.0}, workcell=inputs)
    boundary = state.run_metadata["orchestrator_planning_boundary"] = {
        "key": "run:planning-design:case",
        "status": "consumed",
        "constraints": constraints,
    }
    wc.bind_run(owner, boundary, inputs)
    stop = asyncio.Event()
    calls = []

    async def live(boundary, count, decision):
        calls.append(count)
        await stop.wait()
        return {"ok": True}

    owner._run_admitted_series = live
    owner._set_planning_handoff_task = lambda task: setattr(owner, "_planning_handoff_task", task)
    launched = await asyncio.wait_for(owner._continue_admitted_series(boundary, 1, None, True, inputs), 2)
    assert launched["status"] == "started" and launched["run_id"] == "run"
    task = owner._planning_handoff_task
    assert not task.done()
    stop.set()
    assert await task == {"ok": True} and calls == [1]


def test_flat_lhs_requires_publication_before_preparation_and_exact_adoption_before_dispatch(fleet):
    from workspaces.design.campaign import CANDIDATE, TOKEN, receipt_digest

    state, v, cell = setup(fleet)
    sf = authorize(state, v, cell)
    s = state.current_experiment_spec
    req = s.pop("geometry_request")
    s.pop("geometry_result")
    receipt = s.pop("geometry_receipt")
    s.update(gyroid_parameterization="wall_cell_v1", cell_size_mm=10., wall_thickness_mm=.8, candidate_id="lhs-1")
    receipt.update(request=req, final_geometry_valid=True, identity=dict(
        run_id=state.run_id, experiment_id=state.experiment_id,
        candidate_id=s["candidate_id"], specimen_id=s["specimen_id"]))
    with pytest.raises(ValueError):
        Specimen.reviewed_inputs(state, s)
    s[CANDIDATE] = receipt_digest(receipt)
    s[TOKEN] = "0" * 64
    with pytest.raises(ValueError):
        Specimen.reviewed_inputs(state, s)
    s[TOKEN] = s[CANDIDATE]
    assert Specimen.reviewed_inputs(state, s) == s
    with pytest.raises(ValueError):
        with printer_run_scope(state, printer_run_inputs(state)):
            pytest.fail("No receipt or adopted STL")
    geometry = dict(stl_path="/virtual/adopted.stl", geometry_receipt=receipt)
    sf.adopt_campaign(state, s, geometry)
    with printer_run_scope(state, printer_run_inputs(state)):
        assert sf.matches(s)
    assert "geometry_request" not in s
    for key, invalid in [(TOKEN, "c" * 64), (CANDIDATE, "d" * 64), ("candidate_id", "lhs-2"),
                         ("cell_size_mm", 9.), ("wall_thickness_mm", .9), ("geometry_receipt", {})]:
        before = s[key]
        s[key] = invalid
        with pytest.raises(ValueError):
            with printer_run_scope(state, printer_run_inputs(state)):
                pytest.fail("Stale campaign")
        s[key] = before


async def test_restarted_queue_rebinds_only_scale_session_and_removal_permit(fleet, tmp_path):
    from agents.vision import pickup
    from experiments import support_free as sf
    from experiments.specimen_queue import Queue
    from tests.integration.test_supplied_workcell import FixtureCell

    state, packet = trial_slice(fleet, tmp_path)
    spec = state.current_experiment_spec
    response = send_local(fleet, state, packet)
    rig = FixtureCell(state, fleet)
    data = dict(response, printer_path="live", specimen_id="sample", printer_prepare_status=response["status"])
    state.run_metadata["specimen_result"] = data
    complete = await rig._await_specimen_printer_completion_before_vision(spec, data)
    ready = rig._apply_printer_completion_wait_to_specimen(data, complete)
    state.run_metadata["specimen_result"] = ready
    assert pickup._scope(state)
    boundary = state.run_metadata["orchestrator_planning_boundary"]
    previous = boundary[sf.KEY]["body"]
    new_scale = dict(previous["cas_scale"], session_id="restored")
    updated = sf.reconnected(previous, new_scale)
    plan = updated["schedule"]
    rig._paths = SimpleNamespace(memory_root=tmp_path / "journal")
    queue = Queue(rig._paths.memory_root, state, plan)
    queue.reserve(spec, spec["fabrication_route"], {})
    queue.move(1, "printing", packet=data)
    queue.move(1, "ready", completion=complete)
    boundary["workcell_review_id"] = "reopened"
    sf.bind(state, boundary, updated)
    rig._run_workcell = (boundary["key"], updated)
    rig._recovered_workcell = wc._scope(rig)
    assert pickup._scope(state) is None
    wc.refresh_removal(rig)
    assert state.current_experiment_spec["cas_scale"] == new_scale
    assert queue.rows()[0]["spec"]["cas_scale"] == previous["cas_scale"]
    assert pickup._scope(state)["print_job_id"] == "park-1"
    state.current_experiment_spec["material"] = "other"
    assert pickup._scope(state) is None
    with pytest.raises(ValueError):
        wc.refresh_removal(rig)
    state.current_experiment_spec["material"] = "PLA"
    ready["device_assignment"]["action"]["digest"] = "f" * 64
    assert pickup._scope(state) is None
