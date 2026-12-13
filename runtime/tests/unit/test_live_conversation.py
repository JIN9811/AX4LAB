"""Conversation routes run against an isolated disposable checkout, never the lab."""
import asyncio
import json
import subprocess
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from app import live_conversation as api
from tests.unit.test_primary_planning_backend import planning_clients


@pytest.mark.parametrize("provider", ["vllm", "openai"])
def test_chat_card_tool_is_display_only_and_scoped(planning_clients, monkeypatch, provider):
    ctx, requests, replies = planning_clients
    endpoint = next(iter(ctx.primary_backends[provider]._endpoint_routes))
    monkeypatch.setattr(api, "chat_options", lambda _: dict(provider=provider, endpoint_id=endpoint,
                                                          route_revision="current", available=True))
    owner = SimpleNamespace(_planning_session_id="session", _state=SimpleNamespace(run_id="run"),
                            _deps=SimpleNamespace(agent_context=ctx))
    app = FastAPI()
    api.register(app, lambda: owner)
    client = TestClient(app)
    def send():
        return client.post("/api/planning/chat", json=dict(session_id="session", run_id="run",
                           mode="chat", message="Compare two materials", route_revision="current"))

    choice = replies[provider]["choices"][0]
    choice.update(finish_reason="stop", message=dict(role="assistant", content="Hello"))
    assert send().json() == {"answer":"Hello"}
    wire = requests[-1][2]
    assert [t["function"]["name"] for t in wire["tools"]] == ["show_research_card", "lookup_evidence", "suggest_handoff"]
    fields = wire["tools"][0]["function"]["parameters"]["properties"]
    assert "everyday" in fields["answer"]["description"]
    assert wire["tool_choice"] == "auto" and wire["parallel_tool_calls"] is False
    assert "response_format" not in wire
    choice["message"]["content"] = '{"answer":"Text only","card":{"kind":"brief"}}'
    assert send().json() == {"answer":"Text only"}
    fn = dict(name="show_research_card")
    choice.update(finish_reason="tool_calls", message=dict(role="assistant", content=None,
                  tool_calls=[dict(id="c1", type="function", function=fn)]))
    for card in [dict(kind="brief", goal="Compare", conditions="25 °C"),
                 dict(kind="plan", goal="Compare", steps=[f"Step {n}" for n in range(1, 9)]),
                 dict(kind="clarify", missing="conditions", goal="Compare")]:
        reply = "I suggest tea. Which temperature?" if card["kind"] == "clarify" else "I suggest tea."
        fn["arguments"] = json.dumps(dict(answer=reply, **card))
        assert send().json() == {"answer":reply, "card":card}
    for invalid in [dict(kind="plan", goal="Test"), dict(kind="brief", goal="Test", confirmed=True),
                    dict(kind="brief", goal="x"*2001), dict(kind="clarify", missing="execute")]:
        fn["arguments"] = json.dumps(dict(answer="Review", **invalid))
        assert send().json() == {"answer":"Review"}
    fn["name"] = "start_experiment"
    assert send().status_code == 502
    assert [name for name, _, _ in requests] == [provider] * 10


