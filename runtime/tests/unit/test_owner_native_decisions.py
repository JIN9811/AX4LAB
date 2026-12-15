"""Exercise installed owner bindings and validators with only HTTP replaced."""
import json
from unittest.mock import AsyncMock
from pathlib import Path

import httpx
import pytest

from backends.vllm_client import VLLMBackend
from graphs import load_module_config
from orchestrator.langgraph_runtime import ModuleRuntimeContext
from orchestrator.state import Stage
from test_agent_harness_integration import base_context, Endpoint
import test_specimen_decision as specimen
import test_orchestrator_decision as orc
import test_manipulation_decision as man
import test_equipment_decision as eqp
import test_knowledge_decision as knw
import test_bo_decision as bo


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", ["manipulation", "vision", "specimen", "orchestrator"])
async def test_narrowed_prompt_and_schema_share_the_same_callable_names(tmp_path, monkeypatch, owner):
    from agents.manipulation.decision import select_manipulation_tool
    from agents.vision.decision import select_vision_tool

    def choose(offered, step):
        name, = offered
        args = {k: v["enum"][0] for k, v in offered[name]["properties"].items() if "enum" in v}
        refs = {"manipulation": "task:configured", "vision": "context:task",
                "specimen": "context:request", "orchestrator": "context:a"}
        return name, dict(args, evidence_refs=[refs[owner]], reason="Current scope only.")

    allowed = {"manipulation": "lerobot.manipulation.start", "vision": "return_to_owner",
               "specimen": "return_to_owner", "orchestrator": "prepare_handoff"}[owner]
    ctx, posts = route(owner, tmp_path, monkeypatch, choose,
                       edit=lambda cfg: cfg["harness"].update(allowed_tools=[allowed]))
    if owner == "manipulation":
        result = await select_manipulation_tool(man.state(), ctx, allowed, {"mtc_task": {"revision": 12}})
        assert result["request"]["tool"] == allowed
    elif owner == "vision":
        await select_vision_tool(man.state(), ctx, "pickup")
    elif owner == "specimen":
        state, _, evidence, execute = specimen.setup([])
        await specimen.decide_specimen(state, ctx, "s1", evidence, execute)
        execute.assert_not_called()
    else:
        handlers = {"prepare_handoff": AsyncMock(return_value={"ok": True}), "defer": AsyncMock()}
        await orc.decision.decide_orchestration(orc.state(), ctx, context=orc.context(), handlers=handlers)
    post, = posts
    prompt = post["messages"][1]["content"]
    params = {t["function"]["name"]: t["function"]["parameters"] for t in post["tools"]}
    if owner == "orchestrator":
        packet = json.JSONDecoder().raw_decode(prompt[prompt.index('{"operation"'):])[0]
        assert params[allowed]["properties"]["candidate"]["enum"] == ["design"]
        handlers["prepare_handoff"].assert_awaited_once()
    elif owner == "specimen":
        packet = json.JSONDecoder().raw_decode(prompt[prompt.index('{"context"'):])[0]["context"]
    else:
        packet = json.loads(prompt.split("\nCONTEXT:\n")[1])
        if owner == "vision":
            assert {r["tool"] for r in packet["response_examples"]} == set(params)
    assert set(packet["tools"]) == set(params)


