"""Live queue and actual publication fence with offline device transports."""

import asyncio
from types import SimpleNamespace

import pytest

from agents.base_agent import AgentContext
from agents.bo.agent import BOAgent
from app import specimen_pipeline as pipeline
from app.control.contracts import ControllerDeps
from app.workcell_timing import display_pipeline
from device_bridges.printer_fleet import dispatch
from experiments import transfer_mass
from experiments.specimen_queue import Queue, publication_allowed
from experiments.workcell import Workcell
from orchestrator import workcell_scheduler
from orchestrator.state import Stage
from orchestrator.step_receipt import StepReceipt
from tests.unit.test_bambu_existing_specimen import fleet  # noqa: F401
from tests.unit.test_bo_agent import _add_completed_lhs_observations, _CtxStub
from tests.unit.test_serial_service import rig  # noqa: F401
from tests.unit.test_specimen_queue import OutOfOrder, initial, owner, specimen
from tests.unit.test_workcell_coordination import SETTINGS
from utils.utm_clear_cycle import scope


class LiveCell(OutOfOrder):
    """Complete printer 2 first. Use the installed journal, claims and measurement tickets."""

    _broadcast_event = _append_planning_message = None

    def __init__(self, root, count=10):
        super().__init__(root, count=count)
        self.cell = Workcell(root)
        ctx = AgentContext(
            None, None, None, None, None, None, None, owner_current_state=lambda: self._state
        )
        self._deps = ControllerDeps(
            None, "orchestrator", ctx, root, {}, {"workcell_scheduling": SETTINGS}, {}
        )
        self._state.run_metadata.update(
            planning_cycle_contract={
                "schema": "planning_cycle_contract.v1",
                "total_cycles": count,
                "mode": "live",
            },
            bo_settings={
                "strategy": "bo",
                "bo_backend": "botorch",
                "acquisition": "expected_improvement",
                "initial_design_size": 4,
                "random_seed": 7,
                "num_restarts": 2,
                "raw_samples": 16,
            },
        )
        self.measurements = []
        self.trace = []

    def _route_available(self, first, route):
        return not self.cell.busy(route["printer"], route["station"])

    async def _run_planning_design_stage(self, *, cycle_index, **kw):
        builder = owner(self._paths.memory_root)
        builder._state = self._state
        design = builder._publish_orchestrator_design_contract(
            initial(), cycle_index=cycle_index, total_cycles=self.plan["limit"]
        )
        params = self._state.run_metadata["orchestrator_design_contract"]["requested_parameters"]
        return {
            **design,
            **params,
            **specimen(cycle_index),
            "gyroid_parameterization": "wall_cell_v1",
            "cas_scale": {"profile_id": "scale"},
            "experiment_devices": {"robot": "arm", "utm": "press"},
        }

    async def _run_planning_specimen_stage(self, spec, *, defer_wait):
        result = await super()._run_planning_specimen_stage(spec, defer_wait=defer_wait)
        packet = result["specimen"]
        binding = packet["device_assignment"]
        printer = binding["printer_profile_id"]
        binding.update(resource=printer, camera_key="wrist", revision="r1")
        action = binding["action"]
        assert self.cell.reserve(action, binding)["dispatch"]
        stub = SimpleNamespace(
            memory_root=self._paths.memory_root,
            fleet_selection=lambda: (SimpleNamespace(profile_id=printer), None),
            health=lambda payload: {
                "ok": True,
                "selected_printer": {"profile_id": printer},
                "observed_job_state": "IDLE",
                "mqtt_snapshot": {"ok": True, "state_age_sec": 0},
            },
        )
        assert dispatch.ready_before_effect(stub, binding)
        assert not publication_allowed(self._paths.memory_root, action, "wrong-printer")
        self.cell.record(action, {"task_id": packet["print_job_id"]})
        return result

    async def _await_specimen_printer_completion_before_vision(self, spec, packet):
        result = await super()._await_specimen_printer_completion_before_vision(spec, packet)
        binding = packet["device_assignment"]
        self.cell.reconcile(
            binding["action"],
            {"resource": binding["resource"], "task_id": result["task_id"], "terminal": True},
        )
        return result

    async def _run_planning_loop_tail(
        self, spec, *, cycle_index, total_cycles, printer_release=None
    ):
        s, memory = self._state, self._paths.memory_root
        current = s.loop_count + 1
        s.stage = Stage.MANIPULATION
        self.events.append(("load", current))
        if printer_release:
            printer_release.before(Stage.MANIPULATION)
            await asyncio.sleep(0)
        ticket = self.cell.begin(s, "manipulation")
        self.cell.finish(ticket, "completed")
        s.stage = Stage.EQUIPMENT
        if printer_release:
            printer_release.before(Stage.EQUIPMENT)
            printer_release.measuring({**ticket, "operation": "measure", "loop_id": -1})
            assert not printer_release.committed
        proof = dict(
            scope(s),
            detected=True,
            evidence_path="fixture",
            rollout_stopped=True,
            session_id="test",
        )
        s.run_metadata["utm_verifications"] = dict(
            scope(s), verification_1={"confirmed": True, "evidence": proof}
        )
        receipt = StepReceipt(s, "equipment", self._paths, memory / s.run_id)
        receipt.start()
        self.events.append(("measure", current))
        if printer_release:
            printer_release.measuring(receipt.ticket)
            printer_release.measuring(receipt.ticket)
            await printer_release.settle()
            assert s.current_experiment_spec == spec and s.loop_count + 1 == current
            assert {"utm_platen", "scale:scale", "robot:arm", "utm:press"} <= set(
                self.cell.occupied()
            )
            self.cell.confirm_transfer(s)  # repeat checks never reclaim a handed-off pickup
        receipt.end("completed")
        self.events.append(("clear", current))
        # Emulate a completed removal on an isolated database.
        with self.cell.transaction() as db:
            db.execute("DELETE FROM cell_owners")
        s.run_metadata["fixture_release"] = dict(scope(s), released=True)
        self.measurements.append(current)
        self.first_done.set()
        s.stage = Stage.BO
        _add_completed_lhs_observations(s, count=1)
        result = s.experiment_evaluations[-1]
        result.update(
            evaluation_id=f"m-{current}",
            candidate_id=str(current),
            objective_score=1 + spec["wall_thickness_mm"] / spec["cell_size_mm"],
        )
        result["objective"]["constraints"] = {
            k: spec[k] for k in BOAgent.DEFAULT_PARAMETER_SPACE if k in spec
        }
        ctx = _CtxStub()
        ctx.artifact_run_root = memory
        answer = await BOAgent()._run_task(s, ctx, settings=s.run_metadata["bo_settings"])
        assert answer.success, answer.summary
        bo = answer.data["bo_result"]
        if bo.get("optimization_phase") == "acquisition":
            model = bo["benchmark"]["strategies"]["bo"]["surrogate_trace"][0]["model"]
            self.trace.append((model["training_count"], model["pending_count"]))
        return {"ok": True, "decision": "continue"}

    async def run(self):
        first = await self._run_planning_design_stage(cycle_index=1)
        return await pipeline.run(self, self.plan, first, {})