@pytest.mark.parametrize("provider", ["vllm","openai"])
def test_scoped_chat_native_search_and_handoff(planning_clients, monkeypatch, provider):
    ctx, requests, replies = planning_clients
    endpoint = next(iter(ctx.primary_backends[provider]._endpoint_routes))
    monkeypatch.setattr(api, "chat_options", lambda _: dict(provider=provider, endpoint_id=endpoint,
                                                          route_revision="current", available=True))
    owner = SimpleNamespace(_planning_session_id="s", _state=SimpleNamespace(run_id="run"),
                            _deps=SimpleNamespace(agent_context=ctx))
    app = FastAPI()
    api.register(app, lambda: owner)
    client = TestClient(app)
    def send(message, name, **params):
        fn = dict(name=name, arguments=json.dumps(params))
        replies[provider]["choices"][0].update(finish_reason="tool_calls", message=dict(
            role="assistant", content=None, tool_calls=[dict(id="c1", type="function", function=fn)]))
        return client.post("/api/planning/chat", json=dict(session_id="s", run_id="run",
                           mode="chat", message=message, route_revision="current"))
    searches = []
    async def search(kind, query):
        searches.append((kind, query))
        replies[provider]["choices"][0].update(finish_reason="stop",message={"content":'{"answer":"Result [1]"}'})
        return {"status":"ok","items":[{"title":"Publication","snippet":"Summary"}]}
    monkeypatch.setattr(api, "search_public", search)
    result = send("Find published papers on TPU", "lookup_evidence", kind="papers", query="TPU").json()
    assert result["answer"] == "Result [1]" and result["evidence"]["items"][0]["title"] == "Publication"
    assert len(requests) == 2 and "tools" not in requests[-1][2]
    assert all(p == provider for p, _, _ in requests)
    for dest, msg in [("system","Change UI settings"), ("orc","실험 실행해")]:
        result = send(msg, "suggest_handoff", destination=dest, draft=msg).json()
        assert result["handoff"] == {"destination":dest,"draft":msg}
        assert "proposal" not in result
    mixed = send("Compare our run with TPU papers", "lookup_evidence", kind="papers", query="TPU").json()
    assert mixed["search_offer"]["query"] == "TPU"
    assert "evidence" not in send("Thanks!", "lookup_evidence", kind="papers", query="TPU").json()
    assert searches == [("papers", "TPU")]
    assert send("Read device status", "lookup_evidence", kind="telemetry").status_code == 403


def test_openai_compatible_without_tools_retries_only_unsupported_schema(planning_clients, monkeypatch):
    import httpx
    ctx, calls, replies = planning_clients
    monkeypatch.setattr(api, "chat_options", lambda _: dict(provider="openai", endpoint_id="api-main",
                                                          route_revision="current", available=True))
    owner = SimpleNamespace(_planning_session_id="s", _state=SimpleNamespace(run_id="run"),
                            _deps=SimpleNamespace(agent_context=ctx))
    app = FastAPI()
    api.register(app, lambda: owner)
    client = TestClient(app)
    backend = ctx.primary_backends["openai"]
    original, attempts = backend.complete, []
    async def send(**kwargs):
        attempts.append(kwargs["model"])
        if "tool_request" in kwargs:
            response = httpx.Response(400, text="tools unsupported", request=httpx.Request("POST", "https://fixture.invalid"))
            response.raise_for_status()
        return await original(**kwargs)
    monkeypatch.setattr(backend, "complete", send)
    replies["openai"]["choices"][0]["message"]["content"] = json.dumps(
        {"handoff":{"destination":"system", "draft":"Change theme"}})
    body = dict(session_id="s", run_id="run", mode="chat", message="Change theme", route_revision="current")
    assert client.post("/api/planning/chat", json=body).json()["handoff"]["destination"] == "system"
    assert attempts == ["endpoint:api-main"] * 2 and "tools" not in calls[0][2]


def test_json_compat_confirm_and_stale(live, monkeypatch):
    searches = []
    async def search(kind, query):
        searches.append((kind, query))
        return {"status":"empty","items":[]}
    monkeypatch.setattr(api, "search_public", search)
    live.context.replies.extend([{"lookup":{"kind":"papers","query":"TPU"}},
                                 {"handoff":{"destination":"system","draft":"설정 변경"}}])
    assert live.send(message="TPU 최신 논문 찾아줘").json()["evidence"]["status"] == "empty"
    assert live.send(message="설정 변경").json()["handoff"]["destination"] == "system"
    args = dict(message="our private comparison", lookup={"kind":"papers","query":"gyroid"})
    assert live.send("system", **args).status_code == 422
    assert live.send(**args).is_success
    assert live.send(lookup={"kind":"web","query":"secret=never"}).status_code == 422
    assert live.send(lookup={"kind":"execute","query":"run"}).status_code == 422
    assert searches == [("papers","TPU"),("papers","gyroid")]
    async def stale(kind, query):
        live.endpoint["route_revision"] = "changed"
        return {"items":[],"status":"empty"}
    monkeypatch.setattr(api, "search_public", stale)
    assert live.send(**args).status_code == 409
    assert len(live.context.calls) == 2