@pytest.mark.asyncio
async def test_rs_service_proposal_native(tmp_path, monkeypatch):
    from agents.manipulation.preparation import ensure_ready
    from device_bridges.lerobot.tools import register_lerobot_tools
    from mcp_tools.tool_registry import ToolRegistry
    from orchestrator.state import Mode
    from test_rs_preparation import status
    def choose(tools, step):
        name = "prepare_rs_services"
        assert set(tools) == {name, "return_to_owner"}
        return name, dict(proposal_id=tools[name]["properties"]["proposal_id"]["enum"][0],
                          reason="Reviewed startup", evidence_refs=["task:configured"])
    state = man.state()
    state.mode, state.stage = Mode.LIVE, Stage.DESIGN
    tools = ToolRegistry()
    provider = register_lerobot_tools(tools, repo_root=tmp_path).rebot_provider
    starts = []
    monkeypatch.setattr(provider, "service_status", lambda: {
        "services":status(True, True, True) if starts else status()})
    monkeypatch.setattr(provider, "prepare_service", lambda service: starts.append(service) or {"success":True})
    ctx, posts = route("manipulation", tmp_path, monkeypatch, choose, state=state, tools=tools)
    task = dict(task_id="printer-scale-utm-left", revision=12, mode="planning", target="physical")
    await ensure_ready(state, ctx, task, approved=True, guard=lambda: None)
    assert starts == ["planning"]
    assert len(posts) == 1


def route(owner, tmp_path, monkeypatch, choose, *, edit=None, state=None, mutate=None, tools=None):
    posts = []
    async def post(self, url, **kwargs):
        packet = kwargs["json"]
        posts.append(packet)
        definitions = {t["function"]["name"]: t["function"]["parameters"] for t in packet["tools"]}
        name, args = choose(definitions, len(posts))
        msg = {"role": "assistant", "content": None, "tool_calls": [
            {"id": f"r{len(posts)}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
        if mutate:
            mutate(msg)
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [
            {"finish_reason": "tool_calls", "message": msg}]})
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    backend = VLLMBackend()
    backend._endpoint_routes = Endpoint(None)._endpoint_routes
    backend._endpoint_routes["alpha"]["capabilities"] = {"vision": True}
    module = load_module_config(Path(__file__).resolve().parents[2] / "graphs/modules" / owner / "module.yaml").model_dump(exclude_none=True)
    module["llm"] = {"backend": "vllm", "model": "endpoint:alpha"}
    if edit:
        edit(module)
    stage = Stage.DESIGN if owner == "orchestrator" else Stage(owner)
    base = base_context(tmp_path, backend)
    if tools is not None:
        base.tools = tools
    return ModuleRuntimeContext(base, module, stage, state=state), posts


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [False, True])
@pytest.mark.parametrize("owner", ["specimen", "vision", "equipment", "manipulation", "analysis", "orchestrator", "bo", "knowledge"])
async def test_owner_selects_current_native_action_and_rejects_forgery(tmp_path, monkeypatch, owner, bad):
    from agents.analysis.decisions import decide
    from agents.core.knowledge.decision import run_knowledge_decision
    from agents.equipment.decision import decide_equipment
    from agents.manipulation.decision import select_manipulation_tool
    from agents.vision.decision import select_vision_tool
    def choose(tools, step):
        names = {"analysis":"analyze", "specimen":"execute_fabrication", "vision":"execute_verification",
                 "equipment":"execute_stacked_workflow", "manipulation":"propose_configured_replay",
                 "orchestrator":"prepare_handoff", "bo":"return_to_owner",
                 "knowledge":"inspect_evidence" if step == 1 else "publish_context"}
        name = names[owner]
        if owner == "knowledge":
            if step == 1:
                assert set(tools) == {"inspect_evidence"}
                return name, {}
            assert "no_knowledge_reason" in tools[name]["required"]
            assert tools[name]["properties"]["no_knowledge_reason"]["minLength"] == 1
            return name, {"summary":"No unsupported claims.", "source_ids":["unknown"] if bad else [],
                          "no_knowledge_reason":"No new claim."}
        if owner == "analysis":
            return name, {"reason":"Process the available curve.", **({"extra": 1} if bad else {})}
        args = {"specimen":{"specimen_id":"s1"}, "vision":{"contract_id":"pickup"},
                "equipment":{"proposal_id":"bound-flow","revision":1},"orchestrator":{"candidate":"design"},
                "bo":{}}.get(owner)
        if owner == "manipulation":
            assert tools[name]["properties"]["proposal_id"]["type"] == "string"
            args = {"proposal_id":tools[name]["properties"]["proposal_id"]["enum"][0]}
        refs = {"specimen":["context:request"],"vision":["context:task"],"equipment":["task:configured","flow:configured"],
                "manipulation":["task:configured"],"orchestrator":["context:a"],"bo":["context:request"]}[owner]
        return name, {**args,"reason":"Checked scope.","evidence_refs":["forged"] if bad else refs}
    ctx, posts = route(owner, tmp_path, monkeypatch, choose)
    if owner == "analysis":
        if bad:
            with pytest.raises(ValueError):
                await decide(ctx, "data_processing", {}, {"analyze":"analysis.process_curve","hold":None})
            accepted = False
        else:
            accepted = (await decide(ctx, "data_processing", {}, {"analyze":"analysis.process_curve","hold":None}))["tool"] == "analysis.process_curve"
    elif owner == "specimen":
        state, _, evidence, execute = specimen.setup([])
        result, _ = await specimen.decide_specimen(state, ctx, "s1", evidence, execute)
        accepted = result["status"] == "executed"
        assert execute.await_count == int(not bad)
    elif owner == "vision":
        result = await select_vision_tool(man.state(), ctx, "pickup")
        accepted = result["status"] == "accepted"
    elif owner == "equipment":
        evidence, proposals = eqp.inputs()
        result = await decide_equipment(eqp.state(), ctx, phase="select", context=evidence, proposals=proposals)
        accepted = result["status"] == "accepted"
    elif owner == "manipulation":
        result = await select_manipulation_tool(man.state(), ctx, "lerobot.replay.start", {})
        accepted = result["status"] == "accepted"
    elif owner == "orchestrator":
        handle = AsyncMock(return_value={"ok":True})
        result = await orc.decision.decide_orchestration(orc.state(), ctx, context=orc.context(), handlers={"prepare_handoff":handle})
        accepted = result["status"] == "prepared"
        assert handle.await_count == int(not bad)
    elif owner == "knowledge":
        state, _, store, evidence = knw.setup(tmp_path, [])
        result = await run_knowledge_decision(state, ctx, store=store, evidence=evidence, scope={"run_id":state.run_id})
        accepted = result["status"] == "accepted"
    else:
        result = await bo.run_bo_decision(context=bo._decision_context(), ctx=ctx, settings={}, run_optimizer=None)
        accepted = result["status"] == "returned"
    assert accepted is not bad
    assert posts and all(p["tool_choice"] == "auto" and p["parallel_tool_calls"] is False for p in posts)


