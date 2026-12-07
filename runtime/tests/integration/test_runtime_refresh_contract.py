"""Opening a workspace and polling its event window are observational operations."""

import asyncio
import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.integration.test_orchestrator_setup_loop import actual_controller


@pytest.fixture
def api(handoff_no_external, actual_controller, monkeypatch):
    controller, guard = actual_controller
    import app.bootstrap as bootstrap
    monkeypatch.setattr(bootstrap, "load_runtime", lambda: controller)
    from app import main
    monkeypatch.setattr(main, "controller", controller)
    yield TestClient(main.app), controller
    assert guard.physical_call_count == 0


@pytest.mark.parametrize("page", ["/live", "/planning"])
def test_page_refresh_preserves_run_and_conversation(api, page):
    from orchestrator.state import Mode, Stage

    client, controller = api
    state = controller._state
    state.mode, state.stage, state.is_paused = Mode.TEST, Stage.EQUIPMENT, True
    state.active_goal = "Measure peak load"
    state.run_metadata.update(runtime_approvals={"pinned": {"status": "pending"}},
                              equipment_receipt={"outcome": "unknown", "attempt": 2})
    controller._record_planning_message({"role": "operator", "content": "Keep this conversation"})
    before = controller.planning_snapshot()
    original = state.model_dump(mode="json")
    for _ in range(2):
        response = client.get(page, params={"fresh": "1", "goal": "Other goal", "backend": "openai"})
        assert response.status_code == 200
        after = controller.planning_snapshot()
        assert after["planning_session_id"] == before["planning_session_id"]
        assert after["messages"] == before["messages"]
        assert after["runtime"] == before["runtime"]
        assert state.model_dump(mode="json") == original


@pytest.mark.asyncio
async def test_run_event_window_preserves_execution_contract_and_order(api):
    from agents.execution_graph import CompiledExecutionEdge, EXECUTION_TRACE_SCHEMA

    client, controller = api
    run = controller._state.run_id
    url = f"/api/runs/{run}/events"
    edge = CompiledExecutionEdge(source="review", target="store", on="accepted", kind="execution")
    base = {"schema": EXECUTION_TRACE_SCHEMA, "graph_revision": "a"*64, "invocation_id": "try-1",
            "loop_index": 2, "run_id": run, "module_id": "analysis"}
    for sequence, (owner, name) in enumerate([(run, "graph.started"), ("other-run", "node.started"),
                                               (run, "edge.traversed"), (run, "node.completed")]):
        payload = {**base, "run_id": owner, "node_id": str(sequence)}
        if name == "edge.traversed":
            payload["edge"] = {**edge.describe(), "unrelated": "private detail"}
        await controller.emit_runtime_event(run_id=owner, event_type="execution."+name,
                                            message=name, payload=payload)
    full = client.get(url).json()["events"]
    recent = client.get(url, params={"limit": 2}).json()["events"]
    assert recent == full[-2:]
    assert [event["payload"]["node_id"] for event in recent] == ["2", "3"]
    assert recent[0]["payload"]["edge"] == edge.describe()
    assert all(all(event["payload"][k] == v for k, v in base.items()) for event in recent)
    assert len(client.get(url+"?limit=1").json()["events"]) == 1
    assert client.get(url+"?limit=0").status_code == 422
    assert client.get("/api/runs/not-this-run/events?limit=1").status_code == 404
    assert client.get("/api/events/recent").json()["events"][-3]["run_id"] == "other-run"


@pytest.mark.asyncio
async def test_compiled_owner_trace_reaches_both_event_views(api):
    from agents.execution_graph import compile_execution_graph, run_execution_graph
    from tests.unit.test_agent_execution_graph import _catalog, _graph

    client, controller = api
    calls = []
    graph = compile_execution_graph(_graph(), _catalog(calls))
    queue = controller.subscribe()
    run = controller._state.run_id
    try:
        await run_execution_graph(graph, controller._state, None, emit=controller._emit_agent_execution_event,
                                  invocation={"run_id": run, "loop_index": 3, "invocation_id": "try-2"})
        buffered = client.get(f"/api/runs/{run}/events?limit=40").json()["events"]
        streamed = []
        while not queue.empty():
            streamed.append(queue.get_nowait())
        assert buffered == streamed
        assert calls == ["a", "b"]
        assert all(event["payload"]["graph_revision"] == graph.revision for event in buffered)
        edge = next(event for event in buffered if event["type"] == "execution.edge.traversed")
        assert edge["payload"]["edge"] == graph.edge("a", "next").describe()
    finally:
        controller.unsubscribe(queue)


