"""OpenAI-compatible wire contract, exercised without a network connection."""
import json

import httpx
import pytest

from agents.harness.context import ContextBudget, ContextBudgetExceeded, harness_request_budget
from backends import llm_backend
from backends.openai_client import OpenAIBackend
from backends.vllm_client import VLLMBackend
from test_agent_harness_integration import Endpoint, base_context, module_context, state_named


TOOL = {"type": "function", "function": {"name": "inspect", "parameters": {"type": "object"}}}


def call(call_id="new", arguments="{}"):
    return {"id": call_id, "type": "function", "function": {"name": "inspect", "arguments": arguments}}


def native(history=(), tools=None):
    cls = getattr(llm_backend, "NativeToolRequest", None)
    assert cls is not None, "A backend-neutral native request must be available"
    return cls(tools=[TOOL] if tools is None else tools, messages=list(history))


def serve(monkeypatch, calls, *, finish="tool_calls", content=None):
    posts = []
    async def post(self, url, **kwargs):
        posts.append(kwargs["json"])
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [{
            "finish_reason": finish, "message": {"role": "assistant", "tool_calls": calls, "content": content}
        }]})
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return posts


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter", [OpenAIBackend, VLLMBackend])
async def test_native_wire_history_and_null_content(monkeypatch, adapter):
    posts = serve(monkeypatch, [call(arguments='{"reading":"ok"}')])
    history = [{"role": "assistant", "content": None, "tool_calls": [call("old")]},
               {"role": "tool", "tool_call_id": "old", "content": "observed"}]
    backend = adapter(api_key="synthetic")
    response = await backend.complete(model="m", system_prompt="system", user_prompt="user",
                                      tool_request=native(history))
    payload, = posts
    assert payload["tools"] == [TOOL] and payload["messages"][2:] == history
    assert payload["tool_choice"] == "auto" and payload["parallel_tool_calls"] is True
    assert response.text == ""
    proposal, = response.tool_calls
    assert (proposal.id, proposal.name, json.loads(proposal.arguments)) == ("new", "inspect", {"reading": "ok"})
    await backend.complete(model="m", system_prompt="s", user_prompt="u")
    assert not {"tools", "tool_choice", "parallel_tool_calls"}.intersection(posts[1])


@pytest.mark.asyncio
@pytest.mark.parametrize("module", [False, True])
@pytest.mark.parametrize("failure", ["none", "truncated", "bad_json", "duplicate", "unsupported", "budget"])
async def test_native_context_never_changes_endpoint_or_protocol(tmp_path, monkeypatch, module, failure):
    calls = [call(), call()] if failure == "duplicate" else [call(arguments="{" if failure == "bad_json" else "{}")]
    posts = serve(monkeypatch, calls, finish="length" if failure == "truncated" else "tool_calls")
    async def unexpected(_):
        pytest.fail("unsupported adapter must never be invoked")
    backend = Endpoint(unexpected) if failure == "unsupported" else VLLMBackend()
    if failure != "unsupported":
        backend._endpoint_routes = Endpoint(unexpected)._endpoint_routes
    base = base_context(tmp_path, backend)
    ctx = module_context(base, state_named("native-context"), []) if module else base
    request = native(tools=[{**TOOL, "function": {**TOOL["function"], "description": "x" * 2000}}])
    with harness_request_budget(ContextBudget(2000 if failure == "budget" else 20000, 50, 50)):
        if failure == "none":
            result = await ctx.complete("design_reasoning", "u", tool_request=request)
            assert [c.id for c in result.tool_calls] == ["new"]
        else:
            with pytest.raises(ContextBudgetExceeded if failure == "budget" else ValueError):
                await ctx.complete("design_reasoning", "u", tool_request=request)
    assert len(posts) == (0 if failure in {"budget", "unsupported"} else 1)
    if failure == "none":
        system = posts[0]["messages"][0]["content"]
        if module:
            assert system == "controlled system"
        else:
            assert "Return JSON only." not in system and "function call" in system