@pytest.mark.asyncio
async def test_source_job_native_uses_scoped_phase_and_atomic_publication(tmp_path, monkeypatch):
    from knowledge.source_runtime import curation_context
    from test_source_curation import _prepared, _grounded_note, curate_source
    from utils.runtime_paths import current_paths
    library, source, extracted = _prepared(tmp_path)
    def choose(tools, step):
        if step == 1:
            assert set(tools) == {"inspect_source"}
            return "inspect_source", {"offset": 0, "limit": 1}
        assert set(tools) == {"publish_knowledge", "search_existing"}
        note_schema = tools["publish_knowledge"]["properties"]["notes"]["items"]
        assert "source_block_ids" in note_schema["required"] and not note_schema["additionalProperties"]
        return "publish_knowledge", {"notes": [_grounded_note(extracted["blocks"][0]["block_id"])]}
    module, posts = route("knowledge", tmp_path, monkeypatch, choose)
    base = module._base
    base.paths = current_paths()
    backend = base.primary_backend
    backend._endpoint_routes["alpha"]["id"] = "alpha"
    async def serving(self, url, **kwargs):
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data":[{"id":"same-model"}]})
    monkeypatch.setattr(httpx.AsyncClient, "get", serving)
    await backend.refresh_serving(["endpoint:alpha"])
    result = await curate_source(library, source, curation_context(base))
    assert result["ok"] and result["status"] == "ready", result
    assert result["model"]["real"] and len(posts) == 2
    assert library.search("")["hits"]


