"""The operator, graph and handoff packet describe the same remaining visits."""
import copy
import json
from types import SimpleNamespace

import pytest
from agents.core.orchestrator.capabilities import OwnerCatalog
from agents.registry import AgentRegistry
from app.bootstrap import load_runtime
from graphs import load_graph_config
from orchestrator.state import Mode, Stage
from orchestrator.supervisor import (
    build_mission_contract, build_orchestration_plan, build_orchestrator_control_plane_snapshot,
)
from tests.unit.test_controller_planning import _write_graph_with_custom_quality_stage
from tests.unit.test_experiment_progress import campaign

pytestmark = pytest.mark.usefixtures("handoff_no_external")


def supplied():
    c = load_runtime()
    state = c._state
    state.mode, state.stage = Mode.LIVE, Stage.SPECIMEN
    state.current_experiment_spec = {"existing_specimen": True, "specimen_id": "part",
        "geometry_role": "reference_only", "test_type": "compression",
        "cas_scale": {"profile_id": "scale"}, "removal": {"task_id": "clear"},
        "workcell_transfer_review": {"run_id": state.run_id, "specimen_id": "part", "task": "weigh"}}
    state.run_metadata.update(planning_cycle_contract={"schema": "planning_cycle_contract.v1",
        "mode": "live", "total_cycles": 1}, orchestrator_design_contract={"schema": "orchestrator_design_contract.v1",
        "run_id": state.run_id, "phase": "existing_specimen", "status": "ready",
        "optimization": {"status": "not_requested"}})
    return c


def test_operator_plan_expands_only_reviewed_physical_visits_without_fabrication():
    c = supplied()
    state = c._state
    before = state.model_dump(mode="json")
    plan = c._build_orchestration_plan()
    assert [s["stage"] for s in plan["route"]] == [
        "specimen", "vision", "manipulation", "vision", "equipment", "manipulation", "vision",
        "analysis", "knowledge", "bo", "guardian"]
    assert [s["purpose"] for s in plan["route"][:7]] == [
        "prepare_existing", "pickup_observation", "transfer", "placement_verification",
        "compression", "removal", "clearance_verification"]
    assert plan["route"][-2]["purpose"] == "final_report"
    assert "specimen_fabricated" not in plan["route"][0]["required_outputs"]
    assert "next_design_request" not in plan["route"][-2]["required_outputs"]
    actions = plan["serial_physical_actions"]
    assert "printer.start_or_virtual_bridge" not in actions and not any("ejection" in x for x in actions)
    assert actions.index("scale.zero") < actions.index("scale.measure") < actions.index("equipment.utm_start_test")
    assert actions.index("equipment.utm_start_test") < actions.index("robot.utm_to_discard")
    assert not {"specimen.stl", "specimen.gcode"}.intersection(plan["expected_artifacts"])
    assert state.model_dump(mode="json") == before
    assert build_mission_contract(state=state)["experiment"]["optimization"] == "not_requested"


def test_release_phase_has_no_second_transfer_weigh_or_compression():
    c = supplied()
    s = c._state
    s.stage = Stage.MANIPULATION
    scope = dict(run_id=s.run_id, specimen_id="part", loop_id=0)
    s.run_metadata["utm_clear_execution"] = dict(scope, state="requested")
    s.run_metadata["manipulation_agent_payload"] = {"old": True}
    plan = c._build_orchestration_plan()
    assert [p["stage"] for p in plan["route"][:3]] == ["manipulation", "vision", "analysis"]
    assert plan["serial_physical_actions"] == ["robot.utm_to_discard", "vision.verify_clearance"]
    assert plan["route"][0]["required_outputs"] == ["utm_clear_execution", "removal_evidence"]
    before = plan["plan_id"]
    s.run_metadata["utm_clear_execution"]["specimen_id"] = "unrelated"
    transfer = c._build_orchestration_plan()
    assert transfer["plan_id"] != before
    assert transfer["route"][0]["purpose"] == "transfer"


def test_only_one_visit_is_active_and_stale_owners_cannot_complete_an_upcoming_step():
    c = supplied()
    s = c._state
    s.stage = Stage.VISION
    s.run_metadata["manipulation_agent_payload"] = {"status": "old"}
    plan = c._build_orchestration_plan()
    queue = build_orchestrator_control_plane_snapshot(state=s, orchestration_plan=plan)["task_queue"]
    assert queue["active_count"] == 1
    assert all(row["status"] == "pending" for row in queue["items"][1:])
    assert len({row["task"] for row in queue["items"] if row["stage"] == "vision"}) == 3


def test_custom_module_plan_pinned_in_controller_supervisor_and_handoff(tmp_path):
    c = supplied()
    c._active_graph_config_path = _write_graph_with_custom_quality_stage(tmp_path)
    s = c._state
    s.stage = Stage.SPECIMEN
    c._owner_catalog_run_id = None
    plan = c._build_orchestration_plan()
    assert [row["stage"] for row in plan["route"]] == ["specimen", "custom_quality_gate", "guardian"]
    assert not any(action.startswith(("robot.", "equipment.", "scale.")) for action in plan["serial_physical_actions"])
    assert "utm_raw_file" not in plan["expected_artifacts"]
    assert "bo.constraint_sanity_check" not in plan["parallelizable_checks"]
    assert plan["route"][1]["required_outputs"] == ["quality_metrics", "handoff_packet"]
    assert plan["route"][1]["agent"] == "custom_quality_agent"


