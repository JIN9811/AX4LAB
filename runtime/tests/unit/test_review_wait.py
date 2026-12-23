"""Held handoffs stay readable without repeatedly admitting an owner."""
import json
from types import SimpleNamespace

import pytest

from agents.core.orchestrator.agent import OrchestratorAgent
from agents.design.agent import DesignAgent
from agents.registry import AgentRegistry
from logging_system.structured_logger import StructuredLogger
from orchestrator.langgraph_runtime import LangGraphRunLoop
from orchestrator.state import Mode, OrchestratorState, Stage


def held_runtime(tmp_path, *, failed=False):
    calls, events = [], []

    async def model(task, prompt, **kwargs):
        calls.append(json.loads(prompt))
        if failed:
            raise ValueError("Endpoint registry is not configured.")
        return SimpleNamespace(model="controlled", text=json.dumps({
            "tool": "defer", "arguments": {"condition": "operator reply"},
            "reason": "Review inputs", "evidence_refs": ["boundary:result"],
        }))

    registry = AgentRegistry()
    registry.register(DesignAgent())
    registry.register(OrchestratorAgent())
    state = OrchestratorState(run_id="held", experiment_id="e", stage=Stage.DESIGN, mode=Mode.TEST)
    loop = LangGraphRunLoop(state=state, agent_registry=registry, orchestrator_agent_name="orchestrator_agent",
                           ctx=SimpleNamespace(complete=model), on_event=events.append,
                           logger=StructuredLogger(tmp_path / 'events', tmp_path / 'summary'))
    return loop, state, calls, events


@pytest.mark.parametrize('failed', [False, True])
async def test_unchanged_held_entry_has_one_notice_no_extra_dispatch_or_start(tmp_path, failed):
    loop, state, calls, events = held_runtime(tmp_path, failed=failed)
    await loop.step()
    assert state.run_metadata['orchestrator_waiting_entry']
    assert len(calls) == 1
    previous = state.model_dump(mode='json')
    count = len(events)
    for _ in range(4):
        await loop.step()
    assert len(events) == count
    assert state.model_dump(mode='json') == previous
    assert len(calls) == 1
    assert not any(e['event_type'] == 'agent_started' and e['node_id'] == 'design' for e in events)
    notices = [e for e in events if e['event_type'] == 'orchestrator.handoff_waiting']
    assert len(notices) == 1
    assert notices[0]['payload']['kind'] == 'entry'
    assert notices[0]['payload']['decision'] == ('failed' if failed else 'deferred')
    assert 'scope' not in notices[0]['payload']
    state.run_metadata['operator_followup_queue'] = [{'message': 'retry', 'followup_id': 'reply'}]
    await loop.step()
    assert len(calls) == 2
    assert len([e for e in events if e['event_type'] == 'orchestrator.handoff_waiting']) == 2
    await loop.step()
    assert len(calls) == 2
    state.safe_stop_requested = True
    await loop.step()
    assert state.stage == Stage.COMPLETE and len(calls) == 2


async def test_availability_change_reopens_entry_review_once(tmp_path):
    loop, state, calls, events = held_runtime(tmp_path)
    await loop.step()
    state.run_metadata['availability_reports'] = {'test': {'revision': 2}}
    await loop.step()
    count = len(events)
    await loop.step()
    assert len(calls) == 2 and len(events) == count


async def test_held_entry_does_not_hide_changed_design_input(tmp_path):
    loop, state, calls, events = held_runtime(tmp_path)
    await loop.step()
    state.active_goal = "changed goal"
    await loop.step()
    assert len(calls) == 2
    assert state.loop_count == 0