@pytest.mark.asyncio
async def test_native_image_budget_keeps_exact_order_and_existing_output_cap(tmp_path, monkeypatch):
    import base64
    from agents.vision.decision import review_visual_evidence
    from test_vision_decision import capture as make_capture
    evidence = make_capture.__wrapped__(tmp_path)
    ctx, posts = route("vision", tmp_path, monkeypatch, lambda *_: ("accept_visual_evidence", {
        "contract_id":"pickup","reason":"Same capture.","evidence_refs":["frame:current"]}))
    result = await review_visual_evidence(man.state(), ctx, evidence, "pickup")
    assert result["status"] == "accepted", result
    body = posts[0]["messages"][1]["content"]
    assert [base64.b64decode(msg["image_url"]["url"].split(",")[1]) for msg in body[1:]] == [
        Path(evidence[key]).read_bytes() for key in ("raw_frame_path", "annotated_frame_path")]
    assert posts[0]["max_tokens"] == 1536
    assert posts[0]["metadata"]["harness_budget"]["reserved_image_tokens"] == 8192


@pytest.mark.asyncio
@pytest.mark.parametrize("problem", ["text", "multiple", "extra", "unregistered", "changed-scope", "budget", "allowlist"])
async def test_bad_native_reply_cannot_trigger_text_replay_or_fabrication(tmp_path, monkeypatch, problem):
    state, _, evidence, execute = specimen.setup([])
    def mutate(msg):
        if problem == "text":
            msg.update(content=specimen.request(), tool_calls=[])
        elif problem == "multiple":
            msg["tool_calls"].append({**msg["tool_calls"][0], "id":"second"})
        elif problem == "changed-scope":
            state.experiment_id = "replacement"
    def edit(module):
        if problem == "allowlist":
            module["harness"]["allowed_tools"] = ["return_to_owner"]
        if problem == "budget":
            module["harness"]["context_window_tokens"] = 3073
    ctx, posts = route("specimen", tmp_path, monkeypatch,
        lambda *_: ("execute_fabrication", {"specimen_id":"s1", "reason":"OK","evidence_refs":["context:request"],
                                            **({"extra":True} if problem == "extra" else {})}), edit=edit, mutate=mutate)
    if problem == "unregistered":
        ctx._base.primary_backend._endpoint_routes.clear()
    result, response = await specimen.decide_specimen(state, ctx, "s1", evidence, execute)
    assert result["status"] == "failed" and response is None
    assert execute.await_count == 0 and len(posts) == (0 if problem in {"budget","unregistered"} else 1)


@pytest.mark.asyncio
async def test_specimen_native_read_uses_paired_transcript_and_fixed_prefix(tmp_path, monkeypatch):
    state, _, evidence, execute = specimen.setup([])
    def choose(_, step):
        return (("inspect_fabrication_evidence", {"evidence_ref":"context:request","reason":"Check.","evidence_refs":["context:request"]})
                if step == 1 else ("execute_fabrication", {"specimen_id":"s1","reason":"Scoped.","evidence_refs":["context:request"]}))
    ctx, posts = route("specimen", tmp_path, monkeypatch, choose)
    result, _ = await specimen.decide_specimen(state, ctx, "s1", evidence, execute)
    assert result["status"] == "executed" and execute.await_count == 1
    assert posts[0]["messages"] == posts[1]["messages"][:2]
    reply, observation = posts[1]["messages"][2:]
    assert reply["tool_calls"][0]["id"] == observation["tool_call_id"] == "r1"
    assert json.loads(observation["content"])["result"] == {"specimen_id":"s1"}


