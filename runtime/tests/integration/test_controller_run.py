"""
Integration tests for controller-driven test mode loop execution.
"""

import asyncio
import json
from pathlib import Path

import pytest

from app.bootstrap import load_runtime
from agents.design.agent import DesignAgent
from tests.virtual_cycle import virtual_controller
from orchestrator.state import Mode, Stage
from utils.agent_artifact_archive import list_executions

pytestmark = pytest.mark.usefixtures("handoff_no_external", "simulated_vision_process")


def _virtual_cycle_watchdog(*, total: int, started: float, idle_s: float):
    """Monitor committed cycles. Repeated display polls or stage retries cannot buy time."""
    completed, last_progress = 0, started

    def check(count: int, stage: str, now: float) -> None:
        nonlocal completed, last_progress
        assert type(count) is int and completed <= count <= total
        if count > completed:
            completed, last_progress = count, now
        elif now - last_progress >= idle_s:
            raise TimeoutError(f"no completed cycle in {idle_s}s at {count}/{total}, stage={stage}")

    return check


def test_virtual_loop_watchdog_tracks_completed_cycles_not_polling_or_wall_time():
    advance = _virtual_cycle_watchdog(total=20, started=0.0, idle_s=1200.0)
    # Once the run has passed an hour, new cycles still contain fresh evidence.
    for index in range(1, 18):
        advance(index, "specimen", index * 230)
    advance(17, "vision", 17 * 230 + 1199)
    with pytest.raises(TimeoutError, match="17/20.*stage=equipment"):
        advance(17, "equipment", 17 * 230 + 1200)
    with pytest.raises(AssertionError):
        advance(16, "design", 17 * 230 + 1201)
    with pytest.raises(AssertionError):
        advance(21, "design", 17 * 230 + 1202)


