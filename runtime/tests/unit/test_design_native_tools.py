"""Exercise native Design through the real owner, registered route and HTTP payload."""
import asyncio
import json

import httpx
import pytest

from agents.design.agent import DesignAgent
from backends.vllm_client import VLLMBackend
from test_agent_harness_integration import ENABLED, Endpoint, base_context, module_context, state_named
from test_design_decision import request


CID = "cand-1-01"
READ = request("inspect_candidate", CID)
HISTORY = request("inspect_history")
ACCEPT = request("accept_candidate", CID, evidence_refs=[f"candidate:{CID}", "context:history"])


def frame(key, proposal):
    args = {**proposal["arguments"], "reason": proposal["reason"], "evidence_refs": proposal["evidence_refs"]}
    return {"id": key, "type": "function", "function": {"name": proposal["tool"], "arguments": json.dumps(args)}}


async def graph(tmp_path, monkeypatch, steps, posts, *, protocol="native", budget=6, timeout=2):
    async def post(self, url, **kwargs):
        posts.append(kwargs["json"])
        item = next(steps)
        if isinstance(item, asyncio.Event):
            await item.wait()
        native = isinstance(item, list)
        msg = {"role": "assistant", "content": None, "tool_calls": item} if native else {
            "role": "assistant", "content": json.dumps(item)}
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [
            {"finish_reason": "tool_calls" if native else "stop", "message": msg}]})
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    backend = VLLMBackend()
    backend._endpoint_routes = Endpoint(None)._endpoint_routes
    state = state_named("graph-fixture")
    state.run_metadata["design_decision_settings"] = {"max_calls": budget, "timeout_s": timeout}
    ctx = module_context(base_context(tmp_path, backend), state, [], settings={**ENABLED, "tool_protocol": protocol})
    return await DesignAgent().run(state, ctx)


@pytest.mark.asyncio
async def test_batch_reads_preserve_owner_outcome_in_two_model_rounds(tmp_path, monkeypatch):
    reads = [frame("a", READ), frame("b", HISTORY)]
    json_posts, native_posts = [], []
    sequential = await graph(tmp_path/"json", monkeypatch, iter([READ, HISTORY, ACCEPT]), json_posts, protocol="json")
    batched = await graph(tmp_path/"native", monkeypatch, iter([reads, [frame("c", ACCEPT)]]), native_posts, budget=2)
    assert batched.success and sequential.success
    assert batched.data["experiment_spec"]["candidate_id"] == sequential.data["experiment_spec"]["candidate_id"] == CID
    assert len(native_posts) == 2 and len(json_posts) == 3
    first, second = native_posts
    assert first["tool_choice"] == "auto" and first["parallel_tool_calls"]
    assert {t["function"]["name"] for t in first["tools"]} == set(ENABLED["allowed_tools"])
    assert first["messages"][:2] == second["messages"][:2]
    assistant, a, b = second["messages"][2:]
    assert assistant == {"role": "assistant", "content": None, "tool_calls": reads}
    assert [a["tool_call_id"], b["tool_call_id"]] == ["a", "b"]
    assert CID in a["content"] and "prior_count" in b["content"] and "context:history" in b["content"]
    assert [x["request"] for x in batched.data["design_decision"]["trace"]] == [READ, HISTORY, ACCEPT]


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [
    [frame("a", READ), frame("b", request("return_to_owner"))],
    [frame("a", request("return_to_owner")), frame("b", request("return_to_owner"))],
    [frame("a", HISTORY), frame("b", request("inspect_history", evidence_refs=["context:history"]))],
    [frame("a", READ), frame("a", HISTORY)],
    [frame("a", READ), frame("b", request("inspect_candidate", "missing"))],
    [frame("a", READ), frame("b", request("printer.start"))],
    [frame("a", READ), frame("b", request("inspect_history", arguments={"wall_thickness_mm": 3}))],
    {"tool": "return_to_owner", "arguments": {}, "reason": "JSON is not a native call", "evidence_refs": ["context:request"]},
])
async def test_rejects_entire_invalid_batch_without_any_owner_dispatch(tmp_path, monkeypatch, batch):
    posts = []
    result = await graph(tmp_path, monkeypatch, iter([batch]), posts)
    assert len(posts) == 1 and "tools" in posts[0]
    assert not result.success and "experiment_spec" not in result.data
    decision = result.data["design_decision"]
    assert decision["failure_code"] == "DESIGN_DECISION_INVALID"
    assert not any("result" in entry for entry in decision["trace"])
    if batch == [frame("a", READ), frame("b", request("return_to_owner"))]:
        assert [entry["tool_call_id"] for entry in decision["trace"]] == ["a", "b"]


@pytest.mark.asyncio
async def test_reused_id_from_previous_round_reaches_owner_review(tmp_path, monkeypatch):
    posts = []
    result = await graph(tmp_path, monkeypatch, iter([[frame("a", HISTORY)], [frame("a", ACCEPT)]]), posts)
    assert not result.success and len(posts) == 2
    assert result.data["failure_code"] == "DESIGN_DECISION_INVALID"
    assert [e["request"] for e in result.data["design_decision"]["trace"] if "result" in e] == [HISTORY]


