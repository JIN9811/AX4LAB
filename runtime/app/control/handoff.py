"""Track ownership and completion of the background planning handoff."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from orchestrator.state import Mode, Stage
from app.planning_display import PLANNING_RESUME_CONTEXT_KEY
from app.control.contracts import _execution_entry, _reserve_run_start


class PlanningHandoff:
    def _set_planning_handoff_task(self, task: asyncio.Task[dict[str, Any]]) -> None:
        """Track a Live GUI background handoff task and clear the handle on completion."""
        self._planning_handoff_task = task
        initial = self._state

        def _clear(done: asyncio.Task[dict[str, Any]]) -> None:
            owned = self._planning_handoff_task is done
            if owned:
                self._planning_handoff_task = None
            failed = False
            try:
                result = done.result()
                failed = isinstance(result, dict) and (
                    result.get("decision") == "error" or result.get("status") == "failed")
            except asyncio.CancelledError:
                pass
            except Exception:
                failed = True

            if owned and (not done.cancelled() or self._state is initial):
                from app.saved_runs import capture
                if done.cancelled():
                    from orchestrator.step_receipt import retain_progress
                    retain_progress(initial, self._deps.run_root / initial.run_id, "cancelled")
                    if (initial.stop_requested or initial.safe_stop_requested or initial.emergency_stop_requested
                            or initial.run_metadata.get("active_safety_sources")):
                        return
                capture(self)
                if not done.cancelled():
                    from app.workcell_release import finish
                    finish(self, failed=failed)

        task.add_done_callback(_clear)

    def _store_planning_resume_context(
        self,
        *,
        goal: str | None,
        current_spec: dict[str, Any] | None,
        design_constraints: dict[str, Any] | None,
        cycle_index: int,
        total_cycles: int,
        phase: str,
    ) -> None:
        """Persist the current Live GUI test-loop boundary for E-STOP resume."""
        context = {
            "kind": "planning_cycle_series",
            "goal": goal or self._state.active_goal,
            "mode": self._state.mode.value,
            "current_spec": dict(current_spec or self._state.current_experiment_spec or {}),
            "design_constraints": dict(design_constraints or {}),
            "cycle_index": int(cycle_index),
            "total_cycles": int(total_cycles),
            "phase": phase,
            "interrupted_stage": self._state.stage.value,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._state.run_metadata[PLANNING_RESUME_CONTEXT_KEY] = context

    def _capture_planning_resume_context(self, *, reason: str) -> dict[str, Any]:
        """Capture an E-STOP resume point before the active background task is cancelled."""
        existing = self._state.run_metadata.get(PLANNING_RESUME_CONTEXT_KEY)
        context = dict(existing) if isinstance(existing, dict) else {}
        if not context and not self._planning_handoff_active():
            return {}
        current_spec = self._state.current_experiment_spec if isinstance(self._state.current_experiment_spec, dict) else {}
        design_constraints = context.get("design_constraints") if isinstance(context.get("design_constraints"), dict) else {}
        if not design_constraints:
            spec_constraints = current_spec.get("constraints") if isinstance(current_spec.get("constraints"), dict) else {}
            design_constraints = {**spec_constraints, **current_spec}
        bound_cycles = self._bound_series_limit({**design_constraints, **current_spec})
        context.update(
            {
                "kind": context.get("kind") or "planning_cycle_series",
                "goal": context.get("goal") or self._state.active_goal,
                "mode": context.get("mode") or self._state.mode.value,
                "current_spec": context.get("current_spec") if isinstance(context.get("current_spec"), dict) else dict(current_spec),
                "design_constraints": dict(design_constraints),
                "cycle_index": int(context.get("cycle_index") or max(1, int(self._state.loop_count or 0) + 1)),
                "total_cycles": int(bound_cycles or context.get("total_cycles") or self._planning_cycle_limit(current_spec or design_constraints)),
                "interrupted_stage": self._state.stage.value,
                "stopped_reason": reason,
                "stopped_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self._state.run_metadata[PLANNING_RESUME_CONTEXT_KEY] = context
        return context

    async def _resume_planning_handoff_from_context(self, context: dict[str, Any]) -> dict[str, Any]:
        """Resume a Live GUI test-loop from the last stored planning boundary."""
        goal = str(context.get("goal") or self._state.active_goal or "")
        mode = str(context.get("mode") or self._state.mode.value or "").strip()
        if mode:
            try:
                self._state.mode = Mode(mode)
            except ValueError:
                pass
        interrupted_stage = str(context.get("interrupted_stage") or "").strip()
        try:
            resume_stage = Stage(interrupted_stage)
        except ValueError:
            resume_stage = Stage.DESIGN
        if resume_stage in {Stage.IDLE, Stage.COMPLETE, Stage.ERROR}:
            resume_stage = Stage.DESIGN
        current_spec = context.get("current_spec") if isinstance(context.get("current_spec"), dict) else {}
        design_constraints = context.get("design_constraints") if isinstance(context.get("design_constraints"), dict) else {}
        if not design_constraints:
            spec_constraints = current_spec.get("constraints") if isinstance(current_spec.get("constraints"), dict) else {}
            design_constraints = {**spec_constraints, **current_spec}
        cycle_index = context.get("cycle_index", 1)
        bound = self._bound_series_limit({**design_constraints, **current_spec})
        total_cycles = bound or context.get("total_cycles") or self._planning_cycle_limit(current_spec or design_constraints)
        if (type(total_cycles) is not int or type(cycle_index) is not int
                or not 1 <= cycle_index <= total_cycles):
            self._state.is_paused = True
            return dict(ok=False, status="blocked", message="Resume cycle is outside the admitted experiment plan.")
        self._state.stage = resume_stage
        if self._state.run_metadata.get("specimen_pipeline"):
            if self._state.mode == Mode.TEST and self._state.run_metadata["specimen_pipeline"].get("virtual"):
                from app import virtual_checkpoint, virtual_series
                checkpoint = virtual_checkpoint.load(self._state, total_cycles)
                return await virtual_series.run(self, current_spec, design_constraints, total_cycles,
                                                checkpoint=checkpoint)
            from app.workcell_review import run_inputs
            from app.specimen_pipeline import run
            plan = run_inputs(self).get("schedule")
            if not plan:
                raise ValueError("Reconcile the queue and review the workcell before resuming")
            return await run(self, plan, current_spec, design_constraints)
        if self._is_planning_test_cycle({**design_constraints, **current_spec}):
            if current_spec:
                current_spec = {**current_spec, "test_mode_autofill": True, "test_total_cycles": total_cycles}
            design_constraints = {**design_constraints, "test_total_cycles": total_cycles}
            if not bound:
                self._bind_planning_cycle_contract({**design_constraints, "test_mode_autofill": True})
        self._store_planning_resume_context(
            goal=goal,
            current_spec=current_spec,
            design_constraints=design_constraints,
            cycle_index=cycle_index,
            total_cycles=total_cycles,
            phase="resumed",
        )
        await self._append_planning_message(
            {
                "role": "system",
                "content": (
                    "SYSTEM_EVENT: WORKFLOW_RESUME\n"
                    f"cycle={cycle_index}\n"
                    f"total_cycles={total_cycles}\n"
                    f"stage={resume_stage.value}"
                ),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "ok": True,
                "cycle_index": cycle_index,
                "total_cycles": total_cycles,
            },
            event_type="planning_handoff",
            level="WARNING",
            message="Planning LangGraph handoff resumed after E-STOP.",
        )
        if current_spec:
            # Re-enter the interrupted result owner directly. The default tail
            # starts at the first stage after Specimen and can include motion.
            postprocess = resume_stage in {Stage.ANALYSIS, Stage.KNOWLEDGE, Stage.BO, Stage.GUARDIAN}
            return await self._run_planning_cycle_series(
                first_spec=current_spec,
                design_constraints=design_constraints,
                start_cycle=cycle_index,
                **({"resume_tail_stage": resume_stage} if postprocess else {}),
            )
        return await self._handoff_planning_to_design(goal=goal, constraints=design_constraints, new_series=False)

    @_reserve_run_start
    @_execution_entry
    async def _start_planning_handoff_background(self, *, goal: str | None, constraints: dict[str, Any], new_series: bool = True) -> dict[str, Any]:
        """Return the Live GUI request before the full test/live planning loop blocks fetch."""
        revision = self._test_input_revision
        if self._runtime_followup_is_active({}):
            await self._append_planning_message(
                {
                    "role": "system",
                    "content": "이미 실행 중인 Live GUI workflow가 있습니다. 현재 작업이 끝난 뒤 다음 요청을 보내세요.",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "ok": False,
                },
                event_type="planning_handoff",
                level="WARNING",
                message="Planning handoff already active.",
            )
            return {"ok": False, "message": "Planning handoff already active.", "session": self.planning_snapshot()}

        printer_path = str(constraints.get("printer_test_path") or constraints.get("test_printer_path") or "").strip()
        if printer_path == "physical_print":
            background_content = "테스트 모드 실제 출력 workflow를 시작했습니다. 슬라이싱, G-code 업로드, 출력 시작은 시간이 걸릴 수 있어 백그라운드에서 계속 진행하고 이 창에 단계별 결과를 갱신합니다."
            schedule_message = "Physical-print planning handoff scheduled in background."
        elif printer_path == "installed_printer":
            background_content = "테스트 모드 설치 프린터 workflow를 시작했습니다. 실제 slicing 결과에서 출력 구간을 제거한 ejection-only project file 하나만 전송해 실행합니다."
            schedule_message = "Installed-printer test planning handoff scheduled in background."
        elif printer_path == "virtual_bridge":
            background_content = "테스트 모드 가상 브릿지 workflow를 시작했습니다. Specimen Making의 virtual 3DP bridge boundary를 통과한 뒤 Vision, Manipulation, Equipment, Analysis, Knowledge, BO, Guardian까지 백그라운드 closed-loop로 진행하고 단계별 결과를 이 창에 갱신합니다."
            schedule_message = "Virtual-bridge test planning handoff scheduled in background."
        else:
            background_content = "Live GUI workflow를 시작했습니다. 전체 agent closed-loop는 백그라운드에서 진행하고 이 창에 단계별 결과를 갱신합니다."
            schedule_message = "Planning handoff scheduled in background."

        await self._append_planning_message(
            {
                "role": "system",
                "content": background_content,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "ok": True,
            },
            event_type="planning_handoff",
            message=schedule_message,
        )

        async def _runner() -> dict[str, Any]:
            try:
                return await self._handoff_planning_to_design(goal=goal, constraints=constraints,
                    **({"new_series": False} if not new_series else {}))
            except Exception as exc:
                await self._append_planning_message(
                    {
                        "role": "system",
                        "content": f"백그라운드 workflow 실행 실패: {exc.__class__.__name__}: {exc}",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "ok": False,
                    },
                    event_type="planning_handoff",
                    level="ERROR",
                    message="Background planning handoff failed.",
                )
                return {"ok": False, "message": "Background planning handoff failed.", "session": self.planning_snapshot()}

        if revision != self._test_input_revision:
            return {"ok": False, "status": "blocked", "message": "Control changed during admission."}
        task = asyncio.create_task(_runner())
        self._set_planning_handoff_task(task)
        if self._test_scenario.is_submitting():
            self._test_scenario.track_admission(task)
        return {"ok": True, "message": "Planning handoff started in background.", "session": self.planning_snapshot()}