@pytest.mark.parametrize("prompt", ["Compare our run with papers on gyroid lattices.", "우리 런과 자이로이드 논문을 비교해줘"])
def test_mixed_comparison_never_silently_stops_after_local_search(live, prompt):
    live.context.replies.append({"lookup":{"kind":"runs"}})
    data = live.send(message=prompt).json()
    assert data["search_offer"]["kind"] == "papers"
    assert "our" not in data["search_offer"]["query"] and "우리" not in data["search_offer"]["query"]


def test_direct_terms_and_mixed_research_keep_local_data_out_of_search(live, monkeypatch):
    calls = []
    async def find(kind, query):
        calls.append((kind,query))
        return {"status":"ok","items":[{"title":"Open reference", "snippet":"Published."}]}
    monkeypatch.setattr(api, "search_public", find)
    live.owner._deps.run_root = live.tmp_path
    live.owner._state.loop_count = 0
    live.owner._state.stage = "analysis"
    live.owner._state.experiment_evaluations = [{"objective_score":7.81}]
    live.context.replies.extend([{"answer":"Search [1]"},{"answer":"Comparison [1][2]"}])
    assert live.send(message="TPU", direct=True, lookup={"kind":"papers","query":"TPU"}).json()["evidence"]
    mixed = live.send(message="Compare our run to TPU papers",direct=True,
                      lookup={"kind":"papers","query":"Compare our run to TPU papers"})
    assert "search_offer" in mixed.json()
    compared = live.send(message="Compare our run to TPU papers", lookup={"kind":"papers","query":"TPU"})
    assert "7.81" in str(compared.json()["evidence"]) and "7.81" in str(live.context.calls[-1])
    assert calls == [("papers","TPU")]*2


def test_local_only_retrieval_and_no_tool_recursion(live):
    live.owner._deps.run_root = live.tmp_path
    live.owner._state.loop_count = 1
    live.owner._state.stage = "design"
    live.context.replies.extend([{"lookup":{"kind":"run"}}, {"answer":"설계 중 [1]","handoff":{"destination":"orc","draft":"go"}}])
    result = live.send(message="현재 런 확인").json()
    assert result["evidence"]["private"] and "handoff" not in result
    assert "design" in str(live.context.calls[-1])
    live.endpoint["local_recall"] = False
    assert live.send(lookup={"kind":"run"}).status_code == 403
    assert len(live.context.calls) == 2


def test_chat_uses_api_when_local_offline_without_retargeting_stale_turns(planning_clients):
    from app import chat_attachment_routes as routes

    ctx, requests, replies = planning_clients
    for key, adapter in ctx.primary_backends.items():
        for name, row in adapter._endpoint_routes.items():
            row.update(id=name, provider=key, capabilities={"text": True})
            if key == "vllm":
                row["base_url"] = "http://127.0.0.1:8001/v1"
        replies[key]["choices"][0].update(finish_reason="stop", message=dict(role="assistant", content='{"answer":"Hi"}'))
    owner = SimpleNamespace(_planning_session_id="session", _state=SimpleNamespace(run_id="run"),
                            _deps=SimpleNamespace(agent_context=ctx))
    app, router = FastAPI(), APIRouter()
    api.register(router, lambda: owner)
    app.include_router(router)
    client = TestClient(app)
    def send(revision, mode="chat"):
        return client.post("/api/planning/chat", json={"session_id":"session", "run_id":"run",
            "mode":mode, "message":"Hello", "route_revision":revision})

    local = routes.attachment_options(owner)
    assert local["local_recall"]
    assert local["ready"] is False
    cloud = routes.chat_options(owner)
    assert cloud["provider"] == "openai" and not cloud["local_recall"]
    assert cloud["remote_recall"] is True
    assert send(cloud["route_revision"], "system").status_code == 403
    assert send(local["route_revision"]).status_code == 409
    assert send(cloud["route_revision"]).json() == {"answer":"Hi"}
    assert ctx.active_backend == "vllm"
    ctx.primary_backends["openai"]._api_routing_enabled = False
    assert routes.chat_options(owner) == local
    assert send(cloud["route_revision"]).status_code == 409
    assert [p for p, _, _ in requests] == ["openai"]


