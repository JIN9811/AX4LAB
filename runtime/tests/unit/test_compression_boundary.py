"""A scoped compression continuation has exactly one graph step, even on a hold."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.control.loop_tail import PlanningLoopTail
from orchestrator.state import Mode, Stage
from utils.utm_clear_cycle import scope


@pytest.mark.asyncio
@pytest.mark.parametrize('next_stage', [Stage.EQUIPMENT, Stage.GUARDIAN, Stage.MANIPULATION, Stage.ERROR, None])
async def test_no_second_dispatch_or_removal(next_stage):
    state = SimpleNamespace(mode=Mode.LIVE,stage=Stage.EQUIPMENT,run_id='R',loop_count=0,
        current_experiment_spec={'specimen_id':'one'},run_metadata={},stop_requested=False,
        safe_stop_requested=False,emergency_stop_requested=False,is_paused=False)
    calls = []

    async def step():
        calls.append(state.stage)
        if next_stage is None:
            raise ConnectionError('worker response lost')
        state.stage = next_stage
        if next_stage==Stage.MANIPULATION:
            state.run_metadata.update(equipment_result=dict(**scope(state),ok=True,status='verified_complete'),
                                      utm_clear_execution=dict(**scope(state),state='requested'))

    c = SimpleNamespace(_state=state,_is_planning_test_spec=lambda _:False,
        _planning_stage_label=lambda s:s.value,_planning_tail_stages=lambda _:set(Stage),
        _new_execution_run_loop=lambda **kw:SimpleNamespace(step=step),_append_planning_message=AsyncMock())
    async def run(stage):
        return await PlanningLoopTail._run_planning_loop_tail(c,state.current_experiment_spec,
                                                              resume_stage=stage,pause_after_equipment=True)
    with pytest.raises(ValueError):
        await run(Stage.MANIPULATION)
    if next_stage is None:
        with pytest.raises(ConnectionError):
            await run(Stage.EQUIPMENT)
    else:
        result = await run(Stage.EQUIPMENT)
        assert result['ok'] == (next_stage==Stage.MANIPULATION)
        assert state.is_paused and state.stage==next_stage
    assert calls==[Stage.EQUIPMENT]
