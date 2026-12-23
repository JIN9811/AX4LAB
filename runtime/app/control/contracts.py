"""Controller dependency types, event identifiers and admission guards."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from functools import wraps
from datetime import datetime
from pathlib import Path
from typing import Any
from contextvars import ContextVar
from agents.base_agent import AgentContext
from agents.registry import AgentRegistry
from orchestrator.state import Stage
from utils.runtime_paths import RuntimePaths


async def step_with_scheduled_retries(controller, loop) -> None:
    """Finish retries already granted by the runtime before interpreting a GUI step."""
    state = controller._state
    stage = state.stage
    while True:
        count = state.retry_counters.get(stage.value, 0)
        await loop.step()
        if (controller._state is not state or state.stage != stage or state.is_paused
                or stage not in {Stage.DESIGN, Stage.ANALYSIS, Stage.BO, Stage.GUARDIAN}
                or state.retry_counters.get(stage.value, 0) <= count
                or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested):
            return


WORKSPACE_ARTIFACT_COPY_LIMIT_BYTES = 50 * 1024 * 1024
PLANNING_TRANSCRIPT_PAGE_LIMIT = 160
PLANNING_TRANSCRIPT_MAX_PAGE_LIMIT = 240
_DISPLAY_OWNER_CATALOG: ContextVar = ContextVar("display_owner_catalog", default=None)
_TASK_EVENT_ID = re.compile(r"evt-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{4}")
_TASK_EVENT_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
                              r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})")
_TASK_EVENT_STAGES = frozenset(stage.value for stage in Stage)
EMERGENCY_STOP_INTERRUPTED_RUNTIME_KEY = "_emergency_stop_interrupted_runtime"
ACTIVE_SAFETY_SOURCES_KEY = "active_safety_sources"
PLC_SAFETY_SOURCE = "plc_pb2"
RUNTIME_TERMINAL_SAFETY_SOURCE = "runtime_terminal_error"
PLC_RECOVERY_SOURCES = frozenset({"plc", PLC_SAFETY_SOURCE})
GUI_ESTOP_SAFETY_SOURCE = "gui_estop"
PLC_RECOVERABLE_SAFETY_SOURCES = frozenset(
    {PLC_SAFETY_SOURCE, RUNTIME_TERMINAL_SAFETY_SOURCE, GUI_ESTOP_SAFETY_SOURCE}
)


def _task_event_timestamp(value: Any) -> str:
    if type(value) is not str or _TASK_EVENT_TIME.fullmatch(value) is None:
        return ""
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return value


@dataclass(slots=True)
class ControllerDeps:
    """Dependency bundle injected from bootstrap."""

    agent_registry: AgentRegistry
    orchestrator_agent_name: str
    agent_context: AgentContext
    run_root: Path
    logging_config: dict[str, Any]
    system_config: dict[str, Any]
    runtime_profile: dict[str, Any]
    paths: RuntimePaths | None = None


class PlanningModuleApprovalPending(RuntimeError):
    """The execution loop produced a pending gate for the current stage."""


def _execution_entry(method):
    """Reserve one admission on the controller loop, never queue another start or a stop."""
    @wraps(method)
    async def enter(self, *args, **kwargs):
        if self._admitting_execution or self._error_resume_lock.locked():
            return {"ok": False, "status": "busy", "failure_code": "EXECUTION_ADMISSION_BUSY",
                    "run_id": self._state.run_id, "message": "Execution admission already in progress."}
        self._admitting_execution = True
        try:
            return await method(self, *args, **kwargs)
        finally:
            self._admitting_execution = False
    return enter


def _reserve_run_start(method):
    """Claim the single controller before the first await, including setup and PLC checks."""
    @wraps(method)
    async def admit(self, *args, **kwargs):
        if self._run_starting or (self._run_task and not self._run_task.done()):
            return {"ok": False, "message": "Run already active."}
        # The scheduled planning task already owns the controller for its lifetime.
        self._run_starting = asyncio.current_task() is not self._planning_handoff_task
        try:
            return await method(self, *args, **kwargs)
        finally:
            self._run_starting = False
    return admit
