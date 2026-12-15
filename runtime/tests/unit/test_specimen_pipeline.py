import asyncio
from types import SimpleNamespace as NS

import pytest

from orchestrator.state import Mode, OrchestratorState
from app.specimen_pipeline import run
from experiments.specimen_queue import Queue


def scenario(root, width=2, limit=3):
    state = OrchestratorState(mode=Mode.LIVE, run_id="run", experiment_id="exp")
    events = []
    routes = [dict(printer=x, station="bed"+x, camera="cam"+x, task={"task_id":x}) for x in "ab"]
    plan = dict(width=width, limit=limit, routes=routes, removal={"revision":1})
    owner = NS(_state=state, _paths=NS(memory_root=root))
    def design(n):
        return dict(specimen_id=str(n), cell_size_mm=4+n, wall_thickness_mm=1, geometry_type="gyroid",
                    workcell_transfer_review={}, cas_scale={"profile_id":"cas"})
    async def create(**kw):
        events.append(("design",kw["cycle_index"]))
        return design(kw["cycle_index"])
    async def submit(spec, **kw):
        i = spec["specimen_id"]
        events.append(("print",i,spec["printer_profile_id"]))
        assert kw["defer_wait"] and state.loop_count == int(i)-1
        assignment = dict(printer_profile_id=spec["printer_profile_id"], station=spec["fabrication_route"]["station"],
                          action=dict(run_id="run", cycle=state.loop_count, specimen_id=i))
        return {"specimen":dict(specimen_id=i,print_job_id="job"+i,device_assignment=assignment,
                                print_result={"published":True})}
    async def watch(spec, packet, **kwargs):
        i = spec["specimen_id"]
        await asyncio.sleep(.06 if i=="1" else 0)
        return dict(run_id="run",loop_id=int(i)-1,specimen_id=i,status="complete",task_id="job"+i)
    async def finish(spec,packet,completion_wait):
        state.run_metadata["specimen_result"]=packet
    async def tail(spec,**kw):
        i = spec["specimen_id"]
        events.append(("test",i))
        assert state.loop_count==int(i)-1 and state.run_metadata["specimen_result"]["print_job_id"]=="job"+i
        assert kw["cycle_index"] == len([e for e in events if e[0]=="test"])
        state.run_metadata["workcell"]=dict(run_id="run",specimen_id=i,loop_id=state.loop_count,released=True)
        return dict(ok=True,decision="continue")
    owner._run_planning_design_stage=create
    owner._run_planning_specimen_stage=submit
    owner._await_specimen_printer_completion_before_vision=watch
    owner._finish_planning_specimen=finish
    owner._run_planning_loop_tail=tail
    owner._store_planning_resume_context=lambda **kw:None
    owner._closed_loop_static_design_constraints=lambda d:d
    owner._active_safety_sources=lambda: []
    owner._route_available=lambda spec,route:True
    return owner,plan,design(1),events


@pytest.mark.asyncio
async def test_two_beds_reverse_completion_keeps_shared_tail_serial(tmp_path):
    o,plan,first,events=scenario(tmp_path)
    assert (await run(o,plan,first,{}))["ok"]
    assert events[:5]==[("print","1","a"),("design",2),("print","2","b"),("test","2"),("design",3)]
    assert events[5]==("print","3","b")
    assert sorted(e[1] for e in events if e[0]=="test")==["1","2","3"]
    assert o._state.run_metadata["specimen_pipeline"]["completed"]==3
    await run(o,plan,first,{})
    assert len([e for e in events if e[0]=="print"])==3


@pytest.mark.asyncio
@pytest.mark.parametrize("issue", ["unknown","stop","stale","occupied","paused"])
async def test_no_second_start_on_lost_ack_or_bad_evidence(tmp_path,issue):
    o,plan,first,events=scenario(tmp_path, width=1, limit=2)
    submit=o._run_planning_specimen_stage
    async def failing(spec,**kw):
        result=await submit(spec,**kw)
        if issue=="unknown":
            raise TimeoutError("lost ack")
        if issue=="stop":
            o._state.stop_requested=True
        if issue=="paused":
            o._state.is_paused=True
        return result
    o._run_planning_specimen_stage=failing
    if issue=="stale":
        async def stale(*a,**k):
            return dict(run_id="run",loop_id=0,specimen_id="1",status="complete",task_id="other")
        o._await_specimen_printer_completion_before_vision=stale
    if issue=="occupied":
        async def occupied(*a,**k):
            return dict(ok=True,decision="continue")
        o._run_planning_loop_tail=occupied
    for _ in range(2):
        with pytest.raises((RuntimeError,ValueError,TimeoutError)):
            await run(o,plan,first,{})
    assert events==[("print","1","a")]


