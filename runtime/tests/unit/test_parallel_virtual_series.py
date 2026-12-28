"""Exercise virtual scheduling independently from the configured language model."""
import asyncio

import pytest

from agents.base_agent import AgentContext
from app.control.contracts import ControllerDeps
from app import virtual_series as series
from app.planning_schedule import virtual_test_schedule
from orchestrator.state import OrchestratorState
from utils.test_mode_execution_profiles import TestModeExecutionProfileStore


def test_virtual_width_is_explicit_and_never_inherited_by_physical_tests(tmp_path):
    message = "Test mode, virtual bridge, 10 specimens total, LHS 4 points then BO 6 points, 2 printers in parallel"
    contract = virtual_test_schedule(message)
    assert contract == dict(specimen_count=10, initial_design_size=4, parallel_printers=2)
    assert not virtual_test_schedule(message + ", physical print")
    assert not virtual_test_schedule(message.replace("virtual bridge", "installed printer"))
    c = Cell(tmp_path)
    assert series.parallel_virtual({**c.spec, **contract}, c._state)
    assert not series.parallel_virtual({**c.spec, **contract, "allow_test_printer_live":True}, c._state)
    assert not series.parallel_virtual({**c.spec, **contract, "execution_policy":{"printer":"execute"}}, c._state)


class Cell:
    def __init__(self, root):
        self._state = OrchestratorState(run_id="test", experiment_id="test")
        profile = TestModeExecutionProfileStore(root/"test.json").resolve("virtual_bridge")
        self.spec = dict(test_mode_profile=profile, printer_test_path="virtual_bridge",
                         test_printer_transport="virtual", execution_policy=profile["execution_policy"])
        self.waits = {2: asyncio.Event(), 4: asyncio.Event()}
        self.accepted = []
        self.active = set()
        ctx = AgentContext(None, None, None, None, None, None, None, owner_current_state=lambda: self._state)
        self._deps = ControllerDeps(None, "orchestrator", ctx, root, {}, {}, {})

    _broadcast_event = None

    _active_safety_sources = lambda self: []
    _closed_loop_static_design_constraints = staticmethod(dict)
    _store_planning_resume_context = lambda self, **kw: None
    _clear_previous_specimen_tail_state = lambda self, name: None
    _append_planning_message = None

    async def _run_planning_design_stage(self, *, cycle_index, **kw):
        if cycle_index > 4:
            assert len(self.accepted) == cycle_index - 1
        self._state.run_metadata["orchestrator_design_contract"] = dict(
            requested_parameters={"cell_size_mm":cycle_index},
            phase="initial_design" if cycle_index <= 4 else "acquisition",
            initial_design=dict(target=4, points=[dict(status="planned")]))
        return {**self.spec, "specimen_id":str(cycle_index), "cell_size_mm":float(cycle_index),
                "wall_thickness_mm":.8, "gyroid_parameterization":"wall_cell_v1"}

    async def _run_planning_specimen_stage(self, spec, *, defer_wait):
        assert self._deps.agent_context.owner_current_state() is self._state
        n = int(spec["specimen_id"])
        printer = spec["printer_profile_id"]
        assert defer_wait and printer not in self.active
        self.active.add(printer)
        if n in self.waits:
            assert len(self.active) == 2
            self.waits[n].set()
        elif n < 4:
            await self.waits[n+1].wait()
        else:
            assert len(self.active) == 1
        self.active.remove(printer)
        return dict(specimen=dict(printer_path="virtual_bridge", specimen_id=str(n),
                                  selected_printer={"profile_id":printer}, printer_prepare_status="VIRTUAL_BAMBU_READY"))

    async def _finish_planning_specimen(self, spec, packet, completion):
        assert spec["specimen_id"] == packet["specimen_id"]

    async def _run_planning_loop_tail(self, spec, *, cycle_index, total_cycles):
        assert self._state.run_metadata["orchestrator_design_contract"]["requested_parameters"]["cell_size_mm"] == cycle_index
        self.accepted.append(cycle_index)
        return dict(ok=True, decision="continue" if cycle_index < total_cycles else "stop",
                    planned_final_stop=cycle_index == total_cycles)

    async def emit_runtime_event(self, **event):
        assert event["payload"]["completed"] == len(self.accepted)