@pytest.mark.asyncio
async def test_shared_route_for_live_harness_knowledge_and_profile(planning_clients, monkeypatch):
    from app import chat_attachment_routes as routes
    from agents.harness.integration import decision_endpoint
    from knowledge.source_runtime import curation_context
    from fastapi import HTTPException

    ctx, requests, replies = planning_clients
    owner = SimpleNamespace(_deps=SimpleNamespace(agent_context=ctx))
    for provider, adapter in ctx.primary_backends.items():
        for name, row in adapter._endpoint_routes.items():
            row.update(id=name, provider=provider, capabilities={"text": True})
        ctx.model_routers[provider]._task_routes["knowledge_query"] = "orchestrator"
    local = ctx.primary_backends["vllm"]
    ready = True
    monkeypatch.setattr(local, "is_serving", lambda ref: ready and ref == "endpoint:local-main")
    options = routes.chat_options(owner)
    assert options["provider"] == "vllm"
    assert options["ready"] is True
    assert decision_endpoint(ctx, "vllm", {}, "orchestrator_plan")[0] == "vllm"
    assert decision_endpoint(ctx, "vllm", {"backend":"openai"}, "orchestrator_plan")[0] == "openai"
    assert curation_context(ctx).active_backend == "vllm"
    assert ctx.runtime_profile()["effective_routes"]["orchestrator"] == {
        "provider":"vllm", "endpoint_id":"local-main", "model":"gemma4:31b"}
    with routes.live_destination(owner, options["route_revision"]):
        await ctx.complete("orchestrator_plan", "hello")
        ready = False
        with pytest.raises(HTTPException, match="destination changed"):
            await ctx.complete("orchestrator_plan", "private")
    assert routes.chat_options(owner)["provider"] == "openai"
    assert [p for p, _, _ in requests] == ["vllm"]


@pytest.mark.asyncio
async def test_live_uses_only_credentialed_api_fallback(planning_clients):
    from app import chat_attachment_routes as routes
    ctx, requests, _ = planning_clients
    api = ctx.primary_backends["openai"]
    primary = api._endpoint_routes["api-main"]
    primary.update(id="api-main", provider="openai", capabilities={"text": True}, access_token="")
    api._endpoint_routes["second"] = dict(primary, id="second", model="other", access_token="test")
    ctx.model_routers["openai"]._models["orchestrator"]["fallback"] = "endpoint:second"
    owner = SimpleNamespace(_deps=SimpleNamespace(agent_context=ctx))
    choice = routes.chat_options(owner)
    assert choice["endpoint_id"] == "second"
    with routes.live_destination(owner, choice["route_revision"]):
        await ctx.complete("orchestrator_plan", "hello")
    assert [r[2]["model"] for r in requests] == ["other"]


@pytest.fixture
def live(monkeypatch, tmp_path):
    context = SimpleNamespace(calls=[], replies=[])
    async def complete(task, prompt, *, reference_check, timeout_s):
        reference_check()
        assert task == "orchestrator_plan"
        context.calls.append(json.loads(prompt))
        return SimpleNamespace(text=json.dumps(context.replies.pop(0)))

    context.complete = complete
    endpoint = {"available": True, "local_recall": True, "route_revision": "route"}
    monkeypatch.setattr(api, "chat_options", lambda _: endpoint)
    owner = SimpleNamespace(
        _planning_session_id="session", _paths=SimpleNamespace(repository_root=tmp_path),
        _state=SimpleNamespace(run_id="run", run_metadata={"latest_guardian_decision": {
            "decision": "recover", "reason_code": "example", "private": "not-for-context"}}),
        _deps=SimpleNamespace(agent_context=context), _planning_request_lock=asyncio.Lock(),
        _run_starting=False, _admitting_execution=False, _run_task=None, _planning_handoff_active=lambda: False,
    )
    app, router = FastAPI(), APIRouter()
    api.register(router, lambda: owner)
    app.include_router(router)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 5010),
                        headers={"Origin": "http://127.0.0.1"})
    scope = {"session_id": "session", "run_id": "run", "route_revision": "route"}
    def send(mode="chat", **values):
        return client.post("/api/planning/chat", json={**scope, "mode": mode, "message": "start", **values})

    def apply(proposal, **values):
        return client.post("/api/planning/chat/apply", json={**scope, "proposal_id": proposal["id"],
            "digest": proposal["digest"], "approved": True, **values})
    return SimpleNamespace(**locals())


