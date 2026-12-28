"""Observable decisions and timings without replaying the owners."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents.core.orchestrator.decision import _native_handoff
from agents.harness.evaluation import evaluate_run, recorded_runs
from agents.harness.metrics import TaskMetrics
from agents.harness.projection import project_task_metadata
from agents.harness.tasks import (
    HarnessCoordinator,
    TaskScope,
    measure_provider,
    measured_lease,
    task_metrics,
)
from app.routes.run_control import install_run_control


async def test_counters_distinguish_retries_images_and_owner_decisions():
    stats = TaskMetrics()
    calls = []

    async def send(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise TimeoutError("sensitive provider message")
        return SimpleNamespace(raw={"usage": {"prompt_tokens": 11, "completion_tokens": 0}})

    packet = {"model": "local", "user_prompt": "sensitive text"}
    with pytest.raises(TimeoutError):
        await stats.infer(send, packet)
    await stats.infer(send, packet)
    await stats.infer(send, {**packet, "images": ["private"]})
    await stats.infer(send, {**packet, "metadata": {"attempt": 3}})
    stats.proposal(False)
    stats.proposal(True)
    stats.owner_result(
        SimpleNamespace(success=False, data={"orchestration_decision": {"status": "deferred"}})
    )
    counters = stats.fields()
    assert counters["owner_result"] == "deferred"
    assert counters["provider_calls"] == len(calls) == 4
    assert counters["compared_inputs"] == counters["usage_calls"] == 3
    assert counters["provider_errors"] == counters["repeated_inputs"] == 1
    assert counters["valid_proposals"] == counters["invalid_proposals"] == 1
    assert counters["prompt_tokens"] == 33 and counters["completion_tokens"] == 0
    assert "sensitive" not in json.dumps(counters)
    assert (
        project_task_metadata(
            {
                "failure_kind": "private",
                "owner_result": "x",
                "provider_ms": -2,
                "provider_calls": True,
                "raw": object(),
            }
        )
        == {}
    )


def test_totals_keep_children_out_of_percentiles_and_ignore_other_runs():
    base = {"run_id": "r", "status": "completed", "module_id": "design", "loop_index": 0}
    records = [
        dict(base, elapsed_ms=5, native_owners={"vision": 1}, native_sessions=1),
        dict(base, elapsed_ms=11, owner_result="unsuccessful"),
        dict(base, elapsed_ms=300, parent_task_id="root"),
        dict(base, status="interrupted", loop_index=1),
        dict(base, run_id="different", loop_index=3),
    ]
    result = evaluate_run("r", records, cycle=1)
    assert result["cycles"] == [1, 2]
    assert result["totals"]["tasks"] == result["totals"]["completed"] == 3
    assert result["totals"]["owner_results"] == {"unsuccessful": 1}
    assert result["totals"]["p50_ms"] == 8
    assert result["totals"]["p95_ms"] == 11
    assert result["agents"][0]["delegated_sessions"] == {"vision": 1}
    old = evaluate_run("r", records, cycle=2)["totals"]
    assert old["interrupted"] == 1 and old["pending"] == 0
    assert old["queue_ms"] is old["provider_ms"] is old["prompt_tokens"] is None


async def test_archived_report_is_read_only_and_one_based(tmp_path):
    assert recorded_runs(tmp_path / "missing") == []
    journal = tmp_path / "archive" / "harness"
    pool = HarnessCoordinator()

    @asynccontextmanager
    async def acquire():
        yield

    async def provider(**kwargs):
        return SimpleNamespace(raw={"input_tokens": 20, "output_tokens": 4})

    async def run(ctx):
        async with measured_lease(SimpleNamespace(acquire=acquire)):
            await measure_provider(provider, {"user_prompt": "never-logged"})
        task_metrics().proposal(True)
        return 1

    await pool.run_owner(TaskScope("archive", 1, "design", "inv", "rev"), run, journal=journal)
    (tmp_path / "alias").symlink_to(tmp_path / "archive", target_is_directory=True)
    app = FastAPI()
    deps = SimpleNamespace(
        run_root=tmp_path, agent_context=SimpleNamespace(harness_coordinator=None)
    )
    install_run_control(
        app,
        SimpleNamespace(controller=SimpleNamespace(_deps=deps), _current_run_id=lambda: "current"),
    )
    before = [p.read_bytes() for p in journal.glob("*.jsonl")]
    assert before and b"never-logged" not in b"".join(before)
    with TestClient(app) as client:
        assert client.get("/api/harness/runs").json()["runs"] == ["archive"]
        url = "/api/runs/archive/agent-evaluation"
        assert client.get(url + "?cycle=0").status_code == 422
        assert client.get(url + "?cycle=1").json()["totals"]["tasks"] == 0
        detail = client.get(url + "?cycle=2")
        assert detail.headers["cache-control"] == "no-store"
        stats = detail.json()["totals"]
        assert stats["completed"] == stats["valid_proposals"] == stats["provider_calls"] == 1
        assert stats["lease_wait_ms"] >= 0 and stats["provider_ms"] >= 0
        assert stats["prompt_tokens"] == 20 and stats["completion_tokens"] == 4
        assert client.get("/api/runs/missing/agent-evaluation").status_code == 404
    assert before == [p.read_bytes() for p in journal.glob("*.jsonl")]


def test_native_handoff_preserves_distinct_packets_and_original_inputs():
    packet = {"schema": "proposal", "value": 1}
    data = {
        "handoff_packet": packet,
        "design_candidate": dict(packet),
        "bo_observation": dict(packet, value=True),
    }
    source = {
        "evidence": {"boundary:result": {"result_data": data}},
        "tools": ["base"],
        "response_schema": {},
    }
    view = _native_handoff(source)
    outputs = view["evidence"]["boundary:result"]["result_data"]
    assert "tools" not in view and "response_schema" not in view
    assert outputs["design_candidate"] == {"same_contract_ref": "result_data.handoff_packet"}
    assert outputs["bo_observation"]["value"] is True
    assert data["design_candidate"]["value"] == 1 and source["tools"] == ["base"]


def test_handoff_view_keeps_disagreements_and_distinct_corrective_actions():
    actions = [
        {"stage": "design", "owner": "guardian", "action_id": "a", "status": "open"},
        {"stage": "design", "owner": "guardian", "action_id": "b", "status": "closed"},
    ]
    gate = {
        "schema": "guardian_gate_result.v1",
        "stage": "design",
        "decision": "allow",
        "guardian_decision": {"stage": "design", "decision": "defer"},
        "corrective_actions": actions,
    }
    packet = {"evidence": {"boundary:result": {"guardian_context": gate}}}
    view = _native_handoff(packet)["evidence"]["boundary:result"]["guardian_context"]
    assert view["guardian_decision"] == {"same_as_gate": ["stage"], "decision": "defer"}
    shared = view["corrective_actions"]["shared_fields"]
    assert [{**shared, **row} for row in view["corrective_actions"]["items"]] == actions
    assert gate["corrective_actions"] is actions
    assert gate["guardian_decision"]["stage"] == "design"
