"""The owner may choose a feedback-specific edit exclusively for a matching held proposal."""
import json
from types import SimpleNamespace

import pytest

from agents.core.orchestrator.decision import classify_chat_request


@pytest.mark.asyncio
@pytest.mark.parametrize("intent,contract,adaptive,eligible", [
    ("revise_route_draft", "feedback_cycle.v1", True, True),
    ("revise_route_draft", None, True, True),
    ("question", "null", True, True),
    ("question", "feedback_cycle.v1", True, False),
    ("confirm_pending", "feedback_cycle.v1", True, False),
    ("revise_route_draft", "feedback_cycle.v1", False, False),
    ("revise_route_draft", "unknown", True, False),
])
async def test_classifier_selection_is_optional_and_scoped(intent, contract, adaptive, eligible):
    parent = {"kind":"plan","digest":"review", "inverse_design":{
        "program":{"actions":[1]}, "design_basis":{"sampling_mode":"adaptive" if adaptive else "fixed"},
        "structured_review":{"findings":[{"code":"adaptive_feedback_unproven"}]}},
        "authored_graph":{"schema_version":"agent_route_preview.v1","execution_enabled":False}}
    pending = {"purpose":"route_design", "pending_id":"pending", "kind":"conversation", "request":{"draft":parent}}
    packet = {}
    async def complete(owner, message, **kwargs):
        packet.update(json.loads(message))
        response = {"intent": intent, "reason":"recorded model decision",
                    "pending_id": "pending" if intent != "question" else None}
        if contract is not None:
            response["edit_contract"] = None if contract == "null" else contract
        return SimpleNamespace(text=json.dumps(response))
    result = await classify_chat_request(SimpleNamespace(run_id="r"), SimpleNamespace(complete=complete),
        message="Review the next experiment.", pending_id="pending", context={
            "route_design":True, "request":{"pending_request":pending}})
    assert ("edit_contract" in packet["response_schema"]) == adaptive
    assert "program" not in packet["context"]["pending_request"]["request"]["draft"]
    if eligible:
        assert result["intent"] == intent and result.get("edit_contract") == (None if contract == "null" else contract)
    else:
        assert result["intent"] == "unclear" and "edit_contract" not in result