def _task_metadata(run, **extra):
    return {"schema_version": 1, "run_id": run, "participant": "private-provider-body",
            "task_id": "task-3", "parent_task_id": "parent-1", "loop_index": 2, "invocation_id": "try-4",
            "node_id": "choose", "module_id": "design", "input_revision": "input-r1", "graph_revision": "graph-r1",
            "name": "module.invocation", "depth": 1, "status": "running", "event_type": "execution.task.running",
            "sequence": 41, "token": "private-token", "provider_url": "https://provider.invalid/v1",
            "raw_input": {"prompt": "private-input"}, "reason": "private-provider-body", **extra}


@pytest.mark.asyncio
async def test_direct_retired_graph_never_logs_failure_into_replacement(api):
    from agents.execution_graph import (ExecutionCatalog, ExecutionOperation, OperationResult,
                                        compile_execution_graph, run_execution_graph)
    from logging_system.logger_factory import build_logger_bundle
    _, controller = api
    previous = controller._state
    arrived, release = asyncio.Event(), asyncio.Event()
    async def operation(*_):
        arrived.set()
        await release.wait()
        return OperationResult(outputs={"agent_result": "returned"})
    graph = compile_execution_graph({"schema": "ax4lab.execution_graph.v1", "entry": "tick",
        "nodes": [{"id": "tick", "area": "middle", "handler": "fixture.tick"}], "edges": [],
        "terminals": ["tick"]}, ExecutionCatalog("equipment",
        (ExecutionOperation("fixture.tick", operation, produces=("agent_result",)),)))
    job = asyncio.create_task(run_execution_graph(graph, previous,
        controller._deps.agent_context, emit=controller._emit_agent_execution_event))
    await asyncio.wait_for(arrived.wait(), 2)
    controller._state = previous.model_copy(update={"run_id": "replacement-run"})
    controller._logger_bundle = build_logger_bundle(run_id="replacement-run", run_root=controller._deps.run_root,
                                                   logging_config={})
    log = controller._logger_bundle.json_log_path
    before = log.read_bytes() if log.exists() else None
    baseline = controller.recent_events()
    queue = controller.subscribe()
    try:
        release.set()
        with pytest.raises(ValueError, match="state or cycle changed"):
            await job
        assert queue.empty() and controller.recent_events() == baseline
        assert (log.read_bytes() if log.exists() else None) == before
    finally:
        controller.unsubscribe(queue)