@pytest.mark.asyncio
async def test_parallel_lhs_and_observation_dependent_bo(tmp_path, monkeypatch):
    cell = Cell(tmp_path)
    monkeypatch.setattr(series, "_routes", lambda _: [dict(printer=side, station=side) for side in ("left","right")])
    first = await cell._run_planning_design_stage(cycle_index=1)
    outcome = await asyncio.wait_for(series.run(cell, first, {}, 10), timeout=3)
    assert outcome["planned_final_stop"]
    assert cell.accepted == list(range(1,11))
    assert all(event.is_set() for event in cell.waits.values())
    items = cell._state.run_metadata["specimen_pipeline"]["items"]
    assert all(r["parameters"]["gyroid_parameterization"] == "wall_cell_v1" for r in items)
    assert [r["printer"] for r in items] == ["left","right"]*5


def test_second_lane_uses_own_harness_state_and_follows_parent_stop(tmp_path):
    cell = Cell(tmp_path)
    peer = series._second_lane(cell, cell._state)
    assert peer._state is not cell._state
    assert peer._deps.agent_context.owner_current_state() is peer._state
    assert cell._deps.agent_context.owner_current_state() is cell._state
    cell._state.stop_requested = True
    assert peer._deps.agent_context.owner_current_state() is None


@pytest.mark.parametrize("profile", ["rebot_b601_rs", "rebot_b601_rs_quest"])
def test_explicit_virtual_rollout_uses_simulator_on_native_profile(tmp_path, monkeypatch, profile):
    from device_bridges.lerobot import rebot_native
    from tests.unit.test_lerobot_bridge import _bridge
    bridge = _bridge(tmp_path)
    bridge.config.profiles[profile] = {**bridge.config.profiles["fake_omx_ai"], "profile_id":profile}
    bridge._selected_profile_id = profile

    def forbidden(*args, **kwargs):
        pytest.fail("A virtual motion session touched the native runtime")

    for name in ("start", "stop", "status"):
        monkeypatch.setattr(rebot_native, name, forbidden)
    monkeypatch.setattr(bridge, "_cleanup_lerobot_processes", forbidden)
    request = dict(runtime_mode="test", mode="test", virtual_bridge_simulation=True, profile_id=profile, rollout_linear_enabled=True)
    result = bridge.rollout_start(request)
    assert result["ok"] and result["mode"] == "test" and result["virtual_bridge_simulation"]
    assert not result.get("pid") and result["status"] == "POLICY_ACTIVE"
    query = dict(profile_id=profile, session_id=result["session_id"], runtime_mode="test")
    assert bridge.rollout_status(query)["status"] == "POLICY_ACTIVE"
    assert bridge.rollout_stop(query)["status"] == "STOPPED"
    assert not bridge._virtual_motion_request({**request, "runtime_mode":"live"})
    assert not bridge._virtual_motion_request({"runtime_mode":"test", "profile_id":profile})


def test_new_specimen_cannot_consume_previous_clearance_or_compression(tmp_path):
    from app.control.cycles import CycleContracts
    cell = Cell(tmp_path)
    meta = cell._state.run_metadata
    meta.update(specimen_result={"specimen_id": "a"}, utm_clear_next_stage="analysis",
                utm_clear_execution={"success": True}, utm_data_ready={"specimen_id": "a"},
                equipment_result={"specimen_id": "a"}, manipulation_execution={"specimen_id": "a"},
                latest_utm_completion_artifact={"path": "evidence"}, bo_initial_design={"completed": 1})
    CycleContracts._clear_previous_specimen_tail_state(cell, "a")
    assert meta["utm_clear_next_stage"] == "analysis"
    CycleContracts._clear_previous_specimen_tail_state(cell, "b")
    assert not set(meta).intersection({"utm_clear_next_stage", "utm_clear_execution", "utm_data_ready",
                                       "equipment_result", "manipulation_execution"})
    assert meta["latest_utm_completion_artifact"]["path"] == "evidence"
    assert meta["bo_initial_design"]["completed"] == 1


