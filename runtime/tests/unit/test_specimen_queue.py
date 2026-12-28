"""Reviewed queues keep printer work independent and serialize dependent decisions."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agents.bo.agent import BOAgent
from app import specimen_pipeline as pipeline
from app.controller import MainController
from experiments.specimen_queue import Queue, publication_allowed
from orchestrator.state import Mode, OrchestratorState


def state():
    return OrchestratorState(run_id="series", experiment_id="ex", mode=Mode.LIVE)


def plan(limit=3, width=2):
    return dict(limit=limit, width=width, routes=[
        dict(printer=tag, station="station-" + tag, camera="wrist", task=dict(task_id="task-" + tag))
        for tag in ("425", "450")
    ])


def specimen(ordinal, **fields):
    return dict(specimen_id=f"piece-{ordinal}", workcell_transfer_review={}, **fields)


def owner(tmp_path, seed=19):
    c = MainController.__new__(MainController)
    c._state = state()
    c._planning_session_id = "session"
    c._paths = SimpleNamespace(memory_root=tmp_path)
    c._state.run_metadata["bo_settings"] = dict(random_seed=seed, initial_design_size=4)
    return c


def initial():
    return dict(geometry_type="gyroid", specimen_size_mm=[50.] * 3,
                cell_size_bounds_mm=[5., 10.], wall_thickness_bounds_mm=[.6, 1.2],
                top_cap_enabled=False, bottom_cap_enabled=False, skin_thickness_mm=0.)


@pytest.mark.parametrize("seed", [0, 19])
def test_design_and_bo_use_the_same_configured_lhs_seed_and_size(tmp_path, seed):
    c = owner(tmp_path, seed)
    constraints = initial()
    answer = c._publish_orchestrator_design_contract(constraints, cycle_index=1, total_cycles=9)
    metadata = c._state.run_metadata
    selected = metadata["orchestrator_design_contract"]["initial_design"]
    expected = BOAgent.initial_design_request(c._state, seed=seed, initial_design_size=4, incoming=constraints)
    assert (selected["seed"], selected["target"]) == (seed, 4)
    assert selected["points"] == expected["points"]
    for k in ("cell_size_mm", "wall_thickness_mm"):
        assert answer[k] == expected["constraints"][k]
    assert c._state.loop_count == 0


def test_explicit_lhs_seed_zero_is_a_real_seed_and_is_forwarded_to_bo(tmp_path):
    c = owner(tmp_path)
    request = initial() | dict(design_optimization=dict(initial_design=dict(
        sampler="latin_hypercube", size=3, seed=0)))
    c._publish_orchestrator_design_contract(request, cycle_index=1, total_cycles=5)
    data = c._state.run_metadata
    assert data["orchestrator_design_contract"]["initial_design"]["seed"] == 0
    assert data["bo_settings"]["random_seed"] == 0
    assert data["bo_settings"]["initial_design_size"] == 3


def test_pending_tpms_level_is_a_derived_output_not_a_second_sample(tmp_path):
    c = owner(tmp_path)
    s = c._state
    sample = BOAgent.initial_design_request(s, initial_design_size=4, seed=19)
    point = dict(sample["constraints"], tpms_thickness=.322)
    s.run_metadata["specimen_pipeline"] = {"items": [dict(status="printing", parameters=point)]}
    second = BOAgent.initial_design_request(s, initial_design_size=4, seed=19)
    assert [v["status"] for v in second["points"]] == ["pending", "next", "planned", "planned"]
    assert second["index"] == 2
    assert second["constraints"] == sample["points"][1]["parameters"]


def test_completed_job_does_not_unlock_a_different_or_repeated_start(tmp_path):
    s, schedule = state(), plan()
    q = Queue(tmp_path, s, schedule)
    left, right = schedule["routes"]
    q.reserve(specimen(1), left, {"cell_size_mm": 8})
    action = dict(run_id="series", cycle=0, specimen_id="piece-1")
    assert publication_allowed(tmp_path, action, "425")
    assert not publication_allowed(tmp_path, action, "450")
    q.move(1, "printing")
    assert not publication_allowed(tmp_path, action, "425")
    with pytest.raises(ValueError, match="candidate"):
        q.reserve(specimen(2), right, {"cell_size_mm": 8})
    q.reserve(specimen(2), right, {"cell_size_mm": 9})
    q.move(2, "printing")
    q.move(2, "ready")
    q.move(2, "testing")
    q.move(2, "accepted")
    with pytest.raises(RuntimeError):
        q.move(2, "testing")
    with pytest.raises(ValueError):
        Queue(tmp_path, s, dict(schedule, limit=4)).rows()
    assert [row["status"] for row in Queue(tmp_path, s, schedule).rows()] == ["printing", "accepted"]


def test_queue_plan_cannot_mutate_after_registration(tmp_path):
    schedule = plan(limit=1, width=1)
    original = deepcopy(schedule)
    q = Queue(tmp_path, state(), schedule)
    schedule["limit"] = 4
    schedule["routes"][0]["printer"] = "other"
    assert q.plan == original
    with pytest.raises(RuntimeError):
        q.reserve(specimen(1), schedule["routes"][0], {})


@pytest.mark.parametrize("bad", [0, -1, True, 2])
def test_invalid_ordinal_never_consumes_a_valid_queue_transition(tmp_path, bad):
    q = Queue(tmp_path, state(), plan())
    q.reserve(specimen(1), plan()["routes"][0], {})
    with pytest.raises(ValueError, match="ordinal"):
        q.move(bad, "printing")
    assert q.rows()[0]["status"] == "sending"


class OutOfOrder:
    """Deterministic printer acknowledgements. Journal, controller queue and routing are real."""

    def __init__(self, tmp_path, *, phase="initial_design", count=3):
        import asyncio

        self._state = state()
        self._paths = SimpleNamespace(memory_root=tmp_path)
        self.events = []
        self.first_done = asyncio.Event()
        self.allow_first = phase != "initial_design"
        self.plan = plan(limit=count)
        self._state.run_metadata["orchestrator_design_contract"] = self.contract(1, phase)

    @staticmethod
    def contract(n, phase):
        return dict(phase=phase, source="bo_agent_initial_design_request" if phase == "initial_design"
                    else "bo_agent_next_design_request", cycle_index=n, status="ready",
                    initial_design=dict(target=2, index=n, points=[
                        dict(index=i, status=("planned" if i > n else "next" if i == n else "pending"))
                        for i in (1, 2)
                    ]) if phase == "initial_design" else {})

    def _active_safety_sources(self):
        return []

    def _closed_loop_static_design_constraints(self, inputs):
        return dict(inputs)

    def _store_planning_resume_context(self, **kw):
        self._state.run_metadata["_planning_resume_context"] = kw

    def _route_available(self, first, route):
        return True

    async def _run_planning_design_stage(self, *, cycle_index, **kw):
        n = cycle_index
        self.events.append(("design", n))
        phase = "initial_design" if n == 2 and not self.allow_first else "acquisition"
        self._state.run_metadata["orchestrator_design_contract"] = self.contract(n, phase)
        return specimen(n, cell_size_mm=6. + n)

    async def _run_planning_specimen_stage(self, spec, *, defer_wait):
        assert defer_wait
        s = self._state
        n, route = s.loop_count + 1, spec["fabrication_route"]
        self.events.append(("send", n, route["printer"]))
        from device_bridges.printer_fleet.dispatch import digest
        action = dict(run_id=s.run_id, cycle=n-1, specimen_id=spec["specimen_id"],
                      stage="spc", operation="print", attempt=1, digest=digest(spec))
        assert publication_allowed(self._paths.memory_root, action, route["printer"])
        packet = dict(specimen_id=spec["specimen_id"], print_job_id=f"job-{n}",
                      print_result={"published": True}, device_assignment=dict(
                          printer_profile_id=route["printer"], station=route["station"], action=action))
        return dict(specimen=packet)

    async def _await_specimen_printer_completion_before_vision(self, spec, packet):
        import asyncio

        s = self._state
        n = s.loop_count + 1
        if n == 1 and not self.allow_first:
            await self.first_done.wait()
            # Simulate a slower first printer while the second clears its fixture.
            await asyncio.sleep(.04)
        else:
            await asyncio.sleep(.02)
        assert s.run_metadata["specimen_result"] == packet
        return dict(status="complete", task_id=f"job-{n}", run_id=s.run_id,
                    loop_id=s.loop_count, specimen_id=f"piece-{n}")

    async def _finish_planning_specimen(self, spec, packet, completion):
        assert completion["task_id"] == packet["print_job_id"]
        assert completion["specimen_id"] == spec["specimen_id"]

    async def _run_planning_loop_tail(self, spec, *, cycle_index, total_cycles):
        s = self._state
        n = s.loop_count + 1
        assert spec["specimen_id"] == f"piece-{n}"
        assert s.run_metadata["orchestrator_design_contract"]["cycle_index"] == n
        self.events.append(("test", n, cycle_index))
        s.run_metadata["fixture_release"] = dict(released=True, run_id=s.run_id,
                                                 specimen_id=f"piece-{n}", loop_id=n-1)
        if n == 2:
            self.first_done.set()
        return dict(ok=True, decision="continue")

    async def execute(self):
        import asyncio

        return await asyncio.wait_for(pipeline.run(self, self.plan, specimen(1, cell_size_mm=7.), {}), 4)


async def test_warmup_can_finish_out_of_order_but_acquisition_waits_for_both(tmp_path):
    cell = OutOfOrder(tmp_path)
    assert (await cell.execute())["decision"] == "complete"
    assert cell.events == [
        ("send", 1, "425"), ("design", 2), ("send", 2, "450"),
        ("test", 2, 1), ("test", 1, 2), ("design", 3), ("send", 3, "425"), ("test", 3, 3),
    ]
    progress = cell._state.run_metadata["specimen_pipeline"]
    assert cell._state.loop_count == progress["completed"] == 3
    assert [r["accepted_order"] for r in progress["items"]] == [2, 1, 3]
    assert progress["remaining"] == 0 and progress["unassigned"] == 0
    # An identical restart cannot resubmit any print.
    before = deepcopy(cell.events)
    assert (await cell.execute())["decision"] == "complete"
    assert cell.events == before


async def test_two_ready_printers_do_not_authorize_speculative_acquisition(tmp_path):
    cell = OutOfOrder(tmp_path, phase="acquisition")
    assert (await cell.execute())["ok"]
    assert [event[0] for event in cell.events] == [
        "send", "test", "design", "send", "test", "design", "send", "test"
    ]


async def test_ready_peer_does_not_block_a_matching_free_lane_proposal(tmp_path):
    from experiments.specimen_queue import bo_lookahead

    class Rolling(OutOfOrder):
        def contract(self, n, phase):
            contract = super().contract(n, phase)
            if n <= 2:
                contract["initial_design"].update(target=3, points=[dict(status="planned")])
            return contract

        async def _run_planning_loop_tail(self, spec, **kwargs):
            result = await super()._run_planning_loop_tail(spec, **kwargs)
            if kwargs["cycle_index"] == 1:
                slot = bo_lookahead(self._state)
                assert slot == dict(ordinal=3, pending_specimen_ids=["piece-1"])
                self._state.run_metadata["next_design_request"] = dict(status="ready", lookahead=slot)
                await self.peer_ready.wait()
            return result

        async def _await_specimen_printer_completion_before_vision(self, spec, packet):
            result = await super()._await_specimen_printer_completion_before_vision(spec, packet)
            if spec["specimen_id"] == "piece-1":
                self.peer_ready.set()
            return result

    import asyncio
    cell = Rolling(tmp_path)
    cell.peer_ready = asyncio.Event()
    assert (await cell.execute())["ok"]
    assert cell.events.index(("send", 3, "450")) < cell.events.index(("test", 1, 2))
    assert len([e for e in cell.events if e[0] == "send"]) == 3


@pytest.mark.parametrize("limit", [2, 3])
async def test_bo_records_the_ready_observation_without_drawing_beyond_reserved_lhs(tmp_path, monkeypatch, limit):
    import agents.bo.agent as module
    from orchestrator.state import Stage
    from tests.unit.test_bo_agent import _CtxStub, _add_completed_lhs_observations

    s = state()
    s.mode, s.stage, s.loop_count = Mode.TEST, Stage.BO, 1
    s.run_metadata["planning_cycle_contract"] = dict(
        schema="planning_cycle_contract.v1", total_cycles=limit, mode="test")
    points = BOAgent.initial_design_request(s, initial_design_size=2)["points"]
    _add_completed_lhs_observations(s, count=1)
    observed = s.experiment_evaluations[0]
    observed["objective"]["constraints"] = points[1]["parameters"]
    observed["candidate_id"] = "piece-2"
    s.current_experiment_spec = specimen(2, **points[1]["parameters"])
    s.run_metadata["orchestrator_design_contract"] = OutOfOrder.contract(2, "initial_design")
    s.run_metadata["specimen_pipeline"] = dict(
        completed=0, limit=limit, width=2, items=[
            dict(ordinal=i, specimen_id=f"piece-{i}", status=status, parameters=points[i-1]["parameters"])
            for i, status in enumerate(("printing", "testing"), 1)
        ])
    s.run_metadata["next_design_request"] = {"status": "ready", "candidate_id": "old"}

    async def forbidden(**kw):
        pytest.fail("Do not fit the optimizer or invent a spare candidate while the final LHS job is pending")

    monkeypatch.setattr(module, "run_bo_decision", forbidden)
    monkeypatch.setattr(BOAgent, "_artifact_dir", staticmethod(lambda state: tmp_path))
    result = await BOAgent().run_with_settings(s, _CtxStub(), dict(initial_design_size=2))
    assert result.success
    report = result.data["bo_result"]
    assert report["observation_integrity"]["accepted_count"] == 1
    assert report["optimization_phase"] == "awaiting_observations"
    assert report["decision"]["pending_specimens"] == ["piece-1"]
    assert not report.get("recommendation") and not s.run_metadata.get("next_design_request")
    assert not s.is_paused and s.loop_count == 1
    assert "piece-1" in MainController._format_planning_bo_message(owner(tmp_path), result.data)


class PreparedQueue(OutOfOrder):
    """SPC publishes a copy with validated geometry, as the real agent does."""
    fault = None

    async def _run_planning_specimen_stage(self, spec, *, defer_wait):
        from device_bridges.printer_fleet.dispatch import digest

        result = await super()._run_planning_specimen_stage(spec, defer_wait=defer_wait)
        prepared = dict(spec, printing_requirements={"stage": "geometry", "geometry_sha256": "c" * 64})
        self._state.current_experiment_spec = prepared
        if self.fault == "route":
            prepared["fabrication_route"] = self.plan["routes"][1]
        action = result["specimen"]["device_assignment"]["action"]
        action["digest"] = digest(prepared) if self.fault != "digest" else "d" * 64
        if self.fault == "identity":
            prepared["specimen_id"] = "other"
        return result

    async def _finish_planning_specimen(self, spec, packet, completion):
        from device_bridges.printer_fleet.dispatch import digest
        assert digest(spec) == packet["device_assignment"]["action"]["digest"]
        assert spec["printing_requirements"]["stage"] == "geometry"
        await super()._finish_planning_specimen(spec, packet, completion)


async def test_journal_and_pickup_use_the_exact_successfully_published_spec(tmp_path):
    cell = PreparedQueue(tmp_path, phase="acquisition", count=2)
    assert (await cell.execute())["ok"]
    for row in Queue(tmp_path, cell._state, cell.plan).rows():
        assert row["spec"]["printing_requirements"]["geometry_sha256"] == "c" * 64


@pytest.mark.parametrize("fault", ["route", "digest", "identity"])
async def test_mismatched_post_dispatch_state_cannot_reenter_the_printer_or_pickup(tmp_path, fault):
    cell = PreparedQueue(tmp_path, phase="acquisition", count=2)
    cell.fault = fault
    with pytest.raises(RuntimeError, match="dispatch|published|reconcile"):
        await cell.execute()
    with pytest.raises(RuntimeError, match="Reconcile"):
        await cell.execute()
    assert cell.events == [("send", 1, "425")]


async def test_unreachable_priority_printer_falls_back_before_reservation(tmp_path):
    cell = OutOfOrder(tmp_path, phase="acquisition", count=2)

    def availability(first, route):
        if route["printer"] == "425":
            raise TimeoutError()
        return True

    cell._route_available = availability
    assert (await cell.execute())["decision"] == "complete"
    assert [e for e in cell.events if e[0] == "send"] == [("send", 1, "450"), ("send", 2, "450")]


async def test_resume_after_lost_status_only_observes_the_original_job(tmp_path):
    from experiments.specimen_queue import PrinterMonitorInterrupted

    class Interrupted(OutOfOrder):
        async def _await_specimen_printer_completion_before_vision(self, spec, packet):
            event = ("watch", packet["print_job_id"])
            first = event not in self.events
            self.events.append(event)
            if first and packet["print_job_id"] == "job-1":
                raise PrinterMonitorInterrupted("lost")
            return await super()._await_specimen_printer_completion_before_vision(spec, packet)

    cell = Interrupted(tmp_path, phase="acquisition", count=2)
    with pytest.raises(PrinterMonitorInterrupted):
        await cell.execute()
    assert cell._state.is_paused
    assert cell._state.run_metadata["specimen_pipeline"]["items"][0]["status"] == "monitor_interrupted"
    cell._state.is_paused = False
    assert (await cell.execute())["decision"] == "complete"
    assert cell.events.count(("send", 1, "425")) == 1 and cell.events.count(("watch", "job-1")) == 2
    assert [e[1] for e in cell.events if e[0] == "test"] == [1, 2]


async def test_no_send_wait_is_checkpointable_and_retries_only_the_same_piece(tmp_path):
    class NeedsInput(OutOfOrder):
        async def _run_planning_specimen_stage(self, spec, *, defer_wait):
            if not self.events:
                self.events.append(("prompt", spec["specimen_id"]))
                return dict(pending=True, specimen=dict(
                    specimen_id=spec["specimen_id"], requires_operator_input=True,
                    input_request=dict(type="printer_assignment"),
                    tool_result=dict(status="waiting", failure_code="PRINTER_ASSIGNMENT_UNAVAILABLE",
                                     published=False, will_publish=False)))
            return await super()._run_planning_specimen_stage(spec, defer_wait=defer_wait)

    cell = NeedsInput(tmp_path, phase="acquisition", count=2)
    assert (await cell.execute())["decision"] == "pending_operator_input"
    assert cell._state.is_paused and cell.events == [("prompt", "piece-1")]
    cell._state.is_paused = False
    result = await pipeline.run(cell, cell.plan, cell._state.current_experiment_spec, {}, retry_input=True)
    assert result["decision"] == "complete"
    assert [e for e in cell.events if e[0] == "send"] == [("send", 1, "425"), ("send", 2, "425")]


async def test_printer_wait_does_not_reread_every_specimen_on_control_ticks(tmp_path, monkeypatch):
    import asyncio

    cell = OutOfOrder(tmp_path, phase="acquisition", count=2)
    rows = Queue.rows
    count = 0

    def read(*args, **kw):
        nonlocal count
        count += 1
        return rows(*args, **kw)

    monkeypatch.setattr(Queue, "rows", read)
    started = asyncio.Event()
    release = asyncio.Event()

    async def wait(self, spec, packet):
        if packet["print_job_id"] == "job-1":
            started.set()
            await release.wait()
        return await monitor(self, spec, packet)

    monitor = OutOfOrder._await_specimen_printer_completion_before_vision
    monkeypatch.setattr(OutOfOrder, "_await_specimen_printer_completion_before_vision", wait)
    run = asyncio.create_task(cell.execute())
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        initial = count
        await asyncio.sleep(.55)
        assert count == initial
        assert cell._state.run_metadata["specimen_pipeline"]["waiting_for"] == "measurements"
    finally:
        release.set()
        result = await run
    assert result["decision"] == "complete"
