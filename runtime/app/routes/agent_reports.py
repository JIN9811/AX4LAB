"""Agent reports: AX4LAB web interface."""

from __future__ import annotations

from typing import Any
from fastapi import HTTPException
from orchestrator.state import OrchestratorState
from orchestrator.supervisor import (
    build_mission_contract,
    build_orchestration_plan,
    build_orchestrator_control_plane_snapshot,
)
from app.routes.objective_access import LIVE_AGENT_DEFINITIONS, LIVE_AGENT_REPORT_PROFILES
from app.routes.knowledge_stores import _knowledge_relation_summary


def _event_payload(event: dict[str, Any]) -> dict[str, Any]:
    """Return event payload as a dict."""
    payload = event.get("payload")
    return payload if isinstance(payload, dict) else {}


def _event_matches_agent(event: dict[str, Any], definition: dict[str, str]) -> bool:
    """Match a runtime event to a Live GUI agent without relying on one backend shape."""
    payload = _event_payload(event)
    tokens = {
        str(event.get("agent") or "").lower(),
        str(event.get("agent_id") or "").lower(),
        str(event.get("node_id") or "").lower(),
        str(event.get("module_id") or "").lower(),
        str(event.get("timestamp_stage") or "").lower(),
        str(payload.get("agent") or "").lower(),
        str(payload.get("agent_id") or "").lower(),
        str(payload.get("node_id") or "").lower(),
        str(payload.get("module_id") or "").lower(),
        str(payload.get("stage") or "").lower(),
    }
    aliases = {definition["agent_id"], definition["stage"], definition["module_id"]}
    if tokens.intersection(aliases):
        return True
    event_type = str(event.get("event_type") or event.get("type") or "").lower()
    message = str(event.get("message") or "").lower()
    return definition["agent_id"] in event_type or definition["agent_id"] in message


