"""Presentation is a read model, never an execution or device admission path."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import shutil
import time
from types import SimpleNamespace

import pytest
import yaml

from tests.unit.test_planning_setup_api import action, controller, goal_block


SLOT = {"id": "design_space", "renderer": "design_space", "span": 4, "inputs": ["design.coordinates"]}
CONTRACT = {"version": 1, "slots": [SLOT], "attention": [{"checkpoint": "handoff", "view": "report"}]}


@pytest.mark.parametrize("raw", [
    None, {}, {"version": True, "slots": [SLOT]}, {"version": 1, "slots": [{"span": 13}]},
    {**CONTRACT, "slots": []}, {**CONTRACT, "slots": [SLOT, SLOT]},
    {**CONTRACT, "script": "run()"}, {**CONTRACT, "attention": [{"checkpoint": "handoff", "view": "control"}]},
    *[{**CONTRACT, "slots": [{**SLOT, **change}]} for change in (
        {"span": 0}, {"span": True}, {"span": 13}, {"span": 1.25}, {"inputs": ["bo.coordinates"]},
        {"inputs": ["metadata.*"]}, {"renderer": "candidate_comparison"}, {"renderer": "file:///x.js"},
        {"actions": ["approve"]}, {"subscriptions": ["printer.monitor"]}, {"unit": "<svg>"},
        {"when": {"fact": "design.enabled", "equals": 1}}, {"when": {"fact": "unknown", "equals": True}},
        {"when": {"fact": "design.enabled", "equals": True, "expr": "alert()"}},
        {"css": "position:fixed"},
    )],
])
def test_invalid_contract_cannot_add_inputs_actions_or_executable_content(raw):
    from app.live_presentation import validate_live
    with pytest.raises(ValueError, match="design"):
        validate_live("design", raw)


@pytest.fixture
def runtime(controller, tmp_path, monkeypatch):
    from app import bootstrap
    from agents.core.knowledge.agent import KnowledgeAgent
    from agents.module_discovery import discover_agent_modules
    from mcp_tools.tool_registry import ToolRegistry
    controller._deps.agent_context.primary_backends = {"openai": SimpleNamespace(_base_url="")}
    controller._deps.agent_context.tools = ToolRegistry()
    monkeypatch.setattr(bootstrap, "load_runtime", lambda: controller)
    from app import main as api
    monkeypatch.setattr(api, "controller", controller)
    controller._deps.agent_registry.register(KnowledgeAgent())
    for module in discover_agent_modules():
        if module.agent_name not in controller._deps.agent_registry.names():
            controller._deps.agent_registry.register_module(module)
    root = tmp_path / "graphs"
    (root / "configs").mkdir(parents=True)
    path = root / "configs/atr_closed_loop.yaml"
    shutil.copyfile(controller._paths.runtime_root / "graphs/configs/atr_closed_loop.yaml", path)
    for module in (controller._paths.runtime_root / "graphs/modules").glob("*/module.yaml"):
        target = root / "modules" / module.parent.name
        target.mkdir(parents=True)
        shutil.copyfile(module, target / "module.yaml")
        if (module.parent / "ui.yaml").is_file():
            shutil.copyfile(module.parent / "ui.yaml", target / "ui.yaml")
    controller._active_graph_config_path = path
    monkeypatch.setattr(api, "RUNTIME_MODULE_ROOT", root / "modules")
    return api


def owner(layout, ident):
    return next(item for item in layout["owners"] if item["id"] == ident)


def field(layout, key):
    return next(row for row in layout["fields"] if row["key"] == key)


@pytest.mark.asyncio
async def test_ide_round_trip_rejects_bad_edit_before_writing(runtime):
    from fastapi import HTTPException
    path = runtime.RUNTIME_MODULE_ROOT / "design/ui.yaml"
    request = runtime.RuntimeModuleUiSaveRequest(ui={"live": deepcopy(CONTRACT)})
    await runtime.save_runtime_module_ui("design", request)
    assert (await runtime.get_runtime_module_ui("design"))["ui"]["live"] == CONTRACT
    before = path.read_bytes()
    request.ui["live"]["slots"][0]["span"] = 99
    with pytest.raises(HTTPException, match="design.*design_space.*span"):
        await runtime.save_runtime_module_ui("design", request)
    assert path.read_bytes() == before


def test_preview_reads_an_atomic_generation_without_taking_the_write_lock(runtime, controller, monkeypatch):
    block = goal_block(controller)
    store = controller._setup_store()
    store.propose(block["block_id"], block["revision"], {"research.goal": "Reduce mass"}, "p1")
    monkeypatch.setattr(store, "_file_lock", lambda: pytest.fail("preview must be read only"))
    layout = runtime._runtime_agent_manifests_payload()["presentation"]
    assert field(layout, "active_goal")["source"] == "draft"


def test_preview_uses_only_bound_owners_and_isolates_malformed_yaml(runtime, controller):
    bad = runtime.RUNTIME_MODULE_ROOT / "design/ui.yaml"
    bad.write_text("ui: {short: DSN, live: {version: 1, slots: [{id: script}]}}")
    path = controller._active_graph_config_path
    graph = yaml.safe_load(path.read_text())
    graph["graph"]["nodes"] = [node for node in graph["graph"]["nodes"] if node["id"] != "analysis"]
    path.write_text(yaml.safe_dump(graph))
    before = deepcopy(controller._state.run_metadata)
    manifest = runtime._runtime_agent_manifests_payload()
    layout = manifest["presentation"]
    assert layout["source"] == "preview" and layout["setup_revision"] is None
    assert "analysis" not in {row["id"] for row in layout["owners"]}
    assert owner(layout, "design")["live_version"] is None
    assert owner(layout, "vision")["slots"][0]["id"] == "observation"
    assert [row["node_id"] for row in owner(layout, "vision")["bindings"]] == ["vision", "vision_verify"]
    assert any(row["role"] == "pre_execution" for row in owner(layout, "orchestrator")["bindings"])
    assert "live" not in runtime._module_ui_payload("design")[0]
    assert controller._state.run_metadata == before
    assert getattr(controller, "_experimental_setup_store", None) is None


def test_platform_owned_knowledge_retains_its_read_only_renderer(runtime):
    layout = runtime._runtime_agent_manifests_payload()["presentation"]
    assert owner(layout, "knowledge")["slots"][0]["id"] == "learned_patterns"


def test_package_import_accepts_decorative_metadata_but_not_embedded_layouts():
    from tests.unit.test_package_contracts import service, payload
    packages = service()
    draft = packages.export_experimental(payload())["package"]
    node = draft["graph"]["nodes"][0]
    node["metadata"] = {"ui": {"icon": "metrics"}, "live": True}
    assert packages.import_experimental(draft)["ok"]
    for embedded in ({"ui": {"live": CONTRACT}}, {"live_presentation": {"schema": "live.presentation.v1"}}):
        node["metadata"] = embedded
        assert packages.import_experimental(draft)["draft"] is None


@pytest.mark.parametrize("broken_graph", ["not a graph", "graph: [", None])
def test_restored_layout_does_not_require_present_day_graph(runtime, controller, broken_graph):
    from app.live_presentation import pin_presentation
    pin_presentation(controller)
    saved = controller._state.model_dump_json()
    controller._state = type(controller._state).model_validate_json(saved)
    controller._execution_owner_catalog = None
    if broken_graph is None:
        controller._active_graph_config_path = controller._active_graph_config_path.with_name("absent.yaml")
    else:
        controller._active_graph_config_path.write_text(broken_graph)
    manifest = runtime._runtime_agent_manifests_payload()
    assert manifest["presentation"] == controller._state.run_metadata["live_presentation"]
    assert any(agent["id"] == "vision" for agent in manifest["agents"])
    controller._state.run_metadata["orchestrator_pending_handoff"] = "held"
    controller._state.safe_stop_requested = True
    compact = controller.planning_snapshot()["state"]
    assert compact["setup"]["status"] == "unavailable" and compact["setup"]["blocks"] == []
    assert controller._build_orchestration_plan()["route"] == []
    assert compact["run_metadata"]["live_presentation_id"] == manifest["presentation"]["layout_digest"]
    assert compact["pending_request"]["pending_id"] == "held" and compact["safe_stop_requested"] is True


@pytest.mark.parametrize("owners", [None, [{"id": ["specimen"]}], [{"id": "specimen"}, {}]])
def test_malformed_restored_owners_leave_compact_controls_readable(controller, owners):
    state = controller._state
    state.current_experiment_spec = {"specimen_id": "s1", "printer_test_path": "physical_print"}
    state.safe_stop_requested = True
    state.run_metadata.update(live_presentation_id="damaged", live_presentation={
        "run_id": state.run_id, "owners": owners, "facts": {"printer.physical": True}},
        specimen_execution={"run_id": state.run_id, "loop_id": state.loop_count,
                            "specimen_id": "s1", "state": "running"})
    controller._state = type(state).model_validate_json(state.model_dump_json())
    compact = controller.planning_snapshot()["state"]
    assert compact["safe_stop_requested"] is True
    assert compact["run_metadata"]["live_presentation_facts"] == {}


@pytest.mark.asyncio
async def test_start_freezes_applied_readback_despite_new_setup_graph_resume_and_compaction(runtime, controller, monkeypatch):
    from orchestrator.state import Mode
    block = goal_block(controller)
    store = controller._setup_store()
    proposal = store.propose(block["block_id"], block["revision"], {"research.goal": "Reduce mass"}, "p1")
    await controller.planning_setup_action(action(controller, block, proposal))
    preview = runtime._runtime_agent_manifests_payload()["presentation"]
    assert field(preview, "active_goal")["source"] == "next_run"
    stop = asyncio.Event()
    monkeypatch.setattr(controller, "_run_live_or_test", stop.wait)
    result = await controller.start(mode=Mode.TEST, graph_config_path=controller._active_graph_config_path)
    assert result["ok"]
    try:
        layout = runtime._runtime_agent_manifests_payload()["presentation"]
        assert layout["source"] == "run" and layout["run_id"] == result["run_id"]
        assert field(layout, "active_goal")["value"] == "Reduce mass"
        assert field(layout, "active_goal")["source"] == "applied"
        assert layout["setup_revision"] == controller._state.run_metadata["experimental_setup_snapshot"]["revision"]
        block = goal_block(controller)
        store.propose(block["block_id"], block["revision"], {"research.goal": "Next objective"}, "p2")
        await controller.pause()
        assert (await controller.resume())["ok"]
        controller._compact_planning_runtime_state()
        compact = controller.planning_snapshot()["state"]["run_metadata"]
        assert compact["live_presentation_id"] == layout["layout_digest"]
        assert "live_presentation" not in compact
        controller._active_graph_config_path.write_text("not a graph")
        layout["owners"].clear()
        restored = runtime._runtime_agent_manifests_payload()["presentation"]
        assert restored["layout_digest"] == layout["layout_digest"] and restored["owners"]
        assert field(restored, "active_goal")["value"] == "Reduce mass"
    finally:
        stop.set()
        await controller._run_task


@pytest.mark.asyncio
async def test_planning_start_pins_resolved_facts_before_owner_review(runtime, controller, monkeypatch):
    async def defer(*args, **kwargs):
        return {"status": "deferred"}
    monkeypatch.setattr("app.control.design.review_handoff", defer)
    result = await controller._handoff_planning_to_design(
        goal="Compare designs", constraints={"printer_test_path": "virtual_bridge", "mtc_task": {"task_id": "abc"}})
    assert result["status"] == "deferred"
    layout = runtime._runtime_agent_manifests_payload()["presentation"]
    assert layout["source"] == "run" and layout["setup_revision"] is None
    assert layout["facts"]["printer.physical"] is False and layout["facts"]["motion.policy"] is False
    assert owner(layout, "specimen")["slots"] == []
    assert [s["id"] for s in owner(layout, "manipulation")["slots"]] == ["robot_pose"]


@pytest.mark.parametrize("objective", [
    {"metric": "specific_energy_absorption_J_per_g", "direction": "maximize", "unit": "J/g"}, {},
])
def test_new_boundary_does_not_borrow_prior_objective(runtime, controller, objective):
    from app.live_presentation import pin_presentation
    state = controller._state
    state.current_experiment_objective = {"metric_name": "old_mass", "direction": "minimize", "unit": "g"}
    state.run_metadata["orchestrator_planning_boundary"] = {
        "constraints": {"design_optimization": {"objective": objective}}}
    pin_presentation(controller)
    layout = state.run_metadata["live_presentation"]
    assert "old_mass" not in json.dumps(layout) and "minimize" not in json.dumps(layout)
    if objective:
        assert field(layout, "metric_name")["value"] == "specific_energy_absorption_J_per_g"
        assert field(layout, "metric_name")["unit"] == "J/g"
        assert field(layout, "direction")["value"] == "maximize"
    else:
        assert not {"metric_name", "direction"}.intersection(row["key"] for row in layout["fields"])


def test_current_receipts_only_and_no_secrets_or_asset_urls_in_replay(runtime, controller):
    from app.live_presentation import pin_presentation, valid_layout
    state = controller._state
    space = {"schema": "ax4lab.catalog_domain.v1", "parameter": "spoke_angle_deg",
             "unit": "deg", "bounds": [10, 30], "fixed_parameters": {"tread": 42, "token": "secret"}}
    def receipt(row, *, run=state.run_id, status="applied"):
        return {"receipts": {"bo_agent": {"owner": "bo_agent", "run_id": run, "status": status, "readback": row}}}
    state.run_metadata["experimental_setup_snapshot"] = {"revision": 4, "run_id": state.run_id, "blocks": [
        receipt({"parameter_space": space, "acquisition": "ucb", "misc": "unknown field",
                 "url": "https://private", "password": "secret", "access_code": "secret",
                 "label": "javascript:alert(1)", "extra": "local/file.js"}),
        receipt({"stale": "secret"}, run="not-this-run"),
        receipt({"pending": "secret"}, status="applying"),
    ]}
    state.run_metadata["bo_settings"] = {"acquisition": "ei"}
    pin_presentation(controller)
    layout = state.run_metadata["live_presentation"]
    space["bounds"][0] = 20
    assert layout["coordinates"] == [{"key": "spoke_angle_deg", "unit": "deg", "bounds": [10, 30]}]
    assert field(layout, "tread")["role"] == "fixed" and field(layout, "tread")["unit"] == ""
    assert field(layout, "misc")["value"] == "unknown field"
    assert field(layout, "acquisition")["value"] == "ei" and field(layout, "acquisition")["mismatch"]
    assert not any(s in json.dumps(layout) for s in ("secret", "https:", ".js", "module-assets", "javascript:"))
    assert valid_layout(json.loads(json.dumps(layout)), state.run_id)
    assert not valid_layout(layout, "wrong-run")
    layout["owners"].clear()
    assert not valid_layout(layout, state.run_id)


def test_unknown_slots_are_reserved_and_display_evidence_must_be_current(runtime, controller):
    from app.live_presentation import pin_presentation
    state = controller._state
    state.run_metadata["bo_settings"] = {"parameter_space": {"cell_size_mm": [5, 7],
        "wall_thickness_mm": [0.8, 1.2], "orientation_deg": [25], "novel": [2, 6]}}
    pin_presentation(controller)
    layout = state.run_metadata["live_presentation"]
    assert layout["coordinates"] == [{"key": "cell_size_mm", "bounds": [5, 7], "unit": "mm"},
                                     {"key": "wall_thickness_mm", "bounds": [0.8, 1.2], "unit": "mm"},
                                     {"key": "novel", "bounds": [2, 6], "unit": ""}]
    assert field(layout, "orientation_deg")["role"] == "fixed"
    assert layout["facts"]["printer.physical"] is None
    assert owner(layout, "specimen")["slots"][0]["subscriptions"] == ["printer.monitor"]
    report = {"owner": "vision_agent", "capability": "vision.camera", "status": "ready",
              "run_id": state.run_id, "observed_at": time.time() - 2, "expires_at": time.time() + 60,
              "evidence_refs": ["observation:1"]}
    state.run_metadata["availability_reports"] = {"vision_agent": {"vision.camera": report}}
    def current():
        metadata = controller.planning_snapshot()["state"]["run_metadata"]
        assert metadata["live_presentation_id"] == layout["layout_digest"]
        return metadata["live_presentation_facts"]["vision.available"]
    assert current() is True
    report["status"] = "unavailable"
    assert current() is False
    report["run_id"] = "old-run"
    assert current() is None


def test_scoped_execution_reports_drive_only_their_own_current_display(runtime, controller):
    from app.live_presentation import pin_presentation
    state = controller._state
    state.current_experiment_spec = {"specimen_id": "s1", "printer_test_path": "installed_printer"}
    pin_presentation(controller)
    scope = {"run_id": state.run_id, "loop_id": state.loop_count, "specimen_id": "s1"}
    meta = state.run_metadata
    vision = controller._deps.agent_registry.get_installed("vision_agent")
    item = vision._signal(state=state, signal="pickup_ready", zone_id="bed", value=True, confidence=1,
                          stable_for_ms=100, target_agent="manipulation_agent", status="ready",
                          timestamp=datetime.now(timezone(timedelta(hours=9))).isoformat())
    packet = vision._vision_packet(state=state, specimen={"specimen_id": "s1"}, signals=[item],
                                   evidence_refs=[], decisions=[], ready=True, anomaly=False)
    meta.update(specimen_execution={**scope, "state": "running"},
                manipulation_execution={**scope, "state": "running", "session_id": "m1"},
                vision_signal=packet,
                latest_vision_agent_report={"run_id": state.run_id, "loop_index": state.loop_count + 1,
                                            "camera_health": {"capture_ok": True, "status": "ready"}})
    def evidence():
        return controller.planning_snapshot()["state"]["run_metadata"]["live_presentation_facts"]
    available = evidence()
    for key in ("printer.available", "motion.available", "vision.available"):
        assert available[key] is True
    for expiry in (None, "invalid", "2099-01-01T00:00:00", "2001-01-01T00:00:00Z"):
        meta["vision_signal"] = {**packet, "fresh": True, "expires_at": expiry}
        assert evidence()["vision.available"] is None
    meta["vision_signal"] = packet
    state.current_experiment_spec["specimen_id"] = "s2"
    for key in ("printer.available", "motion.available", "vision.available"):
        assert evidence()[key] is None


@pytest.mark.parametrize("confirmed_off", [False, True])
def test_late_selection_resolves_only_unknown_facts_without_recompiling(runtime, controller, confirmed_off):
    from app.live_presentation import current_facts, pin_presentation
    state = controller._state
    metadata = state.run_metadata
    previous = {"specimen_id": "old", "printer_test_path": "physical_print", "motion_source": "vla"}
    state.current_experiment_spec = previous
    metadata["orchestrator_planning_boundary"] = {
        "previous_spec": previous, "constraints": {"printer_test_path": "virtual_bridge", "mtc_task": {}}
        if confirmed_off else {}}
    pin_presentation(controller)
    pinned = deepcopy(metadata["live_presentation"])
    assert current_facts(state)["printer.physical"] is (False if confirmed_off else None)
    state.current_experiment_spec = {"specimen_id": "new", "printer_test_path": "installed_printer",
                                     "manipulation_strategy": "pi05_lerobot_policy"}
    metadata["specimen_execution"] = {"run_id": state.run_id, "loop_id": state.loop_count,
                                      "specimen_id": "new", "state": "running"}
    compact = controller.planning_snapshot()["state"]["run_metadata"]
    facts = compact["live_presentation_facts"]
    assert facts["motion.policy"] is (not confirmed_off)
    assert facts["printer.physical"] is (not confirmed_off)
    assert (facts["printer.available"] is True) is (not confirmed_off)
    assert bool(owner(pinned, "specimen")["slots"]) is (not confirmed_off)
    assert compact["live_presentation_id"] == pinned["layout_digest"] and pinned == metadata["live_presentation"]
    state.current_experiment_spec["run_id"] = "retired"
    assert current_facts(state)["motion.policy"] is (False if confirmed_off else None)


@pytest.mark.asyncio
async def test_presentation_failure_does_not_cancel_admission(runtime, controller, monkeypatch):
    from orchestrator.state import Mode
    def broken(*args, **kwargs):
        raise RuntimeError("bad display descriptor")
    monkeypatch.setattr("app.live_presentation.build_presentation", broken)
    monkeypatch.setattr(controller, "_run_live_or_test", lambda: asyncio.sleep(0))
    result = await controller.start(mode=Mode.TEST, goal="Reduce mass")
    await controller._run_task
    assert result["ok"]
    assert runtime._runtime_agent_manifests_payload()["presentation"]["source"] == "legacy"
