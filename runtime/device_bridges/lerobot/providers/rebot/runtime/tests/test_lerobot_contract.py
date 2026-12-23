import pytest
from rebot_vr_mock.lerobot_contract import ReferenceExchange, ACTION_NAMES


def reference():
    return {name:(.02 if 'gripper' in name else .1) for name in ACTION_NAMES}


def test_fresh_action_keeps_original_source_stamp_and_cannot_replay():
    exchange=ReferenceExchange();q=reference()
    exchange.update(q,10.,123.25)
    issued=exchange.issue(10.01)
    accepted=exchange.accept(issued['ticket'],q,10.02)
    assert accepted['stamp']==123.25 and accepted['action']==q
    with pytest.raises(ValueError,match='ticket'):exchange.accept(issued['ticket'],q,10.03)


def test_new_samples_do_not_refresh_an_old_issued_action():
    exchange=ReferenceExchange();q=reference()
    exchange.update(q,10.,123.25);issued=exchange.issue(10.01)
    exchange.update(q,10.12,123.37)
    with pytest.raises(ValueError,match='stale'):exchange.accept(issued['ticket'],q,10.12)


@pytest.mark.parametrize('mutation',[lambda q:q.pop(next(iter(q))),
    lambda q:q.update({next(iter(q)):float('nan')}),
    lambda q:q.update({next(iter(q)):2.})])
def test_changed_actions_are_not_silently_replaced_or_forwarded(mutation):
    exchange=ReferenceExchange();q=reference();exchange.update(q,10.,123.)
    issued=exchange.issue(10.01);mutation(q)
    with pytest.raises(ValueError):exchange.accept(issued['ticket'],q,10.02)


def test_missing_stale_or_future_reference_refused():
    exchange=ReferenceExchange()
    with pytest.raises(ValueError):exchange.issue(10.)
    exchange.update(reference(),10.,100.)
    with pytest.raises(ValueError):exchange.issue(10.101)
    with pytest.raises(ValueError):exchange.issue(9.)


def test_new_connection_cannot_issue_a_previous_sessions_reference():
    exchange=ReferenceExchange();q=reference()
    exchange.update(q,10.,123.25);ticket=exchange.issue(10.01)['ticket']
    exchange.clear()
    with pytest.raises(ValueError,match='ticket'):exchange.accept(ticket,q,10.02)
    with pytest.raises(ValueError,match='reference'):exchange.issue(10.02)
