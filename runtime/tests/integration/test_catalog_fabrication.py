"""Reviewed series -> real Design Workspace -> SPC materialization, closed at the artifact boundary."""

from copy import deepcopy
from types import SimpleNamespace

from agents.specimen.agent import SpecimenMakingAgent
from app import workcell_review
from app.specimen_pipeline import pin
from experiments import device_selection, support_free
from experiments.specimen_queue import Queue
from tests.integration.test_design_workspace_agent import (
    DESIGN_MODULE,
    context as context,
    state_for,
)
from tests.integration.test_supplied_workcell import FixtureCell
from tests.unit.test_bambu_existing_specimen import fleet as fleet
from tests.unit.test_catalog_series import series
from tests.unit.test_paired_pickup import pair as pair, offer
from tests.unit.test_support_free_pickup import setup
from utils import equipment_profiles
from workspaces.design.series import preview


def reviewed(context, fleet, monkeypatch, *, paired=False):
    state, view, cell = offer(fleet) if paired else setup(fleet)
    defaults = dict(
        printer_profile="bambulab_x2d_pla_0p4_nozzle",
        material="PLA",
        nozzle_diameter_mm=0.4,
        layer_height_mm=0.2,
        slicer_profile_hint="0.2mm_quality",
        storage="sdcard",
        printer_selection=state.current_experiment_spec["printer_selection"],
        specimen_placement={"mode": "auto", "center_x_mm": 128.0, "center_y_mm": 128.0},
        max_print_time_min=120,
        top_cap_enabled=True,
        bottom_cap_enabled=True,
        skin_thickness_mm=0.8,
        start_immediately_live=True,
    )
    owner = FixtureCell(state, fleet)
    owner._paths = context.paths
    owner._planning_session_id = "fixture"
    owner._validated_printer_defaults = lambda **kw: deepcopy(defaults)
    owner._setup_store = lambda: SimpleNamespace(
        proposal=lambda i: dict(
            status="confirmed",
            target="next_run",
            values=state.run_metadata["experimental_setup_source"]["settings"],
        )
    )
    monkeypatch.setattr(device_selection, "selection", lambda root: deepcopy(view["devices"]))
    monkeypatch.setattr(equipment_profiles, "is_qm_profile", lambda key, root: key == "press")
    values = series()
    values["specimen_series"].pop()
    c = owner._planning_start_readiness(
        goal=state.active_goal, constraints=values, include_history=False
    )["constraints"]
    view["specimen_series"] = preview(c, owner._paths.memory_root)
    if not paired:
        support_free.offer(view, "bench")
    cell["schedule"] = workcell_review.schedule(view, 2, 2 if paired else 1, True)
    cell[support_free.KEY] = support_free.review(view, cell, paired=paired)
    inputs = owner._reviewed_run_inputs(c, cell)
    boundary = {
        "key": "run:planning-design:mixed",
        "workcell_review_required": True,
        "constraints": deepcopy(inputs),
    }
    state.run_metadata["orchestrator_planning_boundary"] = boundary
    support_free.bind(state, boundary, cell)
    owner._run_workcell = (boundary["key"], deepcopy(cell))
    owner._recovered_workcell = None
    assert owner._bind_planning_cycle_contract(inputs) == 2
    return owner, cell, inputs


def test_admitted_catalog_inputs_preserve_schedule_and_budget(fleet, monkeypatch, tmp_path):
    owner, cell, inputs = reviewed(
        SimpleNamespace(paths=SimpleNamespace(memory_root=tmp_path)), fleet, monkeypatch
    )
    for ordinal in [1, 2]:
        owner._state.loop_count = ordinal - 1
        prepared = owner._publish_orchestrator_design_contract(
            deepcopy(inputs), cycle_index=ordinal, total_cycles=2
        )
        contract = owner._state.run_metadata["orchestrator_design_contract"]
        assert contract["specimen_series_sha256"] == cell["schedule"]["specimen_series_sha256"]
        assert contract["geometry_request"]["geometry_id"] == (
            "simple_cubic" if ordinal == 1 else "schwarz_p"
        )
        assert "specimen_series" not in prepared
        assert prepared["print"]["start_immediately"] and not prepared["ejection"]["enabled"]


async def test_reviewed_catalog_can_prepare_both_real_artifacts_on_the_same_printer(
    context, fleet, monkeypatch
):
    await materialize(context, fleet, monkeypatch, paired=False)


async def test_reviewed_catalog_on_independent_printers(context, pair, monkeypatch):
    await materialize(context, pair, monkeypatch, paired=True)


