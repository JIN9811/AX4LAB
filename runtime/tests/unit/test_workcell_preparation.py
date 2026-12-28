"""Speculative numerical work is useful without issuing a device or model request."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS
import json

import pytest

from agents.base_agent import AgentContext
from agents.manipulation.agent import ManipulationAgent
from agents.specimen.agent import SpecimenMakingAgent
from app.specimen_pipeline import pin
from app.workcell_preparation import prepare
from device_bridges.printer_fleet import predictive_slice
from device_bridges.printer_fleet.instances import LAN
from mcp_tools.tool_registry import ToolRegistry
from orchestrator.state import OrchestratorState, Mode, Stage
from utils.printing_requirements import file_digest
from utils.workcell_prediction import consume, geometry_step


def workcell(tmp_path, mode):
    route = dict(printer="p1", station="printer_left", camera="left",
                 task=dict(task_id="printer-scale-utm-left", revision=1, target="physical", mode="planning"))
    spec = dict(specimen_id="next", candidate_id="design", geometry_type="lattice_bcc", specimen_size_mm=[20]*3,
                cell_size_mm=4, wall_thickness_mm=1, relative_density=.25, material="PLA", printer_profile="fdm",
                slicer_profile_hint="quality", layer_height_mm=.2, nozzle_diameter_mm=.4,
                manipulation_strategy="lerobot_policy", workcell_transfer_review={})
    if mode == Mode.TEST:
        spec.update(printer_test_path="virtual_bridge", test_printer_transport="virtual")
    state = OrchestratorState(run_id="run1", experiment_id="batch", mode=mode,
                              loop_count=2, stage=Stage.DESIGN, current_experiment_spec=deepcopy(spec))
    tools = ToolRegistry()
    ctx = AgentContext(None, None, None, None, None, None, tools, artifact_run_root=str(tmp_path))
    calls = []

    def generate(payload):
        calls.append("generate")
        stl = Path(payload["output_dir"]) / "specimen.stl"
        stl.write_bytes(b"STL")
        return dict(ok=True, stl_path=str(stl))

    def mesh(payload):
        calls.append("mesh")
        return dict(ok=True, mesh_status="pass", mesh_report={})

    def manufacturing(payload):
        calls.append("manufacturing")
        return dict(ok=True, manufacturability_status="pass")

    def handoff(payload):
        calls.append("handoff")
        return dict(ok=True, handoff_status="ready")

    for name, handler in [("generate_metamaterial_stl", generate), ("check_mesh_quality", mesh),
                          ("check_manufacturability", manufacturing)]:
        tools.register("geometry." + name, geometry_step(handler))
    tools.register("artifact.create_specimen_handoff", handoff)

    def slice_job(**args):
        calls.append("slice")
        artifact = tmp_path / "output.3mf"
        artifact.write_bytes(b"toolpath")
        return dict(ok=True, status="sliced_not_published", sliced_artifact_path=str(artifact), sha256=file_digest(artifact))

    preset = tmp_path / "preset.json"
    preset.write_text("{}")
    config = NS(auto_no_skirt_profile=True, resolved_payload=lambda **kw: dict(enabled=True, resolved_executable_path=__file__))
    runner = NS(memory_root=tmp_path, config=config, run_profile={}, repo_root=tmp_path, paths=None,
                _default_profile_sources=lambda: [preset]*3, _print_start_settings=lambda: {}, slice=slice_job)
    manager = NS(config=NS(profile=lambda _: NS(enabled=True, protocol=LAN)), for_profile=lambda _: manager,
                 slicer_runner=lambda: runner, _bambu_source_path=lambda p: p["stl_path"])
    worker = NS(_deps=NS(agent_context=ctx), _state=state, _bound_printer=lambda _: manager)
    return worker, state, ctx, route, spec, calls


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [Mode.TEST, Mode.LIVE])
async def test_prepares_then_consumes_without_early_handoff(tmp_path, mode):
    worker, state, ctx, route, spec, calls = workcell(tmp_path, mode)
    original = state.model_copy(deep=True)
    report = await prepare(worker, spec, route)
    assert state == original and spec == original.current_experiment_spec
    assert calls == ["generate", "mesh", "manufacturing", "slice"], report
    state.current_experiment_spec = pin(spec, route) if mode == Mode.LIVE else dict(spec, printer_profile_id="p1")
    with consume(ctx, state, "specimen"):
        prepared = await SpecimenMakingAgent()._prepare_fabrication_async(state, ctx)
        request = prepared["printer_payload"]
        result = predictive_slice.slice_for(worker._bound_printer(None), request, request["stl_path"], virtual=mode == Mode.TEST)
    assert calls == ["generate", "mesh", "manufacturing", "slice", "handoff"]
    assert report["geometry_reused"] == 3 and report["slice_reused"] and result["prepared_during_transfer"]
    assert prepared["spec"]["printer_profile_id"] == "p1"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["geometry", "artifact", "preset", "printer", "candidate"])
async def test_mismatch_recalculates_instead_of_consuming_stale_prediction(tmp_path, change):
    worker, state, ctx, route, spec, calls = workcell(tmp_path, Mode.TEST)
    report = await prepare(worker, spec, route)
    state.current_experiment_spec = dict(spec, printer_profile_id="p1")
    if change == "candidate":
        state.current_experiment_spec["candidate_id"] = "different"
    with consume(ctx, state, "specimen"):
        prepared = await SpecimenMakingAgent()._prepare_fabrication_async(state, ctx)
        payload = prepared["printer_payload"]
        if change == "geometry":
            Path(payload["stl_path"]).write_bytes(b"changed")
        if change == "artifact":
            (tmp_path / "output.3mf").write_bytes(b"changed")
        if change == "preset":
            (tmp_path / "preset.json").write_text('{"nozzle":0.8}')
        if change == "printer":
            payload["printer_profile_id"] = "p2"
        assert not predictive_slice.slice_for(worker._bound_printer(None), payload, payload["stl_path"], virtual=True)
        predictive_slice.slice_for(worker._bound_printer(None), payload, payload["stl_path"])
    assert not report["slice_reused"] and calls.count("slice") == 2
    if change == "candidate":
        assert calls.count("generate") == 2


@pytest.mark.asyncio
async def test_policy_uses_current_pickup_pose_and_session_inputs(tmp_path):
    worker, state, ctx, route, spec, calls = workcell(tmp_path, Mode.TEST)
    report = await prepare(worker, spec, route)
    state.current_experiment_spec = dict(spec, printer_profile_id="p1")
    state.latest_observations = dict(pose_estimate={"x": 25}, pickup_target={"source_location": "new"})
    state.run_metadata["specimen_result"] = dict(specimen_id="next")
    with consume(ctx, state, "manipulation"):
        payload = ManipulationAgent()._lerobot_payload(state, "now", "lerobot_policy")
    assert report["motion_reused"] and payload["pickup_pose"] == {"x": 25} and payload["source_location"] == "new"
    assert payload["protocol_note"] == "now"


@pytest.mark.asyncio
async def test_mtc_rechecks_console_revision_and_document(tmp_path, monkeypatch):
    from device_bridges.lerobot import saved_runs
    from device_bridges.lerobot.providers.rebot.runtime.console.rebot_tasks import cli

    worker, state, ctx, route, spec, calls = workcell(tmp_path, Mode.LIVE)
    task = route["task"]
    monkeypatch.setattr(cli, "DATA", tmp_path)
    (tmp_path / "tasks").mkdir()
    doc = dict(task={"id": task["task_id"]}, revision=1, archived_at=None)
    (tmp_path / "tasks" / (task["task_id"] + ".json")).write_text(json.dumps(doc))
    compiled = []
    monkeypatch.setattr(saved_runs, "_pickup_node", lambda task: True)
    monkeypatch.setattr(saved_runs.task_model(), "to_xml", lambda task, **kw: compiled.append(task) or "<tree/>")
    report = await prepare(worker, spec, route)
    assert len(compiled) == 1

    async def get(method, path, target):
        assert method == "GET"
        return doc

    monkeypatch.setattr(saved_runs, "_request", get)
    binding = saved_runs.Binding.model_validate(task)
    with consume(ctx, state, "manipulation"):
        await saved_runs._check_pickup_task(binding)
        assert len(compiled) == 1 and report["motion_reused"]
        doc["task"]["name"] = "changed"
        await saved_runs._check_pickup_task(binding)
        assert len(compiled) == 2
        doc["revision"] = 2
        with pytest.raises(ValueError):
            await saved_runs._check_pickup_task(binding)


@pytest.mark.asyncio
async def test_optional_failure_and_stop_do_not_start_or_block_fabrication(tmp_path):
    worker, state, ctx, route, spec, calls = workcell(tmp_path, Mode.TEST)
    state.stop_requested = True
    await prepare(worker, spec, route)
    assert not calls and not ctx.workcell_preparation
    state.stop_requested = False
    worker._bound_printer = lambda _: None
    report = await prepare(worker, spec, route)
    assert report["slice_error"] and calls[-1] == "manufacturing"
    state.current_experiment_spec = dict(spec, printer_profile_id="p1")
    with consume(ctx, state, "specimen"):
        await SpecimenMakingAgent()._prepare_fabrication_async(state, ctx)
    assert calls[-1] == "handoff"


@pytest.mark.asyncio
@pytest.mark.parametrize("needs_support", [False, True])
async def test_virtual_bridge_consumes_exact_local_slice_through_registered_graph(tmp_path, monkeypatch, needs_support):
    from device_bridges.printer_fleet.bridge import PrinterDeviceBridgeManager
    from mcp_tools.experiment_tools import register_experiment_tools
    from mcp_tools.printer_tools import register_printer_tools

    worker, state, ctx, route, spec, calls = workcell(tmp_path, Mode.TEST)
    runner = worker._bound_printer(None).slicer_runner()
    if needs_support:
        runner.slice = _with_support(tmp_path, calls)
    config = dict(devices=dict(printer=dict(mode="test", provider="bambulab_x2d",
                  connection_memory_path=str(tmp_path / "printer.json"))))
    manager = PrinterDeviceBridgeManager.from_devices_config(config, repo_root=tmp_path)
    route["printer"] = manager.fleet_selection()[0].profile_id
    monkeypatch.setattr(PrinterDeviceBridgeManager, "slicer_runner", lambda self: runner)
    worker._bound_printer = lambda _: manager
    register_printer_tools(ctx.tools, config, repo_root=tmp_path)
    register_experiment_tools(ctx.tools)
    ctx.force_real_llm_in_test = False
    report = await prepare(worker, spec, route)
    assert not ctx.tools.queue_status().get("devices") and calls[-1] == "slice", report
    state.current_experiment_spec = dict(spec, printer_profile_id=route["printer"])
    state.stage = Stage.SPECIMEN
    result = await SpecimenMakingAgent().run(state, ctx)
    assert result.success, result.summary
    packet = result.data["specimen_result"]
    assert packet["printer_path"] == "virtual_bridge" and packet["print_result"]["published"] is False
    assert packet["slicer_result"]["prepared_during_transfer"] and report["slice_reused"]
    if needs_support:
        assert packet["slicer_result"]["estimated_material_g"] == 15.8
        assert packet["slicer_result"]["estimated_print_time_sec"] == 7500
        assert packet["slicer_result"]["printing_requirements"]["printable"] is None
    assert calls == ["generate", "mesh", "manufacturing", "slice", "handoff"]


def _with_support(tmp_path, calls):
    from utils.printing_requirements import finalize_print_check, initial_requirements

    def sliced(**args):
        calls.append("slice")
        stl = args["source_path"]
        req = initial_requirements(stl)
        req.update(stage="preflight", support_required=True)
        path = tmp_path / "plate.gcode"
        path.write_text("; generated by BambuStudio\n; estimated printing time (normal mode) = 2h 5m\n"
                        "; filament used [g] = 15.8\n; FEATURE: Support\nG1 X3 E0.1\n")
        checked = finalize_print_check(req, stl, path, {})
        assert checked["reasons"] == ["support_removal_unassessed"]
        return dict(ok=False, failure_code="PRINT_CHECK_NOT_PASSED", printing_requirements=checked,
                    sliced_artifact_path=str(path))
    return sliced


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [Mode.TEST, Mode.LIVE])
async def test_local_support_estimate_never_certifies_a_physical_print(tmp_path, mode):
    worker, state, ctx, route, spec, calls = workcell(tmp_path, mode)
    manager = worker._bound_printer(None)
    manager.slicer_runner().slice = _with_support(tmp_path, calls)
    report = await prepare(worker, spec, route)
    state.current_experiment_spec = pin(spec, route) if mode == Mode.LIVE else dict(spec, printer_profile_id="p1")
    with consume(ctx, state, "specimen"):
        prepared = await SpecimenMakingAgent()._prepare_fabrication_async(state, ctx)
        payload = prepared["printer_payload"]
        if mode == Mode.TEST:
            result = predictive_slice.slice_for(manager, payload, payload["stl_path"], virtual=True)
            assert result["virtual_only"] and not result["physical_print_ready"]
            assert result["printing_requirements"]["printable"] is None
            assert result["estimated_material_g"] == report["estimated_material_g"] == 15.8
            assert result["estimated_print_time_sec"] == 7500
        else:
            assert report["slice_failure"] == "PRINT_CHECK_NOT_PASSED"
        normal = predictive_slice.slice_for(manager, payload, payload["stl_path"])
        assert normal["ok"] is False and normal["failure_code"] == "PRINT_CHECK_NOT_PASSED"
    assert calls.count("slice") == 2


@pytest.mark.asyncio
async def test_missing_cli_backoff_resets_when_its_binary_changes(tmp_path):
    worker, state, ctx, route, spec, calls = workcell(tmp_path, Mode.TEST)
    runner = worker._bound_printer(None).slicer_runner()
    cli = tmp_path / "cli"
    cli.write_text("missing")
    runner.config.resolved_payload = lambda **kw: dict(enabled=True, resolved_executable_path=str(cli))
    original = runner.slice

    def unavailable(**args):
        calls.append("launch")
        return dict(ok=False, failure_code="BAMBU_STUDIO_SLICE_FAILED", returncode=127)

    runner.slice = unavailable
    first = await prepare(worker, spec, route)
    second = await prepare(worker, dict(spec, specimen_id="next2"), route)
    assert first["slice_failure"] == "BAMBU_STUDIO_SLICE_FAILED"
    assert second["slice_failure"] == "launcher_unavailable" and calls.count("launch") == 1
    cli.write_text("present and executable")
    runner.slice = original
    third = await prepare(worker, dict(spec, specimen_id="next3"), route)
    assert third["slicing"] == "prepared" and calls.count("slice") == 1
