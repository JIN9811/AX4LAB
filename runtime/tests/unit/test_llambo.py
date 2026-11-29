"""Workspace API acceptance with the real model router and an inert completion boundary."""
import json
import socket
import subprocess
from copy import deepcopy
from pathlib import Path

import httpx
import pytest


def study(direction="maximize", provider="vllm"):
    return {"strategy": "llambo", "mode": "test", "llambo_study": {
        "provider": provider, "metric": "loading_SEA", "unit": "J/g", "source": "synthetic",
        "direction": direction, "budget": 6, "parameter_space": {"cell_mm": [6., 9.], "material": ["TPU"]},
        "observations": [{"parameters": {"cell_mm": 7., "material": "TPU"}, "score": 0.08,
                          "metric": "loading_SEA", "unit": "J/g", "source": "synthetic"}]}}


@pytest.fixture
def workspace(monkeypatch):
    from tools.repository_layout.sandbox import require_boundary
    require_boundary()
    def denied(*args, **kwargs):
        if args and isinstance(args[0], list) and args[0][:1] == ["fc-list"]:
            raise FileNotFoundError("No font discovery in the fixture")
        raise AssertionError("Offline test attempted external I/O")
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, denied)
    monkeypatch.setattr(subprocess, "Popen", denied)
    from app import main
    from backends.llm_backend import LLMResponse
    from backends.model_router import ModelRouter
    ctx = main.controller._deps.agent_context
    calls = []
    state = {"invalid": None, "bad_predictions": None, "fail": False}
    class Recorded:
        def __init__(self, provider):
            self.provider = provider

        async def complete(self, **kwargs):
            packet = json.loads(kwargs["user_prompt"])
            calls.append((self.provider, packet, kwargs))
            if state["fail"]:
                raise RuntimeError("recorded provider failure")
            if packet["phase"] in {"warmstart", "sample_candidates"}:
                values = [6.5, 8.5] if state["invalid"] is None else state["invalid"]
                obj = {"candidates": [{"cell_mm": val} for val in values]}
            else:
                # The prediction is conditional on observed data, and is not an evaluation.
                reverse = packet["observations"][0]["score"] > .1
                scores = [.04, .13] if not reverse else [.14, .04]
                obj = {"predictions": [{"index": i, "score": scores[i]} for i in (1, 0)]}
            if packet["phase"] == "predict" and state["bad_predictions"] is not None:
                obj = {"predictions":state["bad_predictions"]}
            return LLMResponse(text=json.dumps(obj), model="recorded", raw={"model": "recorded"})
    for provider in ("vllm","openai"):
        monkeypatch.setitem(ctx.primary_backends, provider, Recorded(provider))
        monkeypatch.setitem(ctx.model_routers, provider, ModelRouter({
            "models": {"worker":{"primary":"offline-fixture"}}, "task_routes":{"bo_policy":"worker"}}))
    return main, calls, state


@pytest.mark.asyncio
async def test_workspace_acknowledges_llambo_without_generic_bo_fallback(workspace):
    main, calls, _ = workspace
    assert "llambo_study" in main.BOAgentRequest.model_fields, "Explicit LLAMBO study contract is missing"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url="http://localhost") as client:
        body = study()
        before = deepcopy(main.controller._state.current_experiment_spec)
        for score, expected in ((.08,8.5),(.12,6.5)):
            body["llambo_study"]["observations"][0]["score"]=score
            response = await client.post("/api/bo/benchmark",json=body)
            assert response.status_code == 200, response.text
            trace = response.json()["benchmark"]["strategies"]["llambo"]
            assert trace["next"] == {"cell_mm":expected, "material":"TPU"}
            assert trace["phase"] == "acquisition" and trace["evaluations_performed"] == 0
            assert trace["provider"] == "vllm" and trace["observations_used"] == 1
        assert [row[0] for row in calls] == ["vllm"]*8
        assert main.controller._state.current_experiment_spec == before
        assert not main.controller._state.run_metadata.get("next_design_request")
        Path("/snapshot/llambo_example_result.json").write_text(json.dumps(trace, indent=2))

@pytest.mark.asyncio
async def test_warmstart_minimize_and_primary_only(workspace):
    main, calls, controls = workspace
    body = study("minimize", "openai")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url="http://localhost") as client:
        async def suggest():
            return await client.post("/api/bo/benchmark", json=body)
        answer = await suggest()
        assert answer.status_code == 200, answer.text
        trace = answer.json()["benchmark"]["strategies"]["llambo"]
        assert trace["next"]["cell_mm"] == 6.5 and trace["phase"] == "acquisition"
        assert all(row[0] == "openai" for row in calls)
        assert all(row[2]["metadata"]["response_format"] == "json_object" for row in calls)
        assert all(row[2]["metadata"]["task_type"] == "bo_llambo" for row in calls)
        body["llambo_study"]["observations"].clear()
        calls.clear()
        answer = await suggest()
        trace = answer.json()["benchmark"]["strategies"]["llambo"]
        assert trace["phase"] == "warmstart" and len(calls) == 1
        assert trace["next"] == {"cell_mm":6.5,"material":"TPU"}
        controls["fail"] = True
        calls.clear()
        assert (await suggest()).status_code == 409
        assert [row[0] for row in calls] == ["openai"]


