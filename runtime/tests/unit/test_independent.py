"""Keep archived routing outside the planner, including its interpretation and repair packets."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from agents.core.orchestrator.behavior_contract import admit_interpretation, intent_request
from app import gyroid_study, inverse_route, route_authoring
from orchestrator.approval_binding import fingerprint


def test_scope_excludes_archive_even_when_named(monkeypatch):
    from app import main
    c = main.controller
    _, ctx, _ = route_authoring.inventory(c)
    assert ctx["study_references"]
    poisoned = {**ctx, "study_references": {"forbidden-history": None}}
    setup = {"cell_size_bounds_mm": [7, 8]}
    scope, evidence = inverse_route._author_inputs(c, poisoned, setup, "Gyroid 15회 캠페인",)
    assert scope["studies"] == {} and evidence["sources"] == []
    assert scope["setup"]["cell_size_bounds_mm"] == [7, 8]
    assert scope["capabilities"] and scope["equipment"]["skill_catalog"]
    assert "forbidden-history" not in json.dumps(scope)
    with patch.object(gyroid_study, "references", side_effect=AssertionError("A new review opened study history")):
        _, clean, _ = route_authoring.inventory(c, include_studies=False)
    assert not clean["study_references"]


def test_model_cannot_request_reconstruction():
    scope = {"capabilities": {}, "roles": {"entry":"idle","guard":"guardian","success":"complete","failure":"error"},
             "planning_brief":{"initial_request":"compare later","clarifications":[]}, "studies":{}}
    packet, schema = intent_request("compare later",scope,[])
    assert "choose reconstruct_study" not in packet["instruction"]
    assert "reconstruct_study" not in str(schema)
    from backends.llm_backend import LLMResponse
    reply = LLMResponse(text=json.dumps({"kind":"reconstruct_study","study_id":"any","examples":[],"explanation":"copy"}),
                        model="fixture",raw={"ax4lab_delivery":{"provider":"vllm","model":"fixture","endpoint":"local","response_id":"test"}})
    with pytest.raises(ValueError):
        admit_interpretation(reply,packet)


def test_official_intent_contract_requires_both_languages_empty_evidence_and_bounded_text():
    from agents.core.orchestrator.behavior_contract import api_behavior_format
    from backends.openai_client import OpenAIBackend
    scope={"source_policy":"operator_and_current_capabilities","capabilities":{"analysis":{"predicates":[]}},
           "roles":{"entry":"idle","guard":"guardian","success":"complete","failure":"error"},
           "planning_brief":{"initial_request":"Ask me first","clarifications":[]},"studies":{}}
    _, decoder=intent_request("Ask me first",scope,[])
    api=api_behavior_format(decoder)["json_schema"]
    fields=api["schema"]["properties"]
    assert api["strict"] and set(fields)==set(api["schema"]["required"])
    assert set(fields["language"]["enum"])=={"en","ko"} and fields["explanation"]["maxLength"]==400
    assert "reconstruct_study" not in fields["kind"]["enum"] and fields["examples"]["type"]=="array"
    fmt={"type":"json_schema","json_schema":api}
    assert OpenAIBackend._response_format_for_metadata({"task_type":"orchestrator_plan","response_format":fmt})==fmt
    assert OpenAIBackend._response_format_for_metadata({"task_type":"other","response_format":fmt}) is None
    other={"type":"json_schema","json_schema":{**api,"name":"different"}}
    assert OpenAIBackend._response_format_for_metadata({"task_type":"orchestrator_plan","response_format":other}) is None


def test_legacy_parent_requires_fresh_authoring():
    old={"inverse_design":{"input_contract_version":4,"program":{"title":"old rules"}}, "summary":"archived hints"}
    assert not inverse_route.independent_review(old)
    assert not inverse_route.independent_review(None)
    assert inverse_route.independent_review({"inverse_design":{"input_contract_version":5}})


@pytest.mark.asyncio
@pytest.mark.parametrize("lang, phrase", [("en","Request a new experiment plan"),("ko","새 실험 계획")])
async def test_previous_review_explains_new_plan_in_the_review_language(lang, phrase):
    old = {"language":lang,"inverse_design":{"input_contract_version":4}}
    with pytest.raises(ValueError, match=phrase):
        await inverse_route.author(None, "review", old, {}, {}, [], {}, "operator_revision", lambda: None)


def test_rewiring_reference_changes_evaluation_only(monkeypatch):
    """Evaluate the same sealed agent program against two graphs with identical owner catalogs."""
    from app import main, inverse_match
    from copy import deepcopy
    from graphs.agent_edits import GraphEditProgram
    from tests.unit.test_authored_route_flow import fixture_program

    c = main.controller
    configs, ctx, _ = route_authoring.inventory(c)
    native = configs["atr_closed_loop"]
    first = inverse_route._author_inputs(c, ctx, {}, "Gyroid compression SEA")[0]
    changed = deepcopy(ctx)
    for graph in changed["graphs"]:
        for row in graph["stages"].values():
            row["next"] = [{"to_stage":"unpublished-canary","condition":"historical-answer-key"}]
        graph["editor"] = {"old_solution":"historical-answer-key"}
    changed["study_references"] = {"unpublished-canary": None}
    second = inverse_route._author_inputs(c, changed, {}, "Gyroid compression SEA")[0]
    assert first == second
    program = GraphEditProgram.model_validate(fixture_program("fixed")["graph_edit"])
    before = fingerprint(program.model_dump(exclude_none=True))
    original = inverse_match.compare_proposal(program, {native.id:native}, require_predicates=True)
    hypothetical = native.model_copy(deep=True)
    hypothetical.transitions["idle"] = "equipment" if native.transitions["idle"] != "equipment" else "design"
    different = inverse_match.compare_proposal(program, {native.id:hypothetical}, require_predicates=True)
    assert original["comparisons"] != different["comparisons"]
    assert before == original["program_digest"] == different["program_digest"] == fingerprint(program.model_dump(exclude_none=True))


def test_native_ide_uses_sealed_post_comparison_only():
    from app import main, inverse_match, route_editor
    from copy import deepcopy
    from graphs.agent_edits import GraphEditProgram
    from tests.unit.test_inverse_live import proposal

    configs, _, _ = route_authoring.inventory(main.controller, include_studies=False)
    native = configs["atr_closed_loop"]
    actions = [a for a in proposal("gyroid")["graph_edit"]["actions"] if a["op"]=="add_node"]
    # Exact and slightly reordered controls on the evaluator side, never provider responses.
    for s,t,when,default in inverse_match.registered_decisions(native):
        actions.append({"op":"connect","source":s,"target":t,"default_route":default,"reason":"Offline display control",
                        **({"when":when} if when else {})})
    def evaluate(ops):
        program=GraphEditProgram.model_validate({"title":"Test-only display control","actions":ops})
        record=inverse_match.compare_proposal(program,configs,require_predicates=True)
        return {"digest":"fixture","inverse_design":{**record,"program":program.model_dump(exclude_none=True),
                "input_contract_version":5},"authored_graph":{"program_digest":record["program_digest"]}}
    match=evaluate(actions)
    display=route_editor.reviewed_runtime_contract(native,configs,match)
    assert display["whole_study_match"]["logical_edges"]==20
    assert "study_id" not in display["whole_study_match"]
    damaged=deepcopy(match)
    damaged["authored_graph"]["program_digest"]="other"
    with pytest.raises(ValueError):
        route_editor.reviewed_runtime_contract(native,configs,damaged)
    different=evaluate(actions[:-1])
    assert "whole_study_match" not in route_editor.reviewed_runtime_contract(native,configs,different)


@pytest.mark.parametrize("conditional",[False,True])
def test_conflicting_defaults_point_to_the_authors_original_action_indices(conditional):
    from agents.core.orchestrator.experiment_route import InferredRoute
    from graphs.agent_route_preview import compile_agent_route
    from tests.unit.test_authored_route_flow import fixture_program

    draft = fixture_program("fixed")
    actions = draft["graph_edit"]["actions"]
    inputs = {"roles":{"entry":"idle","guard":"guardian","success":"complete","failure":"error"},
              "capabilities":{a["stage"]:{} for a in actions if a["op"]=="add_node"}}
    index = next(i for i, a in enumerate(actions) if a.get("source") == inputs["roles"]["entry"])
    if conditional:
        inputs["capabilities"]["idle"]={"predicates":["intent:review"]}
        actions[index].update(when="intent:review",default_route=False)
    extra = len(actions)
    actions.append(dict(actions[index]) if conditional else {**actions[index], "target": inputs["roles"]["guard"], "default_route": True})
    with pytest.raises(ValueError) as error:
        compile_agent_route(InferredRoute.model_validate(draft), inputs)
    assert f"actions[{index}]" in str(error.value) and f"actions[{extra}]" in str(error.value)
    assert inputs["roles"]["entry"] in str(error.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("route_design", [True,False])
async def test_classification_names_the_requested_activity(route_design):
    from types import SimpleNamespace
    from agents.core.orchestrator.decision import classify_chat_request

    recorded = []
    async def complete(task, text, **kwargs):
        recorded.append(json.loads(text))
        intent = "infer_experiment_route" if route_design else "start_run"
        return SimpleNamespace(text=json.dumps({"intent":intent,"reason":"recording boundary","pending_id":None}))
    result = await classify_chat_request(SimpleNamespace(run_id="test"), SimpleNamespace(complete=complete),
                message="실험을 설계할 조건을 물어봐.",context={"route_design":route_design,"planning_questions":True})
    assert result["intent"] == ("infer_experiment_route" if route_design else "start_run")
    packet = recorded[0]
    assert "테스트 모드" in packet["command_contract"]["scenario_start"]
    assert ("Natural requests to begin research planning are start_run" in packet["command_contract"]["meaning"]) != route_design
    assert ("infer_experiment_route" in packet["question_routing"]) == route_design


def test_guided_decoder_removes_only_duplicate_schema():
    from agents.core.orchestrator.experiment_route import guided_author_prompt, InverseRouteResponseSchema
    schema = {"properties":{"steps":{"type":"array"}},"$defs":{"Step":{"properties":{"stage":{},"purpose":{}}}}}
    packet = {"operation":"infer_experiment_graph","inputs":{"source_policy":"operator_and_current_capabilities"},
              "request":"내가 지정한 조건에서 비교해 줘.","response_schema":schema}
    text = json.dumps(packet)
    compact = json.loads(guided_author_prompt(text,InverseRouteResponseSchema(schema)))
    assert compact["request"] == packet["request"] and compact["inputs"] == packet["inputs"]
    assert "response_schema" not in compact and compact["response_fields"]["Step"] == ["stage","purpose"]
    with pytest.raises(ValueError):
        guided_author_prompt(text,InverseRouteResponseSchema({"properties":{}}))
    legacy = json.dumps({**packet,"inputs":{}})
    assert guided_author_prompt(legacy,InverseRouteResponseSchema(schema)) == legacy


def test_compact_amendment_keeps_legal_edits_and_original_indices_visible():
    from agents.core.orchestrator.experiment_route import guided_author_prompt, InverseRouteResponseSchema
    props={"op":{"const":"remove_action"},"index":{"type":"integer","minimum":0,"maximum":17}}
    schema={"properties":{"changes":{"items":{"anyOf":[{"properties":props}]}}}}
    packet={"operation":"amend_experiment_graph","inputs":{"source_policy":"operator_and_current_capabilities"},
            "instruction":"Review your draft.", "response_schema":schema}
    compact=json.loads(guided_author_prompt(json.dumps(packet),InverseRouteResponseSchema(schema)))
    assert compact["allowed_edits"]=={"remove_action":{"fields":["op","index"],"last_original_index":17}}
    assert "response_schema" not in compact


@pytest.mark.asyncio
async def test_read_only_preexisting_review_survives_without_reauthoring(monkeypatch):
    import httpx
    from app import main
    from app.controller import MainController
    from experiments.job_queue import DeviceJobQueue
    state_file = Path("/tmp/test-legacy-state/run_root/.live-research-review.json")
    if not state_file.is_file():
        pytest.skip("This test runs with the isolated earlier-session fixture")
    stored=json.loads(state_file.read_bytes())
    previous=stored["pending"]["request"]["draft"]
    assert not inverse_route.independent_review(previous)
    def forbidden(*args,**kw):
        pytest.fail("Read-only review attempted planning or dispatch")
    monkeypatch.setattr(DeviceJobQueue,"submit_sync",forbidden)
    monkeypatch.setattr(inverse_route,"author",forbidden)
    controller=MainController(main.controller._deps)
    monkeypatch.setattr(main,"controller",controller)
    controller.restore_live_research(stored["session_id"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url="http://isolated") as client:
        state=await client.get("/api/planning/session",params={"session_id":stored["session_id"]})
        assert state.json()["state"]["pending_request"]["request"]["draft"]["digest"]==previous["digest"]
        response=await client.get("/api/planning/route-design/ide",params={"session_id":stored["session_id"],"route_review":previous["digest"]})
        assert response.status_code==200,response.text[:200]
        assert response.json()["actions"]==previous["inverse_design"]["program"]["actions"]
        assert response.json()["draft_digest"]==previous["digest"]


@pytest.mark.asyncio
async def test_one_grounding_correction_has_no_reference_and_cannot_change_provider():
    from types import SimpleNamespace
    from agents.core.orchestrator.agent import OrchestratorAgent
    from backends.llm_backend import LLMResponse
    text="관측 보고가 없으면 검토를 요청해."
    scope={"source_policy":"operator_and_current_capabilities","capabilities":{"bo":{"predicates":[]}},
           "roles":{"entry":"idle","guard":"guardian","success":"complete","failure":"error"},
           "planning_brief":{"initial_request":text,"clarifications":[]},"studies":{}}
    example={"quote":text,"condition_quote":"관측 보고가 없으면","action_quote":"검토를 요청해","source":"bo","observed":"no_report","expected":"guardian"}
    invalid={"kind":"examples","examples":[example,example],"explanation":"fixture"}
    valid={"kind":"protocol_only","examples":[],"explanation":"반복 수는 측정 조건이다."}
    async def exercise(switch):
        seen=[]
        async def complete(task,prompt,**kwargs):
            packet=json.loads(prompt);seen.append(packet)
            if len(seen)==2:
                assert packet["grounding_correction"]["previous"]==invalid
                assert packet["operator_text"]==text and not packet["retrieved_study_ids"]
                assert "review_findings" not in packet
            return LLMResponse(text=json.dumps(invalid if len(seen)==1 else valid), model="fixture",
                 raw={"ax4lab_delivery":{"provider":"vllm","model":"fixture","endpoint":
                     "other" if switch and len(seen)==2 else "local","response_id":"fixture"}})
        result=await OrchestratorAgent().interpret_experiment_behavior(SimpleNamespace(complete=complete),
                       request=text,inputs=scope,retained=[],timeout_s=10)
        assert len(seen)==2 and result["kind"]=="protocol_only" and result["grounding_correction"]["original"]==fingerprint(invalid)
    await exercise(False)
    with pytest.raises(ValueError,match="different planning provider"):
        await exercise(True)
