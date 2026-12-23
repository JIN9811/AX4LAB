"""Run the saved removal stage while Equipment finishes the read-only QM tail."""
import asyncio
from contextvars import copy_context
from copy import deepcopy, copy
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

from experiments.removal import authorized
from orchestrator.handoff_boundary import authorization_scope
from orchestrator.orchestrator_checkpoint import handoff_checkpoint
from orchestrator.state import Mode, Stage
from utils.utm_clear_cycle import current_clear, matches, request_removal


def _now():
    return datetime.now(timezone.utc).isoformat()


class ParallelRemoval:
    """One graph, one physical owner, two tasks joined before the next graph tick."""

    def __init__(self, loop, receipt, pre_gate):
        self.loop, self.receipt, self.pre_gate = loop, receipt, pre_gate
        self.state = loop._state
        self.task = None
        self.finished = asyncio.Event()
        # The sibling must not inherit the Equipment owner's active archive,
        # tool scope, inference lease or execution-graph node.
        self.context = copy_context()

    def eligible(self):
        state, m = self.state, self.state.run_metadata
        trial = state.current_experiment_spec.get("qm100t_trial") or {}
        marks = m.get("utm_verifications")
        ticket = self.receipt.ticket or {}
        return (state.stage == Stage.EQUIPMENT and state.mode == Mode.LIVE
                and not getattr(self.loop, "_pause_after_equipment", False)
                and trial.get("confirmed") is True and authorized(state)
                and not state.current_experiment_spec.get("qm100t_retry")
                and not matches(state, m.get("equipment_explicit_restart"))
                and not m.get("equipment_selection_retry")
                and not m.get("equipment_terminal_review_retry")
                and (m.get("equipment_tail_recovery") or {}).get("status") != "running"
                and ticket.get("operation") == "measure" and matches(state, ticket)
                and not self.receipt.closed and matches(state, marks)
                and (marks.get("verification_1") or {}).get("confirmed") is True
                and not current_clear(state) and not m.get("mtc_clear_execution")
                and not m.get("orchestrator_pending_handoff")
                and not (state.is_paused or state.stop_requested or state.emergency_stop_requested or state.safe_stop_requested)
                and self.loop._state is state
                and (not self.loop._is_current_state or self.loop._is_current_state(state)))

    def equipment_owner(self):
        # Keep the live controller as the movement owner. Equipment has its
        # own cursor and harness identity, sharing the real run inputs during
        # the physical step. There is no second controller or separate permit.
        parent = self.state
        branch = copy(self.loop)
        child = self.reader = branch._state = parent.model_copy()
        base = self.loop._ctx

        def current(state):
            for name in ("is_paused", "stop_requested", "safe_stop_requested", "emergency_stop_requested"):
                setattr(child, name, getattr(parent, name))
            return (state is child and self.loop._state is parent
                    and (not self.loop._is_current_state or self.loop._is_current_state(parent))
                    and (not base.owner_current_state or base.owner_current_state() is parent)
                    and all(getattr(parent,k) == getattr(child,k) for k in (
                        "run_id","experiment_id","loop_count","mode","active_session_id","active_goal",
                        "current_experiment_spec","current_experiment_objective"))
                    and (parent.stage == Stage.EQUIPMENT or
                         (self.task and parent.stage == Stage.MANIPULATION
                          and parent.run_metadata.get("qm_return_handoff") is self.mark
                          and current_clear(parent).get("session_id") == self.mark["session_id"])))

        branch._is_current_state = current
        branch._ctx = replace(base, owner_current_state=lambda: child if current(child) else None)
        # The parent retains the shared Guardian and tool-call journal.
        branch._record_guardian_gate_snapshot = self.loop._record_guardian_gate_snapshot
        branch._record_tool_call_snapshot = self.loop._record_tool_call_snapshot
        context = branch._context_for_stage(Stage.EQUIPMENT)
        context.tools.bind_running_step(self.receipt.ticket)
        self.reader_current = current
        return child,context

    def reader_valid(self, reader):
        if not hasattr(self, "reader"):
            return reader is self.state
        if not self.reader_current(reader) or reader.is_paused:
            return False
        if self.task:
            from agents.equipment.workflow import _scope
            # The read-only result is still tied to the live trial and to the
            # original incoming placement. Ignore only the sibling's cursor.
            live = self.state.model_copy(update={"stage": Stage.EQUIPMENT})
            return _scope(live) == _scope(reader)
        return True

    async def __call__(self, evidence):
        if self.task or not self.eligible():
            return
        state, m = self.state, self.state.run_metadata
        trial = state.current_experiment_spec["qm100t_trial"]
        if not (matches(state, evidence) and evidence["test_no"] == trial["test_no"]
                and evidence["physical_contact"] is True and evidence["workflow_id"]
                and evidence["position"] < evidence["approach"] - .1):
            raise ValueError("QM return does not match the running measurement")
        candidates = self.loop._graph_config.transition_candidates("equipment")
        edge = next((x for x in candidates if x.get("to_stage") == "manipulation"),None)
        data = {
            "phase": "qm_platen_return", "workflow_id": evidence["workflow_id"],
            "qm_platen_return": deepcopy(evidence), "platen_return_verified": True,
            "removal_ready": True, "result_review": "pending", "ready_for_analysis": False,
            "instruction": "The upper platen has returned. The saved removal task is ready. "
                           "Equipment is still collecting and reviewing this trial's results.",
        }
        if not edge or self.loop._graph_config.next_stage("equipment", guardian_decision="continue",
                state_metadata={**m, "utm_clear_next_stage":"manipulation", "agent_result":data}) != "manipulation":
            return
        # End only the workcell's motion step. The fixture stays reserved until
        # Vision confirms clearance. No CSV or agent completion is asserted here.
        self.receipt.end("completed", {"equipment_workflow_execution_id": evidence["workflow_id"],
                                      "qm_platen_return":deepcopy(evidence)})
        if (m.get("workcell") or {}).get("status") != "completed":
            raise RuntimeError("Could not close the physical QM measurement")
        request_removal(state, ready=True)
        m["utm_clear_next_stage"] = "manipulation"
        key = f"{state.run_id}:equipment:{uuid4()}"
        self.mark = m["qm_return_handoff"] = dict(evidence, checkpoint=key, at=_now(),
                session_id=current_clear(state)["session_id"], measurement=self.receipt.ticket["id"])
        # The two owner manifests now overlap. The saved removal result
        # carries the physical handoff so Replay can verify its chronology.
        current_clear(state)["qm_platen_return"] = dict(evidence, at=self.mark["at"])
        self.authority = authorization_scope(state)
        if hasattr(self, "reader"):
            # The remaining non-moving programs own their review evidence,
            # never the active removal state or its native attempt records.
            self.reader.run_metadata = deepcopy(m)
        handoff_checkpoint(m, key, action="prepare", payload={
            "stage":"equipment", "next_stage":"manipulation", "result_data":data,
            "selected_transition":edge, "transition_candidates":candidates,
            "guardian_context":self.pre_gate, "mandatory":False, "reuse_observation_task":False})
        m["orchestrator_pending_handoff"] = key
        self.task = self.context.run(asyncio.create_task, self.dispatch(key), name="qm-return-removal")
        await asyncio.sleep(0)

    async def dispatch(self, key):
        state = self.state
        await self.loop._resume_completed_handoff(key)
        if (state.stage != Stage.MANIPULATION or self.loop._state is not state
                or state.run_metadata.get("orchestrator_pending_handoff")
                or state.is_paused or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested):
            return
        if (authorization_scope(state) != self.authority or not authorized(state)
                or current_clear(state).get("session_id") != self.mark["session_id"]
                or (self.loop._is_current_state and not self.loop._is_current_state(state))):
            raise ValueError("Removal binding changed during QM handoff")
        self.mark["manipulation_at"] = _now()
        # Drive the ordinary graph stage including its owner, Guardian, step
        # ticket, native tool selection and archive. Never dispatch a second job.
        self.loop._qm_join = self
        try:
            await self.loop._execute_agent_stage(Stage.MANIPULATION)
        finally:
            self.loop._qm_join = None
            self.mark["manipulation_finished_at"] = _now()

    async def run(self, agent, ctx):
        if not self.eligible():
            return await agent.run(self.state, ctx)
        from orchestrator.module_context import ModuleRuntimeContext
        state = self.state
        if isinstance(ctx, ModuleRuntimeContext):
            state, ctx = self.equipment_owner()
        ctx.on_qm_platen_returned = self
        try:
            return await agent.run(state, ctx)
        except asyncio.CancelledError:
            if self.task:
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)
                self.mark["result_review"] = "cancelled"
            raise
        finally:
            self.finished.set()
            if self.task and not self.task.cancelled():
                self.mark["equipment_finished_at"] = _now()
                await self.task
                self.mark["joined_at"] = _now()
