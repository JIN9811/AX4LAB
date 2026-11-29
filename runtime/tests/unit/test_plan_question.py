import json
import pytest

from tests.unit.test_inverse_live import pending, reopen
from tests.unit.test_operator_guided_build import edit_reply, recorded_operator
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("provider", ["vllm", "openai"])
async def test_initial_plan_question_is_answered_on_the_same_canvas(monkeypatch, tmp_path, planning_clients, provider):
    goal = "출력된 Gyroid 시편 두 종류의 최대 압축력(N)을 비교할 실험 초안을 잡아 줘."
    question = "압축 전에 위치를 어떻게 확인하고, 시험 후에는 어떤 확인을 거쳐 분석할까요?"
    answer = ("측정 전에는 위치를 확인하고 지그가 비었는지 애매하면 영상으로 다시 확인해. "
              "비움 전용 신호를 일반 위치 신호보다 먼저 평가해.")
    correction = "지그 비움 영상에서 재확인이 필요하면 영상 반복 대신 담당자 검토로 보내 줘."
    def author(packet, count):
        op = packet["operation"]
        if op == "classify_chat_request":
            revising = packet["message"] in (answer, correction)
            if packet["message"] == answer:
                assert packet["context"]["pending_request"]["request"]["edit_question"] == question
                assert "confirm_pending" not in packet["response_schema"]["intent"]
            hint = {"edit_contract":"feedback_cycle.v1"} if packet["message"] == correction and "feedback_edit" in packet else {}
            return {"intent":"revise_route_draft" if revising else "infer_experiment_route",**hint,
                    "pending_id":packet["pending_id"] if revising else None, "reason":"Offline conversational intent."}
        if op == "interpret_experiment_behavior":
            if packet["operator_text"] == correction:
                return {"kind":"branch_edit", "language":"ko", "explanation":"비움 재확인 분기의 처리만 바꿉니다.",
                        "examples":[{"quote":correction, "condition_quote":"지그 비움 영상에서 재확인이 필요하면",
                            "action_quote":"담당자 검토로 보내", "source":"vision","observed":"utm_clear_next_stage:vision",
                            "simultaneous":None,"expected":"guardian"}]}
            return {"kind":"protocol_only","language":"ko","examples":[],"explanation":"측정 조건을 검토합니다."}
        if op == "infer_experiment_graph":
            plan = fixed_plan()
            return {**plan, "summary":"두 Gyroid 시편의 최대 압축력(N)을 비교합니다.", "followup_question":question}
        if op == "revise_experiment_graph":
            if packet["request"] == correction:
                assert packet["base"]["parent_digest"] == draft["digest"]
                routes = []
                for original_edge in packet["branch_scope"]["vision"]["old_routes"]:
                    edge = {k:original_edge[k] for k in ("target","when","default_route","reason") if k in original_edge}
                    edge.setdefault("default_route",edge.get("when") is None)
                    if edge.get("when") == "utm_clear_next_stage:vision":
                        edge.update(target="guardian", reason="시편 비움 재확인은 담당자가 검토한다.")
                    routes.append(edge)
                return {"kind":"revise", "changes":[{"op":"outbound","source":"vision","routes":routes}],
                        "goals":[{"quote":"담당자 검토로 보내","changes":[0],"reason":"재확인을 담당자 검토로 연결한다."}]}
            assert packet["answer_to"] == {"kind":"clarification","text":question}
            assert packet["request"] == answer and packet["base"]["parent_digest"] == initial["digest"]
            assert "reference_graph" not in packet and "comparisons" not in packet
            return edit_reply()
        raise AssertionError(op)

    async with recorded_operator(monkeypatch,tmp_path,planning_clients,provider,scripted_reply=author) as live:
        response = (await live.post(goal)).json()
        assert response.get("ok"), response.get("message")
        first = pending(response)
        initial = first["request"]["draft"]
        assert first["request"]["edit_question"]["question"] == question
        assert initial["summary"] in response["message"] and question in response["message"]
        original = (await live.editor(initial["digest"])).json()
        assert original["compilation_status"] == "compiled"
        from app.reviewed_run import ReviewedPlanRequest, reviewed_route
        with pytest.raises(ValueError, match="Answer the current route question"):
            reviewed_route(live.controller, ReviewedPlanRequest(session_id=live.session, review_digest=initial["digest"]),draft_only=True)
        assert reopen(monkeypatch,live.controller,live.session)._planning_pending_request() == first
        # Reopening mounts the restored controller as the active ASGI owner.
        from app import main
        restored = main.controller
        revised = (await live.post(answer,expected=first["pending_id"])).json()
        assert revised.get("ok"), revised.get("message")
        assert "2차 초안" in revised["message"] and "vision" in revised["message"]
        item = pending(revised)
        draft = item["request"]["draft"]
        assert draft["parent_digest"] == initial["digest"] and draft["revision"] == initial["revision"]+1
        assert draft["session_id"] == initial["session_id"] == live.session and draft["run_id"] == initial["run_id"]
        assert "edit_question" not in item["request"] and "reviewed_digest" not in item["request"]
        assert draft["planning_brief"]["clarifications"][-1]["answer"] == answer
        next_view = (await live.editor(draft["digest"])).json()
        assert next_view["compilation_status"] == "compiled"
        def edges(view):
            return {(r["source"], r["target"], r.get("when")) for r in view["actions"] if r["op"]=="connect"}
        before, after = edges(original), edges(next_view)
        assert ("equipment","vision","utm_clear_next_stage:vision") in after - before
        assert ("analysis","guardian",None) in before & after
        stale = (await live.post(answer,expected=first["pending_id"])).json()
        assert not stale["ok"] and restored._planning_pending_request() == item
        assert not restored._state.run_metadata.get("runtime_approvals") and not restored._run_task
        final = (await live.post(correction,expected=item["pending_id"])).json()
        assert final.get("ok"), final.get("message")
        assert "vision → guardian" in final["message"]
        third = pending(final)["request"]["draft"]
        assert third["revision"] == 3 and third["parent_digest"] == draft["digest"] and third["session_id"] == live.session
        final_view = (await live.editor(third["digest"])).json()
        assert final_view["compilation_status"] == "compiled"
        assert edges(final_view)-after == {("vision","guardian","utm_clear_next_stage:vision")}
        assert after-edges(final_view) == {("vision","vision","utm_clear_next_stage:vision")}
        outcomes = third["inverse_design"]["behavior_review"]["outcomes"]
        assert any(case["passed"] and case["selected"] == "guardian" and case["quote"] == correction for case in outcomes)
        assert not restored._state.run_metadata.get("runtime_approvals") and not restored._run_task
        print(json.dumps({"provider_fixture":provider,"goal":goal,"question":question,"operator_answer":answer,
            "revisions":[initial["revision"],draft["revision"]],"digests":[initial["digest"],draft["digest"]],
            "last_instruction":correction,"last_revision":third["revision"],"native_selected":outcomes[-1]["selected"],
            "added":[list(x) for x in sorted(after-before,key=str)],"retained":[list(x) for x in sorted(after&before,key=str)]},ensure_ascii=False))