@pytest.mark.asyncio
async def test_native_analysis_cannot_accept_after_bound_run_stops(tmp_path, monkeypatch):
    from agents.analysis.decisions import decide
    state = man.state()
    ctx, posts = route("analysis", tmp_path, monkeypatch, lambda *_: ("accept", {"reason":"Measured."}),
                       state=state, mutate=lambda _: setattr(state, "stop_requested", True))
    with pytest.raises(ValueError):
        await decide(ctx, "data_validation", {}, {"accept":"analysis.accept_metrics"})
    assert len(posts) == 1


@pytest.mark.asyncio
async def test_native_bo_detects_stale_decision_input_before_launch(tmp_path, monkeypatch):
    context = bo._decision_context()
    calls = []
    def choose(tools, step):
        if step == 1:
            assert "run_optimizer" not in tools
            return "inspect_diagnostics", {"reason":"Inspect.", "evidence_refs":["context:request"]}
        assert "run_optimizer" in tools
        context["goal"] = "Superseded."
        return "run_optimizer", {"reason":"Use original solver.", "evidence_refs":["diagnostics:current"]}
    ctx, posts = route("bo", tmp_path, monkeypatch, choose)
    result = await bo.run_bo_decision(context=context, ctx=ctx, settings={}, run_optimizer=lambda *_: calls.append("ran"))
    assert result["status"] == "failed" and len(posts) == 2 and not calls


@pytest.mark.asyncio
async def test_adaptive_bo_can_keep_configured_strategy_without_new_parameters(tmp_path, monkeypatch):
    calls = []
    def choose(tools, step):
        name = ["inspect_diagnostics", "run_optimizer", "accept_recommendation"][step-1]
        args = {"candidate_id":"solver-candidate-007"} if step == 3 else {}
        return name, {**args, "reason":"Selected.", "evidence_refs":["candidate:solver-candidate-007" if step == 3 else "context:request"]}
    ctx, _ = route("bo", tmp_path, monkeypatch, choose)
    def solver(args):
        calls.append(args)
        return bo._optimizer_result()
    result = await bo.run_bo_decision(context=bo._decision_context(), ctx=ctx, settings={"strategy_control":"adaptive",
        "acquisition":"expected_improvement"}, run_optimizer=solver)
    assert result["status"] == "accepted" and calls == [{"acquisition":"expected_improvement"}]


@pytest.mark.asyncio
async def test_native_knowledge_rejects_changed_source_evidence_before_writing(tmp_path, monkeypatch):
    from agents.core.knowledge.decision import run_knowledge_decision
    state, _, store, evidence = knw.setup(tmp_path, [])
    def choose(tools, step):
        if step == 1:
            return "inspect_evidence", {}
        assert "read_knowledge" not in tools  # No candidate from a search or write.
        evidence[0]["content"]["objective_score"] = 0
        return "write_knowledge_note", {"title":"Stale reading","body":"Stale.","ontology_type":"KnowledgeClaim",
                                       "source_ids":["current-analysis"]}
    ctx, posts = route("knowledge", tmp_path, monkeypatch, choose)
    result = await run_knowledge_decision(state, ctx, store=store, evidence=evidence, scope={})
    assert result["status"] == "failed" and len(posts) == 2 and not result["note_receipts"]
    assert "inputs changed" in result.get("validation_error", "")


@pytest.mark.asyncio
async def test_owner_api_first_shared_route_does_not_fallback_on_malformed_native(tmp_path, monkeypatch):
    from agents.analysis.decisions import decide
    from backends.openai_client import OpenAIBackend
    module, posts = route("analysis", tmp_path, monkeypatch, lambda *_: ("hold", {"reason":"Insufficient."}),
                          mutate=lambda msg: msg.update(tool_calls=[], content='{"option_id":"hold","reason":"wrong protocol"}'))
    base = module._base
    api = OpenAIBackend(api_key="fixture")
    api._endpoint_routes = {"alpha":{"provider":"openai", "model":"api-fixture",
        "base_url":"https://api.invalid/v1", "access_token":"fixture"}}
    base.backend_fallbacks["vllm"] = "openai"
    base.fallback_backends["vllm"] = api
    config = module.runtime_module_config()
    config.pop("llm")  # Inherited runtime routing honors API-first.
    ctx = ModuleRuntimeContext(base, config, Stage.ANALYSIS)
    with pytest.raises(ValueError):
        await decide(ctx, "data_validation", {}, {"hold":None})
    assert len(posts) == 1 and posts[0]["model"] == "api-fixture" and posts[0]["tools"]


