import pytest

from tests.unit.test_agent_route_preview import compile_proposal, proposal, step


def test_discontinuity_names_the_authors_own_stages_and_zero_based_indices(proposal):
    proposal["steps"].pop(4)
    with pytest.raises(ValueError) as error:
        compile_proposal(proposal)
    message = str(error.value)
    assert "steps[3]=revise" in message and "steps[4]=review" in message
    assert "Authored successors of revise: collect." in message
    assert "Authored predecessors of review: collect." in message


@pytest.mark.parametrize(("stages", "fault"), [
    (["collect", "review", "done"], "steps[0]=collect"),
    (["start", "collect", "review"], "last step=review"),
    (["start", "collect", "done"], "guard stage review"),
    (["start", "review", "done"], "capability stage"),
])
def test_feedback_distinguishes_the_review_contract_that_failed(proposal, stages, fault):
    proposal["steps"] = [step(stage) for stage in stages]
    with pytest.raises(ValueError) as error:
        compile_proposal(proposal)
    assert fault in str(error.value)