def offline(monkeypatch):
    monkeypatch.setattr(dispatch, "revision", lambda *_: "r1")
    monkeypatch.setattr(transfer_mass, "require", lambda *_: {"mass_g": 30})
    monkeypatch.setattr(
        "agents.manipulation.saved_task.placement_context",
        lambda *_: {"ready_for_utm_snapshot": True},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["release", "await_result", "printer_input"])
async def test_live_handoff(tmp_path, monkeypatch, decision):
    async def choose(worker, facts):
        return {**facts, "choice": "release" if decision == "printer_input" else decision}

    offline(monkeypatch)
    from agents.bo import agent

    decide = agent.run_bo_decision

    async def offline_decision(**kwargs):
        return await decide(**{**kwargs, "virtual_test": True})

    monkeypatch.setattr(agent, "run_bo_decision", offline_decision)
    monkeypatch.setattr(workcell_scheduler, "choose", choose)
    cell = LiveCell(tmp_path, 10 if decision == "release" else 3)
    if decision == "printer_input":
        original = LiveCell._run_planning_specimen_stage

        async def prompt(self, spec, *, defer_wait):
            if spec["specimen_id"] == "piece-3" and self is not cell:
                return {
                    "pending": True,
                    "specimen": {
                        "specimen_id": "piece-3",
                        "requires_operator_input": True,
                        "input_request": {"type": "printer_assignment"},
                        "tool_result": {
                            "status": "waiting",
                            "failure_code": "PRINTER_ASSIGNMENT_UNAVAILABLE",
                            "published": False,
                            "will_publish": False,
                        },
                    },
                }
            return await original(self, spec, defer_wait=defer_wait)

        monkeypatch.setattr(LiveCell, "_run_planning_specimen_stage", prompt)
    result = await cell.run()
    if decision == "printer_input":
        s = cell._state
        assert result["decision"] == "pending_operator_input" and s.is_paused
        assert (
            cell.measurements == [2]
            and s.run_metadata["pending_specimen_input"]["specimen_id"] == "piece-3"
        )
        assert s.run_metadata["_planning_resume_context"]["cycle_index"] == 3
        s.is_paused = False
        result = await pipeline.run(
            cell, cell.plan, s.current_experiment_spec, {}, retry_input=True
        )
        assert cell.events.count(("send", 3, "450")) == 1
    assert result["decision"] == "complete"
    data = cell._state.run_metadata
    view = display_pipeline(cell._state, data["specimen_pipeline"])
    assert not view.get("virtual") and view["completed"] == cell.plan["limit"]
    assert view["coordination"]["equipment"] == {"testing": None, "released": None, "printers": {}}
    rows = Queue(tmp_path, cell._state, cell.plan).rows()
    assert cell.measurements[0] == 2
    assert len({r["spec"]["specimen_id"] for r in rows}) == cell.plan["limit"]
    if decision == "release":
        assert [r["phase"] for r in view["coordination"]["decisions"]] == ["LHS"] * 2 + ["BO"] * 6
        assert cell.trace == [(i, 2) for i in range(2, 8)]
        for n, current in enumerate(cell.measurements[:-2], 3):
            source = rows[current - 1]
            assert rows[n - 1]["refill_of"] == source["handoff"]
            publish = cell.events.index(("send", n, source["route"]["printer"]))
            assert (
                cell.events.index(("measure", current))
                < publish
                < cell.events.index(("clear", current))
            )
    elif decision == "await_result":
        assert not any(row.get("handoff") for row in rows)
        assert cell.events.index(("send", 3, "450")) > cell.events.index(("clear", 2))


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_verified_handoff_keeps_shared_cell_and_fences_interrupted_slice(
    fleet,  # noqa: F811
    rig,  # noqa: F811
    monkeypatch,
    tmp_path,
):
    from tests.integration.test_supplied_workcell import compress, deliver, dispose

    state, ctx, cell = await deliver(fleet, rig, monkeypatch)
    spec = state.current_experiment_spec
    route = spec["fabrication_route"]
    right = {**route, "printer": "other", "station": "printer_right"}
    queue = Queue(fleet.memory_root, state, {"limit": 3, "width": 2, "routes": [route, right]})
    queue.reserve(spec, route, {})
    queue.move(1, "printing", packet=state.run_metadata["specimen_result"])
    queue.move(1, "ready")
    queue.reserve(specimen(2), right, {})
    queue.move(2, "printing")
    queue.move(1, "testing")
    ticket = {**scope(state), "operation": "measure", "id": "unissued"}
    assert not queue.handoff(ticket, route, 3)
    assert "printer_left" in cell.occupied()
    with pytest.raises(RuntimeError):
        queue.reserve(specimen(3), route, {})
    await compress(state, ctx, cell, tmp_path, monkeypatch)
    with cell.transaction() as db:
        ticket["id"] = db.execute("SELECT id FROM cell_steps WHERE operation='measure'").fetchone()[
            0
        ]
    assert not queue.handoff(ticket, right, 3)
    assert queue.handoff(ticket, route, 3)
    assert not queue.handoff(ticket, route, 3)
    assert "printer_left" not in cell.occupied() and "utm_platen" in cell.occupied()
    queue.reserve(specimen(3), route, {}, refill_of=ticket["id"])
    action = {"run_id": state.run_id, "cycle": 2, "specimen_id": "piece-3"}
    assert publication_allowed(fleet.memory_root, action, route["printer"])
    queue.interrupt_refill(3, ticket["id"])
    assert not publication_allowed(fleet.memory_root, action, route["printer"])
    await dispose(state, ctx, cell, monkeypatch, tmp_path)