@pytest.mark.asyncio
async def test_restored_virtual_tail_keeps_pending_second_printer(tmp_path, monkeypatch):
    from orchestrator.state import Stage
    cell = Cell(tmp_path)
    routes = [dict(printer=side, station=side) for side in ("left", "right")]
    monkeypatch.setattr(series, "_routes", lambda _: routes)
    specs = [await cell._run_planning_design_stage(cycle_index=n) for n in (1, 2)]
    cell._state.current_experiment_spec = specs[0]
    rows = [dict(n=i+1, route=routes[i], status="testing" if not i else "ready", spec=spec,
                 timing={}, design={}, packet=dict(specimen_id=str(i+1))) for i, spec in enumerate(specs)]
    saved = dict(run_id=cell._state.run_id, rows=rows, pending={2: dict(cell._state.run_metadata)},
                 stage=Stage.MANIPULATION)
    stages = []

    async def tail(spec, *, cycle_index, resume_stage=None, **kwargs):
        stages.append((spec["specimen_id"], resume_stage))
        cell.accepted.append(cycle_index)
        return dict(ok=True, decision="continue" if cycle_index == 1 else "stop",
                    planned_final_stop=cycle_index == 2)

    cell._run_planning_loop_tail = tail
    result = await series.run(cell, None, {"parallel_printers": 2}, 2, checkpoint=saved)
    assert result["planned_final_stop"]
    assert stages == [("1", Stage.MANIPULATION), ("2", None)]
    assert cell._state.run_metadata["specimen_pipeline"]["completed"] == 2


def test_second_lhs_pair_uses_the_initial_design_view():
    from app.bootstrap import load_runtime
    from experiments.specimen_queue import independent_slot

    controller = load_runtime()
    settings = controller._normalize_test_mode_constraints(
        controller._default_test_constraints({}),
        {"design_optimization": {"initial_design": {"sampler": "latin_hypercube", "size": 4, "seed": 7}}},
    )
    publish = controller._publish_orchestrator_design_contract
    publish(settings, cycle_index=1, total_cycles=10)
    meta = controller._state.run_metadata
    points = meta["orchestrator_design_contract"]["initial_design"]["points"]
    for point, status in zip(points, ("measured", "measured", "next", "planned"), strict=True):
        point["status"] = status
    meta.update(
        specimen_pipeline=dict(limit=10, width=2, completed=2),
        next_design_request=dict(constraints=points[2]["parameters"]),
        bo_agent=dict(optimization_phase="initial_design", visualization={},
                      initial_design=dict(target=4, completed=2, next_index=3),
                      lhs_visualization=dict(initial_design=dict(points=points))),
    )
    publish(settings, cycle_index=3, total_cycles=10)
    contract = meta["orchestrator_design_contract"]
    assert independent_slot(contract, 3)
    assert not independent_slot(contract, 4)