@pytest.mark.asyncio
@pytest.mark.parametrize("actual_controller", ["native_fake_wire"], indirect=True)
@pytest.mark.parametrize("boundary", ["queued", "inflight"])
async def test_manual_manipulation_bridge_tracks_live_provider(api, monkeypatch, boundary):
    from app import main
    from agents.harness.tasks import TaskScope
    _, controller = api
    base = controller._deps.agent_context
    pool = base.harness_coordinator
    release, arrived = asyncio.Event(), asyncio.Event()
    hosts, held = [], []
    async def post(self, url, **kwargs):
        hosts.append(httpx.URL(url).host)
        arrived.set()
        if boundary == "inflight":
            await release.wait()
        offered = {t["function"]["name"]: t["function"]["parameters"] for t in kwargs["json"]["tools"]}
        fields = offered["return_to_owner"]["properties"]
        args = {"proposal_id": fields["proposal_id"]["enum"][0], "reason": "Needs review.",
                "evidence_refs": ["task:configured"]}
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [{
            "finish_reason": "tool_calls", "message": {"role": "assistant", "content": None,
                "tool_calls": [{"id": "return", "type": "function", "function": {
                    "name": "return_to_owner", "arguments": json.dumps(args)}}]}}]})
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    # Synthetic credential for the configured fake API transport.
    for row in base.primary_backends["openai"]._endpoint_routes.values():
        row["access_token"] = "offline"
    if boundary == "queued":
        held = [asyncio.create_task(pool.run_owner(TaskScope("holders", i, "vision", "held", "r"),
                                                lambda _: release.wait())) for i in (0, 1)]
    try:
        async with asyncio.timeout(8):
            if held:
                while pool.status()["active_count"] != 2:
                    await asyncio.sleep(0)
            job = asyncio.create_task(main._run_manipulation_agent_bridge(main.ManipulationAgentBridgeRequest(
                manipulation_strategy="fixed_kinematic"), force_test=True))
            if held:
                while pool.status()["queued_count"] != 1 and not job.done():
                    await asyncio.sleep(0)
            else:
                while not arrived.is_set() and not job.done():
                    await asyncio.sleep(0)
            controller._apply_inference_backend("openai")
            release.set()
            response = await job
        decision = response["data"]["manipulation_decision"]
        if held:
            assert hosts == ["unused.invalid"] and decision["request"]["tool"] == "return_to_owner"
        else:
            assert hosts == ["native-loop.invalid"] and decision.get("request") is None
            assert "binding changed" in decision["error"]
    finally:
        release.set()
        await asyncio.gather(*held)


@pytest.mark.asyncio
async def test_task_events_are_redacted_before_log_archive_and_delivery(api):
    client, controller = api
    run = controller._state.run_id
    via_graph = controller._new_execution_run_loop(interval_seconds=0, on_event=controller._broadcast_event)
    review = []
    controller.review_event_sink = review.append
    payload = _task_metadata(run, message="private-result", name={"token": "private-token"})
    event = {"type": "execution.task.running", "payload": payload}
    queue = controller.subscribe()
    try:
        await controller._emit_agent_execution_event(event)
        await via_graph._emit_execution_event({**event, "run_id": run})
        await controller.emit_runtime_event(event_type=event["type"], message="private-result",
                                            payload={**payload, "graph_id": "https://provider.invalid/v1"})
        buffered = client.get(f"/api/runs/{run}/events?limit=3").json()["events"]
        assert buffered == [queue.get_nowait(), queue.get_nowait(), queue.get_nowait()]
        expected = {"schema_version": 1, "run_id": run, "task_id": "task-3", "parent_task_id": "parent-1",
                    "loop_index": 2, "invocation_id": "try-4", "node_id": "choose", "module_id": "design",
                    "input_revision": "input-r1", "graph_revision": "graph-r1", "depth": 1, "status": "running",
                    "event_type": "execution.task.running", "sequence": 41}
        assert [e["payload"] for e in buffered] == [expected] * 3
        archive = next((via_graph._run_dir() / "runtime/loops").glob("loop-*/events.jsonl")).read_text()
        logs = controller._logger_bundle.json_log_path.read_text()
        assert "task-3" in logs and "task-3" in archive
        for output in (json.dumps(buffered), json.dumps(review), logs, archive):
            assert all(secret not in output for secret in ("private-", "provider.invalid"))
    finally:
        controller.unsubscribe(queue)


@pytest.mark.asyncio
async def test_direct_task_bus_projects_only_safe_envelope_metadata(api):
    client, controller = api
    run = controller._state.run_id
    event = {"type": "execution.task.running", "run_id": run, "payload": _task_metadata(run)}
    review = []
    controller.review_event_sink = review.append
    queue = controller.subscribe()
    valid = {"event_id": "evt-20261208T102030Z-a1b2", "experiment_id": controller._state.experiment_id,
             "timestamp_stage": "design", "ts": "2026-12-08T10:20:30.123456+00:00",
             "timestamp": "2026-12-08T10:20:30.123456Z"}
    try:
        await controller._broadcast_event({**event, **valid})
        await controller._broadcast_event({**event, **{key: {"token": "private-outer-value"} for key in valid}})
        await controller._broadcast_event({**event, **dict.fromkeys(valid, "private-scalar-value")})
        url = f"/api/runs/{run}/events?limit=3"
        buffered = client.get(url).json()["events"]
        assert buffered == review == [queue.get_nowait(), queue.get_nowait(), queue.get_nowait()]
        assert client.get(url).json()["events"] == buffered
        assert {key: buffered[0][key] for key in valid} == valid
        for delivered in buffered[1:]:
            assert not valid.keys() & delivered.keys()
            assert delivered["payload"]["task_id"] == "task-3"
    finally:
        controller.unsubscribe(queue)


