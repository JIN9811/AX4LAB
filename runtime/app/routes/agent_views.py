"""Agent views: AX4LAB web interface."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import Response
from app.runtime_requests import RuntimeAgentMessageRequest


def install_agent_views(app: FastAPI, services):
    @app.get("/api/agents")
    async def get_agents_compat() -> dict[str, object]:
        """Compatibility endpoint listing Live GUI agent tabs and runtime aliases."""
        snapshot = services.controller.snapshot()
        state = snapshot.get("state", {}) if isinstance(snapshot.get("state"), dict) else {}
        active_stage = str(state.get("stage") or "")
        agents = []
        for manifest in services._runtime_agent_manifests_payload()["agents"]:
            item = {"agent_id": manifest["id"], "label": manifest["label"],
                    "stage": manifest["stage"], "module_id": manifest["module_id"]}
            agents.append({
                **item,
                "status": "running" if item["stage"] == active_stage and snapshot.get("is_running") else "idle",
                "report_url": f"/api/agents/{item['agent_id']}/report",
                "backend_trace_url": f"/api/agents/{item['agent_id']}/backend-trace",
            })
        return {"ok": True, "agents": agents, "active_stage": active_stage}

    @app.get("/api/agents/{agent_id}/report")
    async def get_agent_report_compat(agent_id: str, response: Response, run_id: str | None = None) -> dict[str, object]:
        """Compatibility endpoint returning a structured agent report payload."""
        response.headers['Cache-Control'] = 'no-store'
        return {"ok": True, "report": services._agent_report_payload(agent_id, run_id=run_id)}

    @app.get("/api/runs/{run_id}/tool-evidence")
    def tool_evidence(run_id: str, response: Response):
        """Archive observations only. Never issue a device command or replay a model turn."""
        from app.tool_evidence import read
        from fastapi import HTTPException
        try:
            evidence = read(services.controller._deps.run_root, run_id)
        except (OSError, ValueError) as exc:
            raise HTTPException(404, "Run evidence is unavailable.") from exc
        response.headers["Cache-Control"] = "no-store"
        return evidence

    @app.get("/api/agents/{agent_id}/backend-trace")
    async def get_agent_backend_trace_compat(agent_id: str, run_id: str | None = None) -> dict[str, object]:
        """Compatibility endpoint returning raw runtime trace events for one agent."""
        definition, events = services._events_for_agent(agent_id, run_id=run_id)
        return {"ok": True, "agent": definition, "run_id": run_id or services._current_run_id(), "events": events}

    @app.post("/api/agents/{agent_id}/message")
    async def post_agent_message_compat(agent_id: str, req: RuntimeAgentMessageRequest) -> dict[str, object]:
        """Compatibility endpoint routing agent-targeted messages through Runtime Chat."""
        definition = services._agent_definition(agent_id)
        constraints = dict(req.constraints)
        constraints.update({
            "live_chat_target": definition["agent_id"],
            "live_chat_mode": req.mode,
            "live_selected_agent": definition["agent_id"],
            "compatibility_endpoint": f"/api/agents/{definition['agent_id']}/message",
        })
        return await services.controller.planning_message(
            message=req.message,
            goal=req.goal,
            backend=req.backend,
            constraints=constraints,
            session_id=req.session_id,
        )