@pytest.mark.asyncio
async def test_native_handoff_fits_optional_wiki_to_entire_rendered_request(tmp_path, monkeypatch):
    from orchestrator.handoff_projection import project_handoff_prompt
    from tests.integration.test_orchestrator_handoff_projection import packet
    raw = packet()
    receipts = [{"action":"owner_review","status":"pending","reason":"Current required evidence must remain available. " * 20,
                 "receipt_id":str(i)} for i in range(20)]
    raw["evidence"]["boundary:result"]["guardian_context"]["corrective_actions"] = receipts
    receipts[-1]["reason"] = receipts[-1]["reason"][400:]  # Keep room for an explicit exclusion marker.
    reference = {"pack":{"items":[{"citation_id":"wiki:optional","content":"W" * 1200}]},
                 "delivery":{"stage":"retrieved","citation_ids":["wiki:optional"]}}
    monkeypatch.setattr(orc.decision, "build_reference_context", lambda *_, **kw: reference)
    delivered = []
    monkeypatch.setattr(orc.decision, "mark_reference_delivered", lambda *_, **kw: delivered.append(kw))
    ctx, posts = route("orchestrator", tmp_path, monkeypatch, lambda *_: ("defer",
        {"condition":"Review.", "reason":"No readiness.", "evidence_refs":["boundary:result"]}))
    handle = AsyncMock(return_value={"status":"deferred"})
    result = await orc.decision.decide_orchestration(orc.state(), ctx, context={"scope":raw["scope"]["context"],
        "evidence":raw["evidence"],"prompt_projection":project_handoff_prompt}, handlers={"defer":handle})
    assert result["status"] == "deferred" and len(posts) == 1 and not delivered, result
    rendered = json.loads(posts[0]["messages"][1]["content"])
    assert not rendered["context"]["reference_only"]["items"] and result["knowledge_delivery"]["stage"] == "excluded"
    assert rendered["evidence"]["boundary:result"]["guardian_context"]["corrective_actions"] == receipts


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["goal", "settings", "analysis"])
async def test_real_knowledge_task_rejects_changed_live_source_before_note(tmp_path, monkeypatch, change):
    from agents.core.knowledge.agent import KnowledgeAgent
    from test_knowledge_agent import _state, _CtxStub
    from knowledge.markdown_memory import MarkdownKnowledgeStore
    from knowledge.stores import JsonlKnowledgeStore
    state = _state()
    written = []
    def write(self, note):
        written.append(note)
        raise ValueError("Fixture does not write notes")
    monkeypatch.setattr(MarkdownKnowledgeStore, "write_note", write)
    monkeypatch.setattr(JsonlKnowledgeStore, "default", classmethod(lambda *a, **kw:
        JsonlKnowledgeStore(memory_root=tmp_path / "memory", run_root=tmp_path / "runs")))
    def choose(_, step):
        if step == 1:
            return "inspect_evidence", {}
        if change == "analysis":
            state.latest_analysis = {"objective_score":9.9}
        elif change == "goal":
            state.active_goal = "replacement"
        else:
            state.run_metadata["knowledge_settings"] = {"corpora":[]}
        return "write_knowledge_note", {"title":"Old analysis","body":"Stale.","ontology_type":"KnowledgeClaim",
                                       "source_ids":["current-analysis"]}
    ctx, posts = route("knowledge", tmp_path, monkeypatch, choose, state=state)
    ctx._base.experiment_db = _CtxStub().experiment_db
    result = await KnowledgeAgent()._run_task(state, ctx)
    assert not result.success and len(posts) == 2 and not written


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["goal", "settings", "analysis"])
async def test_real_bo_task_rejects_changed_live_source_before_optimizer(tmp_path, monkeypatch, change):
    from agents.bo.agent import BOAgent
    from orchestrator.state import OrchestratorState, Mode
    from unittest.mock import Mock
    state = OrchestratorState(run_id="bo-live-source", experiment_id="e", mode=Mode.TEST, stage=Stage.BO)
    def choose(_, step):
        if step == 1:
            return "inspect_diagnostics", {"reason":"Inspect.", "evidence_refs":["context:request"]}
        if change == "goal":
            state.active_goal = "replacement"
        elif change == "settings":
            state.run_metadata["bo_settings"] = {"budget":19}
        else:
            state.latest_analysis = {"bo_handoff":{"candidate_id":"new","parameters":{"cell_size_mm":7},
                                                    "ok_for_bo":False}}
        return "run_optimizer", {"reason":"Use solver.", "evidence_refs":["diagnostics:current"]}
    ctx, posts = route("bo", tmp_path, monkeypatch, choose, state=state)
    ctx.tools = Mock()
    ctx.tools.resource.return_value = None
    ctx.tools.call.side_effect = ValueError("Fixture does not run optimizer")
    result = await BOAgent()._run_task(state, ctx, {})
    assert not result.success and len(posts) == 2 and not ctx.tools.call.called
    if change == "settings":
        assert state.run_metadata["bo_settings"] == {"budget":19}


