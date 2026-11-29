"""Exercise the native IDE's read-only projection of a sealed held experiment route."""
from copy import deepcopy

import pytest

from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import CONFIRM, REQUESTS, live_route, pending, reopen
from tests.unit.test_plan_revision_wire import fixed_plan


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


async def test_uncompiled_editor_shows_exact_authored_connections_without_activating(monkeypatch, tmp_path):
    first = fixed_plan()
    # Keep the author's Analysis node and its two edges, but omit Analysis from the narrated itinerary.
    first["steps"] = [s for s in first["steps"] if s["stage"] != "analysis"]
    def recorded(packet):
        if packet["operation"] == "infer_experiment_graph":
            return first
        raise RuntimeError("fixture withholds correction")

    async with live_route(monkeypatch, tmp_path, recorded) as live:
        item = pending(await live.post(REQUESTS["fixed"]))
        draft = item["request"]["draft"]
        assert draft["kind"] == "unmatched" and "authored_graph" not in draft
        assert any(f["code"] == "invalid_graph" for f in draft["inverse_design"]["structured_review"]["findings"])
        restored = reopen(monkeypatch, live.controller, live.session)
        previous = deepcopy(restored._planning_pending_request())
        response = await live.editor(draft["digest"])
        assert response.status_code == 200, response.text
        view = response.json()
        assert view["compilation_status"] == "held" and "authored_graph" not in view and "ide_edit" not in view
        graph = view["uncompiled_graph"]
        assert "compiler" not in graph and graph["execution_enabled"] is False
        assert graph["schema_version"] == "agent_route_uncompiled.v1"
        assert view["actions"] == first["graph_edit"]["actions"]
        assert graph["program_digest"] == fingerprint(first["graph_edit"])
        assert graph["edges"] == [{k: v for k, v in op.items() if k != "op"} for op in view["actions"] if op["op"] == "connect"]
        assert graph["itinerary"] == [s["stage"] for s in first["steps"]]
        assert set((n["id"], n["role"]) for n in graph["nodes"]) == {
            ("equipment", "capability"), ("analysis", "capability"), ("guardian", "guard"),
            ("complete", "success"), ("idle", "entry")}
        assert view["draft_digest"] == draft["digest"] and view["holds"] == draft["protocol_holds"]
        assert view["review_contract"]["draft_digest"] == draft["digest"]
        assert (await live.editor("f" * 64)).status_code == 409
        assert (await live.editor(draft["digest"], "foreign-session")).status_code == 409
        assert restored._planning_pending_request() == previous
        assert not (await live.post(CONFIRM, item))["ok"]
        assert not restored._state.run_metadata.get("runtime_approvals") and not restored._run_task

        for corruption in ("seal", "foreign_owner", "unresolved_stage"):
            copy = deepcopy(previous)
            revised = copy["request"]["draft"]
            record = revised["inverse_design"]
            if corruption == "seal":
                record["program"]["title"] += "?"
            elif corruption == "foreign_owner":
                record["author_agent"] = "unknown_author"
            else:
                record["program"]["actions"][-1]["target"] = "unknown_destination"
                record["program_digest"] = fingerprint(record["program"])
            revised["digest"] = fingerprint({k: v for k, v in revised.items() if k != "digest"})
            with monkeypatch.context() as local:
                local.setattr(restored, "_planning_pending_request", lambda: copy)
                assert (await live.editor(revised["digest"])).status_code == 409, corruption


async def test_compiled_editor_keeps_its_existing_verified_graph(monkeypatch, tmp_path):
    async with live_route(monkeypatch, tmp_path, lambda _: fixed_plan()) as live:
        draft = pending(await live.post(REQUESTS["fixed"]))["request"]["draft"]
        result = await live.editor(draft["digest"])
        assert result.status_code == 200, result.text
        view = result.json()
        assert view["compilation_status"] == "compiled" and "uncompiled_graph" not in view
        assert view["authored_graph"] == draft["authored_graph"]
        assert view["authored_graph"]["compiler"] == "langgraph.StateGraph"
