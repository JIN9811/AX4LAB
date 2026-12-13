"""Planning through the real ASGI router with transport replaced, devices denied."""
from contextlib import asynccontextmanager

import httpx
from httpx import AsyncClient
import pytest

from tests.unit.test_operator_guided_build import recorded_operator
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
BRIEF = "/api/planning/route-design/brief"
VALIDATE = "/api/planning/route-design/validate"


@asynccontextmanager
async def session(monkeypatch, tmp_path, clients, provider="openai", switch=False, explicit=False):
    from app import main
    from app.chat_attachment_routes import chat_options

    ctx = clients[0]
    for key, adapter in ctx.primary_backends.items():
        for name, row in adapter._endpoint_routes.items():
            row.update(id=name, provider=key, capabilities={"text": True})
    ctx.primary_backends["openai"]._api_routing_enabled = provider == "openai"

    def respond(packet, count):
        if switch is True or switch == count:
            ctx.primary_backends["openai"]._api_routing_enabled = False
        if packet["operation"] == "interpret_experiment_behavior":
            return {"kind":"protocol_only", "language":"ko", "examples":[], "explanation":"최대 힘 비교"}
        assert packet["operation"] == "infer_experiment_graph"
        plan = fixed_plan()
        if explicit == "echo":
            metric = plan["protocol"]["endpoints"][0]
            metric.pop("method", None)
            metric.update(metric="private table 7", unit="private unit")
        elif explicit:
            plan["steps"][1]["operation"] = "utm_compression_cycle"
        return plan

    async with recorded_operator(monkeypatch, tmp_path, clients, provider, scripted_reply=respond) as live:
        owner = live.controller
        snapshot = owner.planning_snapshot()["state"]
        body = dict(session_id=live.session, run_id=snapshot["run_id"], confirmed=True,
                    route_revision=chat_options(owner)["route_revision"], setup_revision=snapshot["setup"]["revision"],
                    goal="start", conditions="두 시편의 최대 압축력(N) 비교", references="table 7", unknowns="온도")
        async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
            yield live, body, client


@pytest.mark.parametrize("provider,goal", [("vllm","stop"), ("openai","start")])
async def test_handoff_is_never_a_command(monkeypatch, tmp_path, planning_clients, provider, goal):
    async with session(monkeypatch, tmp_path, planning_clients, provider) as (live, body, client):
        reply = await client.post(BRIEF, json={**body, "goal":goal})
        assert reply.status_code == 200, reply.text[:200]
        data = reply.json()
        assert data["ok"], data.get("message")
        draft = data["session"]["state"]["pending_request"]["request"]["draft"]
        text = draft["planning_brief"]["initial_request"]
        assert goal in text and "최대 압축력(N)" in text and "unverified" in text and "table 7" in text
        assert [p["operation"] for p in live.packets] == ["interpret_experiment_behavior", "infer_experiment_graph"]
        assert not draft["authored_graph"]["execution_enabled"]
        assert (await client.post(BRIEF, json=body)).status_code == 409
        assert live.controller._planning_pending_request()["request"]["draft"]["digest"] == draft["digest"]
        assert not live.controller._state.stop_requested


async def test_handoff_rejects_implicit_context_and_stale_requests(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients) as (live, body, client):
        for change in [{"confirmed":False}, {"confirmed":1}, {"history":[]}, {"goal":"   "},
                       {"references":"Authorization: Bearer private_test_token_123456789"}]:
            assert (await client.post(BRIEF, json={**body, **change})).status_code == 422, change
        for field in ("session_id","run_id","route_revision","setup_revision"):
            assert (await client.post(BRIEF, json={**body, field:body[field]+1 if field=="setup_revision" else "old"})).status_code == 409
        async with live.controller._planning_request_lock:
            assert (await client.post(BRIEF, json=body)).status_code == 409
        assert not live.packets and not live.controller._planning_pending_request()


async def test_exact_fields_sealed_without_parsing_multiline_labels(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients) as (live, body, client):
        body.update(goal="Study\nConditions: dry", conditions="wet")
        await submit_review(client, body)
        draft = live.controller._planning_pending_request()["request"]["draft"]
        assert draft["brief_fields"] == {key:body[key] for key in ("goal","conditions","references","unknowns")}


async def test_endpoint_switch_does_not_publish_a_draft(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients, switch=True) as (live, body, client):
        reply = await client.post(BRIEF, json=body)
        assert reply.status_code == 409
        assert not live.controller._planning_pending_request()
        assert len(live.packets) == 1


async def submit_review(client, body):
    data = (await client.post(BRIEF, json=body)).json()
    item = data["session"]["state"]["pending_request"]
    return dict(run_id=body["run_id"], session_id=body["session_id"], pending_id=item["pending_id"],
                review_digest=item["request"]["draft"]["digest"])