@pytest.mark.asyncio
@pytest.mark.parametrize("seam", ["agent", "run-loop", "controller-log", "graph-bus"])
async def test_late_task_events_do_not_reach_any_new_run_sink(api, seam):
    from logging_system.logger_factory import build_logger_bundle

    client, controller = api
    previous = controller._state
    previous_loop = controller._new_execution_run_loop(interval_seconds=0, on_event=controller._broadcast_event)
    old_log = controller._logger_bundle.json_log_path
    controller._state = previous.model_copy(update={"run_id": "new-run"})
    controller._logger_bundle = build_logger_bundle(run_id="new-run", run_root=controller._deps.run_root,
                                                    logging_config={})
    # Also exercise a surviving loop whose state points to the newly named run,
    # and a retired loop whose local state still matches the old task.
    current_loop = controller._new_execution_run_loop(interval_seconds=0, on_event=controller._broadcast_event)
    queue = controller.subscribe()
    review = []
    controller.review_event_sink = review.append
    new_log = controller._logger_bundle.json_log_path
    before = {p: p.read_bytes() if p.exists() else None for p in (old_log, new_log)}
    baseline = controller.recent_events()
    def archives():
        return {p: p.read_bytes() for p in controller._deps.run_root.glob("*/runtime/loops/*/events.jsonl")}
    original_archives = archives()
    try:
        kind = {"type": "execution.task.running"}
        for event in ({**kind, "payload": _task_metadata(previous.run_id)},
                      {**kind, "payload": {"task_id": "unscoped"}},
                      {**kind, "run_id": previous.run_id, "payload": _task_metadata("new-run")}):
            if seam == "agent":
                await controller._emit_agent_execution_event(event)
            elif seam == "run-loop":
                await current_loop._emit_execution_event(event)
                await previous_loop._emit_execution_event(event)
            elif seam == "controller-log":
                await controller.emit_runtime_event(event_type=event["type"], message="late", payload=event["payload"],
                                                    run_id=event.get("run_id"))
            else:
                await controller._broadcast_event({"run_id": "new-run", **event, "message": "late"})
        assert {p: p.read_bytes() if p.exists() else None for p in before} == before
        assert archives() == original_archives
        assert not review and queue.empty() and controller.recent_events() == baseline
        assert not client.get("/api/runs/new-run/events").json()["events"]
        await current_loop._emit_execution_event({"type": "execution.task.running", "payload": _task_metadata("new-run")})
        assert queue.get_nowait()["payload"]["run_id"] == "new-run"
        assert len(review) == 1 and "task-3" in new_log.read_text()
    finally:
        controller.unsubscribe(queue)


