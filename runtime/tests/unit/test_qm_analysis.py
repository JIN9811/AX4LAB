"""A completed disposal can advance only its own, as yet unprocessed measurement."""
import pytest
from app import saved_runs
from app.control.loop_tail import PlanningLoopTail
from orchestrator.state import OrchestratorState, Mode, Stage


def test_analysis_checkpoint_supersedes_disposal_once(tmp_path):
    folder = tmp_path / 'run/recovery'
    folder.mkdir(parents=True)
    for name in ('qm_disposal.json', 'qm_disposal.claim', 'qm_analysis.json'):
        p = folder / name
        p.touch(mode=0o600)
    assert saved_runs.selection(tmp_path, 'run') == p
    (folder / 'qm_analysis.claim').touch(mode=0o600)
    with pytest.raises(ValueError):
        saved_runs.selection(tmp_path, 'run')


class Tail(PlanningLoopTail):
    def __init__(self):
        self._state = OrchestratorState(run_id="run", experiment_id="exp", mode=Mode.LIVE, stage=Stage.ANALYSIS)
        self.stages = []

    def _planning_tail_stages(self, stage):
        return {Stage.ANALYSIS, Stage.KNOWLEDGE}

    def _planning_stage_label(self, stage):
        return stage.value

    def _is_planning_test_spec(self, spec):
        return False

    def _new_execution_run_loop(self, **kw):
        return self

    async def step(self):
        self.stages.append(self._state.stage)
        self._state.stage = Stage.KNOWLEDGE


async def test_one_step_never_dispatches_a_following_agent():
    c = Tail()
    await c._run_planning_loop_tail({}, resume_stage=Stage.ANALYSIS, pause_after_analysis=True)
    assert c.stages == [Stage.ANALYSIS]
    assert c._state.is_paused and c._state.stage == Stage.KNOWLEDGE


@pytest.mark.parametrize('stage', [Stage.MANIPULATION, Stage.VISION, Stage.EQUIPMENT, Stage.DESIGN])
async def test_no_device_step_on_wrong_entry(stage):
    c = Tail()
    with pytest.raises(ValueError):
        await c._run_planning_loop_tail({}, resume_stage=stage, pause_after_analysis=True)
    assert not c.stages


def test_issued_analysis_checkpoint_cannot_fall_back_to_unissued_disposal(tmp_path):
    folder = tmp_path / 'run/recovery'
    folder.mkdir(parents=True)
    for name in ('qm_disposal.json', 'qm_analysis.claim'):
        (folder / name).touch(mode=0o600)
    with pytest.raises(ValueError):
        saved_runs.selection(tmp_path, 'run')