def test_automatic_amendment_may_echo_but_cannot_replace_the_open_question():
    from agents.core.orchestrator.experiment_route import ExperimentRouteProposal
    from agents.core.orchestrator.route_amendment import AmendmentResponse, amendment_request, apply_amendment
    from tests.unit.test_sparse_route_edits import case, corrected, reply

    original, inputs, packet = case()
    question = "How should the sample be exchanged?"
    plan = {**json.loads(original.provider_text), "followup_question":question}
    source = ExperimentRouteProposal.from_reply(original.packet_digest,reply(plan),author_scope_digest=original.author_scope_digest)
    new_packet, _ = amendment_request("compare coupons",inputs,source,packet["findings"])
    def receipt(q):
        return AmendmentResponse.from_reply(new_packet,reply({"kind":"amend","changes":corrected(),"question":q}))
    with pytest.raises(ValueError,match="pending question"):
        apply_amendment(source,inputs,receipt("Should the experiment begin?"))
    amended = apply_amendment(source,inputs,receipt(question))
    assert amended.followup_question == question and amended.steps[0].stage == "idle"
    assert source.candidate.steps[0].stage == "read"


def test_both_revision_grammars_name_only_visits_in_the_sealed_parent():
    from agents.core.orchestrator.indexed_repair import indexed_repair_schema
    from agents.core.orchestrator.operator_revision import operator_revision_request
    from tests.unit.test_operator_revision import example

    inputs, plan = example()
    packet, revision = operator_revision_request("Add a second capture.", inputs, plan, "a"*64, [])
    for schema, name in [(revision.schema, "Itinerary"), (indexed_repair_schema(packet), "IndexedWalk")]:
        shape = schema["$defs"][name]["properties"]["steps"]
        index, new_visit = shape["items"]["anyOf"]
        assert index["enum"] == list(range(len(plan.steps)))
        assert new_visit["$ref"].endswith("/Step")
        assert "1=capture" in shape["description"] and "4=done" in shape["description"]


