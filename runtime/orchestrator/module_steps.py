"""Run internal steps and publish their completion or failure."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from orchestrator.state import Stage
from policies.guardian_gate import gate_blocks_execution, guardian_gate
from orchestrator.module_tools import _stop_requested
from policies.validation_policy import validate_bound_output


def require_step_success(result: Any) -> None:
    """A well-shaped result is not permission to advance or repeat an effect."""
    from agents.harness.tasks import OwnerEffectNotReplayable

    data = result.data if isinstance(result.data, dict) else {}
    status = str(data.get("status", "")).strip().lower()
    if (result.success is not True or data.get("ok") is False or data.get("success") is False
            or status in {"failed", "error", "blocked", "cancelled", "canceled", "pending",
                          "paused", "waiting", "held", "deferred", "review_required"}):
        raise OwnerEffectNotReplayable(f"Module step did not complete ({status or 'failed'}): {result.summary}")


class ModuleSteps:
    def _module_internal_steps(self, module_runtime: dict[str, Any]) -> list[dict[str, Any]]:
        """Return sanitized internal graph steps from module runtime metadata."""
        if module_runtime.get("execution_graph_migrated") is True or isinstance(module_runtime.get("execution_graph"), dict):
            return []
        steps = module_runtime.get("internal_graph")
        if not isinstance(steps, list):
            return []
        return [dict(step) for step in steps if isinstance(step, dict) and step.get("enabled", True)]

    async def _emit_module_graph_started(self, stage: Stage, agent_name: str, module_runtime: dict[str, Any]) -> None:
        """Emit module internal graph planning events before the monolithic handler runs."""
        steps = self._module_internal_steps(module_runtime)
        if not steps:
            return
        await self._emit(
            event_type="module_graph_started",
            message=f"{agent_name}: module internal graph planned",
            payload={
                "agent": agent_name,
                "node_id": stage.value,
                "module_id": module_runtime.get("module_id", ""),
                "status": "running",
                "module_runtime": module_runtime,
                "step_count": len(steps),
            },
        )
        for step in steps:
            await self._emit(
                event_type="module_step_planned",
                message=f"{agent_name}: planned module step {step.get('id')}",
                payload={
                    "agent": agent_name,
                    "node_id": stage.value,
                    "module_id": module_runtime.get("module_id", ""),
                    "status": "planned",
                    "module_step": step,
                    "module_runtime": module_runtime,
                },
            )

    async def _execute_module_internal_steps(
        self,
        *,
        stage: Stage,
        agent_name: str,
        module_runtime: dict[str, Any],
    ) -> None:
        """Execute configured module internal steps as runtime checkpoints or handler calls."""
        steps = self._module_internal_steps(module_runtime)
        if not steps:
            return
        traces = self._state.run_metadata.setdefault("module_step_trace", {})
        if not isinstance(traces, dict):
            traces = {}
            self._state.run_metadata["module_step_trace"] = traces
        stage_trace = traces.setdefault(stage.value, [])
        if not isinstance(stage_trace, list):
            stage_trace = []
            traces[stage.value] = stage_trace
        results = self._state.run_metadata.setdefault("module_step_results", {})
        if not isinstance(results, dict):
            results = {}
            self._state.run_metadata["module_step_results"] = results
        stage_results = results.setdefault(stage.value, {})
        if not isinstance(stage_results, dict):
            stage_results = {}
            results[stage.value] = stage_results

        for step in steps:
            step_id = str(step.get("id") or f"step_{step.get('index', len(stage_trace) + 1)}")
            handler = str(step.get("handler") or "").strip()
            handler_configured = bool(step.get("handler_configured"))
            step_agent_name = handler.removeprefix("agent.") if handler_configured and handler.startswith("agent.") else ""
            started = {
                "step_id": step_id,
                "handler": handler,
                "status": "running",
                "started_at": datetime.now(timezone.utc).isoformat(),
            }
            stage_trace.append(started)
            self._state.run_metadata["active_module_step"] = {
                "stage": stage.value,
                "module_id": module_runtime.get("module_id", ""),
                "step": step,
            }
            await self._emit(
                event_type="module_step_started",
                message=f"{agent_name}: module step {step_id} started",
                payload={
                    "agent": step_agent_name or agent_name,
                    "node_id": stage.value,
                    "module_id": module_runtime.get("module_id", ""),
                    "status": "running",
                    "module_step": step,
                    "module_runtime": module_runtime,
                    "handler": handler,
                    "executable": bool(step_agent_name),
                    "handler_configured": handler_configured,
                },
            )
            try:
                result_data: dict[str, Any] = {}
                summary = "checkpoint"
                if step_agent_name:
                    if step_agent_name not in self._agent_registry.names():
                        raise RuntimeError(f"Configured module step handler resolved to missing agent={step_agent_name}")
                    if self._state.is_paused or _stop_requested(self._state):
                        return
                    step_ctx = self._context_for_stage(stage, active_internal_step=step, invoked_agent=step_agent_name)
                    result = await self._agent_registry.get(step_agent_name).run(self._state, step_ctx)
                    if self._state.is_paused or _stop_requested(self._state):
                        started["status"] = "waiting"
                        return
                    require_step_success(result)
                    ok, reason = validate_bound_output(self._agent_registry, step_agent_name, result.data)
                    if not ok:
                        raise ValueError(reason)
                    result_data = result.data
                    summary = result.summary
                    stage_results[step_id] = result_data
                    gate = guardian_gate(state=self._state, stage=stage.value, phase="action",
                                         agent=step_agent_name, tool=handler, action=step_id, payload=result_data)
                    await self._record_guardian_gate_result(gate)
                    if gate_blocks_execution(gate):
                        raise RuntimeError(gate["reason_code"])
                    if self._state.is_paused:
                        started["status"] = "waiting"
                        return
                started["status"] = "done"
                started["completed_at"] = datetime.now(timezone.utc).isoformat()
                await self._emit(
                    event_type="module_step_completed",
                    message=f"{agent_name}: module step {step_id} completed",
                    payload={
                        "agent": step_agent_name or agent_name,
                        "node_id": stage.value,
                        "module_id": module_runtime.get("module_id", ""),
                        "status": "done",
                        "module_step": step,
                        "module_runtime": module_runtime,
                        "handler": handler,
                        "executable": bool(step_agent_name),
                        "handler_configured": handler_configured,
                        "summary": summary,
                        "result_keys": self._public_result_keys(result_data),
                    },
                )
            except Exception as exc:
                started["status"] = "error"
                started["completed_at"] = datetime.now(timezone.utc).isoformat()
                started["error"] = str(exc)
                await self._emit(
                    event_type="module_step_failed",
                    message=f"{agent_name}: module step {step_id} failed",
                    payload={
                        "agent": step_agent_name or agent_name,
                        "node_id": stage.value,
                        "module_id": module_runtime.get("module_id", ""),
                        "status": "error",
                        "module_step": step,
                        "module_runtime": module_runtime,
                        "handler": handler,
                        "executable": bool(step_agent_name),
                        "handler_configured": handler_configured,
                        "error": str(exc),
                    },
                    level="ERROR",
                )
                raise
            finally:
                self._state.run_metadata.pop("active_module_step", None)

    @staticmethod
    def _public_result_keys(result_data: dict[str, Any]) -> list[str]:
        """Return user-facing result keys without Guardian sidecar metadata."""
        hidden = {"guardian_gate", "guardian_contract", "guardian_decision", "corrective_actions", "incident_records"}
        return sorted(key for key in result_data.keys() if key not in hidden)

    async def _emit_module_graph_completed(
        self,
        stage: Stage,
        agent_name: str,
        module_runtime: dict[str, Any],
        result_data: dict[str, Any],
    ) -> None:
        """Emit a module-level completion event after the stage handler succeeds."""
        steps = self._module_internal_steps(module_runtime)
        if not steps:
            return
        await self._emit(
            event_type="module_graph_completed",
            message=f"{agent_name}: module internal graph completed",
            payload={
                "agent": agent_name,
                "node_id": stage.value,
                "module_id": module_runtime.get("module_id", ""),
                "status": "done",
                "module_runtime": module_runtime,
                "step_count": len(steps),
                "result_keys": self._public_result_keys(result_data),
            },
        )

    async def _emit_module_graph_failed(
        self,
        stage: Stage,
        agent_name: str,
        module_runtime: dict[str, Any],
        error: Exception,
    ) -> None:
        """Emit a module-level failure event when the stage handler fails."""
        steps = self._module_internal_steps(module_runtime)
        if not steps:
            return
        await self._emit(
            event_type="module_graph_failed",
            message=f"{agent_name}: module internal graph failed",
            payload={
                "agent": agent_name,
                "node_id": stage.value,
                "module_id": module_runtime.get("module_id", ""),
                "status": "error",
                "module_runtime": module_runtime,
                "step_count": len(steps),
                "error": str(error),
            },
            level="ERROR",
        )