@pytest.mark.asyncio
async def test_two_printers_fill_free_lane_from_actual_botorch_proposals(tmp_path, monkeypatch):
    """Exercise the real LHS, GP and Design contract with deterministic test measurements."""
    from agents.bo.agent import BOAgent
    from orchestrator.state import Stage, Mode
    from tests.unit.test_bo_agent import _CtxStub, _add_completed_lhs_observations
    from tests.unit.test_specimen_queue import owner, initial

    ctx = _CtxStub()
    ctx.artifact_run_root = tmp_path
    measured = []
    released = {n: asyncio.Event() for n in range(1, 11)}
    started = {n: asyncio.Event() for n in range(1, 11)}
    phases = []

    class RollingCell(Cell):
        async def _run_planning_design_stage(self, *, cycle_index, **kw):
            controller = owner(tmp_path)
            controller._state = self._state
            n = cycle_index
            spec = controller._publish_orchestrator_design_contract(initial(), cycle_index=n, total_cycles=10)
            m = self._state.run_metadata
            phases.append(m["orchestrator_design_contract"]["phase"])
            if n >= 3:
                assert len(measured) == n - 2
                req = m["next_design_request"]
                assert req["lookahead"] == dict(ordinal=n, pending_specimen_ids=[str(n-1)])
                assert req["candidate_id"] == f"bo-candidate-{n:03d}"
                assert spec["cell_size_mm"] == req["constraints"]["cell_size_mm"]
                assert spec["wall_thickness_mm"] == req["constraints"]["wall_thickness_mm"]
                spec.update(req["constraints"])
            else:
                spec.update(m["orchestrator_design_contract"]["initial_design"]["points"][n-1]["parameters"])
            return {**self.spec, **spec, "specimen_id": str(n)}

        async def _run_planning_specimen_stage(self, spec, *, defer_wait):
            n = int(spec["specimen_id"])
            printer = spec["printer_profile_id"]
            assert printer not in self.active
            self.active.add(printer)
            started[n].set()
            if n > 1:
                await released[n-1].wait()
            self.active.remove(printer)
            return dict(specimen=dict(printer_path="virtual_bridge", specimen_id=str(n),
                                      selected_printer={"profile_id":printer}))

        async def _run_planning_loop_tail(self, spec, *, cycle_index, total_cycles, pending_design=None):
            n = cycle_index
            if pending_design is not None:
                await pending_design
            if n < total_cycles:
                await started[n+1].wait()
            s = self._state
            assert s.run_metadata["orchestrator_design_contract"]["cycle_index"] == n
            assert s.loop_count == len(measured) == n-1
            s.stage = Stage.BO
            _add_completed_lhs_observations(s, count=1)
            observation = s.experiment_evaluations[-1]
            observation.update(evaluation_id=f"observation-{n}", candidate_id=str(n),
                               objective_score=.25 + spec["wall_thickness_mm"] / spec["cell_size_mm"])
            observation["objective"]["constraints"] = {
                k: spec[k] for k in BOAgent.DEFAULT_PARAMETER_SPACE if k in spec}
            measured.append((spec["cell_size_mm"], spec["wall_thickness_mm"]))
            result = await BOAgent()._run_task(s, ctx, settings=s.run_metadata["bo_settings"])
            assert result.success, result.summary
            bo = result.data["bo_result"]
            if 3 <= n <= 8:
                trace = bo["benchmark"]["strategies"]["bo"]["surrogate_trace"][0]
                assert trace["acquisition_class"] == "qLogExpectedImprovement"
                assert trace["model"]["pending_count"] == 1
                assert trace["model"]["training_count"] == n
                assert bo["visualization"]["acquisition"]["name"] == "qEI"
                assert min(bo["visualization"]["acquisition"]["value"]) >= 0
            if n == 9:
                assert bo["optimization_phase"] == "awaiting_observations"
            if n == 10:
                assert bo["optimization_phase"] == "final_report"
                assert "next_design_request" not in s.run_metadata
            released[n].set()
            self.accepted.append(n)
            return dict(ok=True, decision="continue" if n < 10 else "stop", planned_final_stop=n == 10)

    cell = RollingCell(tmp_path)
    cell._state.mode = Mode.TEST
    cell._state.run_metadata.update(
        planning_cycle_contract=dict(schema="planning_cycle_contract.v1", total_cycles=10, mode="test"),
        bo_settings=dict(strategy="bo", bo_backend="botorch", acquisition="expected_improvement",
                         initial_design_size=4, random_seed=7, num_restarts=2, raw_samples=16))
    monkeypatch.setattr(series, "_routes", lambda _: [dict(printer=p, station=p) for p in ("left","right")])
    first = await cell._run_planning_design_stage(cycle_index=1)
    result = await asyncio.wait_for(series.run(cell, first, {}, 10), timeout=60)
    assert result["planned_final_stop"] and len(set(measured)) == 10
    assert phases == ["initial_design"] * 4 + ["acquisition"] * 6
    assert cell.accepted == list(range(1,11))