def test_two_conditions_on_one_owner_cite_one_edit_and_use_its_published_signals():
    from agents.core.orchestrator.operator_revision import operator_revision_request
    from tests.unit.test_operator_revision import example

    inputs, plan = example()
    inputs["behavioral_intent"] = {"kind":"branch_edit","edit_case_indices":[0,1],"examples":[
        {"source":"capture","signals":["quality:repeat"],"expected":"capture"},
        {"source":"capture","signals":["quality:complete"],"expected":"fit"}]}
    packet, response = operator_revision_request("Retry saturation. Fit confirmed readings.", inputs, plan,
        "a"*64, [], answer_to={"kind":"proposal","text":plan.summary})
    assert set(packet["branch_scope"]) == {"capture"}
    schema = response.schema
    assert schema["properties"]["changes"]["maxItems"] == 1
    assert schema["$defs"]["GoalLink"]["properties"]["changes"]["items"]["enum"] == [0]
    assert set(schema["$defs"]["Branch"]["properties"]["when"]["enum"]) == {None,"quality:repeat","quality:complete"}


def test_local_insertion_preserves_both_anchors_and_rejects_partial_or_ambiguous_replacements():
    from tests.unit.test_operator_revision import example, revise

    inputs, plan = example()
    inputs["capabilities"]["log"] = {"predicates":[]}
    visit = {"stage":"log","purpose":"Record the specimen spectrum."}
    insertion = {"op":"insert_visits","after":1,"before":2,"visits":[visit]}
    def connect(source, target):
        return {"op":"outbound","source":source,"routes":[{"target":target,"when":None,"default_route":True,"reason":"Record the spectrum."}]}
    links = [connect("capture", "log"),connect("log", "fit")]
    result, _, _ = revise([insertion,*links], previous=plan, inputs=inputs)
    assert result.candidate.steps[:2] == plan.steps[:2] and result.candidate.steps[3:] == plan.steps[2:]
    assert result.candidate.steps[2].purpose == visit["purpose"]
    assert any(getattr(a,"stage",None) == "log" and a.purpose == visit["purpose"] for a in result.candidate.graph_edit.actions)
    with pytest.raises(ValueError, match="authored connection"):
        revise([insertion,*links[:1]], previous=plan, inputs=inputs)
    with pytest.raises(ValueError, match="unavailable"):
        revise([insertion,*links], previous=plan)
    with pytest.raises(ValueError, match="adjacent"):
        revise([{**insertion,"before":4}], previous=plan, inputs=inputs)
    with pytest.raises(ValueError, match="local fragment"):
        revise([{"op":"itinerary","steps":[1,2]}], previous=plan)
    with pytest.raises(ValueError, match="Conflicting"):
        revise([insertion,{"op":"itinerary","steps":[0,1,2,3,4]}], previous=plan)


def test_normal_handoff_is_distinct_from_an_absent_sensor_report():
    from agents.core.orchestrator.behavior_contract import GroundingError, admit_interpretation, intent_request
    from graphs.behavior_review import exercise_examples
    from tests.unit.test_sparse_route_edits import reply

    request = "설계가 끝나면 제작으로 보내. 상태 보고가 없으면 검토로 보내."
    roles = {"entry":"idle","guard":"guard","failure":"error","success":"complete"}
    caps = {"design":{"predicates":[]},"fabrication":{"predicates":[]}}
    scope = {"capabilities":caps,"roles":roles,"planning_brief":{"initial_request":request},
             "source_policy":"operator_and_current_capabilities","editing_existing_program":True}
    packet, schema = intent_request(request,scope,[])
    assert any(v["properties"]["observed"]["enum"] == ["procedure_handoff"]
               for v in schema.schema["$defs"]["Example"]["anyOf"])
    def response(observed, condition, action, target):
        return {"quote":condition+" "+action,"source":"design","expected":target,
                "observed":observed,"simultaneous":None,"condition_quote":condition,"action_quote":action}
    normal = response("procedure_handoff","설계가 끝나면","제작으로 보내","fabrication")
    absent = response("no_report","상태 보고가 없으면","검토로 보내","guard")
    def interpret(rows):
        return admit_interpretation(reply({"kind":"branch_edit","examples":rows,"explanation":"두 상황을 구분한다."}),packet)
    parsed = interpret([normal,absent])
    assert parsed["kind"]=="examples" and len(parsed["examples"])==2
    graph = {"itinerary":["design","fabrication"],"edges":[{"source":"design","target":"fabrication"}]}
    ok, held = exercise_examples(graph,caps,parsed["examples"])
    assert ok["passed"] and ok["check"]=="authored_itinerary_and_default" and not held["passed"]
    graph["itinerary"].reverse()
    assert not exercise_examples(graph,caps,[parsed["examples"][0]])[0]["passed"]
    with pytest.raises(GroundingError):
        interpret([{**absent,"expected":"fabrication"}])
    with pytest.raises(GroundingError,match="published phase contracts"):
        interpret([normal,normal])
