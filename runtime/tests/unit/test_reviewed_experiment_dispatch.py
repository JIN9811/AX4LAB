"""Package → approval → native entry, inside the attested disconnected lab only."""
import asyncio

import httpx
import pytest

from test_native_reviewed_cycle import install_review, isolated  # noqa: F401


@pytest.mark.asyncio
async def test_saved_review_reaches_its_approved_native_entry(isolated, tmp_path, monkeypatch):
    from agents.base_agent import AgentContext
    from app import main
    from app.planning_dialogue import dialogue_for
    from orchestrator.approval_binding import fingerprint

    async def unavailable(*args, **kwargs):
        raise RuntimeError("No model provider in the isolated fixture")

    owner = main.controller
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                     base_url="http://127.0.0.1") as client:
            owner, draft, transport, *_ = await install_review(client, tmp_path)
            owner._active_graph_id = owner._active_graph_config().id
            state = owner._state
            pending = dialogue_for(owner).pending
            pending["pending_id"] = "current-proposal"
            ref = dict(session_id=owner._planning_session_id, run_id=state.run_id,
                       pending_id=pending["pending_id"], review_digest=draft["digest"])
            saved = await client.post("/api/experiments", json={"display_name":"Native trial","review":ref})
            assert saved.status_code == 200, saved.text[:500]
            row = saved.json()["experiment"]
            key = row["id"]
            path = f"/api/experiments/{key}/review"
            payload = {"revision":row["revision"]}
            assert (await client.post(path, json=payload)).status_code == 409
            result = await client.post(f"/api/graphs/{key}/dry-run", json={})
            assert result.json()["ok"], result.text[:500]
            request = await client.post(path, json=payload)
            assert request.status_code == 200, request.text[:500]
            receipt = request.json()
            assert receipt["status"] == "awaiting_approval" and owner._run_task is None
            aid = receipt["approval_id"]
            payload["approval_id"] = aid
            assert (await client.post(path, json=payload)).status_code == 409
            monkeypatch.setattr(AgentContext, "complete", unavailable)
            approved = await client.post(f"/api/runs/{state.run_id}/approvals/{aid}/resolve",
                json={"decision":"approved","operator":"fixture-operator"})
            assert approved.status_code == 200, approved.text[:500]
            start = await client.post(path, json=payload)
            assert start.status_code == 200, start.text[:500]
            assert start.json()["contract_digest"] == fingerprint(receipt["contract"])
            assert owner._active_graph_config().id == key
            assert state.run_metadata["runtime_graph"]["graph_id"] == key
            for _ in range(100):
                if state.run_metadata.get("orchestrator_waiting_entry") or owner._run_task.done():
                    break
                await asyncio.sleep(.05)
            if owner._run_task.done():
                owner._run_task.result()
            assert state.stage.value == "equipment"
            assert state.run_metadata["orchestrator_waiting_entry"].startswith("entry:")
            assert not transport.sent and not state.run_metadata.get("equipment_agent_payload")
            assert (await client.post(path, json=payload)).status_code == 409
    finally:
        if owner._run_task and not owner._run_task.done():
            owner._run_task.cancel()
            await asyncio.gather(owner._run_task, return_exceptions=True)
        if main.existing_serial_owner():
            main.existing_serial_owner().shutdown()