@pytest.mark.asyncio
async def test_standalone_equipment_native_does_not_send_legacy_response_format(tmp_path, monkeypatch):
    from agents.equipment.decision import decide_equipment
    from utils.runtime_paths import current_paths
    module, posts = route("equipment", tmp_path, monkeypatch, lambda *_:
        ("request_operator", {"proposal_id":"bound-flow","reason":"Review.","evidence_refs":["task:configured"]}))
    base = module._base
    base.paths = current_paths()
    context, proposals = eqp.inputs()
    result = await decide_equipment(eqp.state(), base, phase="select", context=context, proposals=proposals)
    assert result["status"] == "accepted" and len(posts) == 1 and "response_format" not in posts[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["equipment", "file", "geometry", "objective"])
async def test_real_analysis_task_rejects_changed_live_metric_source(tmp_path, monkeypatch, change):
    from agents.analysis.agent import AnalysisAgent
    from test_analysis_agent import _state
    from unittest.mock import Mock
    csv = tmp_path / "measured.csv"
    csv.write_text("time_s,displacement_mm,force_N\n0,0,0\n1,1,100\n2,2,240\n3,3,210\n")
    state = _state(equipment_result={"ok":True, "result_file":str(csv)})
    def choose(tools, step):
        if step == 1:
            return "analyze", {"reason":"Read this curve."}
        assert "accept" in tools
        if change == "equipment":
            state.run_metadata["equipment_result"] = {"ok":True, "result_file":"replacement.csv"}
        elif change == "file":
            csv.write_text(csv.read_text().replace("240", "920"))
        elif change == "geometry":
            state.current_experiment_spec["cross_section_area_mm2"] = 2.0
        else:
            state.current_experiment_objective = {"metric_name":"replacement"}
        return "accept", {"reason":"Old evidence."}
    ctx, posts = route("analysis", tmp_path, monkeypatch, choose, state=state)
    agent = AnalysisAgent()
    evaluation = Mock(side_effect=ValueError("Do not evaluate stale metrics"))
    monkeypatch.setattr(agent, "_evaluate_compiled_objective", evaluation)
    result = await agent._run_task(state, ctx)
    assert len(posts) == 2 and not evaluation.called and not result.success
    assert result.data["analysis"]["quality_gate"]["ok_for_metrics"] is False
