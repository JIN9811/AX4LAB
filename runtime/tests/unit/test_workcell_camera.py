"""Workcell camera consent is per plan, in memory and resolves only a matching camera request."""

from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from app import workcell_camera as cam
from app import workcell_review as wc
from app.controller import MainController
from orchestrator.approval_binding import pending_module_gate
from orchestrator.state import Mode, OrchestratorState, Stage
from utils.vision_cycle_runtime import APPROVAL_REASON, REQUEST


def make():
    state = OrchestratorState(
        mode=Mode.LIVE, stage=Stage.DESIGN, run_id="pilot", experiment_id="exp"
    )
    c = object.__new__(MainController)
    c._state = state
    c._active_safety_sources = lambda: {}
    c.emit_runtime_event = AsyncMock()
    boundary = state.run_metadata["orchestrator_planning_boundary"] = {
        "key": "bound",
        "workcell_review_required": True,
    }
    state.run_metadata["planning_cycle_contract"] = {
        "schema": "planning_cycle_contract.v1",
        "total_cycles": 1,
    }
    target = dict(operation="utm_vision.restart.v1", target_digest="5" * 64)
    inputs = dict(schedule=dict(limit=1), vision_review=target)
    c._workcell_review = ("rev", float("inf"), deepcopy(inputs))
    wc.bind_run(c, boundary, inputs)
    request = state.run_metadata[REQUEST] = dict(target, run_id="pilot", loop=0, cycle=1)
    binding = dict(vision_preparation=request, stage="design", run_id="pilot", loop=0)
    loop = NS(
        _state=state,
        approval_binding=lambda stage: binding,
        vision_preparation_is_current=lambda _: True,
    )
    c._new_execution_run_loop = lambda **kw: loop
    key = "design:loop-0:design"
    gate = pending_module_gate(
        binding,
        stage="design",
        gate_key=key,
        agent="design_agent",
        safety={"requires_human_approval": False},
        reason=APPROVAL_REASON,
    )
    state.run_metadata["runtime_approvals"] = {key: gate}
    state.run_metadata["approval_blocked_stage"] = dict(
        approval_id=gate["approval_id"], gate_key=key, stage="design"
    )
    state.is_paused = True
    return c, loop, gate


async def test_review_resolves_original_pending_gate_once(monkeypatch):
    monkeypatch.setattr("app.resume_routing._guardian_resume_hold", lambda c: False)
    c, loop, gate = make()
    assert await cam.apply(c, loop)
    assert gate["status"] == "approved" and not c._state.is_paused
    assert c.emit_runtime_event.await_args.kwargs["event_type"] == "approval.resolved"
    assert not await cam.apply(c, loop)
    assert not any(key.startswith("vision_review") for key in c._state.run_metadata)
    assert "vision_review" not in wc.run_inputs(c)


@pytest.mark.parametrize(
    "case",
    [
        "run",
        "scope",
        "camera",
        "task",
        "safety",
        "generated",
        "stop",
        "other_gate",
        "reason",
        "already_rejected",
        "restored",
        "changed",
        "cycle",
        "active",
    ],
)
async def test_preapproval_cannot_answer_other_operations(case):
    c, loop, gate = make()
    s = c._state
    req = s.run_metadata[REQUEST]
    if case == "run":
        s.run_id = "new"
    if case == "scope":
        s.run_metadata["orchestrator_planning_boundary"]["key"] = "new"
    if case == "camera":
        req["target_digest"] = "a" * 64
    if case == "task":
        req["operation"] = "test"
    if case == "safety":
        gate["safety"]["requires_human_approval"] = True
    if case == "generated":
        gate["binding"]["generated_adapter"] = {}
    if case == "stop":
        s.stop_requested = True
    if case == "other_gate":
        s.run_metadata["runtime_approvals"]["second"] = {**gate, "approval_id": "new"}
    if case == "reason":
        gate["reason"] = "different"
    if case == "already_rejected":
        gate["status"] = "rejected"
    if case == "restored":
        c._workcell_camera = None
    if case == "changed":
        loop.vision_preparation_is_current = lambda _: False
    if case == "cycle":
        req["cycle"] = 2
    if case == "active":
        c._active_safety_sources = lambda: {"estop": True}
    c.apply_runtime_approval_resolution = Mock(side_effect=AssertionError("foreign grant"))
    assert not await cam.apply(c, loop)
    c.emit_runtime_event.assert_not_called()
    assert s.is_paused and gate["status"] != "approved"


def test_review_not_recoverable_from_a_saved_draft():
    c, loop, gate = make()
    c._workcell_review = (None, 0, {})
    with pytest.raises(ValueError):
        wc.bind_run(
            c,
            dict(key="other"),
            dict(schedule=dict(limit=1), vision_review=gate["binding"]["vision_preparation"]),
        )