@pytest.mark.asyncio
async def test_no_refill_after_halt(tmp_path):
    o,plan,first,events=scenario(tmp_path,width=1,limit=2)
    async def halt(*args,**kw):
        return dict(ok=True,decision="stop")
    o._run_planning_loop_tail=halt
    assert (await run(o,plan,first,{}))["decision"]=="stop"
    assert events == [("print","1","a")]
    assert o._state.run_metadata["specimen_pipeline"]["hold"]


@pytest.mark.asyncio
async def test_wait_resume_observes_existing_job_without_republish(tmp_path):
    o,plan,first,events=scenario(tmp_path,width=1,limit=2)
    original=o._await_specimen_printer_completion_before_vision
    async def interrupt(*a,**k):
        raise asyncio.CancelledError
    o._await_specimen_printer_completion_before_vision=interrupt
    with pytest.raises(asyncio.CancelledError):
        await run(o,plan,first,{})
    o._await_specimen_printer_completion_before_vision=original
    await run(o,plan,first,{})
    assert [e[1] for e in events if e[0]=="print"]==["1","2"]


@pytest.mark.asyncio
async def test_monitor_timeout_reobserves_original_before_admitting_another_job(tmp_path):
    from experiments.specimen_queue import PrinterMonitorInterrupted
    o, plan, first, events = scenario(tmp_path, width=1, limit=2)
    original = o._await_specimen_printer_completion_before_vision
    async def offline(spec, packet):
        raise PrinterMonitorInterrupted("read timed out")
    o._await_specimen_printer_completion_before_vision = offline
    with pytest.raises(PrinterMonitorInterrupted):
        await run(o, plan, first, {})
    assert o._state.is_paused
    assert Queue(tmp_path, o._state, plan).rows()[0]["status"] == "monitor_interrupted"
    async def reconnected(spec, packet):
        events.append(("read",packet["print_job_id"]))
        return await original(spec, packet)
    o._await_specimen_printer_completion_before_vision = reconnected
    o._state.is_paused = False
    assert (await run(o, plan, first, {}))["ok"]
    assert events[:3] == [("print","1","a"),("read","job1"),("test","1")]
    assert [e[1] for e in events if e[0]=="print"] == ["1","2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["pending_operator_approval", "pending_guardian_review"])
async def test_scoped_approval_resumes_without_reprinting_or_resetting_vision(tmp_path,decision):
    from orchestrator.state import Stage
    o,plan,first,events=scenario(tmp_path,width=2,limit=2)
    tail=o._run_planning_loop_tail
    async def suspend(spec, **kw):
        o._state.stage=Stage.GUARDIAN
        o._state.is_paused=True
        return dict(ok=True, decision=decision)
    o._run_planning_loop_tail=suspend
    assert (await run(o,plan,first,{}))["decision"]==decision
    saved=o._state.current_experiment_spec
    o._state.is_paused=False
    with pytest.raises(RuntimeError):
        await run(o,plan,first,{})
    async def resume(spec, **kw):
        if not any(e[0]=="test" for e in events):
            assert kw["resume_stage"] == Stage.GUARDIAN
        return await tail(spec, **kw)
    o._run_planning_loop_tail=resume
    await run(o,plan,saved,{})
    assert [e[1] for e in events if e[0]=="print"]==["1","2"]
    assert [e[1] for e in events if e[0]=="test"]==["2","1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["design", "finish"])
async def test_observer_timeout_cannot_strand_unstarted_second_test(tmp_path, phase):
    from app.specimen_pipeline import resume_queue
    from experiments.specimen_queue import PrinterMonitorInterrupted
    from unittest.mock import AsyncMock
    o, plan, first, events = scenario(tmp_path, width=2, limit=2)
    state = o._state
    state.run_metadata["orchestrator_planning_boundary"] = dict(key="k", workcell_review_required=True)
    o._run_workcell = ("k", {"schedule":plan})
    o._store_planning_resume_context = lambda **kw: state.run_metadata.update(
        _planning_resume_context=dict(kw, kind="planning_cycle_series"))
    o._plc_service_start_rejection = AsyncMock(return_value=None)
    o._planning_handoff_active = lambda: False
    o._set_planning_handoff_task = lambda task: setattr(o, "task", task)
    during, failed = asyncio.Event(), asyncio.Event()
    watch = o._await_specimen_printer_completion_before_vision
    async def timeout(spec, packet):
        if spec["specimen_id"] == "1":
            await during.wait()
            failed.set()
            raise PrinterMonitorInterrupted("offline")
        return await watch(spec, packet)
    name = "_run_planning_design_stage" if phase == "design" else "_finish_planning_specimen"
    original = getattr(o, name)
    async def pause(*a, **kw):
        during.set()
        await failed.wait()
        return await original(*a, **kw)
    setattr(o, name, pause)
    o._await_specimen_printer_completion_before_vision = timeout
    with pytest.raises(PrinterMonitorInterrupted):
        await asyncio.wait_for(run(o, plan, first, {}), timeout=15)
    setattr(o, name, original)
    o._await_specimen_printer_completion_before_vision = watch
    assert not any(e[0]=="test" for e in events)
    assert (await resume_queue(o, lambda _: ""))["ok"]
    await o.task
    assert [e[1] for e in events if e[0]=="print"] == ["1","2"]
    assert sorted(e[1] for e in events if e[0]=="test") == ["1","2"]


@pytest.mark.asyncio
async def test_wrong_job_during_design_prevents_second_dispatch(tmp_path):
    o, plan, first, events = scenario(tmp_path, limit=2)
    observed = asyncio.Event()
    original = o._run_planning_design_stage

    async def wrong_job(*args, **kw):
        observed.set()
        return dict(run_id="run", loop_id=0, specimen_id="1", status="complete", task_id="other")

    async def concurrent_design(**kwargs):
        await observed.wait()
        return await original(**kwargs)

    o._await_specimen_printer_completion_before_vision = wrong_job
    o._run_planning_design_stage = concurrent_design
    with pytest.raises(RuntimeError, match="completion"):
        await run(o, plan, first, {})
    assert [e for e in events if e[0] == "print"] == [("print", "1", "a")]
    assert Queue(tmp_path, o._state, plan).rows()[0]["status"] == "reconciliation_required"
    with pytest.raises(RuntimeError, match="Reconcile"):
        await run(o, plan, first, {})


@pytest.mark.asyncio
@pytest.mark.parametrize("optimized", [False, True])
async def test_replicates_allowed_only_outside_optimizer(tmp_path, optimized):
    o, plan, first, events = scenario(tmp_path, width=1, limit=2)

    async def repeat(**kw):
        return dict(first, specimen_id="2")

    o._run_planning_design_stage = repeat
    if optimized:
        o._state.run_metadata["orchestrator_design_contract"] = {"source": "bo_agent_next_design_request"}
        with pytest.raises(ValueError, match="candidate"):
            await run(o, plan, first, {})
    else:
        assert (await run(o, plan, first, {}))["decision"] == "complete"
    assert len([e for e in events if e[0] == "print"]) == (1 if optimized else 2)


@pytest.mark.asyncio
async def test_before_dispatch_operator_input_retries_same_reserved_item_only(tmp_path):
    o, plan, first, events = scenario(tmp_path, width=1, limit=2)
    original = o._run_planning_specimen_stage

    async def pending(spec, **kw):
        return {"pending": True, "specimen": dict(specimen_id="1", requires_operator_input=True,
                input_request={"type":"printer_assignment"}, tool_result=dict(
                    failure_code="PRINTER_ASSIGNMENT_UNAVAILABLE", status="waiting", published=False, will_publish=False))}

    o._run_planning_specimen_stage = pending
    assert (await run(o, plan, first, {}))["decision"] == "pending_operator_input"
    assert Queue(tmp_path, o._state, plan).rows()[0]["status"] == "waiting_input"
    o._run_planning_specimen_stage = original
    saved = o._state.current_experiment_spec
    assert (await run(o, plan, saved, {}))["decision"] == "pending_operator_input"
    assert events == []
    with pytest.raises(RuntimeError, match="input"):
        await run(o, plan, dict(saved, specimen_id="other"), {}, retry_input=True)
    await run(o, plan, saved, {}, retry_input=True)
    assert [e for e in events if e[0] == "print"] == [("print", "1", "a"), ("print", "2", "a")]


@pytest.mark.asyncio
async def test_reverse_completion_retries_end_only_at_acceptance(tmp_path):
    from orchestrator.cycle_progress import record_guardian_completion
    o, plan, first, events = scenario(tmp_path, limit=2)
    s = o._state
    original = o._run_planning_loop_tail
    o._store_planning_resume_context = lambda **kw: s.run_metadata.update(
        _planning_resume_context=dict(kw, kind="planning_cycle_series"))

    async def counted(spec, **kw):
        result = await original(spec, **kw)
        assert not s.retry_counters
        s.retry_counters["vision"] = int(spec["specimen_id"])
        record_guardian_completion(s)
        return result

    o._run_planning_loop_tail = counted
    await run(o, plan, first, {})
    assert s.run_metadata["completed_cycle_retries"] == {"1": {"vision": 2}, "2": {"vision": 1}}
    assert not s.retry_counters


@pytest.mark.asyncio
async def test_operator_confirmation_must_belong_to_waiting_specimen(tmp_path):
    from app.specimen_pipeline import resume_queue
    from unittest.mock import AsyncMock
    o, plan, first, events = scenario(tmp_path, width=1, limit=2)
    state = o._state
    state.run_metadata["orchestrator_planning_boundary"] = dict(key="k", workcell_review_required=True)
    o._run_workcell = ("k", {"schedule":plan})
    o._store_planning_resume_context = lambda **kw: state.run_metadata.update(
        _planning_resume_context=dict(kw, kind="planning_cycle_series"))
    o._plc_service_start_rejection = AsyncMock(return_value=None)
    o._planning_handoff_active = lambda: False
    o._set_planning_handoff_task = lambda task: setattr(o, "task", task)
    original = o._run_planning_specimen_stage
    o._run_planning_specimen_stage = AsyncMock(return_value={"pending":True, "specimen":dict(
        specimen_id="1", requires_operator_input=True, input_request={"type":"printer_assignment"},
        tool_result=dict(status="waiting", failure_code="PRINTER_ASSIGNMENT_UNAVAILABLE",
                         published=False, will_publish=False))})
    assert (await run(o, plan, first, {}))["decision"] == "pending_operator_input"
    o._run_planning_specimen_stage = original
    for wrong, kind in [("other", "printer_assignment"), ("1", "printer_connection_info")]:
        state.run_metadata["pending_specimen_input"] = dict(type=kind, specimen_id=wrong)
        result = await resume_queue(o, lambda _: "", operator_retry=True)
        if result.get("ok"):
            o.task.cancel()
        assert not result["ok"]
    state.run_metadata["pending_specimen_input"] = dict(type="printer_assignment", specimen_id="1")
    assert (await resume_queue(o, lambda _: "", operator_retry=True))["ok"]
    await o.task
    assert [e[1] for e in events if e[0]=="print"] == ["1","2"]


@pytest.mark.asyncio
async def test_operator_input_cannot_bypass_queue(tmp_path):
    from app.controller import MainController
    o, plan, first, events = scenario(tmp_path, width=1, limit=2)
    state = o._state
    state.run_metadata.update(orchestrator_planning_boundary={"key":"key", "workcell_review_required": True},
                              specimen_pipeline={"limit":2})
    o._run_workcell = ("key", {"schedule": plan})
    o._schedule_post_run_vllm_transition = lambda: None
    o.planning_snapshot = lambda **kw: {}
    async def forbidden(*a, **kw):
        pytest.fail("operator input bypassed the queue")
    async def log(*a, **kw):
        pass
    o._run_specimen_guardian_tail = forbidden
    o._append_planning_message = log
    result = await MainController._resume_specimen_after_operator_input(o, experiment_spec=first, session_id=None)
    assert not result["ok"] and not events


def test_queued_printer_cannot_publish_after_another_job_failed(tmp_path):
    from experiments.specimen_queue import publication_allowed
    o, plan, first, _ = scenario(tmp_path, limit=2)
    queue = Queue(tmp_path, o._state, plan)
    left, right = plan["routes"]
    queue.reserve(first, left, {})
    queue.move(1, "printing")
    queue.reserve(dict(first, specimen_id="2"), right, {})
    action = dict(run_id="run", cycle=1, specimen_id="2")
    assert publication_allowed(tmp_path, action, "b")
    assert not publication_allowed(tmp_path, action, "a")
    queue.move(1, "reconciliation_required")
    assert not publication_allowed(tmp_path, action, "b")
    assert publication_allowed(tmp_path, dict(action, run_id="non-pipeline"), "b")


def test_repeated_catalog_geometry_gets_stable_distinct_instance_ids(tmp_path):
    from agents.design.geometry_adapter import instance_id
    owner, _, first, _ = scenario(tmp_path)
    s = owner._state
    candidate = {"candidate_fingerprint": "abcd" * 16}
    original = instance_id(s, candidate)
    assert original == "specimen-" + "abcd" * 4
    s.run_metadata["specimen_pipeline"] = {"limit": 3}
    s.loop_count = 1
    duplicate = instance_id(s, candidate)
    assert duplicate != original and instance_id(s, candidate) == duplicate
    s.loop_count = 2
    assert instance_id(s, candidate) not in (original, duplicate)


@pytest.mark.asyncio
async def test_resume_monitor_requires_authority_and_consumes_no_second_start(tmp_path, monkeypatch):
    from app import resume_routing
    from orchestrator.state import Stage
    from unittest.mock import AsyncMock
    o, plan, first, events = scenario(tmp_path, width=1, limit=2)
    state = o._state
    def store(**kw):
        state.run_metadata["_planning_resume_context"] = dict(kw, kind="planning_cycle_series")
    o._store_planning_resume_context = store
    watch = o._await_specimen_printer_completion_before_vision
    async def interrupted(*args, **kw):
        raise asyncio.CancelledError
    o._await_specimen_printer_completion_before_vision = interrupted
    with pytest.raises(asyncio.CancelledError):
        await run(o, plan, first, {})
    state.stage = Stage.SPECIMEN
    state.is_paused = True
    state.run_metadata["orchestrator_planning_boundary"] = dict(key="k", workcell_review_required=True)
    o._await_specimen_printer_completion_before_vision = watch
    o._planning_handoff_active = lambda: False
    o._plc_service_start_rejection = AsyncMock(return_value=None)
    o._set_planning_handoff_task = lambda task: setattr(o, "task", task)
    monkeypatch.setattr(resume_routing, "_guardian_resume_hold", lambda c: "")
    assert not (await resume_routing.dispatch(o))["ok"]
    o._run_workcell = ("k", {"schedule": plan})
    o._plc_service_start_rejection.return_value = {"ok":False, "status":"held"}
    assert not (await resume_routing.dispatch(o))["ok"]
    assert state.is_paused
    o._plc_service_start_rejection.return_value = None
    assert (await resume_routing.dispatch(o))["ok"]
    await o.task
    assert [e[1] for e in events if e[0]=="print"] == ["1","2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("already_done", [0, 1])
async def test_busy_routes_resume_only_at_journaled_preflight(tmp_path, already_done):
    from app.specimen_pipeline import resume_queue
    from unittest.mock import AsyncMock
    o, plan, first, events = scenario(tmp_path, width=1, limit=2)
    state = o._state
    state.current_experiment_spec = first
    state.run_metadata["orchestrator_planning_boundary"] = dict(key="k", workcell_review_required=True)
    o._run_workcell = ("k", {"schedule":plan})
    o._store_planning_resume_context = lambda **kw: state.run_metadata.update(
        _planning_resume_context=dict(kw, kind="planning_cycle_series"))
    o._route_available = lambda spec, route: len([e for e in events if e[0]=="test"]) < already_done
    o._plc_service_start_rejection = AsyncMock(return_value=None)
    o._planning_handoff_active = lambda: False
    o._set_planning_handoff_task = lambda task: setattr(o, "task", task)
    result = await run(o, plan, first, {})
    assert result["decision"] == "waiting_printer" and state.is_paused
    assert len(Queue(tmp_path, state, plan).rows()) == already_done
    o._route_available = lambda *args: True
    context = state.run_metadata["_planning_resume_context"]
    context["current_spec"] = dict(context["current_spec"], cell_size_mm=99)
    assert not (await resume_queue(o, lambda _: ""))["ok"]
    context["current_spec"] = state.current_experiment_spec
    assert (await resume_queue(o, lambda _: ""))["ok"]
    assert (await o.task)["decision"] == "complete"
    assert [e[1] for e in events if e[0]=="print"] == ["1","2"]
