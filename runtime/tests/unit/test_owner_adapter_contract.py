"""The same real owner and module context through each adapter's HTTP boundary."""

import asyncio
import base64
import json
from pathlib import Path

import httpx
import pytest

from agents.design.agent import DesignAgent
from agents.vision.decision import review_visual_evidence
from backends.model_router import ModelRouter
from backends.openai_client import OpenAIBackend
from backends.vllm_client import VLLMBackend
from graphs import load_module_config
from orchestrator.langgraph_runtime import ModuleRuntimeContext
from orchestrator.state import Stage
from test_agent_harness_integration import ENABLED, base_context, module_context, state_named
from test_design_decision import request
from test_design_native_tools import ACCEPT, CID, HISTORY, READ, frame
from test_manipulation_decision import state as manipulation_state
from test_vision_decision import capture as make_capture


PROVIDERS = ("openai", "vllm")
BODY = "private-provider-response"


@pytest.fixture
def endpoints(tmp_path):
    backends = {"openai": OpenAIBackend(api_key="default-cloud-key"),
                "vllm": VLLMBackend(api_key="default-local-key")}
    routers = {}
    for provider, adapter in backends.items():
        adapter._endpoint_routes = {
            f"{provider}-pinned": {"provider": provider, "model": f"{provider}:served",
                                   "base_url": f"https://{provider}-pinned.invalid/model/v1",
                                   "access_token": f"{provider}-private-token", "capabilities": {"vision": True}},
        }
        routers[provider] = ModelRouter({"models": {"worker": {"primary": f"endpoint:{provider}-pinned"}},
                                        "task_routes": {"design_reasoning": "worker", "vision_observation": "worker"}})
    base = base_context(tmp_path, backends["vllm"])
    base.model_router, base.model_routers = routers["vllm"], routers
    base.primary_backends = backends
    base.fallback_backends = {"vllm": backends["openai"], "openai": backends["vllm"]}
    base.backend_fallbacks = {"vllm": "openai", "openai": "vllm"}
    return base, backends


def design_context(base, state, provider, events, *, native=True, route=None):
    shell = module_context(base, state, events).runtime_module_config()
    shell["llm"] = {"backend": provider, "model": f"endpoint:{route or provider + '-pinned'}"}
    shell["owner_task_lifecycle"] = True
    shell["harness"] = ({**ENABLED, "tool_protocol": "native", "reserved_output_tokens": 192}
                        if native else {"enabled": False, "tool_protocol": "native"})
    return ModuleRuntimeContext(base, shell, Stage.DESIGN, state=state, execution_event_emitter=events.append)


def at_transport(monkeypatch, responder, *, before_send=None):
    real_client = httpx.AsyncClient
    def client(**kwargs):
        if before_send is not None:
            before_send()
        return real_client(transport=httpx.MockTransport(responder), **kwargs)
    monkeypatch.setattr(httpx, "AsyncClient", client)


def wire_response(calls, *, finish="tool_calls", **fields):
    return httpx.Response(200, json={"choices": [{"finish_reason": finish, "message": {
        "role": "assistant", "content": None, "tool_calls": calls, **fields}}]})


def check_post(post, provider, *, cap, native=True):
    assert post.method == "POST"
    assert str(post.url) == f"https://{provider}-pinned.invalid/model/v1/chat/completions"
    assert post.headers["Authorization"] == f"Bearer {provider}-private-token"
    assert "openai-organization" not in post.headers and "openai-project" not in post.headers
    packet = json.loads(post.content)
    assert packet["model"] == f"{provider}:served"
    field, not_field, role = (("max_completion_tokens", "max_tokens", "developer") if provider == "openai"
                               else ("max_tokens", "max_completion_tokens", "system"))
    assert not_field not in packet and packet[field] == cap
    assert packet["messages"][0]["role"] == role and packet["messages"][1]["role"] == "user"
    assert ("metadata" in packet) is (provider == "vllm")
    if native:
        assert packet["tool_choice"] == "auto" and packet["tools"]
    else:
        assert not {"tools", "tool_choice", "parallel_tool_calls"}.intersection(packet)
    return packet


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("case", ["accepted", "malformed", "refused", "truncated", "raw_error", "timeout", "429",
                                  "redirect", "wrong_endpoint", "revision_before_send", "rotate_key", "stale_reply",
                                  "disabled"])