@pytest.mark.asyncio
async def test_full_history_budget_and_immutable_admitted_request(tmp_path, monkeypatch):
    posts = serve(monkeypatch, [call()])
    backend = VLLMBackend()
    backend._endpoint_routes = Endpoint(None)._endpoint_routes
    ctx = base_context(tmp_path, backend)
    history = [{"role": "assistant", "content": None, "tool_calls": [call("old")]},
               {"role": "tool", "tool_call_id": "old", "content": "측정" * 999}]
    request = native(history)
    history[1]["content"] = "short"
    with harness_request_budget(ContextBudget(5000, 500, 500)), pytest.raises(ContextBudgetExceeded):
        await ctx.complete("design_reasoning", "u", tool_request=request)
    assert not posts


@pytest.mark.parametrize("history", [
    [{"role": "user", "content": "injected"}],
    [{"role": "tool", "tool_call_id": "old", "content": "orphan"}],
    [{"role": "assistant", "content": None, "tool_calls": [call("old")]}],
    [{"role": "assistant", "content": None, "tool_calls": [call("old"), call("old")]}],
])
def test_history_cannot_inject_or_leave_unmatched_tool_results(history):
    with pytest.raises(ValueError):
        native(history)


@pytest.mark.asyncio
@pytest.mark.parametrize("choice,parallel,calls", [
    ("none", True, [call()]), ("required", True, []),
    ({"type": "function", "function": {"name": "other"}}, True, []),
    ({"type": "function", "function": {"name": "other"}}, True, [call()]),
    ("auto", False, [call("first"), call("second")]),
])
async def test_native_response_cannot_contradict_requested_choice_or_parallelism(monkeypatch, choice, parallel, calls):
    posts = serve(monkeypatch, calls, finish="tool_calls" if calls else "stop", content=None if calls else "prose")
    other = {"type": "function", "function": {"name": "other", "parameters": {"type": "object"}}}
    req = llm_backend.NativeToolRequest([TOOL, other], tool_choice=choice, parallel_tool_calls=parallel)
    with pytest.raises(ValueError):
        await OpenAIBackend(api_key="synthetic").complete(model="m", system_prompt="s", user_prompt="u", tool_request=req)
    assert len(posts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("choice,calls", [("none", []), ("required", [call()]),
    ({"type": "function", "function": {"name": "inspect"}}, [call()])])
async def test_native_response_accepts_matching_choice(monkeypatch, choice, calls):
    serve(monkeypatch, calls, finish="tool_calls" if calls else "stop", content=None if calls else "prose")
    req = llm_backend.NativeToolRequest([TOOL], tool_choice=choice, parallel_tool_calls=False)
    result = await OpenAIBackend(api_key="synthetic").complete(model="m", system_prompt="s", user_prompt="u", tool_request=req)
    assert [c.wire() for c in result.tool_calls] == calls
    assert result.text == ("" if calls else "prose")


@pytest.mark.parametrize("module", [False, True])
async def test_verified_native_group_is_archived_once_without_provider_arguments(tmp_path, monkeypatch, module):
    from agents.base_agent import AgentResult
    from app.tool_evidence import read
    from utils.agent_artifact_archive import archive_agent_run, record_tool_artifact

    posts=serve(monkeypatch,[call("private-id-one",'{"fixture":"never-archive"}'),call("private-id-two")])
    backend=VLLMBackend()
    backend._endpoint_routes = Endpoint(None)._endpoint_routes
    base=base_context(tmp_path,backend)
    state=state_named("native-archive")
    ctx=module_context(base,state,[]) if module else base
    root=tmp_path/"run-evidence"
    base.artifact_run_root=root

    class Research:
        name="design_agent"
        @archive_agent_run
        async def run(self,state,ctx):
            model=await ctx.complete("design_reasoning","u",tool_request=native())
            assert len(model.tool_calls)==2
            record_tool_artifact("decision_response","design.decision",dict(
                response=json.dumps(call("repeat")),tool_call_id="repeat"))
            return AgentResult(True,"ok",{})

    with harness_request_budget(ContextBudget(20000,50,50)):
        result=await Research().run(state,ctx)
    assert len(posts)==1
    assert result.success and result.data.get("artifact_execution")
    counts=read(root,state.run_id)
    assert counts["native_responses"]==1 and counts["owners"]["design"]["actions"]=={"inspect":2}
    log=next((root/state.run_id).rglob("events.jsonl")).read_text()
    assert '"native_model_response"' in log and "private-id" not in log and "never-archive" not in log