def test_read_only_chat_never_submits_commands_or_stale_context(live):
    live.context.replies.append({"answer": "Plain text"})
    assert live.send().json()["answer"] == "Plain text"
    assert live.send(run_id="stale").status_code == 409
    assert live.send(route_revision="old").status_code == 409
    assert live.send(mode="orc").status_code == 422
    assert live.send(message="password=abc").status_code == 422
    assert len(live.context.calls) == 1
    assert "not-for-context" not in str(live.context.calls)


def test_chat_rejects_credentials_in_model_answers_before_history(live):
    live.context.replies.extend([{"answer":"password: test-secret"}, {"answer":"Next"}])
    response = live.send()
    assert response.status_code == 422 and "test-secret" not in response.text
    assert live.send().json()["answer"] == "Next"


def test_chat_includes_bounded_public_references_without_reading_runtime(live):
    from knowledge.context_service import KnowledgeContextService
    from utils.runtime_paths import current_paths
    paths = current_paths()
    live.context.knowledge_service = KnowledgeContextService(paths.repository_root, data_root=live.tmp_path,
        wiki_corpus_root=paths.system_root / "knowledge/wiki", wiki_source_root=paths.repository_root)
    live.context.replies.append({"answer":"AX4LAB"})
    result = live.send(message="AX4LAB은 뭐야?")
    assert result.status_code == 200
    packet = live.context.calls[-1]
    assert packet["reference_only"][0]["citation_id"] == "wiki:platform-overview"
    assert 0 < len(packet["reference_only"]) <= 3
    assert all(len(item["content"]) <= 2000 for item in packet["reference_only"])
    assert "guardian" not in packet


def test_remote_system_is_explicit_public_question_only(live):
    live.endpoint["local_recall"] = False
    live.context.replies.append({"answer": "Public", "before": "a", "after": "b"})
    assert live.send("system", message="What is AX4LAB?").status_code == 403
    assert live.send("system", public_question=True,
                     history=[{"question":"private", "answer":"secret"}]).status_code == 422
    response = live.send("system", public_question=True, message="What is AX4LAB?")
    assert response.json() == {"answer":"Public"}
    assert set(live.context.calls[-1]) == {"question", "instruction", "reference_only"}


def test_system_requires_local_destination_and_browser(live):
    live.endpoint["local_recall"] = False
    assert live.send("system").status_code == 403
    live.endpoint["local_recall"] = True
    live.client.headers["Origin"] = "https://outside.example"
    assert live.send("system").status_code == 403
    assert not live.context.calls


@pytest.mark.parametrize("key", ["latest_guardian_gate_decision", "latest_guardian_gate", "guardian_gates"])
def test_system_reads_gate_decision_not_just_hardware_alerts(live, key):
    record = {"decision": "block", "reason_code": "NO_MOTION"}
    gate = {"guardian_decision": {**record, "payload": "private"}}
    live.owner._state.run_metadata = {key: {"latest_guardian_gate_decision": record,
                                           "latest_guardian_gate": gate, "guardian_gates": [gate]}[key]}
    assert api.guardian_evidence(live.owner) == record


