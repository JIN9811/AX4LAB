import pytest

from agents.core.orchestrator.decision_completion import DecisionHold, completion_reply
from agents.core.orchestrator.feedback_resolution import clarification_schema
from tests.unit.test_feedback_resolution import bound, experiment


def test_discriminator_first_and_grounded_hold_never_create_another_question():
    fresh, prior, model = experiment()
    packet = bound(fresh,prior,model)
    packet.update(retained_context={"operator_answers":[{"text":"Read the same detector"}]},
                  completion={"decision":"boundary"})
    revise, hold = clarification_schema(packet)["anyOf"]
    assert [tuple(b["properties"])[:1] for b in (revise,hold)] == [("kind",),("kind",)]
    assert [b["properties"]["kind"]["const"] for b in (revise,hold)] == ["revise","hold"]
    assert revise["required"] == ["kind","boundary","phase_decisions","evidence","reason"]
    phase = next(iter(revise["properties"]["phase_decisions"]["properties"].values()))
    assert phase["required"] == ["priority","protect","phase","waiting","on_missing","evidence","reason"]
    raw = {"kind":"hold","decision":"boundary","problem":"conflicting_evidence",
           "source_refs":["prior:0","current:0"],"reason":"The present message and earlier instruction select incompatible review boundaries."}
    with pytest.raises(DecisionHold) as held:
        completion_reply(packet,raw)
    assert held.value.detail["source_refs"] == raw["source_refs"]
    for invalid in ({**raw,"source_refs":["prior:0"]},{**raw,"reason":"Should I do that again?"},{"kind":"clarify","question":"Confirm again?"}):
        with pytest.raises(ValueError) as exc:
            completion_reply(packet,invalid)
        assert not isinstance(exc.value,DecisionHold)
