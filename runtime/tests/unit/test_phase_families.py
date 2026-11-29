import pytest

from agents.core.orchestrator.decision_completion import completion_schema
from agents.core.orchestrator.feedback_phase import family_schema
from agents.core.orchestrator.feedback_resolution import resolution_schema
from tests.unit.test_feedback_resolution import bound, experiment


def test_published_positive_and_wait_are_correlated_inside_each_owner_schema():
    fresh, previous, plan = experiment()
    packet = bound(fresh,previous,plan)
    packet.update(completion={"decision":"boundary"},retained_context={"operator_answers":[]})
    revise, _ = family_schema(packet,completion_schema(packet,resolution_schema(packet)))["anyOf"]
    owners = revise["properties"]["phase_decisions"]["properties"]
    for owner in owners.values():
        options = owner["anyOf"]
        assert options
        for option in options:
            fields = option["properties"]
            family = fields["priority"]["const"]
            assert fields["phase"]["const"].startswith(family+":")
            assert all(wait.startswith(family+":") for wait in fields["waiting"]["enum"])