@pytest.fixture
def repo(live):
    base = live.tmp_path / "runtime"
    target = base / "web/static/bo_visualization.js"
    test = base / "tests/js/bo_posterior_surface.test.cjs"
    for path in (target, test):
        path.parent.mkdir(parents=True)
    (target.parent / "bo_posterior_surface.js").write_text("// fixture\n")
    (target.parent / "planning.js").write_text("// line\n" * 2000 + "function runLiveQuickAction() {}\n")
    target.write_text("module.exports = '#112233';\n")
    test.write_text("const value = require('../../web/static/bo_visualization.js');\n"
                    "require('node:assert').equal(value, '#123456');\n")
    for args in (["init", "-q", "-b", "main"], ["add", "runtime"],
                 ["-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-qm", "initial"]):
        subprocess.run(["git", *args], cwd=live.tmp_path, check=True)
    def propose(value="'#123456'"):
        live.context.replies.append({"answer": "Proposed", "before": "'#112233'", "after": value})
        return live.send("system", message="Update bo_visualization.js")
    return SimpleNamespace(**locals())


def test_edit_runs_regression_before_one_time_reviewed_apply(live, repo):
    assert repo.propose("broken").status_code == 422
    response = repo.propose()
    assert response.status_code == 200, response.text
    proposal = response.json()["proposal"]
    assert "#123456" in proposal["diff"] and "#112233" in repo.target.read_text()
    assert live.context.calls[-1]["guardian"] == {"decision": "recover", "reason_code": "example"}
    assert live.apply(proposal, approved=False).status_code == 422
    assert live.apply(proposal, digest="0"*64).status_code == 409
    live.owner._run_starting = True
    assert live.apply(proposal).status_code == 409
    live.owner._run_starting = False
    import hashlib
    result = live.apply(proposal)
    assert result.status_code == 200
    assert result.json()["content_sha256"] == hashlib.sha256(repo.target.read_bytes()).hexdigest()
    assert "#123456" in repo.target.read_text()
    assert live.apply(proposal).status_code == 409


def test_concurrent_edits_cannot_be_overwritten(live, repo):
    proposal = repo.propose().json()["proposal"]
    repo.target.write_text("other edit")
    assert live.apply(proposal).status_code == 409
    assert repo.target.read_text() == "other edit"


def test_tested_executable_diff_is_not_appliable(live, repo):
    result = repo.propose("'#123456'; console.log('test')").json()["proposal"]
    assert "console.log" in result["diff"] and "id" not in result
    assert "#112233" in repo.target.read_text()


def test_named_function_in_long_file(live, repo):
    live.context.replies.append({"answer": "Definition"})
    reply = live.send("system", message="Explain runLiveQuickAction in planning.js")
    assert reply.status_code == 200
    assert "function runLiveQuickAction" in live.context.calls[-1]["source"]


@pytest.mark.asyncio
async def test_chat_in_flight_does_not_block_system_or_allow_duplicate_chat(live, repo):
    import httpx
    entered, finish = asyncio.Event(), asyncio.Event()
    async def complete(task, prompt, **kw):
        if json.loads(prompt)["question"] == "chat":
            entered.set()
            await finish.wait()
        return SimpleNamespace(text='{"answer":"done"}')
    live.context.complete = complete
    origin = "http://127.0.0.1"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=live.app),
                                 base_url=origin, headers={"Origin": origin}) as client:
        def send(mode, message):
            return client.post("/api/planning/chat", json={**live.scope, "mode":mode, "message":message})
        first = asyncio.create_task(send("chat", "chat"))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            assert (await send("chat", "duplicate")).status_code == 409
            second = await asyncio.wait_for(send("system", "Explain bo_visualization.js"), 2)
            assert second.status_code == 200, second.text
        finally:
            finish.set()
            assert (await first).status_code == 200


def test_non_main_can_read_but_not_propose(live, repo):
    subprocess.run(["git", "switch", "-qc", "serving"], cwd=live.tmp_path, check=True)
    live.context.replies.append({"answer":"Read only"})
    assert live.send("system", message="Explain bo_visualization.js").status_code == 200
    assert "proposal" not in repo.propose().json()
    assert "#112233" in repo.target.read_text()