async def test_late_switch_preserves_checkpoint_for_retry(monkeypatch, tmp_path, planning_clients):
    from app.planning_recovery import CHECKPOINT
    async with session(monkeypatch, tmp_path, planning_clients, switch=4) as (live, body, client):
        ref = await submit_review(client, body)
        path = live.controller._deps.run_root / CHECKPOINT
        original = path.read_bytes()
        alt = {**body, "alternative_to":ref["review_digest"], "expected_pending_id":ref["pending_id"]}
        assert (await client.post(BRIEF, json=alt)).status_code == 409
        assert len(live.packets) == 4
        assert path.read_bytes() == original
        planning_clients[0].primary_backends["openai"]._api_routing_enabled = True
        assert (await submit_review(client, alt))["review_digest"] != ref["review_digest"]


async def test_pending_handoff_cannot_be_retargeted_by_a_followup(monkeypatch, tmp_path, planning_clients):
    from app.chat_attachment_routes import chat_options
    async with session(monkeypatch, tmp_path, planning_clients, "vllm") as (live, body, client):
        ref = await submit_review(client, body)
        planning_clients[0].primary_backends["openai"]._api_routing_enabled = True
        switched = chat_options(live.controller)
        assert switched["provider"] == "openai"
        for target in ({"route_revision": switched["route_revision"]}, {"backend":"openai"}):
            response = await client.post("/api/planning/message", json={
                "session_id":live.session,"expected_pending_id":ref["pending_id"],"message":"Revise the test.",**target})
            assert response.status_code == 409
        assert len(live.packets) == 2
        assert live.controller._planning_pending_request()["pending_id"] == ref["pending_id"]
        # Only an explicit, newly confirmed alternative can use a different destination.
        draft = live.controller._planning_pending_request()["request"]["draft"]
        assert draft["live_route_revision"] == body["route_revision"]


async def test_review_is_not_authority(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients) as (live, body, client):
        ref = await submit_review(client, body)
        owner = live.controller
        before = owner._planning_intake_scope()
        response = await client.post(VALIDATE, json=ref)
        assert response.status_code == 200
        report = response.json()
        assert report["conditions_digest"]
        assert report["review_digest"] == ref["review_digest"] and report["execution_enabled"] is False
        assert report["graph_compiled"] and not report["installed_match"]
        assert "installed_graph" in report["holds"]
        assert "utm_compression_cycle" in report["capabilities"]["equipment"]["operations"]
        assert report["metrics"] == [{"metric":"peak_force_n", "unit":"N"}]
        assert report["author_ms"] >= 0 and report["validation_ms"] >= 0
        assert report["package_digest"] and report["provider"] == "openai"
        assert report["capabilities"]["equipment"]["owner"] == "equipment_agent"
        assert report["stage_path"] == ["idle","equipment","analysis","guardian","complete"]
        assert "table 7" not in response.text and "최대 압축력" not in response.text
        assert owner._planning_intake_scope() == before and len(live.packets) == 2


async def test_old_digest_is_not_rebased(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients) as (live, body, client):
        ref = await submit_review(client, body)
        for key in ref:
            assert (await client.post(VALIDATE, json={**ref, key:"a"*64})).status_code == 409
        live.controller._setup_store().ensure_block("fixture", "equipment_agent", {"fixture": 1})
        report = (await client.post(VALIDATE, json=ref)).json()
        assert "setup_changed" in report["holds"] and not report["installed_match"]
        assert len(live.packets) == 2


async def test_canvas_native_analysis_is_scoped_and_measured():
    from types import SimpleNamespace
    from app.live_canvas import _recorded_metrics
    observation = dict(run_id="r", experiment_id="x", candidate_id="sample", observation_id="r:x:loop-2:analysis", fidelity="utm_high")
    row = dict(bo_observation=observation, utm_metrics={"peak_force_N": 0, "specific_energy_absorption_J_per_g":2.3})
    state = SimpleNamespace(run_id="r", experiment_id="x", loop_count=2, latest_analysis=row, run_metadata={})
    state.current_experiment_spec = {"specimen_id":"sample"}
    metrics = [dict(metric="peak_force_n", unit="N"), dict(metric="specific_energy_absorption_j_per_g",unit="J/g")]
    assert _recorded_metrics(state, metrics) == {"peak_force_n":0,"specific_energy_absorption_j_per_g":2.3}
    for field in ("run_id","experiment_id","candidate_id","observation_id","fidelity"):
        saved = observation[field]
        observation[field] = "synthetic"
        assert _recorded_metrics(state, metrics) == {}
        observation[field] = saved


