"""Resume the sealed first author response on Live using a recorded, non-actuating repair."""
from hashlib import sha256
import json
from pathlib import Path

import httpx
import pytest

from tests.unit.test_authored_study_measurement import authored
from tests.unit.test_inverse_live import REQUESTS, pending, reopen
from tests.unit.test_operator_guided_build import recorded_operator
from tests.unit.test_primary_planning_backend import planning_clients


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
FIXTURES = Path(__file__).parent / "fixtures"


def repaired_answer():
    return {
        "kind": "revise", "seed": [],
        "trial": ["design", "specimen", "vision", "manipulation", "vision", "equipment", "manipulation", "vision"],
        "after_result": ["analysis", "knowledge", "bo", "guardian"], "consumer": "bo",
        "observation": "bo_observation.v1", "evidence": [0, 1, 2],
        "reason": "Seed the first design before measurement and ask for an explicit decision on each measured proposal.",
        "sources": {
            "vision": {"order": ["next_stage:error", "utm_clear_next_stage:vision", "utm_clear_next_stage:analysis",
                                  "next_stage:manipulation", "next_stage:equipment"],
                       "fallback": "next_stage:error", "phase": "utm_clear_next_stage:analysis", "evidence": [4, 5, 6, 7],
                       "reason": "Stop on error; wait for scoped clearance before acting on a residual placement signal."},
            "guardian": {"order": ["guardian_decision:error", "guardian_decision:stop", "guardian_decision:continue"],
                         "fallback": "guardian_decision:error", "evidence": [2, 3],
                         "reason": "A missing decision cannot authorize another specimen."},
        },
    }


@pytest.mark.parametrize("case", ["accepted", "invalid_repair", "unconfirmed_primary"])
async def test_one_semantic_repair_of_terminal_feedback_on_live(monkeypatch, tmp_path, planning_clients, case):
    seed = json.loads((FIXTURES / "r4_scoped_repair.json").read_bytes())
    fixture = json.loads((FIXTURES / "rejected_feedback_semantics.json").read_bytes())
    assert sha256(fixture["rejected"].encode()).hexdigest() == fixture["rejected_sha256"]
    assert sha256(fixture["parent_repair"].encode()).hexdigest() == fixture["parent_repair_sha256"]
    answer = repaired_answer()
    if case == "invalid_repair":
        answer["consumer"] = "unregistered-owner"

    def respond(packet, count):
        op = packet["operation"]
        if op == "classify_chat_request":
            result = {"intent": "infer_experiment_route" if count == 1 else "revise_route_draft",
                      "pending_id": packet["pending_id"], "reason": "Recorded consent to plan edits only."}
            if packet["message"] == fixture["request"]:
                result["edit_contract"] = "feedback_cycle.v1"
            return result
        if op == "infer_experiment_graph":
            return authored()
        if op == "revise_experiment_graph":
            assert packet["request"] == seed["request"]
            return seed["primary"]
        if op == "repair_experiment_graph_revision":
            assert count == 5
            return fixture["parent_repair"]
        if op == "replan_experiment_feedback":
            assert count == 7 and packet["base"]["effective_digest"] == fixture["parent_effective_digest"]
            if case == "unconfirmed_primary":
                raise httpx.ReadTimeout("The author did not return a confirmed response.")
            return fixture["rejected"]
        assert op == "repair_experiment_feedback" and count == 8
        assert packet["base"]["parent_digest"] == parent["digest"] and packet["request"] == fixture["request"]
        return answer

    async with recorded_operator(monkeypatch, tmp_path, planning_clients, "vllm", scripted_reply=respond) as live:
        first = pending((await live.post(REQUESTS["gyroid"])).json())
        incumbent = pending((await live.post(seed["request"], expected=first["pending_id"])).json())
        parent = incumbent["request"]["draft"]
        assert parent["inverse_design"]["response_digest"] == fixture["parent_effective_digest"]
        response = await live.post(fixture["request"], expected=incumbent["pending_id"])
        response.raise_for_status()
        packet_ops = [p["operation"] for p in live.packets[5:]]
        expected_ops = ["classify_chat_request", "replan_experiment_feedback"]
        if case != "unconfirmed_primary":
            expected_ops.append("repair_experiment_feedback")
        assert packet_ops == expected_ops
        if case != "accepted":
            assert not response.json()["ok"] and live.controller._planning_pending_request() == incumbent
            restored = reopen(monkeypatch, live.controller, live.session)
            assert (await live.editor(parent["digest"])).json()["draft_digest"] == parent["digest"]
            if case == "invalid_repair":
                before_retry = len(live.packets)
                replay = await live.post(fixture["request"], expected=incumbent["pending_id"])
                assert not replay.json()["ok"]
                assert all(p["operation"] == "classify_chat_request" for p in live.packets[before_retry:])
                assert restored._planning_pending_request() == incumbent
                assert not restored._state.run_metadata.get("runtime_approvals")
            return
        updated = pending(response.json())
        child = updated["request"]["draft"]
        assert child["parent_digest"] == parent["digest"] and child["digest"] != parent["digest"]
        assert "reviewed_digest" not in updated["request"]
        native = (await live.editor(child["digest"])).json()
        assert native["compilation_status"] == "compiled" and native["authored_graph"]["execution_enabled"] is False
        assert native["scientific_review"]["status"] == "revised" and not native["scientific_review"]["findings"]
        projection = native["operator_revision"]["feedback_replan"]
        private = child["inverse_design"]["operator_edit"]
        assert json.loads(private["provider_text"]) == answer
        rejection = private["feedback_replan"]["initial_rejection"]
        assert rejection["provider_text"] == fixture["rejected"]
        assert projection["initial_rejection"]["provider_text_sha256"] == fixture["rejected_sha256"]
        assert projection["initial_rejection"]["packet_digest"] == rejection["packet_digest"]
        assert private["delivery"]["response_id"] != rejection["delivery"]["response_id"]
        assert projection["cycle"]["observation"] == answer["observation"]
        assert projection["cycle"]["stages"][0] == projection["cycle"]["stages"][-1] == "analysis"
        assert native["authored_graph"]["itinerary"][projection["cycle"]["consumer"]] == answer["consumer"]
        assert projection["handoffs"][0]["when"] == answer["sources"]["vision"]["phase"]
        assert '"provider_text":' not in json.dumps(native["operator_revision"])
        assert (await live.editor(parent["digest"])).status_code == 409
        reopen(monkeypatch, live.controller, live.session)
        assert (await live.editor(child["digest"])).json() == native
