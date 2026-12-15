"""Check owner prompts against the actual native function surface; no live HTTP."""
import json

import pytest

from agents.analysis.decisions import decide
from agents.bo.decision import run_bo_decision
from agents.core.knowledge.decision import run_knowledge_decision
from test_bo_decision import _decision_context, _optimizer_result
from test_design_native_tools import CID, READ, frame, graph
from test_design_decision import request
from test_knowledge_decision import setup
from test_owner_native_decisions import route
from test_source_curation import _grounded_note, _prepared, curate_source


def _packet(post, first_key):
    text = next(m["content"] for m in post["messages"] if m["role"] == "user")
    return json.JSONDecoder().raw_decode(text[text.index('{"' + first_key + '"'):])[0]


def _functions(post):
    return {tool["function"]["name"]: tool["function"]["parameters"] for tool in post["tools"]}


@pytest.mark.asyncio
async def test_native_design_limits_selection_to_authorized_ids(tmp_path, monkeypatch):
    posts = []
    steps = iter([[frame("read", READ)], [frame("accept", request("accept_candidate", CID))]])
    result = await graph(tmp_path, monkeypatch, steps, posts)
    assert result.success and result.data["experiment_spec"]["candidate_id"] == CID
    context = _packet(posts[0], "context")["context"]
    authorized = {row["candidate_id"] for row in context["candidates"]}
    others = {row["candidate_id"] for row in context["other_candidates"]}
    tools = _functions(posts[0])
    assert set(tools["accept_candidate"]["properties"]["candidate_id"]["enum"]) == authorized
    assert set(tools["inspect_candidate"]["properties"]["candidate_id"]["enum"]) == authorized | others


@pytest.mark.asyncio
async def test_analysis_prompt_excludes_disallowed_processing(tmp_path, monkeypatch):
    ctx, posts = route("analysis", tmp_path, monkeypatch, lambda *_: ("hold", {"reason": "Review."}),
                       edit=lambda m: m["harness"].update(allowed_tools=["hold"]))
    result = await decide(ctx, "data_processing", {}, {"analyze": "analysis.process_curve", "hold": None})
    assert result["tool"] is None
    assert set(_functions(posts[0])) == {"hold"}
    assert _packet(posts[0], "schema")["response_options"] == [{"option_id": "hold", "tool": None}]


@pytest.mark.asyncio
async def test_bo_prompt_and_functions_follow_diagnostics_then_only_solver_candidate(tmp_path, monkeypatch):
    def choose(_, step):
        name = ["inspect_diagnostics", "run_optimizer", "accept_recommendation"][step - 1]
        args = {"reason": "Reviewed.", "evidence_refs": ["context:request"]}
        if step == 3:
            args.update(candidate_id="solver-candidate-007", evidence_refs=["candidate:solver-candidate-007"])
        return name, args

    ctx, posts = route("bo", tmp_path, monkeypatch, choose)
    result = await run_bo_decision(context=_decision_context(), ctx=ctx, settings={},
                                   run_optimizer=lambda _: _optimizer_result())
    assert result["status"] == "accepted"
    assert len(posts) == 3
    for post in posts:
        assert set(_packet(post, "context")["tools"]) == set(_functions(post))
    assert "run_optimizer" not in _functions(posts[0])
    assert "run_optimizer" not in _functions(posts[2])
    accept = _functions(posts[2])["accept_recommendation"]["properties"]
    assert accept["candidate_id"]["enum"] == ["solver-candidate-007"]
    assert _packet(posts[2], "context")["tools"]["accept_recommendation"]["arguments"] == {
        "candidate_id": "solver-candidate-007"}


@pytest.mark.asyncio
@pytest.mark.parametrize("corpora", [[], ["project"]])
async def test_knowledge_native_search_is_scoped_and_prompts_honor_allowlist(tmp_path, monkeypatch, corpora):
    state, _, store, evidence = setup(tmp_path, [])

    def choose(_, step):
        if step == 1:
            return "inspect_evidence", {}
        return "publish_context", {"summary": "No new observations.", "no_knowledge_reason": "Already known."}

    ctx, posts = route("knowledge", tmp_path, monkeypatch, choose,
                       edit=lambda m: m["harness"].update(
                           allowed_tools=["inspect_evidence", "search_knowledge", "publish_context"]))
    result = await run_knowledge_decision(state, ctx, store=store, evidence=evidence, scope={},
                                          settings={"corpora": corpora})
    assert result["status"] == "accepted"
    offered = _functions(posts[1])
    assert set(_packet(posts[1], "goal")["tools"]) == set(offered)
    if corpora:
        search = offered["search_knowledge"]
        assert _packet(posts[1], "goal")["tools"]["search_knowledge"]["corpus"] == ["project"]
        assert search["properties"]["corpus"]["enum"] == ["project"]
        assert "corpus" in search["required"]
    else:
        assert "search_knowledge" not in offered


@pytest.mark.asyncio
async def test_knowledge_native_read_offers_only_scoped_search_hits(tmp_path, monkeypatch):
    state, _, store, evidence = setup(tmp_path, [])
    note = dict(cycle_id="loop-000001", agent_id="equipment", event_id="prior",
                ontology_type="Observation", title="Export guidance", body="Export file present.",
                source_refs=["runs/decision-run/prior.json"])
    store.write_note(dict(note, run_id="other-run"))
    record_id = store.write_note(dict(note, run_id=state.run_id))["record_id"]
    steps = iter([
        ("inspect_evidence", {}),
        ("search_knowledge", {"query": "export"}),
        ("read_knowledge", {"record_id": record_id}),
        ("publish_context", {"summary": "Found a prior export.", "source_ids": [record_id],
                             "no_knowledge_reason": "Already recorded."}),
    ])
    ctx, posts = route("knowledge", tmp_path, monkeypatch, lambda *_: next(steps))
    result = await run_knowledge_decision(state, ctx, store=store, evidence=evidence,
                                          scope={"run_id": state.run_id}, settings={"corpora": ["markdown"]})
    assert result["status"] == "accepted"
    assert result["citations"][0]["source_id"] == record_id
    assert _functions(posts[2])["read_knowledge"]["properties"]["record_id"]["enum"] == [record_id]


@pytest.mark.asyncio
async def test_native_curation_does_not_invite_disabled_search(tmp_path, monkeypatch):
    library, source, extracted = _prepared(tmp_path)

    def choose(_, step):
        if step == 1:
            return "inspect_source", {"offset": 0, "limit": 1}
        return "publish_knowledge", {"notes": [_grounded_note(extracted["blocks"][0]["block_id"])]}

    ctx, posts = route("knowledge", tmp_path, monkeypatch, choose,
                       edit=lambda m: m["harness"].update(allowed_tools=["inspect_source", "publish_knowledge"]))
    monkeypatch.setattr(ctx, "selected_model_loaded", lambda task: True)
    result = await curate_source(library, source, ctx)
    assert result["ok"] and library.search("")["hits"], result
    assert set(_functions(posts[1])) == {"publish_knowledge"}
    assert set(_packet(posts[1], "task")["tools"]) == {"publish_knowledge"}
