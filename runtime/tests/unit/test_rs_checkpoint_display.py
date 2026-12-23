"""The UI receives a review flag only while the restored workcell is unbound."""
from app.control.setup import PlanningSetup
from app.planning_display import PlanningDisplay
from orchestrator.state import Mode, OrchestratorState, Stage


class Display(PlanningSetup, PlanningDisplay):
    def _ensure_orchestrator_supervisor_baseline(self):
        return self._state

    def _planning_setup_projection(self):
        return {}

    def _planning_pending_request(self):
        return None

    def _planning_module_approval(self):
        return None


def test_restore_flag_clears_after_review():
    owner = Display()
    owner._state = OrchestratorState(run_id="case",experiment_id="test",mode=Mode.LIVE,stage=Stage.SPECIMEN,is_paused=True)
    assert not owner._planning_state_payload().get("rs_preparation_review_required")
    owner._state.run_metadata["rs_preparation_restore"] = "checkpoint-digest"
    payload = owner._planning_state_payload()
    assert payload["rs_preparation_review_required"] is True and "checkpoint-digest" not in str(payload)
    owner._pending_rs_fabrication = object()
    assert not owner._planning_state_payload().get("rs_preparation_review_required")