def test_result_only_plan_has_no_stale_hardware_or_next_cycle():
    s = campaign()
    s.stage = Stage.ANALYSIS
    plan = build_orchestration_plan(state=s)
    assert [r["stage"] for r in plan["route"]] == ["analysis", "knowledge", "bo", "guardian"]
    assert not plan["serial_physical_actions"]
    assert "specimen.gcode" not in plan["expected_artifacts"]
    assert "bo.constraint_sanity_check" not in plan["parallelizable_checks"]
    assert build_orchestration_plan(state=s, route_override=[])["route"] == []


def test_mission_progress_uses_accepted_specimens_and_success_only():
    s = campaign(cycle=4, total=4)
    s.run_metadata["specimen_pipeline"] = {"completed": 1}
    s.stage = Stage.ANALYSIS
    plan = build_orchestration_plan(state=s)
    assert build_mission_contract(state=s)["experiment"]["accepted_cycles"] == 1
    assert plan["route"][-2]["purpose"] == "propose_design"
    s.run_metadata.pop("specimen_pipeline")
    s.loop_count = 4
    s.stage = Stage.COMPLETE
    view = build_orchestrator_control_plane_snapshot(state=s)
    assert view["route_state"]["progress_ratio"] == 1
    s.stage = Stage.ERROR
    assert build_orchestrator_control_plane_snapshot(state=s)["route_state"]["progress_ratio"] != 1


async def test_runtime_and_model_handoff_share_the_reviewed_graph(tmp_path):
    from agents.core.orchestrator.agent import OrchestratorAgent
    from orchestrator.handoff_boundary import review_handoff
    from orchestrator.langgraph_runtime import LangGraphRunLoop
    from logging_system.structured_logger import StructuredLogger
    graph_path = _write_graph_with_custom_quality_stage(tmp_path)
    cfg = load_graph_config(graph_path)
    registry = AgentRegistry()
    registry.register(OrchestratorAgent())
    catalog = OwnerCatalog(registry, cfg, graph_root=tmp_path).snapshot()
    state = campaign()
    state.stage = Stage.SPECIMEN
    async def complete(task, prompt, **kwargs):
        return SimpleNamespace(model="controlled", text=json.dumps({
            "tool": "prepare_handoff", "arguments": {"candidate": "custom_quality_gate"},
            "reason": "Quality review", "evidence_refs": ["boundary:result"]}))
    ctx = SimpleNamespace(complete=complete)
    review = await review_handoff(state=state, ctx=ctx, registry=registry, catalog=catalog,
                                  key="test", candidate="custom_quality_gate", payload={"stage": "specimen"},
                                  settings={})
    assert review["status"] == "prepared"
    envelope = review["payload"]
    packet = envelope["decision"]["effect"]
    plan = envelope["agent_data"]["orchestration_plan"]
    assert [item["stage"] for item in plan["route"]] == ["specimen", "custom_quality_gate", "guardian"]
    assert packet["consumer_agent"] == "custom_quality_agent"
    assert packet["required_outputs"] == plan["route"][1]["required_outputs"] == ["quality_metrics", "handoff_packet"]
    frozen = copy.deepcopy(plan["route"][1]["required_outputs"])
    plan["route"][1]["required_outputs"].clear()
    assert catalog.plan_inputs(state)["route_override"][1]["required_outputs"] == frozen
    # Record the same post-transition event used by the production graph.
    c = supplied()
    s = c._state
    s.stage = Stage.MANIPULATION
    s.run_metadata["utm_clear_execution"] = dict(run_id=s.run_id, specimen_id="part", loop_id=0, state="requested")
    loop = LangGraphRunLoop(state=s, agent_registry=registry, orchestrator_agent_name="orchestrator_agent",
        ctx=ctx, logger=StructuredLogger(tmp_path / "events", tmp_path / "summary"))
    await loop._record_orchestrator_transition(stage=Stage.EQUIPMENT, next_stage=Stage.MANIPULATION,
        result_data={}, selected_transition={}, transition_candidates=[])
    assert s.run_metadata["latest_orchestration_plan"]["route"] == c._build_orchestration_plan()["route"]
    assert s.run_metadata["latest_orchestrator_handoff"]["purpose"] == "removal"


def test_admitted_graph_is_immutable_across_owner_boundaries(tmp_path, monkeypatch):
    from pathlib import Path
    c = supplied()
    approved = Path("graphs/configs/atr_closed_loop.yaml").read_text()
    config = tmp_path / "config.yaml"
    monkeypatch.setattr(c, "_active_graph_module_root", lambda: Path("graphs").resolve())
    config.write_text(approved)
    c._active_graph_config_path = config
    c._owner_catalog_run_id = None
    catalog = c._run_owner_catalog()
    before = c._build_orchestration_plan()
    # Editing the next workflow must not change this run's graph or owner contracts.
    config.write_text(approved.replace(catalog.graph_config.name, "Future graph", 1))
    assert load_graph_config(config).name != catalog.graph_config.name
    loop = c._new_execution_run_loop(interval_seconds=0, on_event=None)
    assert loop._graph_config == catalog.graph_config
    assert loop._graph_config is not catalog.graph_config
    assert c._build_orchestration_plan()["plan_id"] == before["plan_id"]
    c._state.run_id = "fresh-workflow"
    assert c._run_owner_catalog().graph_config.name == "Future graph"