@pytest.mark.asyncio
@pytest.mark.parametrize("cycle_count", [2, 20, 3])
async def test_controller_completes_test_run(monkeypatch: pytest.MonkeyPatch, tmp_path, cycle_count: int) -> None:
    controller = virtual_controller(monkeypatch, tmp_path, cycle_count)
    if cycle_count == 3:
        # Explicit user-requested warm start: seven synthetic observations,
        # then the last LHS specimen and two BO-guided specimens.
        from agents.bo.agent import BOAgent
        from learning.bo_parameter_space import BOParameterSpace
        original_prepare = DesignAgent._prepare_design_payload
        seeded = False
        def prepare_with_synthetic_history(self, state, ctx):
            nonlocal seeded
            first = not seeded
            if not seeded:
                seeded = True
                # This test route is open on both ends. A capped measurement
                # is deliberately incompatible and has separate negative coverage.
                domain = dict(BOAgent.DEFAULT_PARAMETER_SPACE, bottom_cap_enabled=[False], skin_thickness_mm=[0.])
                points = BOParameterSpace.from_mapping(domain).lhs_points(8, seed=7)
                for index, point in enumerate(points[:7]):
                    score = 0.1 + 0.03 * index
                    state.experiment_evaluations.append({
                        "evaluation_id": f"synthetic-sea-{index}", "candidate_id": f"synthetic-sea-{index}",
                        "source": "analysis_agent", "simulated": True, "fidelity": "synthetic",
                        "provenance_refs": ["fixture://assumed-prior-data"],
                        "objective_score": score,
                        "metrics": {**point, "specific_energy_absorption_J_per_g": score},
                        "objective": {"metric_name": "specific_energy_absorption_J_per_g", "constraints": point},
                    })
            constraints = controller._default_test_constraints({})
            controller._publish_orchestrator_design_contract(constraints, cycle_index=state.loop_count + 1, total_cycles=3)
            if first:
                initial = state.run_metadata["orchestrator_design_contract"]["initial_design"]
                assert initial["index"] == 8
            return original_prepare(self, state, ctx)
        monkeypatch.setattr(DesignAgent, "_prepare_design_payload", prepare_with_synthetic_history)

    def forbidden_replay(_payload):
        raise AssertionError("explicit virtual clearance must not start a robot replay")

    controller._deps.agent_context.tools.register("lerobot.replay.start", forbidden_replay)
    goal = "maximize SEA specific energy absorption" if cycle_count == 3 else "integration test run"
    result = await controller.start(mode=Mode.TEST, goal=goal)
    assert result["ok"] is True
    assert controller._state.run_metadata["test_design_preset"]["boundary_cleanup"] is True
    assert controller._state.run_metadata["planning_cycle_contract"]["total_cycles"] == cycle_count
    assert controller._state.run_metadata["safety_budget"]["max_loop_count"] == cycle_count
    created_events = [event for event in controller.recent_events() if event.get("type") == "run.created"]
    assert created_events
    assert created_events[-1]["payload"]["mode"] == Mode.TEST.value
    assert created_events[-1]["payload"]["graph_id"] == "atr_closed_loop"
    json_log_path = Path(controller.snapshot()["logs"]["json"])
    log_records = [json.loads(line) for line in json_log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(record["event_type"] == "run.created" for record in log_records)

    clock = asyncio.get_running_loop().time
    check_progress = _virtual_cycle_watchdog(total=cycle_count, started=clock(), idle_s=1200.0)
    while True:
        # Poll via the same compact projection the Live UI consumes.
        # Load the complete history only for the final integrity assertions.
        displayed = controller.display_snapshot()["state"]
        stage = displayed["stage"]
        if stage in {Stage.COMPLETE.value, Stage.ERROR.value}:
            snapshot = controller.snapshot()
            assert snapshot["state"]["stage"] == stage
            break
        if displayed["is_paused"]:
            snapshot = controller.snapshot()
            controller._run_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await controller._run_task
            pytest.fail(f"virtual loop paused: {snapshot['state']['run_metadata'].get('guardian', {})}")
        check_progress(displayed["loop_count"], stage, clock())
        await asyncio.sleep(0.1)

    assert snapshot["state"]["stage"] == Stage.COMPLETE.value
    assert snapshot["state"]["loop_count"] == cycle_count
    assert snapshot["state"]["run_metadata"]["utm_clear_execution"]["success"] is True
    assert snapshot["state"]["run_metadata"]["utm_clear_execution"]["simulated"] is True
    assert snapshot["state"]["run_metadata"]["utm_verifications"]["verification_2"]["confirmed"] is True
    assert snapshot["state"]["run_metadata"]["bo_agent"]["tool"] == "bo.agent"
    assert snapshot["state"]["run_metadata"]["bo_agent"]["knowledge_context"]
    assert snapshot["state"]["run_metadata"]["equipment_result"]["tool"] == "equipment.pyautogui.run"
    assert snapshot["state"]["run_metadata"]["equipment_result"]["status"] == "verified_complete"
    assert snapshot["state"]["run_metadata"]["equipment_handoff"]["status"] == "ready_for_analysis"
    assert snapshot["state"]["run_metadata"]["equipment_report"]["schema"] == "equipment_report.v1"
    assert snapshot["state"]["run_metadata"]["utm_data_ready"]["schema"] == "utm_data_ready.v1"
    assert snapshot["state"]["run_metadata"]["equipment_report"]["cross_checks"]["data_parse_probe_ok"] is True
    assert snapshot["state"]["run_metadata"].get("hardware_alerts", []) == []
    assert any(packet["packet"]["schema"] == "utm_data_ready.v1" for packet in snapshot["state"]["run_metadata"]["handoff_packets"])
    assert snapshot["state"]["latest_analysis"]["equipment_ok"] is True
    assert snapshot["state"]["latest_analysis"]["equipment_result_file"]
    assert "cae_result" not in snapshot["state"]["latest_analysis"]
    assert snapshot["state"]["latest_analysis"]["bo_observation"]["schema"] == "bo_observation.v1"
    if cycle_count == 3:
        observation = snapshot["state"]["latest_analysis"]["bo_observation"]
        assert observation["metric_name"] == "specific_energy_absorption_J_per_g"
        assert observation["unit"] == "J/g"
        history = sorted(json_log_path.parent.glob("runtime/loops/*/bo_agent/attempt-*/result.json"))
        for position, record in enumerate(history, 1):
            decision = json.loads(record.read_bytes())["data"]["bo_result"]
            assert decision["optimization_phase"] == ("acquisition" if position < cycle_count else "final_report")
            assert decision["parameter_space"]["bottom_cap_enabled"] == [False]
            assert decision["parameter_space"]["skin_thickness_mm"] == [0.]
            assert set(decision["observation_integrity"]["accepted_observation_ids"]) >= {
                f"synthetic-sea-{i}" for i in range(7)}
    assert any(
        item.get("schema") == "experiment_evaluation.v1" and item.get("source") == "analysis_agent"
        for item in snapshot["state"].get("experiment_evaluations", [])
    )
    assert snapshot["state"]["latest_observations"]["vision_report"]["schema"] == "vision_report.v1"
    assert snapshot["state"]["latest_observations"]["vision_signal"]["schema"] == "vision_signal.v1"
    assert snapshot["state"]["run_metadata"]["vision_report"]["schema"] == "vision_report.v1"
    assert snapshot["state"]["run_metadata"]["vision_signal"]["schema"] == "vision_signal.v1"
    assert snapshot["state"]["run_metadata"]["vision_handoff_packet"]["schema"] == "vision_signal.v1"
    assert any(packet["packet"]["schema"] == "vision_signal.v1" for packet in snapshot["state"]["run_metadata"]["handoff_packets"])

    run_dir = json_log_path.parent
    import hashlib
    results = sorted(run_dir.glob("runtime/loops/*/bo_agent/attempt-*/result.json"))
    assert len(results) == cycle_count
    for index, record in enumerate(results, 1):
        decision = json.loads(record.read_bytes())["data"]["bo_result"]
        expected = index + (7 if cycle_count == 3 else 0)
        integrity = decision["observation_integrity"]
        assert integrity["accepted_count"] == expected
        assert len(set(integrity["accepted_observation_ids"])) == expected
        assert all(integrity["accepted_observation_ids"])
        assert not integrity["rejected"]
        if index == cycle_count:
            assert decision["optimization_phase"] == "final_report" and decision["budget"] == cycle_count
            assert not decision["next_design_request"] and not decision["recommendation"]
            assert not snapshot["state"]["run_metadata"].get("next_design_request")
        else:
            assert decision["optimization_phase"] in {"initial_design", "acquisition"}
            assert decision["prior_summary"]["measured_count"] == expected
            assert decision["decision"]["diagnostics"]["observation_count"] == expected
        if decision["optimization_phase"] == "acquisition":
            assert decision["visualization"]["backend"]["training_count"] == expected
        loop = record.parents[2]
        designed, = loop.glob("design_agent/attempt-*/result.json")
        spec = json.loads(designed.read_bytes())["data"]["experiment_spec"]
        assert spec["skin_thickness_mm"] == 0 and spec["bottom_cap_enabled"] is False
        for section, key in (("design_candidates", "candidate_id"), ("specimens", "specimen_id")):
            folder = run_dir / section / spec[key]
            receipt = json.loads((folder / "geometry_report.json").read_bytes())["geometry_receipt"]
            from workspaces.design.campaign import receipt_digest
            assert spec["candidate_receipt_sha256"] == receipt_digest(receipt)
            with (folder / "specimen.stl").open("rb") as stream:
                assert hashlib.file_digest(stream, "sha256").hexdigest() == receipt["artifacts"]["stl"]["sha256"]
    artifact_paths = {item.relative_to(run_dir).as_posix() for item in run_dir.rglob("*") if item.is_file()}
    # Current storage is per-loop/per-agent, not the retired runtime/analysis root.
    for loop_index in range(cycle_count):
        executions = list_executions(run_dir, loop_index=loop_index)
        completed_agents = {item["agent"] for item in executions if item["status"] == "completed"}
        assert {"design_agent", "specimen_agent", "vision_agent", "manipulation_agent",
                "equipment_agent", "analysis_agent", "knowledge_agent", "bo_agent", "guardian_agent"} <= completed_agents
        assert all((run_dir / item["result_path"]).is_file() for item in executions)
        loop_prefix = f"runtime/loops/loop-{loop_index + 1:06d}/"
        assert any(path.startswith(loop_prefix + "analysis_agent/") and path.endswith("canonical_curve.csv") for path in artifact_paths)
        assert any(path.startswith(loop_prefix + "analysis_agent/") and path.endswith("analysis_report.json") for path in artifact_paths)
        assert any(path.startswith(loop_prefix + "bo_agent/") and path.endswith("_bo_agent_result.json") for path in artifact_paths)
    if cycle_count == 20:
        # Two-cycle smoke remains in LHS warmup; the long case exercises posterior output.
        posterior_artifacts = {path for path in artifact_paths if "_posterior." in path}
        assert {path.rsplit(".", 1)[-1] for path in posterior_artifacts} == {"png", "svg", "csv"}
    assert any(path.startswith("vision/") and path.endswith("detection.json") for path in artifact_paths)
    assert any(path.startswith("vision/") and path.endswith("scene_map.svg") for path in artifact_paths)

    await controller.emit_workspace_result(
        workspace="unit_workspace",
        tool="unit.tool",
        result={"ok": True, "status": "done", "workflow": "unit-workflow"},
        stage=Stage.BO,
        module_id="bo",
        agent="bo_agent",
        node_event=True,
    )
    log_records = [json.loads(line) for line in json_log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(
        record["event_type"] == "tool.completed" and record["payload"].get("workspace") == "unit_workspace"
        for record in log_records
    )
    assert any(
        record["event_type"] == "node.completed" and record["payload"].get("workspace") == "unit_workspace"
        for record in log_records
    )


@pytest.mark.asyncio
async def test_physical_printer_preflight_ends_before_analysis_without_actuation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """Exercise the real post-print agent chain while every physical boundary is a tripwire."""
    from agents.equipment.agent import LabEquipmentAgent
    from utils.equipment_skill_runtime import EquipmentSkillRegistry, canonical_sha256
    from utils.equipment_utm_skills import bind_deployed_utm_skills, stage_utm_skill_packages
    from utils.runtime_paths import current_paths

    # A clean install has no operator deployment. Bind the exact reference
    # programs in a private simulator registry so real resource checks run.
    skills, flow = tmp_path / "equipment_skills", tmp_path / "flows.json"
    packages = stage_utm_skill_packages(
        registry_root=skills,
        reference_root=current_paths().system_root / "references/trapeziumx_v_equipment_agent",
    )
    registry = EquipmentSkillRegistry(skills)
    for package in packages:
        manifest = package["manifest"]
        registry.mark_deployed(manifest["skill_id"], manifest["version"], bridge_id="simulator",
                               deployment_sha256=canonical_sha256(package["programs"]))
    bind_deployed_utm_skills(registry_root=skills, flow_path=flow)
    monkeypatch.setattr(LabEquipmentAgent, "_SKILL_FLOW_PATH", flow)
    from dataclasses import replace
    from experiments.workcell import Workcell

    def reject_reservation(*args, **kwargs):
        raise AssertionError("preflight attempted to reserve a physical workcell")

    monkeypatch.setattr(Workcell, "begin", reject_reservation)
    paths = replace(current_paths(), repository_root=tmp_path, workspace_root=tmp_path / "workspace",
                    run_root=tmp_path / "runs", memory_root=tmp_path / "memory",
                    artifact_root=tmp_path / "artifacts", output_root=tmp_path / "outputs",
                    source_inbox_root=tmp_path / "source_inbox", user_file_root=tmp_path / "user_files",
                    log_root=tmp_path / "logs")
    controller = load_runtime(paths=paths)
    controller.TEST_MODE_LOOP_CYCLES = 20
    tools = controller._deps.agent_context.tools

    def forbidden_actuation(_payload: dict[str, object]) -> dict[str, object]:
        raise AssertionError("safe preflight cycle crossed a physical or camera execution boundary")

    for tool_name in (
        "camera.capture",
        "lerobot.active_robot_cam.capture",
        "vision.utm_runtime.start",
        "lerobot.rollout.start",
        "robot.pick_place",
        "equipment.pyautogui.run",
        "utm.run_protocol",
    ):
        tools.register(tool_name, forbidden_actuation)

    first_spec = controller._apply_specimen_printer_choice_to_spec(
        controller._default_test_constraints({}),
        "physical_print",
    )
    first_spec.update(
        {
            "test_mode_llm_generated": True,
            "candidate_id": "safe-cycle-01",
            "equipment_skill_registry_root": str(skills),
            "test_total_cycles": 20,
            "specimen_id": "specimen-safe-cycle-01",
            "execution_policy": controller._normalize_execution_policy({"printer": "preflight_only"}),
        }
    )
    controller._state.mode = Mode.TEST
    controller._state.active_goal = "maximize exact 50 percent compression energy density"
    controller._state.current_experiment_spec = dict(first_spec)
    controller._bind_planning_cycle_contract(first_spec)

    def install_specimen_contract(spec: dict[str, object]) -> None:
        specimen_id = str(spec["specimen_id"])
        for key in ("vision_preflight", "manipulation_preflight", "equipment_preflight"):
            controller._state.run_metadata.pop(key, None)
        controller._state.latest_observations = {}
        controller._state.run_metadata["specimen_result"] = {
            "ok": True,
            "specimen_id": specimen_id,
            "candidate_id": str(spec["candidate_id"]),
            "handoff_status": "ready",
            "stl_path": f"virtual://{specimen_id}.stl",
            "fabrication_report": {
                "schema": "fabrication_report.v1",
                "fabrication_outcome": {"status": "preflight_complete", "location": "not_actuated"},
            },
        }
        controller._state.run_metadata["printer_preflight"] = {
            "schema": "printer_preflight.v1",
            "run_id": controller._state.run_id,
            "status": "execution_ready_pending_approval",
            "actuation_performed": False,
            "upload_performed": False,
            "start_command_published": False,
            "specimen_id": specimen_id,
            "candidate_id": str(spec["candidate_id"]),
            "plate_id": 1,
            "immutable_artifact_path": f"virtual://{specimen_id}.autoeject.gcode.3mf",
            "artifact_sha256": f"{int(str(spec['candidate_id']).rsplit('-', 1)[-1]):064x}",
            "source_object_bounds_mm": {
                "min_x": 120.0,
                "max_x": 150.0,
                "min_y": 110.0,
                "max_y": 140.0,
                "center_x_mm": 135.0,
                "center_y_mm": 125.0,
            },
        }

    install_specimen_contract(first_spec)
    # The CAE solver has been retired. A standalone preflight has no UTM
    # curve and no BO training point, even with a requested twenty-cycle budget.
    # The full virtual bridge's twenty redesigns are exercised separately above.
    result = await controller._run_planning_cycle_series(
        first_spec=first_spec, design_constraints=first_spec, start_cycle=1,
    )
    assert result["ok"] and result["decision"] == "preflight_complete", result
    assert controller._state.stage == Stage.COMPLETE
    assert controller._state.loop_count == 0
    assert not controller._state.latest_analysis.get("bo_observation")
    assert not controller._state.run_metadata.get("bo_recommended_constraints")
    # Genuine setup warnings (e.g. no configured action clamp) still apply.
    gates = controller._state.run_metadata["guardian_gates"]
    assert all(gate.get("status") != "blocked" for gate in gates)
    assert not [alarm for gate in gates for alarm in gate.get("alarms", [])
                if "signals.pickup_ready" in alarm.get("source_path", "")]
    assert controller._state.current_experiment_spec["execution_policy"] == first_spec["execution_policy"]
    for role in ("printer", "vision", "manipulation", "equipment"):
        record = controller._state.run_metadata[role + "_preflight"]
        assert record["schema"] == role + "_preflight.v1"
        assert record["status"] == "execution_ready_pending_approval"
        assert record["actuation_performed"] is False
        assert record["specimen_id"] == first_spec["specimen_id"]
    assert controller._state.run_metadata["equipment_handoff"]["ready_for_analysis"] is False
    assert not list(paths.run_root.glob("*/runtime/loops/*/analysis_agent"))
    assert not list(paths.run_root.glob("*/runtime/loops/*/bo_agent"))