async def test_canvas_reads_only_current_review_stages_without_admission(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients) as (live, body, client):
        ref = await submit_review(client, body)
        owner = live.controller
        scope = owner._planning_intake_scope()
        base = "/api/planning/route-design/live-canvas/"
        assert (await client.get(base + "f"*64)).status_code == 409
        url = base + ref["review_digest"]
        state = owner._state
        state.latest_analysis = {"run_id":state.run_id, "loop_index":state.loop_count,
                                 "utm_metrics":{"peak_force_n":31.2, "private":"table 7"}}
        response = await client.get(url)
        assert response.status_code == 200, response.text[:160]
        preview = response.json()
        assert list(preview["catalog"]) == ["equipment","analysis","guardian"]
        assert preview["review"]["stages"] == [
            {"stage":s,"owner":s} for s in ("equipment","analysis","guardian")]
        assert preview["review"]["installed_match"] is False
        assert preview["review"]["holds"] > 0
        assert "installed_graph" in preview["review"]["hold_codes"]
        assert preview["review"]["metrics"] == [{"metric":"peak_force_n","unit":"N"}]
        assert preview["review"]["recorded"] == {"peak_force_n":31.2}
        assert "utm_compression_cycle" in str(preview["review"]["bindings"])
        state.latest_analysis["loop_index"] += 1
        assert (await client.get(url)).json()["review"]["recorded"] == {}
        assert preview["history"] == [] and len(preview["profiles"]) == 1
        assert "table 7" not in response.text and "최대 압축력" not in response.text
        assert owner._planning_intake_scope() == scope and len(live.packets) == 2
        owner._setup_store().ensure_block("fixture", "equipment_agent", {"fixture": 1})
        assert (await client.get(url)).status_code == 409
        assert len(live.packets) == 2


async def test_report_omits_echoed_evidence_from_held_metrics(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients, explicit="echo") as (_, body, client):
        ref = await submit_review(client, body)
        response = await client.post(VALIDATE, json=ref)
        assert response.status_code == 200
        assert "private" not in response.text
        assert response.json()["metrics"] == []
        assert "science" in response.json()["holds"]


async def test_safety_change_invalidates_a_saved_review(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients) as (live, body, client):
        ref = await submit_review(client, body)
        owner = live.controller
        owner._state.stop_requested = True
        assert owner.planning_snapshot()["state"]["route_design_stale"]
        report = (await client.post(VALIDATE, json=ref)).json()
        assert "safety_state" in report["holds"]
        assert report["installed_match"] is False
        assert owner._state.stop_requested
        assert len(live.packets) == 2


async def test_scoped_setup_compares_fixed_and_bounds_to_real_bo(monkeypatch, tmp_path, planning_clients):
    from app.experimental_planning import setup_comparison
    from app.inverse_authoring import scoped_setup
    async with session(monkeypatch, tmp_path, planning_clients) as (live, _, _):
        owner = live.controller
        values = scoped_setup({"cell_size_bounds_mm":[6,8], "wall_thickness_mm":0.8},
                              ["cell_size_mm", "wall_thickness_mm"])
        owner._state.run_metadata["bo_settings"] = {
            "parameter_space":{"cell_size_mm":[5,10], "wall_thickness_mm":[0.8]}}
        rows = {row["field"]:row for row in setup_comparison(owner, values)}
        assert rows["cell_size_bounds_mm"] == {
            "field":"cell_size_bounds_mm", "owner":"bo_agent", "units":"mm", "requested":[6,8],
            "observed":[5,10], "status":"different"}
        assert rows["wall_thickness_mm"]["status"] == "match"
        assert rows["wall_thickness_mm"]["observed"] == [0.8]


async def test_alternative_requires_explicit_parent_and_never_inherits_approval(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients) as (live, body, client):
        ref = await submit_review(client, body)
        alt = {**body, "alternative_to":ref["review_digest"], "expected_pending_id":ref["pending_id"],
               "goal":"독립 대안", "references":""}
        assert (await client.post(BRIEF, json={**alt, "alternative_to":"b"*64})).status_code == 409
        new = await submit_review(client, alt)
        item = live.controller._planning_pending_request()["request"]
        assert item["draft"]["parent_digest"] == ref["review_digest"] != new["review_digest"]
        assert "reviewed_digest" not in item and "table 7" not in str(live.packets[-1])
        assert (await client.post(VALIDATE, json=ref)).status_code == 409


async def test_bound_operation_is_not_a_dispatch_contract(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients, explicit=True) as (_, body, client):
        ref = await submit_review(client, body)
        report = (await client.post(VALIDATE, json=ref)).json()
        assert "operation_unbound" in report["holds"] and "science" in report["holds"]
        assert report["operations"] == [{"stage":"equipment","operation":"utm_compression_cycle"}]
        assert not report["installed_match"] and not report["execution_enabled"]