def test_memory_is_opt_in_confirmed_local_and_bound_to_one_browser(live):
    from knowledge.context_service import KnowledgeContextService
    live.context.knowledge_service = KnowledgeContextService(live.tmp_path)
    def memory(action, **kw):
        return live.client.post("/api/planning/chat/memory", json={**live.scope, "action":action, **kw})
    assert memory("status").json()["enabled"] is False
    value = "Use SI units"
    assert memory("save", text=value, confirmed=True).status_code == 409
    enabled = memory("enable")
    assert "httponly" in enabled.headers["set-cookie"].lower()
    version = enabled.json()["revision"]
    assert memory("save", text=value, revision=version).status_code == 422
    assert memory("save", text="password=redacted", confirmed=True, revision=version).status_code == 422
    saved = memory("save", text=value, confirmed=True, revision=version).json()
    record = saved["items"][0]
    assert record["content"] == value
    live.context.replies.extend([{"answer":"SI"}, {"answer":"public"}])
    assert live.send(memory_revision=saved["revision"]).is_success
    assert live.context.calls[-1]["preferences"] == [value]
    assert memory("disable").is_success
    assert memory("enable", revision=saved["revision"]).status_code == 409
    assert live.send(memory_revision=saved["revision"]).status_code == 409
    assert live.send().is_success and value not in str(live.context.calls[-1])
    restored = memory("enable").json()
    assert restored["items"][0]["content"] == value
    cookies = dict(live.client.cookies)
    live.client.cookies.clear()
    assert memory("enable").json()["items"] == []
    live.client.cookies.clear()
    live.client.cookies.update(cookies)
    assert memory("forget", revision=restored["revision"], record_id=record["record_id"],
                  confirmed=True, expected_revision=record["revision"]).json()["items"] == []
    live.endpoint["local_recall"] = False
    assert live.send(memory_revision=restored["revision"]).status_code == 403
    assert memory("enable").status_code == 403
    assert len(live.context.calls) == 2


@pytest.mark.asyncio
async def test_separate_api_memory_consent(live):
    from knowledge.context_service import KnowledgeContextService
    live.context.knowledge_service = KnowledgeContextService(live.tmp_path)
    def memory(action, **kw):
        return live.client.post("/api/planning/chat/memory", json={**live.scope, "action":action, **kw})
    local = memory("enable").json()
    saved = memory("save", text="Private", confirmed=True, revision=local["revision"]).json()
    live.endpoint.update(local_recall=False, remote_recall=True, route_revision="api-a")
    live.scope["route_revision"] = "api-a"
    assert memory("status").json()["enabled"] is False
    assert memory("enable").status_code == 422
    enabled = memory("enable",confirmed=True).json()
    assert enabled["items"] == []
    pref = memory("save",text="Use SI",confirmed=True,revision=enabled["revision"]).json()
    live.context.replies.append({"answer":"Noted"})
    assert live.send(memory_revision=pref["revision"]).is_success
    assert live.context.calls[-1]["preferences"] == ["Use SI"]
    assert live.send("system",public_question=True,memory_revision=pref["revision"]).status_code == 422
    assert live.send(memory_revision=saved["revision"]).status_code == 409
    live.endpoint["route_revision"] = live.scope["route_revision"] = "api-b"
    assert memory("list").json()["items"] == []
    assert live.send(memory_revision=pref["revision"]).status_code == 409
    live.endpoint["route_revision"] = live.scope["route_revision"] = "api-a"
    assert memory("disable").is_success
    assert live.send(memory_revision=pref["revision"]).status_code == 409
    live.endpoint.update(local_recall=True,remote_recall=False,route_revision="route")
    live.scope["route_revision"] = "route"
    assert memory("list").json()["items"] == saved["items"]


