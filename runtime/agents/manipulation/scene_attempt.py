"""One operator-reviewed continuation, available only inside its graph task."""
from contextvars import ContextVar
from contextlib import contextmanager
from .startup_retry import _scope

_current = ContextVar('scene_attempt', default=None)


@contextmanager
def admitted(state, review):
    token = _current.set((state, review))
    try:
        yield
    finally:
        _current.reset(token)


def active(state):
    item = _current.get()
    if item is None:
        return None
    owner, review = item
    if review.get('observation_return_proof'):
        if review.get('status') == 'verified':
            return None
        if (owner is not state or state.run_metadata.get('scene_retry') is not review
                or review['scope'] != _scope(state) or review['operator_confirmed'] is not True
                or state.current_experiment_spec.get('equipment_agentic_confirm_execute') is not True
                or state.run_metadata.get('printer_wait_recovery',{}).get('pause_before_equipment')
                or review.get('status') not in ('confirmed','reserved','claimed','submitted')):
            raise ValueError('Transfer continuation scope changed')
        return review
    if review.get("platen_return_review"):
        from experiments.removal import authorized
        from utils.utm_clear_cycle import current_clear
        if (owner is not state or state.run_metadata.get("platen_retry") is not review
                or not authorized(state) or review["scope"] != _scope(state)
                or review["operator_confirmed"] is not True or review["source"] != review["prior_execution"]["robot_run_id"]
                or review["retry_session"] != current_clear(state).get("session_id")):
            raise ValueError("UTM observation continuation scope changed")
        return review
    if (owner is not state or state.run_metadata.get('scene_retry') is not review
            or review['scope'] != _scope(state) or review['operator_confirmed'] is not True
            or state.current_experiment_spec.get('equipment_agentic_confirm_execute') is not False
            or state.run_metadata['printer_wait_recovery'].get('pause_before_equipment') is not True):
        raise ValueError('Transfer continuation scope changed')
    return review
