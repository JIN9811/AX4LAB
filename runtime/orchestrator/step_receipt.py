"""Step receipts for LangGraph; the agent remains the only device caller."""
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import PurePosixPath
from types import SimpleNamespace
from uuid import uuid4

from experiments.workcell import Busy, Workcell
from utils.test_mode_execution_profiles import is_resolved_all_virtual_bridge, standalone_device_preflight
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
        if standalone_device_preflight(state):
            return False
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
        # A completed trial can need a new decision even when no physical
        # restart was ever requested. Only the owner's read-only permit matches.
        from agents.equipment.qm_result_review import active
        try:
            if proof := active(state):
                if state.run_metadata.get("equipment_terminal_review_retry") != proof["workflow"]:
                    raise ValueError("Result review is not pending")
                return proof["workflow"]
        except (KeyError, TypeError, ValueError) as exc:
            raise Busy("EQUIPMENT_RETRY_PROOF_REQUIRED") from exc
        request = state.run_metadata.get("equipment_explicit_restart")
        if matches(state, request) and request.get("requested_by") == "operator" and request.get("attempt_id"):
            from app.equipment_entry_resume import inputs, validate_record
            ctx = SimpleNamespace(paths=paths)
            try:
                if request.get("kind") == "qm_collection_only":
                    from agents.equipment.qm_collection_resume import current
                    proof = current(state)
                    if not proof:
                        raise ValueError("No admitted collection review")
                    return proof["workflow"]
                if request.get("kind") == "qm_pointer_rejection":
                    from agents.equipment.qm_pointer import current
                    proof = current(state)
                    if not proof:
                        raise ValueError("No admitted pointer recovery")
                    return proof["workflow"]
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
            if self.ticket or self.row["mode"] == "live":
                stream.flush()
                os.fsync(stream.fileno())
        retain_progress(self.state, self.file.parent, "receipt", event=event)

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
        if self.stage == "equipment" and data.get("qm_platen_return"):
            detail["qm_platen_return"] = data["qm_platen_return"]
            detail["result_review"] = "pending"
        if isinstance(archive, dict):
            path = archive.get("manifest_path")
            if (isinstance(path, str) and path and not PurePosixPath(path).is_absolute()
                    and ".." not in PurePosixPath(path).parts):
                detail.update(execution_id=archive.get("execution_id"), manifest=path)
        if self.stage == "specimen":
            result = data.get("specimen_result")
            binding = result.get("device_assignment") if isinstance(result, dict) else None
            binding = binding or data.get("device_assignment")
            if (status == "unknown" and isinstance(result, dict)
                    and result.get("printer_prepare_status") == "not_dispatched"):
                from agents.specimen.agent import SpecimenMakingAgent
                tool = result.get("tool_result") or {}
                evaluation = result.get("experiment_evaluation") or {}
                if (tool.get("published") is False and tool.get("dispatch_receipt")
                        and evaluation.get("bridge_result") == tool
                        and SpecimenMakingAgent._printer_not_dispatched(
                            self.state, self.row["specimen_id"], evaluation, tool)):
                    status = "refused"
                    binding = tool["device_assignment"]
                    detail.update(not_dispatched=True, failure_code=tool.get("failure_code"))
            if isinstance(binding, dict):
                detail.update({k: binding.get(k) for k in ("station","printer_profile_id","revision")})
        if (self.ticket and self.ticket["operation"] == "remove" and status == "unknown"
                and data.get("utm_clear_execution") == self.state.run_metadata.get("utm_clear_execution")):
            from experiments.task_admission import declined
            if declined(self.state):
                status = "refused"
                receipt = self.state.run_metadata["mtc_clear_execution"]["receipt"]
                detail.update(not_dispatched=True, failure_code=receipt["failure_code"])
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


def retain_progress(state, run, phase, *, event=None):
    """One durable Live cursor. It is evidence, never an authorization to dispatch."""
    import logging
    import tempfile
    from pathlib import Path

    try:
        if getattr(state.mode, "value", state.mode) != "live":
            return
        run = Path(run)
        if run.name != state.run_id or run.is_symlink() or not run.is_dir():
            return
        folder = run / "runtime"
        if folder.is_symlink():
            return
        folder.mkdir(mode=0o700, exist_ok=True)
        meta = state.run_metadata
        spec = state.current_experiment_spec
        record = event if event is not None else meta.get("workcell") or {}
        if record.get("run_id") != run.name or not record.get("id"):
            return
        # The concurrent printer cannot replace the recovery cursor of the
        # specimen on the press. Both lanes still append full step receipts.
        path = folder / ("printer-progress.json" if meta.get("_workcell_printer_lane") else "live-progress.json")
        if path.is_symlink():
            return
        active = {k:record.get(k) for k in ("id","stage","operation","status","loop_id","specimen_id","execution_id","at")}
        previous = None
        if path.is_file():
            prior = json.loads(path.read_bytes())
            if prior["run_id"] != run.name or prior["experiment_id"] != state.experiment_id:
                return
            if phase in ("transition", "cancelled") and prior["step"]["id"] != record["id"]:
                return
            if phase == "receipt" and record["status"] not in {"running","held"} and prior["step"]["id"] != record["id"]:
                return
            if prior["step"]["loop_id"] == record["loop_id"] and prior["step"]["specimen_id"] == record["specimen_id"]:
                previous = prior["last_completed"]
        if record["status"] == "completed":
            previous = active
        if state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested or meta.get("active_safety_sources"):
            phase = "stopped"
        body = dict(schema="live_progress.v1", run_id=run.name, experiment_id=state.experiment_id,
                    stage=state.stage.value, phase=phase, step=active, last_completed=previous,
                    test_no=(spec.get("qm100t_trial") or {}).get("test_no"),
                    total_cycles=(meta.get("planning_cycle_contract") or {}).get("total_cycles"),
                    updated_at=datetime.now(timezone.utc).isoformat())
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".progress-", delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(json.dumps(body, allow_nan=False).encode())
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
        fd = os.open(folder, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except (OSError, TypeError, ValueError, AttributeError, KeyError, OverflowError):
        logging.getLogger(__name__).warning("Live progress could not be persisted", exc_info=True)