@pytest.mark.asyncio
@pytest.mark.parametrize("persist", [True, False], ids=["journal-overlay", "live-only"])
async def test_run_details_refresh_overlays_live_tasks_without_starting_work(api, persist):
    from app import main
    from agents.harness.tasks import TaskScope, TaskSpec

    _, controller = api
    run = controller._state.run_id
    url = f"/api/runs/{run}"
    pool = controller._deps.agent_context.harness_coordinator
    scope = TaskScope(run, 0, "design", "try-4", "input-r1", "graph-r1", "choose")
    journal = controller._deps.run_root / run / "harness"
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def worker(task):
        calls.append(task.task_id)
        entered.set()
        await release.wait()
        return {"domain_outcome": "needs_review"}

    task = asyncio.create_task(pool.run(scope, TaskSpec("once", {"token": "private-input"}, worker),
                                        journal_dir=journal if persist else None))
    async with httpx.ASGITransport(app=main.app) as transport:
        async def get_details():
            # No HTTP client network path: send directly to the app's ASGI transport.
            response = await transport.handle_async_request(httpx.Request("GET", "http://test" + url))
            await response.aread()
            assert response.status_code == 200
            return response.json()
        try:
            await asyncio.wait_for(entered.wait(), 2)
            before = {p: p.read_bytes() for p in journal.glob("*.jsonl")}
            # The legacy snapshot has always initialized its supervisor baseline
            # on first read. That must not dispatch a worker or write task evidence.
            await get_details()
            assert len(calls) == 1
            assert {p: p.read_bytes() for p in journal.glob("*.jsonl")} == before
            state = controller._state.model_dump(mode="json")
            replies = [await get_details() for _ in range(2)]
            assert replies[0] == replies[1]
            reply = replies[0]
            assert reply["active"] and reply["run_dir"] == str(journal.parent)
            (record,) = reply["task_snapshots"]
            assert record["task_id"] == calls[0] and record["status"] == "running"
            assert "private-input" not in json.dumps(replies)
            assert len(calls) == 1 and controller._state.model_dump(mode="json") == state
            assert {p: p.read_bytes() for p in journal.glob("*.jsonl")} == before
        finally:
            release.set()
            await asyncio.wait_for(task, 2)
        final = await get_details()
        assert final["task_snapshots"][0]["status"] == "completed"
        assert final["snapshot"]["state"]["stage"] == state["stage"]
        assert "needs_review" not in json.dumps(final["task_snapshots"])
        assert journal.is_dir() is persist


def test_historical_run_details_recover_only_exact_unaliased_task_journals(api, tmp_path):
    from agents.harness.journal import Journal

    client, controller = api
    root = controller._deps.run_root
    run = "saved-run"
    journal_dir = root / run / "harness"
    writer = Journal(journal_dir)
    try:
        writer.append(_task_metadata(run))
        writer.append(_task_metadata("other-run", task_id="foreign-task"))
        writer.append(_task_metadata("unsafe-harness", task_id="disguised-task"))
    finally:
        writer.close()
    (root / "saved-alias").symlink_to(root / run, target_is_directory=True)
    outside = tmp_path / "outside-run"
    writer = Journal(outside / "harness")
    try:
        writer.append(_task_metadata("unsafe-harness", task_id="outside-task"))
    finally:
        writer.close()
    (root / "outside-alias").symlink_to(outside, target_is_directory=True)
    (root / "not-a-directory").touch()
    bad_journal_run = root / "unsafe-harness"
    bad_journal_run.mkdir()
    (bad_journal_run / "harness").symlink_to(journal_dir, target_is_directory=True)
    before = controller._state.model_dump(mode="json")
    response = client.get(f"/api/runs/{run}")
    assert response.status_code == 200
    reply = response.json()
    assert not reply["active"] and reply["snapshot"] is None and "printer_wait_checkpoint" in reply
    (record,) = reply["task_snapshots"]
    assert (record["run_id"], record["task_id"], record["status"], record["sequence"]) == (run, "task-3", "interrupted", 1)
    assert "private-" not in json.dumps(reply)
    assert client.get("/api/runs/saved%20run").status_code == 400
    for run_id in ("saved-alias", "outside-alias", "absent-run", "not-a-directory"):
        assert client.get(f"/api/runs/{run_id}").status_code == 404
    assert client.get("/api/runs/unsafe-harness").json()["task_snapshots"] == []
    (bad_journal_run / "harness").unlink()
    (bad_journal_run / "harness").symlink_to(outside / "harness", target_is_directory=True)
    assert client.get("/api/runs/unsafe-harness").json()["task_snapshots"] == []
    for path in journal_dir.glob("*.jsonl"):
        with path.open("ab") as stream:
            stream.write(b"malformed-complete-line-private-error\n")
    malformed = client.get(f"/api/runs/{run}").json()
    assert malformed["task_snapshots"] == [] and "private-error" not in json.dumps(malformed)
    assert controller._state.model_dump(mode="json") == before