@pytest.mark.asyncio
async def test_stopped_scoped_and_other_action_guards(workspace):
    main, calls, _ = workspace
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url="http://localhost") as client:
        async def submit(body, path="/api/bo/benchmark"):
            return await client.post(path, json=body)
        body=study()
        body["llambo_study"]["budget"]=1
        stopped = (await submit(body)).json()["benchmark"]["strategies"]["llambo"]
        assert stopped["status"] == "stopped" and "next" not in stopped
        for field, value in [("unit","N"),("source","FEM"),("metric","stiffness")]:
            body = study()
            body["llambo_study"]["observations"][0][field] = value
            assert (await submit(body)).status_code == 422
        for extra in ({"mode":"live"}, {"strategy":"bo"}, {"multi_fidelity_study":{}}, {"budget":12}):
            assert (await submit({**study(),**extra})).status_code == 422
        for route in ("/api/bo/run", "/api/bo/config"):
            assert (await submit(study(),route)).status_code >= 400
        assert calls == []


@pytest.mark.parametrize("bad", [[9.5],[True],[7.0],[8.,8.],[],["8"]])
@pytest.mark.asyncio
async def test_outside_repeated_and_malformed_candidates_hold(workspace, bad):
    main, calls, controls = workspace
    controls["invalid"] = bad
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url="http://localhost") as client:
        result = await client.post("/api/bo/benchmark",json=study())
        assert result.status_code == 409 and len(calls) == 1
        assert "next" not in result.json()


@pytest.mark.parametrize("bad", [[], [{"index":0,"score":0.1},{"index":0,"score":0.2}],
    [{"index":0,"score":True},{"index":1,"score":.2}]])
@pytest.mark.asyncio
async def test_invalid_prediction_cannot_become_a_candidate(workspace, bad):
    main, calls, controls = workspace
    controls["bad_predictions"] = bad
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url="http://localhost") as client:
        result = await client.post("/api/bo/benchmark",json=study())
        assert result.status_code == 409 and len(calls) == 2


def test_expected_improvement_uses_prediction_spread_and_direction():
    from experiments.llambo import _expected_improvement
    assert _expected_improvement([.05,.08,.11], .08, 1) > _expected_improvement([.08]*3,.08,1)
    assert _expected_improvement([.04]*3,.08,-1) == pytest.approx(.04)
    assert _expected_improvement([.04]*3,.08,1) == 0


@pytest.mark.asyncio
async def test_normal_strategy_defaults_and_low_level_calls(workspace):
    from experiments.benchmark import run_benchmark
    main, calls, _ = workspace
    assert main.BOAgentRequest().strategy == "bo"
    assert main.BOAgent.normalize_settings({"strategy":"llambo"})[0]["strategy"] == "llambo"
    assert main.BOAgent.normalize_settings({"strategy":"multi_fidelity_bo"})[0]["strategy"] == "multi_fidelity_bo"
    data = run_benchmark({"strategies":["llambo"]},evaluator=lambda *args:pytest.fail("unexpected evaluation"))
    assert not data["ok"] and data["failure"]["failure_code"] == "LLAMBO_WORKSPACE_REQUIRED"
    assert calls == []


@pytest.mark.asyncio
async def test_api_renders_existing_workspace_choice(workspace):
    main, calls, _ = workspace
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url="http://localhost") as client:
        page = await client.get("/bo")
        assert page.status_code == 200 and '<option value="llambo">' in page.text
        Path("/snapshot/llambo_bo.html").write_text(page.text)
    assert calls == []

def test_positive_prediction_spread_can_win_over_best_mean():
    from experiments.llambo import _expected_improvement
    assert _expected_improvement([0., 1., 2.], 1., 1) > _expected_improvement([1.1]*3, 1., 1)
    assert _expected_improvement([0., 1., 2.], 1., -1) > _expected_improvement([.9]*3, 1., -1)


@pytest.mark.asyncio
async def test_only_fixed_design_and_exhausted_categorical_domain_need_no_provider(workspace):
    main, calls, _ = workspace
    body = study()
    trial = body["llambo_study"]
    trial.update(parameter_space={"fixture_type":["coupon"]},observations=[])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url="http://localhost") as client:
        async def preview():
            result = await client.post("/api/bo/benchmark",json=body)
            return result.json()["benchmark"]["strategies"]["llambo"]
        assert (await preview())["next"] == {"fixture_type":"coupon"}
        trial["parameter_space"]["fixture_type"].append("ring")
        trial["observations"] = [{"parameters":{"fixture_type":kind}, "score":.1, "metric":trial["metric"],
                                  "unit":trial["unit"], "source":"synthetic"} for kind in ["coupon","ring"]]
        assert (await preview())["status"] == "stopped"
        assert calls == []
