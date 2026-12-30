"""Manipulation: AX4LAB web interface."""

from __future__ import annotations

from fastapi import FastAPI
from agents.manipulation.agent import ManipulationAgent
from orchestrator.state import Mode, OrchestratorState, Stage
from utils.manipulation_profile import load_manipulation_agent_profile, save_manipulation_agent_profile
from app.lerobot_requests import ManipulationAgentBridgeRequest
from app.routes.lerobot import _manipulation_profile_from_request, _manipulation_spec_from_request, validate_inference_target
from app.settings_fabrication import ROBOT_LOCK, register_manipulation


class _ManualManipulationContext:
    """Override only invocation ownership; provider resolution stays live on the shared context."""

    def __init__(self, base, current_state):
        self._base = base
        self.owner_current_state = current_state

    def __getattr__(self, name):
        return getattr(self._base, name)


def install_manipulation(app: FastAPI, services):
    async def _run_manipulation_agent_bridge(req: ManipulationAgentBridgeRequest, *, force_test: bool = False) -> dict[str, object]:
        """Run the actual Manipulation Agent bridge with optional forced test mode."""
        mode = Mode.TEST if force_test else Mode(req.runtime_mode or req.mode)
        if mode == Mode.LIVE:
            services._check_manual_entry("lerobot.manipulation.start", req.model_dump())
        specimen_result = dict(req.specimen_result or {})
        specimen_result.setdefault("ok", True)
        specimen_result.setdefault("handoff_status", "ready")
        specimen_result.setdefault("specimen_id", "manual-specimen")
        specimen_result.setdefault("candidate_id", "manual-candidate")
        spec = _manipulation_spec_from_request(req)
        if force_test:
            spec["confirm_live_execute"] = False
            spec["lerobot_profile_id"] = spec.get("lerobot_profile_id") or "fake_omx_ai"
            spec["robot_profile_id"] = spec.get("robot_profile_id") or "fake_omx_ai"
        snapshot = services.controller.snapshot()
        state = OrchestratorState(
            run_id=str(snapshot.get("state", {}).get("run_id") or "gui-manipulation"),
            experiment_id=str(snapshot.get("state", {}).get("experiment_id") or "gui-manipulation-experiment"),
            active_session_id=str(snapshot.get("state", {}).get("active_session_id") or "gui-manipulation"),
            mode=mode,
            stage=Stage.MANIPULATION,
            active_goal=req.task_instruction,
            current_experiment_spec={key: value for key, value in spec.items() if value not in (None, "")},
            latest_observations=dict(req.observation or {}),
            run_metadata={"specimen_result": specimen_result, "source": "lerobot_gui_manipulation_bridge"},
            device_health={"printer": "ready", "camera": "ready", "robot": "ready", "utm": "ready"},
        )
        # This bridge intentionally uses its own state and the base provider/tools.
        # Pin the owning controller epoch, not merely a reusable run-id string.
        from agents.base_agent import AgentContext
        ctx = services.controller._deps.agent_context
        if isinstance(ctx, AgentContext) and ctx.owner_current_state:
            original_state = services.controller._state
            ctx = _ManualManipulationContext(ctx, lambda: state if services.controller._state is original_state else None)
        if mode == Mode.LIVE:
            cell, entry = services._check_manual_entry("lerobot.manipulation.start", req.model_dump(), reserve=True)
        result = await ManipulationAgent().run(state, ctx)
        manipulation = result.data.get("manipulation") if isinstance(result.data.get("manipulation"), dict) else {}
        if mode == Mode.LIVE:
            cell.record_manual(entry, manipulation)
        if manipulation:
            await services.controller.emit_lerobot_result(manipulation)
        response = {
            "ok": bool(result.success),
            "tool": "manipulation_agent.test" if force_test else "manipulation_agent.run",
            "mode": mode.value,
            "summary": result.summary,
            "data": result.data,
            "manipulation": manipulation,
            "manipulation_report": result.data.get("manipulation_report", {}),
            "manipulation_agent_report": result.data.get("manipulation_agent_report", {}),
            "robot_task_result": result.data.get("robot_task_result", {}),
            "next_hint": result.next_hint,
            "state": state.model_dump(mode="json"),
        }
        await services.controller.emit_workspace_result(
            workspace="lerobot",
            tool=str(response["tool"]),
            result=response,
            stage=Stage.MANIPULATION,
            module_id="manipulation",
            agent="manipulation_agent",
            workflow="manipulation_agent_bridge",
            node_event=True,
        )
        return response

    def load_editor():
        with ROBOT_LOCK:
            return load_manipulation_agent_profile(paths=services.RUNTIME_PATHS)

    def save_editor(req):
        with ROBOT_LOCK:
            validate_inference_target(req, services.RUNTIME_PATHS)
            return save_manipulation_agent_profile(_manipulation_profile_from_request(req), paths=services.RUNTIME_PATHS)

    @app.get("/api/lerobot/manipulation-agent/config")
    async def get_lerobot_manipulation_agent_config() -> dict[str, object]:
        """Distinguish experiment execution from the standalone policy editor."""
        from experiments.device_selection import execution_profile, selection
        saved = load_editor()
        return {
            "ok": True,
            "profile": execution_profile(saved, selection(services.RUNTIME_PATHS.memory_root)),
            "editor_profile": saved,
            "profile_path": str(services.RUNTIME_PATHS.memory_root / "manipulation_agent_bridge.json"),
        }

    @app.post("/api/lerobot/manipulation-agent/config")
    async def post_lerobot_manipulation_agent_config(req: ManipulationAgentBridgeRequest) -> dict[str, object]:
        """Persist Manipulation Agent bridge defaults for live/test loop usage."""
        profile = save_editor(req)
        return {
            "ok": True,
            "tool": "manipulation_agent.config.save",
            "profile": profile,
            "profile_path": str(services.RUNTIME_PATHS.memory_root / "manipulation_agent_bridge.json"),
            "message": "Manipulation Agent bridge defaults saved.",
        }

    @app.post("/api/lerobot/manipulation-agent/test")
    async def post_lerobot_manipulation_agent_test(req: ManipulationAgentBridgeRequest) -> dict[str, object]:
        """Run Manipulation Agent bridge in forced test mode before live-loop use."""
        result = await _run_manipulation_agent_bridge(req, force_test=True)
        result["tool"] = "manipulation_agent.test"
        result["test_mode_forced"] = True
        return result

    @app.post("/api/lerobot/manipulation-agent/run")
    async def post_lerobot_manipulation_agent_run(req: ManipulationAgentBridgeRequest) -> dict[str, object]:
        """Run the actual Manipulation Agent bridge from the LeRobot GUI."""
        return await _run_manipulation_agent_bridge(req)

    register_manipulation(app, services, load_editor, _manipulation_profile_from_request, save_editor)
    return (
        _run_manipulation_agent_bridge,
        get_lerobot_manipulation_agent_config,
    )
