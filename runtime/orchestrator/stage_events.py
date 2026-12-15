"""Emit execution events and orchestrator follow-ups."""

from __future__ import annotations

import asyncio
import inspect
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from logging_system.event_logger import log_system_event
from orchestrator.state import Stage
from orchestrator.supervisor import (
    build_decision_record,
    build_loop_reflection,
    build_mission_contract,
    build_orchestration_plan,
    build_orchestrator_control_plane_snapshot,
    build_orchestrator_followup,
    build_orchestrator_handoff_packet,
    build_orchestrator_parallel_check,
    build_orchestrator_parallel_check_batch,
)
from utils.ids import make_event_id
from orchestrator.runtime_payload import compact_runtime_payload
from orchestrator.module_context import _standard_event_type


class StageEvents:
    async def _dispatch_event(self, event: dict[str, Any]) -> None:
        if not self._on_event:
            return
        maybe = self._on_event(event)
        if inspect.isawaitable(maybe):
            await maybe

    async def _emit(
        self,
        *,
        event_type: str,
        message: str,
        payload: dict[str, Any] | None = None,
        level: str = "INFO",
    ) -> None:
        payload = payload or {}
        log_system_event(
            self._logger,
            run_id=self._state.run_id,
            level=level,
            event_type=event_type,
            message=message,
            payload=payload,
        )
        ts = datetime.now(timezone.utc).isoformat()
        event = {
            "event_id": make_event_id(),
            "run_id": self._state.run_id,
            "experiment_id": self._state.experiment_id,
            "timestamp_stage": self._state.stage.value,
            "event_type": event_type,
            "level": level,
            "message": message,
            "payload": payload,
            "ts": ts,
            "type": _standard_event_type(event_type),
            "severity": level.lower(),
            "graph_id": self._graph_config.id,
            "node_id": payload.get("node_id", self._state.stage.value),
            "module_id": payload.get("module_id", ""),
            "agent": payload.get("agent", ""),
            "status": payload.get("status", "failed" if level == "ERROR" else "ok"),
        }
        # Archive events exclude "state". Standalone callbacks keep the full
        # contract; a display-only consumer may opt out before serialization.
        required = getattr(self, "_event_state_required", None)
        if self._on_event and (required is None or required()):
            event["state"] = self._state.model_dump(mode="json")
        if getattr(self._ctx, "artifact_run_root", None):
            from utils.agent_artifact_archive import append_loop_event
            append_loop_event(self._run_dir(), self._state, event)
        await self._dispatch_event(event)

    def _append_metadata_record(self, key: str, record: dict[str, Any], *, limit: int = 200) -> None:
        records = self._state.run_metadata.setdefault(key, [])
        if not isinstance(records, list):
            records = []
            self._state.run_metadata[key] = records
        records.append(record)
        del records[:-limit]

    async def _record_orchestrator_followup(
        self,
        *,
        stage: Stage,
        trigger: str,
        payload: dict[str, Any] | None = None,
        next_stage: Stage | None = None,
        guardian_context: dict[str, Any] | None = None,
        level: str = "INFO",
    ) -> dict[str, Any]:
        followup = build_orchestrator_followup(
            state=self._state,
            stage=stage,
            trigger=trigger,
            payload=payload or {},
            next_stage=next_stage,
            guardian_context=guardian_context,
        )
        self._append_metadata_record("orchestrator_followups", followup)
        self._state.run_metadata["latest_orchestrator_followup"] = followup
        await self._emit(
            event_type="orchestrator.followup",
            message=f"Orchestrator follow-up for {stage.value}: {followup.get('recommendation', '')}",
            payload={
                "agent": "orchestrator",
                "node_id": stage.value,
                "module_id": "orchestrator",
                "status": followup.get("status", "ok"),
                "orchestrator_followup": followup,
            },
            level=level,
        )
        return followup

    async def _drain_operator_followups(self, *, stage: Stage, phase: str) -> list[dict[str, Any]]:
        """Consume Live GUI operator follow-ups at safe stage boundaries."""
        queue = self._state.run_metadata.get("operator_followup_queue")
        if not isinstance(queue, list) or not queue:
            return []
        now = datetime.now(timezone.utc).isoformat()
        pending: list[dict[str, Any]] = []
        remaining: list[dict[str, Any]] = []
        for item in queue:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or "queued")
            if status == "queued":
                consumed = dict(item)
                consumed.update(
                    {
                        "status": "consumed",
                        "consumed_at": now,
                        "consumed_stage": stage.value,
                        "consumed_phase": phase,
                    }
                )
                pending.append(consumed)
            else:
                remaining.append(item)
        self._state.run_metadata["operator_followup_queue"] = remaining[-50:]
        if not pending:
            return []
        self._state.run_metadata["orchestrator_review_revision"] = int(self._state.run_metadata.get("orchestrator_review_revision", 0)) + 1

        context = self._state.run_metadata.setdefault("operator_followup_context", [])
        if not isinstance(context, list):
            context = []
            self._state.run_metadata["operator_followup_context"] = context
        history = self._state.run_metadata.setdefault("operator_followups", [])
        if not isinstance(history, list):
            history = []
            self._state.run_metadata["operator_followups"] = history
        for record in pending:
            context.append(compact_runtime_payload(record))
            history.append(record)
            self._state.run_metadata["latest_operator_followup"] = record
            await self._emit(
                event_type="operator.followup_consumed",
                message=f"Operator follow-up consumed at {stage.value} boundary",
                payload={
                    "agent": "orchestrator",
                    "node_id": stage.value,
                    "module_id": "orchestrator",
                    "status": "consumed",
                    "phase": phase,
                    "operator_followup": record,
                    "target_agent_id": record.get("target_agent", ""),
                    "chat_mode": record.get("chat_mode", "ask"),
                },
            )
            await self._record_orchestrator_followup(
                stage=stage,
                trigger="operator_followup",
                payload={"operator_followup": record, "status": "ok", "phase": phase},
                next_stage=stage,
            )
        del context[:-20]
        del history[:-200]
        return pending

    async def _record_orchestrator_transition(
        self,
        *,
        stage: Stage,
        next_stage: Stage,
        result_data: dict[str, Any],
        selected_transition: dict[str, Any],
        transition_candidates: list[dict[str, Any]],
        guardian_context: dict[str, Any] | None = None,
        prepared_decision: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        evidence_refs: list[str] = []
        if isinstance(result_data.get("handoff_packet"), dict):
            refs = result_data["handoff_packet"].get("evidence_refs")
            if isinstance(refs, list):
                evidence_refs = [str(item) for item in refs if str(item or "").strip()]
        decision = build_decision_record(
            state=self._state,
            stage=stage,
            decision="route_next_stage",
            selected=next_stage.value,
            alternatives=[str(item.get("to_stage")) for item in transition_candidates if isinstance(item, dict)],
            reason=f"Graph transition selected after {stage.value} result and Guardian post-gate review.",
            authority="orchestrator",
            evidence_refs=evidence_refs,
        )
        handoff = build_orchestrator_handoff_packet(
            state=self._state,
            from_stage=stage,
            to_stage=next_stage,
            result_payload=result_data,
            selected_transition=selected_transition,
            guardian_context=guardian_context,
        )
        if prepared_decision and prepared_decision.get("status") == "prepared":
            handoff = deepcopy(prepared_decision["effect"])
            decision.update(decision_id=prepared_decision["decision_id"],
                            reason=prepared_decision["reason"], status="prepared",
                            evidence_refs=deepcopy(prepared_decision["evidence_refs"]))
        self._append_metadata_record("orchestrator_decision_register", decision)
        self._append_metadata_record("orchestrator_handoff_packets", handoff)
        self._state.run_metadata["latest_orchestrator_decision"] = decision
        self._state.run_metadata["latest_orchestrator_handoff"] = handoff
        mission_contract = build_mission_contract(state=self._state)
        orchestration_plan = build_orchestration_plan(state=self._state, graph_id=self._graph_config.id)
        self._state.run_metadata["mission_contract"] = mission_contract
        self._state.run_metadata["latest_mission_contract"] = mission_contract
        self._append_metadata_record("orchestration_plans", orchestration_plan, limit=20)
        self._state.run_metadata["latest_orchestration_plan"] = orchestration_plan
        await self._record_orchestrator_parallel_checks(plan=orchestration_plan, stage=stage)
        self._state.run_metadata["latest_orchestrator_control_plane"] = compact_runtime_payload(
            build_orchestrator_control_plane_snapshot(
                state=self._state,
                mission_contract=mission_contract,
                orchestration_plan=orchestration_plan,
                next_action=f"Route {stage.value} to {next_stage.value}.",
            )
        )
        await self._emit(
            event_type="orchestrator.decision",
            message=f"Orchestrator selected route {stage.value} -> {next_stage.value}",
            payload={
                "agent": "orchestrator",
                "node_id": stage.value,
                "module_id": "orchestrator",
                "status": "ok",
                "decision": decision,
                "handoff_packet": handoff,
            },
        )
        return decision, handoff

    async def _record_orchestrator_loop_reflection(
        self,
        *,
        guardian_payload: dict[str, Any] | None = None,
        next_stage: Stage | None = None,
    ) -> dict[str, Any]:
        reflection = build_loop_reflection(
            state=self._state,
            guardian_payload=guardian_payload,
            next_stage=next_stage,
        )
        self._append_metadata_record("loop_reflections", reflection)
        self._state.run_metadata["latest_loop_reflection"] = reflection
        await self._emit(
            event_type="orchestrator.loop_reflection",
            message=str(reflection.get("operator_visible_summary") or "Orchestrator loop reflection recorded."),
            payload={
                "agent": "orchestrator",
                "node_id": Stage.GUARDIAN.value,
                "module_id": "orchestrator",
                "status": "ok",
                "loop_reflection": reflection,
            },
        )
        return reflection

    async def _record_orchestrator_parallel_checks(
        self,
        *,
        plan: dict[str, Any],
        stage: Stage,
    ) -> dict[str, Any]:
        check_names = plan.get("parallelizable_checks") if isinstance(plan.get("parallelizable_checks"), list) else []
        if not check_names:
            return {}
        tasks = [
            asyncio.to_thread(
                build_orchestrator_parallel_check,
                state=self._state,
                check_id=str(check_name),
                plan_id=str(plan.get("plan_id") or ""),
            )
            for check_name in check_names
        ]
        checks = await asyncio.gather(*tasks)
        batch = build_orchestrator_parallel_check_batch(state=self._state, plan=plan, checks=list(checks), stage=stage)
        self._append_metadata_record("orchestrator_parallel_checks", batch, limit=100)
        self._state.run_metadata["latest_orchestrator_parallel_checks"] = batch
        await self._emit(
            event_type="orchestrator.parallel_checks",
            message=f"Orchestrator executed {batch.get('check_count', 0)} read-only parallel planning checks for {stage.value}.",
            payload={
                "agent": "orchestrator",
                "node_id": stage.value,
                "module_id": "orchestrator",
                "status": batch.get("status", "ok"),
                "parallel_checks": batch,
            },
            level="WARNING" if batch.get("status") in {"warning", "blocked"} else "INFO",
        )
        return batch