@pytest.mark.asyncio
async def test_stale_native_response_records_no_tool_results(tmp_path, monkeypatch):
    backend = VLLMBackend()
    backend._endpoint_routes = Endpoint(None)._endpoint_routes
    posts = []
    async def post(self, url, **kwargs):
        posts.append(url)
        backend._endpoint_routes["alpha"]["model"] = "replacement"
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [
            {"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None,
             "tool_calls": [frame("a", READ), frame("b", HISTORY)]}}]})
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    state = state_named("stale")
    ctx = module_context(base_context(tmp_path, backend), state, [], settings={**ENABLED, "tool_protocol": "native"})
    result = await DesignAgent().run(state, ctx)
    assert not result.success and len(posts) == 1
    assert result.data["failure_code"] == "DESIGN_DECISION_INVALID"
    assert not any("result" in entry for entry in result.data["design_decision"]["trace"])


@pytest.mark.asyncio
async def test_native_deadline_and_cancellation_do_not_retry(tmp_path, monkeypatch):
    posts = []
    timed = await graph(tmp_path/"deadline", monkeypatch, iter([asyncio.Event()]), posts, timeout=0.03)
    assert len(posts) == 1 and "tools" in posts[0] and timed.data["failure_code"] == "DESIGN_DECISION_TIMEOUT"
    posts.clear()
    task = asyncio.create_task(graph(tmp_path/"cancel", monkeypatch, iter([asyncio.Event()]), posts))
    async with asyncio.timeout(2):
        while not posts:
            await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(posts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["bad_args", "duplicate", "unknown", "length", "invalid_json", "invalid_envelope",
                                 "stale", "inputs", "budget", "unsupported", "http_failure"])
async def test_rejected_wire_response_has_only_a_current_sanitized_receipt(tmp_path, monkeypatch, case):
    state, posts = state_named("receipt"), []
    backend = Endpoint(None) if case == "unsupported" else VLLMBackend()
    backend._endpoint_routes = Endpoint(None)._endpoint_routes
    secret = "sensitive-provider-content-" * 200
    async def post(self, url, **kwargs):
        posts.append(url)
        if case == "stale":
            backend._endpoint_routes["alpha"]["model"] = "rotated"
        if case == "inputs":
            state.active_goal = "revised"
        if case in ("invalid_json", "http_failure"):
            return httpx.Response(200 if case == "invalid_json" else 503, request=httpx.Request("POST", url), text=secret)
        if case == "invalid_envelope":
            return httpx.Response(200, request=httpx.Request("POST", url), json=[secret])
        call = frame("one", READ)
        if case in ("bad_args", "stale", "inputs"):
            call["function"]["arguments"] = secret
        if case == "unknown":
            call["function"]["name"] = secret
        msg = {"role": "assistant", "content": secret, "tool_calls": [call] * (2 if case == "duplicate" else 1)}
        return httpx.Response(200, request=httpx.Request("POST", url), json={"model": secret, "choices": [
            {"finish_reason": "length" if case == "length" else "tool_calls", "message": msg}]})
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    settings = {**ENABLED, "tool_protocol": "native"}
    if case == "budget":
        settings["context_window_tokens"] = 3073
    ctx = module_context(base_context(tmp_path, backend), state, [], settings=settings)
    if case == "inputs":
        with pytest.raises(ValueError, match="Design inputs changed"):
            await DesignAgent().run(state, ctx)
    else:
        result = await DesignAgent().run(state, ctx)
        decision = result.data["design_decision"]
        assert not result.success and decision["failure_code"] == "DESIGN_DECISION_INVALID"
    events = [json.loads(s) for path in tmp_path.rglob("events.jsonl") for s in path.read_text().splitlines()]
    records = [e["payload"]["data"] for e in events if e.get("event") == "decision_response"]
    assert not any(e.get("event") == "evidence_result" for e in events)
    assert len(posts) == int(case not in ("budget", "unsupported"))
    if case in ("stale", "inputs", "budget", "unsupported", "http_failure"):
        assert records == []
        if case != "inputs":
            assert decision["llm_used"] is False and decision["trace"] == []
    else:
        assert decision["llm_used"] and decision["model"] == "endpoint:alpha"
        assert len(records) == 1 and records == decision["trace"]
        receipt = records[0]["native_rejection"]
        assert receipt["call_count"] == {"duplicate": 2, "invalid_json": 0, "invalid_envelope": 0}.get(case, 1)
        assert receipt["finish_reason"] == {"length": "length", "invalid_json": "unknown",
                                             "invalid_envelope": "unknown"}.get(case, "tool_calls")
        assert len(json.dumps(records)) < 500 and "sensitive-provider" not in json.dumps(records)


@pytest.mark.asyncio
@pytest.mark.parametrize("calls", [False, True], ids=["oversized_prose", "oversized_call"])
async def test_oversized_native_response_archives_one_bounded_receipt(tmp_path, monkeypatch, calls):
    marker = "private-oversized-content"
    if calls:
        proposal = frame("one", {**READ, "reason": marker})
        # Valid JSON and owner arguments; padding alone exceeds the output limit.
        proposal["function"]["arguments"] = " " * 16001 + proposal["function"]["arguments"]
        reply = [proposal]
    else:
        reply = marker * 1000
    posts = []
    result = await graph(tmp_path, monkeypatch, iter([reply]), posts)
    decision = result.data["design_decision"]
    assert len(posts) == 1 and decision["llm_used"] and decision["failure_code"] == "DESIGN_DECISION_INVALID"
    events = [json.loads(s) for path in tmp_path.rglob("events.jsonl") for s in path.read_text().splitlines()]
    records = [e["payload"]["data"] for e in events if e.get("event") == "decision_response"]
    assert not any(e.get("event") == "evidence_result" for e in events)
    assert len(records) == 1 and records == decision["trace"]
    assert records[0]["native_rejection"] == {"reason": "output_too_large", "call_count": int(calls)}
    assert len(json.dumps(records)) < 500 and marker not in json.dumps(records)