@pytest.mark.asyncio
async def test_live_history_and_recommendations_are_run_and_endpoint_bound(live):
    from app.controller import MainController
    from app.research_advice import Hold, previous_report
    from agents.base_agent import live_model_route
    owner = live.owner
    owner._planning_transcript_path = lambda: live.tmp_path / "history.jsonl"
    row = {"role":"operator", "content":"Local question", "live_route_revision":"local", "live_run_id":"run"}
    owner._planning_messages = [row]
    page_row = MainController._compact_planning_message_for_display(row)
    page_row["research_advice_ref"] = {"run_id":"run", "session_id":"session"}
    owner.planning_messages_page = lambda **kw: {"messages":[page_row]}
    with live_model_route(lambda: {"route_revision":"local"}):
        assert previous_report(owner, "session")
        assert "Local question" in MainController._planning_memory_context(owner)
        owner._state.run_id = "next"
        assert "Local question" not in MainController._planning_memory_context(owner)
    owner._state.run_id = "run"
    with live_model_route(lambda: {"route_revision":"api"}):
        with pytest.raises(Hold):
            previous_report(owner, "session")
    assert "Local question" not in MainController._planning_memory_context(owner)


@pytest.mark.asyncio
async def test_all_three_lanes_share_two_slots_and_the_same_endpoint(planning_clients, monkeypatch):
    from app import chat_attachment_routes as routes
    from backends.llm_lease import LLMLeaseCoordinator

    ctx, requests, replies = planning_clients
    ctx.llm_lease = LLMLeaseCoordinator()
    adapter = ctx.primary_backends["openai"]
    for key, row in adapter._endpoint_routes.items():
        row.update(id=key, provider="openai", capabilities={"text":True})
    replies["openai"]["choices"][0].update(finish_reason="stop", message=dict(role="assistant", content='{"answer":"ok"}'))
    owner = SimpleNamespace(_planning_session_id="session", _state=SimpleNamespace(run_id="run"),
                            _deps=SimpleNamespace(agent_context=ctx))
    revision = routes.chat_options(owner)["route_revision"]
    scope = {"session_id":"session", "run_id":"run", "route_revision":revision}
    app, router = FastAPI(), APIRouter()
    api.register(router, lambda: owner)
    app.include_router(router)
    release = asyncio.Event()
    complete = adapter.complete

    async def delayed(**kwargs):
        await release.wait()
        return await complete(**kwargs)

    async def orc():
        with routes.live_destination(owner, revision):
            return await ctx.complete("orchestrator_plan", "ORC")

    async def wait_for_queue():
        while not ctx.llm_lease.status()["waiting"]:
            await asyncio.sleep(0.005)

    monkeypatch.setattr(adapter, "complete", delayed)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        turns = asyncio.gather(orc(), *(
            client.post("/api/planning/chat", json={**scope, "mode":mode, "message":mode,
                                                    "public_question":mode == "system"})
            for mode in ("chat", "system")))
        try:
            await asyncio.wait_for(wait_for_queue(), 3)
            assert ctx.llm_lease.status()["active_count"] == 2
            assert len(ctx.llm_lease.status()["waiting"]) == 1
        finally:
            release.set()
            plan, chat, system = await asyncio.wait_for(turns, 3)
    assert json.loads(plan.text) == chat.json() == system.json() == {"answer":"ok"}
    assert [provider for provider, _, _ in requests] == ["openai"] * 3
    assert not ctx.llm_lease.status()["active"]


@pytest.mark.asyncio
async def test_live_orc_uses_displayed_destination_only(planning_clients):
    from app import chat_attachment_routes as routes
    ctx, requests, replies = planning_clients
    for provider, adapter in ctx.primary_backends.items():
        for name, row in adapter._endpoint_routes.items():
            row.update(id=name, provider=provider, capabilities={"text": True})
    owner = SimpleNamespace(_deps=SimpleNamespace(agent_context=ctx))
    options = routes.chat_options(owner)
    assert options["provider"] == "openai"
    with routes.live_destination(owner, options["route_revision"]):
        await ctx.complete("orchestrator_plan", "hello")
        ctx.primary_backends["openai"]._api_routing_enabled = False
        with pytest.raises(Exception, match="destination changed"):
            await ctx.complete("orchestrator_plan", "stale")
    assert [p for p, _, _ in requests] == ["openai"]
    assert ctx.active_backend == "vllm"