@pytest.mark.asyncio
async def test_queued_camera_only_runs_in_the_foreground(tmp_path, monkeypatch):
    from copy import copy
    from unittest.mock import AsyncMock

    from app import workcell_camera as camera
    from tests.unit.test_workcell_camera import make
    from utils import vision_cycle_runtime as vision

    controller, loop, gate = make()
    controller._deps = SimpleNamespace(agent_context=None)
    peer = copy(controller)
    peer._state = controller._state.model_copy(deep=True)
    request = gate["binding"]["vision_preparation"]
    monkeypatch.setattr("app.resume_routing._guardian_resume_hold", lambda c: False)
    monkeypatch.setattr(camera, "plan_cycle_vision_runtime", lambda *_: request)
    restart = AsyncMock()
    monkeypatch.setattr(vision, "prepare_cycle_vision_runtime", restart)
    camera.defer(peer, request)
    restart.assert_not_awaited()
    loop._module_approval_ready = AsyncMock(return_value=False)
    loop._agent_name_for_stage = lambda stage: "design_agent"
    loop._module_runtime_payload = lambda stage: {}
    loop._vision_preparation_approval = lambda: gate["approval_id"]
    loop._run_dir = lambda: tmp_path
    await camera.prepare_queued(controller, peer._queued_camera)
    restart.assert_awaited_once()
    assert restart.await_args.args[0] is controller._state and gate["status"] == "approved"
