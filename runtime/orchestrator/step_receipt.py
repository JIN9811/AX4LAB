"""Step receipts for LangGraph; the agent remains the only device caller."""
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import PurePosixPath
from types import SimpleNamespace
from uuid import uuid4

from experiments.workcell import Busy, Workcell
from utils.test_mode_execution_profiles import is_resolved_all_virtual_bridge
from utils.utm_clear_cycle import matches, scope


def invalid_device_binding(stage, agent_name, pre_steps, internal_steps):
    """A device owner may run only as its own guarded graph stage."""
    owners = {"manipulation_agent": "manipulation", "equipment_agent": "equipment",
              "specimen_agent": "specimen", "vision_agent": "vision"}
    if agent_name in owners and owners[agent_name] != stage:
        return True
    return any(str(step.get("handler") or "").strip().removeprefix("agent.") in owners
               for steps, internal in ((pre_steps, False), (internal_steps, True))
               for step in steps if isinstance(step, dict)
               and (step.get("handler_configured") if internal else step.get("enabled", True)))


def _physical(state, stage):
    spec = state.current_experiment_spec or {}
    mode = getattr(state.mode, "value", state.mode)
    if mode == "replay" or is_resolved_all_virtual_bridge(spec, mode=state.mode):
        return False
    policy = spec.get("execution_policy") or {}
    role = "lab_equipment" if stage == "equipment" else stage
    if mode == "test":
        from agents.manipulation.agent import ManipulationAgent
        from agents.equipment.agent import LabEquipmentAgent
        if (ManipulationAgent._physical_printer_tail_requested(state)
                or LabEquipmentAgent._physical_test_equipment_enabled(state)):
            return True
        if policy.get(role) in {"virtual", "simulate", "simulation"}:
            return False
    if policy.get(role) == "preflight_only":
        return False
    return bool(mode == "live" or policy.get(role) == "execute" or spec.get("experiment_devices")
                or spec.get("equipment_profile_id") or spec.get("lerobot_profile_id")
                or spec.get("test_printer_transport") == "real")


def _recheck_session(state, stage, paths):
    """Only existing owner recovery paths can revisit a pending command."""
    if stage == "manipulation":
        from agents.manipulation.startup_retry import _scope
        retry = state.run_metadata.get("manipulation_startup_retry") or {}
        if retry.get("status") == "owner_review" and retry.get("scope") == _scope(state):
            # prepare_retry still has to re-read the terminal status before any start.
            return retry.get("session_id") or ""
    if stage == "equipment":
        request = state.run_metadata.get("equipment_explicit_restart")
        if matches(state, request) and request.get("requested_by") == "operator" and request.get("attempt_id"):
            from app.equipment_entry_resume import inputs, validate_record
            ctx = SimpleNamespace(paths=paths)
            try:
                record, program = inputs(SimpleNamespace(_state=state, _deps=SimpleNamespace(agent_context=ctx)))
                validate_record(state, record, program)
                if record["execution_id"] == request.get("source_execution_id"):
                    return record["execution_id"]
            except (OSError, KeyError, TypeError, ValueError) as exc:
                raise Busy("EQUIPMENT_RETRY_PROOF_REQUIRED") from exc
    return ""


class StepReceipt:
    def __init__(self, state, stage, paths, run_dir):
        self.state = state
        self.stage = stage
        self.paths = paths
        self.file = run_dir / "workcell.jsonl"
        root = getattr(paths, "memory_root", None)
        self.cell = Workcell(root) if root is not None else None
        self.ticket = None
        self.closed = False
        graph = state.run_metadata.get("runtime_graph") or {}
        self.row = dict(**scope(state), id=uuid4().hex, stage=stage, operation=stage,
                        graph_id=graph.get("graph_id"), graph_hash=graph.get("graph_hash"),
                        mode=getattr(state.mode, "value", state.mode))

    def _record(self, status, **detail):
        event = dict(self.row, status=status, at=datetime.now(timezone.utc).isoformat(), **detail)
        self.state.run_metadata["workcell"] = event
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with self.file.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=True) + "\n")
            if self.ticket:
                stream.flush()
                os.fsync(stream.fileno())

    def start(self):
        try:
            if self.stage in ("manipulation", "equipment") and _physical(self.state, self.stage):
                if not self.cell:
                    raise Busy("WORKCELL_STORE_UNAVAILABLE")
                from experiments import transfer_mass
                if self.stage == "equipment" and transfer_mass.required(self.state):
                    try:
                        if self.state.current_experiment_spec.get("fabrication_route"):
                            self.cell.confirm_transfer(self.state)
                        else:
                            transfer_mass.require(self.state, self.paths.memory_root)
                    except (ValueError, TypeError, KeyError, sqlite3.Error) as exc:
                        raise Busy("CAS_MASS_REQUIRED") from exc
                session = _recheck_session(self.state, self.stage, self.paths)
                self.ticket = self.cell.begin(self.state, self.stage, recheck_session=session)
                self.row.update(self.ticket)
            self._record("running")
        except Busy as error:
            self.closed = True
            self._record("held", reason=str(error))
            raise
        except (OSError, sqlite3.Error) as error:
            self.closed = True
            if self.ticket:
                self.cell.finish(self.ticket, "refused")
            raise Busy("WORKCELL_STORAGE_UNAVAILABLE") from error

    def end(self, status="unknown", data=None):
        """A late audit failure must never cause a second physical dispatch."""
        if self.closed:
            return
        self.closed = True
        data = data or {}
        archive = data.get("artifact_execution") or {}
        spec = data.get("experiment_spec") or {}
        if self.stage == "design" and isinstance(spec, dict) and spec.get("specimen_id"):
            self.row["specimen_id"] = str(spec["specimen_id"])
        detail = {}
        if isinstance(archive, dict):
            path = archive.get("manifest_path")
            if (isinstance(path, str) and path and not PurePosixPath(path).is_absolute()
                    and ".." not in PurePosixPath(path).parts):
                detail.update(execution_id=archive.get("execution_id"), manifest=path)
        if self.stage == "specimen":
            result = data.get("specimen_result")
            binding = result.get("device_assignment") if isinstance(result, dict) else None
            binding = binding or data.get("device_assignment")
            if isinstance(binding, dict):
                detail.update({k: binding.get(k) for k in ("station","printer_profile_id","revision")})
        try:
            if self.ticket:
                session = data.get("equipment_workflow_execution_id")
                if self.ticket["operation"] == "transfer":
                    task = data.get("robot_task_result") or {}
                    response = data.get("manipulation") or data.get("manipulation_result") or {}
                    session = task.get("rollout_session_id") or response.get("session_id")
                self.cell.finish(self.ticket, status, session=session if isinstance(session, str) else "")
            elif self.cell and self.stage == "vision" and status == "completed" and _physical(self.state, self.stage):
                detail["released"] = self.cell.release_verified(self.state)
                if detail["released"]:
                    from utils.utm_clear_cycle import scope
                    self.state.run_metadata["fixture_release"] = dict(scope(self.state), released=True)
            self._record(status, **detail)
        except (Busy, OSError, sqlite3.Error, TypeError, ValueError) as exc:
            self.state.run_metadata["workcell"] = dict(self.row, status="reconciliation_required",
                                                      reason=type(exc).__name__)