async def materialize(context, fleet, monkeypatch, *, paired):
    from mcp_tools.tool_registry import ToolRegistry
    from device_bridges.printer_fleet.bridge import printer_run_inputs, printer_run_scope

    import asyncio
    from device_bridges.printer_fleet import bridge
    from mcp_tools.experiment_tools import register_experiment_tools
    from mcp_tools.printer_tools import register_printer_tools
    from app.specimen_pipeline import validate_packet

    owner, cell, inputs = reviewed(context, fleet, monkeypatch, paired=paired)
    trace = []
    if paired:

        def transport(manager, profile, payload, **kwargs):
            if payload.get("health_only"):
                return dict(
                    ok=True,
                    observed_job_state="IDLE",
                    selected_printer={"profile_id": profile.profile_id},
                    mqtt_snapshot={"ok": True, "state_age_sec": 0},
                )
            trace.append(
                (
                    profile.profile_id,
                    manager.autoejection_config().finish_action,
                    payload["experiment_spec"]["mtc_task"]["task_id"],
                )
            )
            return dict(
                ok=True,
                status="PRINT_STARTED",
                print_result={
                    "published": True,
                    "post_publish_status": {
                        "task_id": "test-" + profile.profile_id,
                        "status": "running",
                    },
                },
            )

        monkeypatch.setattr(bridge.PrinterDeviceBridgeManager, "_prepare_bambu", transport)
        monkeypatch.setattr(
            bridge.PrinterDeviceBridgeManager,
            "from_devices_config",
            classmethod(lambda *args, **kw: fleet),
        )
        registry = ToolRegistry()
        register_experiment_tools(registry)
        register_printer_tools(registry)
        owner._bound_printer = lambda assignment: fleet
    state = owner._state
    tools = context.tools.call

    def allow_artifact(name, payload=None):
        if name == "artifact.create_specimen_handoff":
            return ToolRegistry.call(context.tools, name, payload)
        return tools(name, payload)

    monkeypatch.setattr(context.tools, "call", allow_artifact)
    queue = Queue(owner._paths.memory_root, state, cell["schedule"])
    ids = set()
    for ordinal in [1, 2]:
        state.loop_count = ordinal - 1
        prepared = owner._publish_orchestrator_design_contract(
            deepcopy(inputs), cycle_index=ordinal, total_cycles=2
        )
        contract = state.run_metadata["orchestrator_design_contract"]
        design = state_for(contract["geometry_request"], manufacturing_constraints=prepared)
        design.run_id, design.experiment_id, design.loop_count = (
            state.run_id,
            state.experiment_id,
            state.loop_count,
        )
        design.run_metadata["orchestrator_design_contract"] = deepcopy(contract)
        design.current_experiment_spec = {"constraints": deepcopy(prepared)}
        result = await DESIGN_MODULE.factory().run(design, context)
        assert result.success, result.summary
        selected = result.data["experiment_spec"]
        route = cell["schedule"]["routes"][ordinal - 1 if paired else 0]
        spec = owner._build_planning_spec(base_spec=selected, constraints=prepared)
        state.current_experiment_spec = spec = pin(spec, route)
        queue._verify_catalog_slot(spec, ordinal)
        assert spec["geometry_receipt"] == selected["geometry_receipt"]
        assert spec["printer_profile_id"] == route["printer"] and spec["mtc_task"] == route["task"]
        if paired:
            assert owner._route_available(spec, route)
            queue.reserve(spec, route, {}, optimized=False)
        support_free.validate(state, spec, route["printer"], preparing=True)
        ready = await SpecimenMakingAgent()._prepare_fabrication_async(state, context)
        assert isinstance(ready, dict), ready.summary
        printer = ready["printer_payload"]
        with printer_run_scope(state, printer_run_inputs(state)):
            assert support_free.matches(printer["experiment_spec"])
            assert printer_run_inputs(state)[1] == route["printer"]
            if paired:
                response = await asyncio.to_thread(
                    registry.call, "experiment.evaluate", ready["evaluation_payload"]
                )
                payload = response["bridge_result"]
                assert payload["ok"], (payload.get("failure_code"), payload.get("message"))
                assert payload["device_assignment"]["printer_profile_id"] == route["printer"]
                result = SpecimenMakingAgent()._finalize_fabrication(
                    state,
                    ready,
                    dict(
                        specimen_decision=dict(status="accepted", reason="Fixture only"),
                        experiment_response=response,
                    ),
                )
                assert result.success, result.summary
                packet = result.data["specimen_result"]
                validated = validate_packet(state, queue.rows()[-1]["spec"], route, packet)
                queue.move(ordinal, "printing", spec=validated, packet=packet)
        assert printer["stl_path"] == selected["geometry_result"]["stl_path"]
        assert printer["print"]["start_immediately"] and not printer["ejection"]["enabled"]
        assert spec["specimen_id"] not in ids
        ids.add(spec["specimen_id"])
    assert len(ids) == 2 and not any(n == "printer.prepare" for n, _ in context.tools.calls)
    if paired:
        assert trace == [
            ("bench", "lower_bed", "printer-scale-utm-left"),
            ("peer", "lower_bed", "printer-scale-utm-right"),
        ]
        assert [row["status"] for row in queue.rows()] == ["printing", "printing"]