@pytest.mark.asyncio
async def test_run_switch_during_journal_read_cannot_return_new_run_as_old_snapshot(api, monkeypatch):
    from agents.harness import journal
    from app import main

    _, controller = api
    previous = controller._state.run_id
    writer = journal.Journal(controller._deps.run_root / previous / "harness")
    try:
        writer.append(_task_metadata(previous))
    finally:
        writer.close()

    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    read_events = journal._events
    def events(directory_fd):
        loop.call_soon_threadsafe(entered.set)
        if not release.wait(3):
            raise AssertionError("The route did not yield during disk I/O")
        yield from read_events(directory_fd)

    monkeypatch.setattr(journal, "_events", events)
    async with httpx.ASGITransport(app=main.app) as transport:
        query = asyncio.create_task(transport.handle_async_request(httpx.Request("GET", f"http://test/api/runs/{previous}")))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            controller._state = controller._state.model_copy(update={"run_id": "replacement-run"})
            new_state = controller._state.model_dump(mode="json")
        finally:
            release.set()
            response = await asyncio.wait_for(query, 3)
        await response.aread()
    assert response.status_code == 200
    reply = response.json()
    assert not reply["active"] and reply["snapshot"] is None and reply["run_id"] == previous
    assert [row["run_id"] for row in reply["task_snapshots"]] == [previous]
    assert controller._state.model_dump(mode="json") == new_state


def test_fresh_controller_restores_paused_printer_checkpoint_from_exited_writer(tmp_path, request):
    import json
    import subprocess
    import sys
    from orchestrator.state import OrchestratorState, Stage

    root = tmp_path / "runs"
    run_id = "saved-printer-run"
    run = root / run_id
    artifact = run / "fixture.gcode"
    run.mkdir(parents=True)
    artifact.write_text("; inert checkpoint fixture\n")
    specimen = {"specimen_id": "tire-a", "slicer_result": {"sliced_artifact_path": str(artifact)},
                "print_result": {"post_publish_status": {"status": "printing", "task_id": "job-a"}}}
    result = run / "runtime/loops/loop-000001/specimen_agent/attempt-000001/result.json"
    result.parent.mkdir(parents=True)
    result.write_text(json.dumps({"data": {"specimen_result": specimen}}))
    state = OrchestratorState(run_id=run_id, experiment_id="experiment-a", active_session_id="session-a",
                              stage=Stage.SPECIMEN, current_experiment_spec={"specimen_id": "tire-a"},
                              retry_counters={"specimen": 1}, run_metadata={"specimen_result": specimen,
                              "runtime_approvals": {"plan-a": {"status": "pending"}}})
    transcript = run / "live_planning_transcript.jsonl"
    message = {"role": "orchestrator", "ok": False, "content": "printer completion wait timed out: fixture"}
    transcript.write_text(json.dumps(message) + "\n")
    planning = {"planning_session_id": "session-a", "transcript_path": str(transcript), "messages": [message]}
    data = [{"is_running": False, "state": state.model_dump(mode="json")}, planning, str(root), run_id]
    writer = subprocess.run(
        [sys.executable, "-c", "import json, sys; from pathlib import Path; "
         "from app.printer_wait_recovery import save_checkpoint; "
         "state, plan, root, run = json.load(sys.stdin); save_checkpoint(state, plan, Path(root), run)"],
        input=json.dumps(data), capture_output=True, text=True, timeout=20)
    assert writer.returncode == 0, writer.stderr

    client, controller = request.getfixturevalue("api")
    response = client.post(f"/api/runs/{run_id}/recovery/restore-printer-wait")
    assert response.status_code == 200, response.text
    assert response.json()["actuation_performed"] is False
    assert response.json()["task_id"] == "job-a"
    assert client.get("/live?fresh=1").status_code == 200
    restored = controller._state
    assert restored.run_id == run_id and restored.is_paused and restored.stage == state.stage
    assert restored.retry_counters == state.retry_counters
    assert restored.run_metadata["runtime_approvals"] == state.run_metadata["runtime_approvals"]
    assert restored.run_metadata["printer_wait_recovery"]["task_id"] == "job-a"
    assert restored.run_metadata["specimen_result"] == specimen
    assert client.get("/api/planning/session").json()["messages"][-1]["content"] == message["content"]
    assert client.post(f"/api/runs/{run_id}/recovery/restore-printer-wait").status_code == 409