async def test_design_adapter_contract(endpoints, monkeypatch, tmp_path, provider, case):
    base, backends = endpoints
    row = backends[provider]._endpoint_routes[f"{provider}-pinned"]
    posts, events = [], []
    state = state_named(f"design-{provider}")
    state.run_metadata["design_decision_settings"] = {"max_calls": 2, "timeout_s": 2}
    native = case != "disabled"
    ctx = design_context(base, state, provider, events, native=native,
                         route="unregistered" if case == "wrong_endpoint" else None)
    reads = [frame("a", READ), frame("b", HISTORY)]

    def before_send():
        if case == "revision_before_send":
            row["base_url"] = "https://unregistered.invalid/v1"
        if case == "rotate_key":
            row["access_token"] = "replacement-private-key"

    def respond(post):
        posts.append(post)
        if case == "timeout":
            raise httpx.ReadTimeout(BODY, request=post)
        if case in {"raw_error", "429", "redirect"}:
            return httpx.Response({"raw_error": 503, "429": 429, "redirect": 307}[case], text=BODY,
                                  headers={"Retry-After": "2", "Location": "https://unregistered.invalid/v1"})
        if case == "disabled":
            return wire_response([], finish="stop", content=json.dumps(request("accept_candidate", CID)))
        if case == "stale_reply":
            row["model"] = "replacement-revision"
        if case == "malformed":
            return httpx.Response(200, text=BODY)
        if case == "refused":
            return wire_response(reads, refusal=BODY)
        if case == "truncated":
            return wire_response(reads, finish="length", content=BODY)
        return wire_response(reads if len(posts) == 1 else [frame("c", ACCEPT)])

    at_transport(monkeypatch, respond, before_send=before_send)
    result = await DesignAgent().run(state, ctx)
    decision = result.data["design_decision"]
    packets = [check_post(post, provider, cap=192 if native else (1200 if provider == "openai" else 256), native=native)
               for post in posts]
    if case in {"accepted", "disabled"}:
        assert result.success and result.data["experiment_spec"]["candidate_id"] == CID
        assert decision["model"] == f"endpoint:{provider}-pinned"
        if native:
            first, second = packets
            assert first["parallel_tool_calls"] is True and first["messages"][:2] == second["messages"][:2]
            assistant, obs_a, obs_b = second["messages"][2:]
            assert assistant["tool_calls"] == reads and assistant["content"] is None
            assert [observation["tool_call_id"] for observation in (obs_a, obs_b)] == ["a", "b"]
            assert [e["request"] for e in decision["trace"]] == [READ, HISTORY, ACCEPT]
        else:
            assert len(posts) == 1 and not decision.get("harness_task")
    else:
        assert not result.success and "experiment_spec" not in result.data
        assert decision["failure_code"] == "DESIGN_DECISION_INVALID"
        assert not any("result" in e for e in decision["trace"])
        assert not any(e["type"] == "design.candidate_ready" for e in events)
        never_sent = case in {"wrong_endpoint", "revision_before_send", "rotate_key"}
        assert len(posts) == (0 if never_sent else 1)
        if case in {"malformed", "refused", "truncated"}:
            (entry,) = decision["trace"]
            assert decision["llm_used"] and entry["native_rejection"]["reason"] == (
                "invalid_json" if case == "malformed" else "incomplete_response")
        else:
            assert not decision["llm_used"] and decision["trace"] == []
            assert decision["error_type"] == {"wrong_endpoint": "InitialEndpointUnavailable",
                "revision_before_send": "EndpointBindingChanged", "rotate_key": "EndpointBindingChanged",
                "stale_reply": "EndpointBindingChanged", "raw_error": "HTTPStatusError", "timeout": "ReadTimeout",
                "429": "HTTPStatusError", "redirect": "HTTPStatusError"}[case]
    for output in (json.dumps(result.data), json.dumps(events), "".join(p.read_text() for p in tmp_path.rglob("*.jsonl"))):
        assert all(secret not in output for secret in (BODY, "pinned.invalid", "unregistered.invalid", "private-key", "private-token"))
    assert base.harness_coordinator.status()["active_count"] == base.llm_lease.status()["active_count"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("case", ["cancel", "deadline"])
async def test_admitted_design_transport_settles_without_retry(endpoints, monkeypatch, provider, case):
    base, _ = endpoints
    state = state_named("suspended-design")
    state.run_metadata["design_decision_settings"] = {"max_calls": 2, "timeout_s": 0.15 if case == "deadline" else 2}
    entered, blocked, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
    posts, events = [], []
    async def respond(post):
        posts.append(post)
        entered.set()
        try:
            await blocked.wait()
        finally:
            finished.set()

    at_transport(monkeypatch, respond)
    work = asyncio.create_task(DesignAgent().run(state, design_context(base, state, provider, events)))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        if case == "cancel":
            work.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(work, 2)
        else:
            result = await asyncio.wait_for(work, 2)
            assert not result.success and result.data["design_decision"]["failure_code"] == "DESIGN_DECISION_TIMEOUT"
    finally:
        if not work.done():
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
    assert len(posts) == 1 and finished.is_set()
    assert base.harness_coordinator.status()["active_count"] == base.llm_lease.status()["active_count"] == 0
    rows = base.harness_coordinator.task_snapshots_for_run(state.run_id)
    assert rows and all(row["status"] == ("cancelled" if case == "cancel" else "completed") for row in rows)
    assert not any(e["type"] == "design.candidate_ready" for e in events)


@pytest.mark.asyncio
async def test_paired_pins_keep_two_live_owner_states_separate(endpoints, monkeypatch):
    base, _ = endpoints
    posts, entered, release = {}, asyncio.Event(), asyncio.Event()
    owners = {provider: state_named(f"pair-{provider}") for provider in PROVIDERS}
    for provider, state in owners.items():
        state.active_goal += f" ({provider}-only-goal)"

    async def respond(post):
        provider = next(name for name in PROVIDERS if post.url.host == f"{name}-pinned.invalid")
        assert provider not in posts
        posts[provider] = check_post(post, provider, cap=192)
        if len(posts) == 2:
            entered.set()
        await release.wait()
        return (wire_response([frame("pick", request("accept_candidate", CID))]) if provider == "openai"
                else wire_response([], refusal=BODY, finish="stop"))

    at_transport(monkeypatch, respond)
    tasks = {p: asyncio.create_task(DesignAgent().run(s, design_context(base, s, p, []))) for p, s in owners.items()}
    try:
        await asyncio.wait_for(entered.wait(), 2)
        for p, packet in posts.items():
            other = next(name for name in PROVIDERS if name != p)
            prompt = packet["messages"][1]["content"]
            assert f"{p}-only-goal" in prompt and f"{other}-only-goal" not in prompt
            rows = base.harness_coordinator.task_snapshots_for_run(owners[p].run_id)
            assert {row["status"] for row in rows} == {"waiting_for_children", "running"}
        assert base.harness_coordinator.status()["active_count"] == base.llm_lease.status()["active_count"] == 2
    finally:
        release.set()
        succeeded, rejected = await asyncio.wait_for(asyncio.gather(*tasks.values()), 2)
    assert succeeded.success and succeeded.data["experiment_spec"]["candidate_id"] == CID
    assert not rejected.success and "experiment_spec" not in rejected.data
    assert base.harness_coordinator.status()["active_count"] == base.llm_lease.status()["active_count"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_vision_adapter_preserves_ordered_image_bytes_and_provider_cap(endpoints, monkeypatch, tmp_path, provider):
    base, _ = endpoints
    posts = []
    def respond(post):
        posts.append(post)
        return wire_response([frame("image-check", request("accept_visual_evidence", arguments={"contract_id": "pickup"},
                                                           evidence_refs=["frame:current"]))])

    at_transport(monkeypatch, respond)
    evidence = make_capture.__wrapped__(tmp_path)
    state = manipulation_state()
    module = load_module_config(Path(__file__).resolve().parents[2] / "graphs/modules/vision/module.yaml").model_dump(exclude_none=True)
    module["llm"] = {"backend": provider, "model": f"endpoint:{provider}-pinned"}
    ctx = ModuleRuntimeContext(base, module, Stage.VISION, state=state)
    result = await review_visual_evidence(state, ctx, evidence, "pickup")
    assert result["status"] == "accepted", result
    (post,) = posts
    packet = check_post(post, provider, cap=2048 if provider == "openai" else 1536)
    assert packet["parallel_tool_calls"] is False
    _, raw, annotated = packet["messages"][1]["content"]
    assert [base64.b64decode(image["image_url"]["url"].split(",", 1)[1]) for image in (raw, annotated)] == [
        Path(evidence[key]).read_bytes() for key in ("raw_frame_path", "annotated_frame_path")]
    if provider == "vllm":
        assert packet["metadata"]["harness_budget"]["reserved_image_tokens"] == 8192