def bind_agent_reports(services):
    def _agent_definition(agent_id: str, *, include_inactive: bool = False) -> dict[str, str]:
        """Return one Live GUI agent definition by canonical id or module/stage alias."""
        normalized = str(agent_id or "").strip().lower().replace("-", "_")
        definitions = [{"agent_id": item["id"], "label": item["label"], "stage": item["stage"],
                        "module_id": item["module_id"], "handler": item["handler"]} for item in services._runtime_agent_manifests_payload()["agents"]]
        if include_inactive:
            definitions.extend(LIVE_AGENT_DEFINITIONS)
            definitions.extend({"agent_id": module.module_id, "label": module.module_id,
                                "stage": module.module_id, "module_id": module.module_id,
                                "handler": f"agent.{module.agent_name}"}
                               for module in services.controller._deps.agent_registry.modules())
        for item in definitions:
            aliases = {item["agent_id"], item["stage"], item["module_id"]}
            if normalized in aliases:
                return item
        raise HTTPException(status_code=404, detail=f"Unknown agent_id={agent_id}")

    def _events_for_agent(agent_id: str, run_id: str | None = None) -> tuple[dict[str, str], list[dict[str, Any]]]:
        """Return recent runtime events filtered for one Live GUI agent."""
        definition = _agent_definition(agent_id, include_inactive=bool(run_id))
        events = services.controller.recent_events()
        if run_id:
            events = [event for event in events if str(event.get("run_id") or "") == run_id]
        return definition, [event for event in events if _event_matches_agent(event, definition)]

    def _agent_report_payload(agent_id: str, run_id: str | None = None) -> dict[str, object]:
        """Build a lightweight academic-report payload for compatibility consumers."""
        definition, events = _events_for_agent(agent_id, run_id=run_id)
        from app.report_snapshot import report_snapshot
        installed = services._installed_agent_module(definition["module_id"])
        # Reports need the transcript page, not another complete planning projection.
        planning_snapshot = services.controller.planning_messages_page()
        snapshot = report_snapshot(services.controller, definition, installed)
        state = snapshot.get("state", {}) if isinstance(snapshot.get("state"), dict) else {}
        messages = [msg for msg in planning_snapshot.get("messages", []) if isinstance(msg, dict)]
        role_aliases = {definition["agent_id"], definition["stage"], definition["module_id"]}
        agent_messages = [msg for msg in messages if str(msg.get("role") or "").lower() in role_aliases]
        warning_events = [event for event in events if str(event.get("level") or event.get("severity") or "").lower() in {"warning", "error", "critical"}]
        status = "running" if str(state.get("stage") or "") == definition["stage"] and snapshot.get("is_running") else "idle"
        if warning_events:
            status = "warning"
        if events and str(events[-1].get("level") or "").lower() == "error":
            status = "error"
        summary = events[-1].get("message") if events else f"No runtime events recorded for {definition['label']} yet."
        role_specific = dict(LIVE_AGENT_REPORT_PROFILES.get(definition["agent_id"], {
            "title": f"{definition['label']} Runtime Role",
            "summary": f"Runtime evidence and follow-up context for {definition['label']}.",
            "focus_rows": [],
            "checklist": ["Review messages", "Inspect backend trace", "Confirm next action"],
        }))
        metadata = state.get("run_metadata", {}) if isinstance(state.get("run_metadata"), dict) else {}
        agent_payload = metadata.get(f"{definition['stage']}_agent_payload") if isinstance(metadata.get(f"{definition['stage']}_agent_payload"), dict) else {}
        module_sections = {}
        report_decisions: list[object] = []
        report_metrics: dict[str, object] = {}
        if definition["agent_id"] == "orchestrator":
            followups = [dict(item) for item in metadata.get("orchestrator_followups", []) if isinstance(item, dict)] if isinstance(metadata.get("orchestrator_followups"), list) else []
            decisions = [dict(item) for item in metadata.get("orchestrator_decision_register", []) if isinstance(item, dict)] if isinstance(metadata.get("orchestrator_decision_register"), list) else []
            handoffs = [dict(item) for item in metadata.get("orchestrator_handoff_packets", []) if isinstance(item, dict)] if isinstance(metadata.get("orchestrator_handoff_packets"), list) else []
            reflections = [dict(item) for item in metadata.get("loop_reflections", []) if isinstance(item, dict)] if isinstance(metadata.get("loop_reflections"), list) else []
            latest_followup = metadata.get("latest_orchestrator_followup") if isinstance(metadata.get("latest_orchestrator_followup"), dict) else (followups[-1] if followups else {})
            latest_handoff = metadata.get("latest_orchestrator_handoff") if isinstance(metadata.get("latest_orchestrator_handoff"), dict) else (handoffs[-1] if handoffs else {})
            parallel_batches = [dict(item) for item in metadata.get("orchestrator_parallel_checks", []) if isinstance(item, dict)] if isinstance(metadata.get("orchestrator_parallel_checks"), list) else []
            latest_parallel_checks = metadata.get("latest_orchestrator_parallel_checks") if isinstance(metadata.get("latest_orchestrator_parallel_checks"), dict) else (parallel_batches[-1] if parallel_batches else {})
            latest_reflection = metadata.get("latest_loop_reflection") if isinstance(metadata.get("latest_loop_reflection"), dict) else (reflections[-1] if reflections else {})
            latest_mission_contract = metadata.get("latest_mission_contract") if isinstance(metadata.get("latest_mission_contract"), dict) else metadata.get("mission_contract") if isinstance(metadata.get("mission_contract"), dict) else {}
            latest_orchestration_plan = metadata.get("latest_orchestration_plan") if isinstance(metadata.get("latest_orchestration_plan"), dict) else {}
            latest_control_plane = metadata.get("latest_orchestrator_control_plane") if isinstance(metadata.get("latest_orchestrator_control_plane"), dict) else {}
            if not latest_mission_contract or not latest_orchestration_plan:
                try:
                    report_state = OrchestratorState.model_validate(state)
                    latest_mission_contract = latest_mission_contract or build_mission_contract(state=report_state)
                    latest_orchestration_plan = latest_orchestration_plan or build_orchestration_plan(state=report_state)
                except Exception:
                    pass
            if not latest_control_plane:
                try:
                    report_state = OrchestratorState.model_validate(state)
                    latest_control_plane = build_orchestrator_control_plane_snapshot(
                        state=report_state,
                        mission_contract=latest_mission_contract,
                        orchestration_plan=latest_orchestration_plan,
                    )
                except Exception:
                    latest_control_plane = {}
            role_specific.update(
                {
                    "title": "Orchestration Supervisor / Follow-up Control",
                    "summary": "Mission contract, graph route, context handoff registry, intermediate follow-up opinions, decision register, Guardian/operator coordination, and loop reflection.",
                    "orchestrator_control_plane": latest_control_plane,
                    "mission_contract": latest_mission_contract or {
                        "run_id": state.get("run_id", ""),
                        "mode": state.get("mode", ""),
                        "stage": state.get("stage", ""),
                        "active_goal": state.get("active_goal", ""),
                        "current_specimen_id": (state.get("current_experiment_spec") or {}).get("specimen_id") if isinstance(state.get("current_experiment_spec"), dict) else "",
                        "loop_count": state.get("loop_count", 0),
                    },
                    "orchestration_plan": latest_orchestration_plan,
                    "route_map": {
                        "active_graph": latest_orchestration_plan.get("graph_id") or metadata.get("active_graph_id", "atr_closed_loop"),
                        "current_stage": latest_orchestration_plan.get("current_stage") or state.get("stage", ""),
                        "route": latest_orchestration_plan.get("route", []),
                        "parallelizable_checks": latest_orchestration_plan.get("parallelizable_checks", []),
                        "serial_physical_actions": latest_orchestration_plan.get("serial_physical_actions", []),
                        "expected_artifacts": latest_orchestration_plan.get("expected_artifacts", []),
                        "latest_handoff_to": latest_handoff.get("to_stage", ""),
                        "latest_handoff_from": latest_handoff.get("from_stage", ""),
                    },
                    "followup_timeline": followups[-20:],
                    "handoff_registry": handoffs[-20:],
                    "decision_register": decisions[-30:],
                    "parallel_check_batches": parallel_batches[-20:],
                    "latest_parallel_checks": latest_parallel_checks,
                    "loop_reflections": reflections[-10:],
                    "open_questions": [item for item in followups[-20:] if item.get("requires_response")],
                    "latest_followup": latest_followup,
                    "latest_loop_reflection": latest_reflection,
                    "run_health": {
                        "followup_count": len(followups),
                        "decision_count": len(decisions),
                        "handoff_count": len(handoffs),
                        "parallel_check_batch_count": len(parallel_batches),
                        "latest_parallel_check_status": latest_parallel_checks.get("status", "not_run") if latest_parallel_checks else "not_run",
                        "reflection_count": len(reflections),
                        "warning_followup_count": sum(1 for item in followups if item.get("concerns")),
                    },
                }
            )
            report_decisions = decisions
            report_metrics = role_specific["run_health"]
        if installed is not None and installed.project_report is not None:
            role_specific.update(installed.describe().get("report_profile", {}))
            # Request-only context preserves owner observation precedence without a new store.
            projection_metadata = {**metadata, "_projection_state": state}
            if definition["agent_id"] == "bo" and state.get("run_id"):
                projection_metadata["_objective_status"] = services._objective_service().status(run_id=state["run_id"])
                projection_metadata["_objective_registry"] = services._objective_service().registry
            if definition["agent_id"] == "knowledge":
                projection_metadata["_relation_reconciliation"] = _knowledge_relation_summary()
            projection = installed.project_report(projection_metadata, agent_payload)
            role_specific.update(projection["role_specific"])
            report_decisions = projection["decisions"]
            report_metrics = projection["metrics"]
            module_sections = {key: value for key, value in projection.items()
                               if key not in {"role_specific", "decisions", "metrics"}}
        knowledge_report = module_sections.get("knowledge_report")
        process_steps = [
            {
                "timestamp": event.get("ts") or event.get("timestamp") or "",
                "event_type": event.get("event_type") or event.get("type") or "runtime.event",
                "message": event.get("message") or "",
                "node_id": event.get("node_id") or _event_payload(event).get("node_id") or "",
                "trace_id": event.get("trace_id") or _event_payload(event).get("trace_id") or "",
            }
            for event in events[-20:]
        ]
        tool_calls = [
            {
                "timestamp": event.get("ts") or event.get("timestamp") or "",
                "event_type": event.get("event_type") or event.get("type") or "tool",
                "message": event.get("message") or "",
                "payload": _event_payload(event),
            }
            for event in events[-50:]
            if "tool" in str(event.get("event_type") or event.get("type") or "").lower()
            or bool(_event_payload(event).get("tool_calls"))
            or bool(_event_payload(event).get("tool_call"))
        ]
        artifacts = []
        for event in events[-50:]:
            payload = _event_payload(event)
            artifact_ids = event.get("artifact_ids") or payload.get("artifact_ids") or payload.get("artifacts") or []
            if isinstance(artifact_ids, (str, bytes)):
                artifact_ids = [artifact_ids]
            if isinstance(artifact_ids, list):
                for artifact_id in artifact_ids:
                    artifacts.append({
                        "artifact_id": str(artifact_id),
                        "event_id": str(event.get("event_id") or event.get("id") or ""),
                        "event_type": str(event.get("event_type") or event.get("type") or ""),
                    })
        next_action = "Inspect backend trace, answer pending questions, or continue the active run." if events else "Wait for runtime activity."
        return {
            "agent_id": definition["agent_id"],
            "label": definition["label"],
            "run_id": run_id or services._current_run_id(),
            "status": status,
            "summary": summary,
            "role_specific": role_specific,
            "inputs": agent_messages[-12:],
            "decisions": report_decisions,
            "metrics": report_metrics,
            "process_steps": process_steps,
            "tool_calls": tool_calls,
            "artifacts": artifacts,
            "warnings": warning_events[-12:],
            "handoff": {
                "current_stage": str(state.get("stage") or ""),
                "agent_stage": definition["stage"],
                "next_action": next_action,
            },
            "next_action": next_action,
            "sections": {
                "overview": summary,
                "role_specific": role_specific,
                "specimen_agent_report": None,
                "fabrication_report": None,
                "vision_agent_report": None,
                "vision_report": None,
                **module_sections,
                "knowledge_report": knowledge_report if definition["agent_id"] == "knowledge" else None,
                "metrics": report_metrics,
                "messages": agent_messages[-12:],
                "events": events[-50:],
                "process_steps": process_steps,
                "tool_calls": tool_calls,
                "artifacts": artifacts,
                "warnings": warning_events[-12:],
                "handoff": {
                    "current_stage": str(state.get("stage") or ""),
                    "agent_stage": definition["stage"],
                    "next_action": next_action,
                },
                "next_action": next_action,
            },
            "backend_refs": {
                "trace_id": str(events[-1].get("trace_id") or _event_payload(events[-1]).get("trace_id") or "") if events else "",
                "node_id": str(events[-1].get("node_id") or "") if events else definition["stage"],
                "graph_version": str(events[-1].get("graph_version") or "") if events else "",
            },
        }

    return (
        _agent_definition,
        _events_for_agent,
        _agent_report_payload,
    )
