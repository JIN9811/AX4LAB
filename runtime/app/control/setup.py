"""Bind an experiment setup to its verified owner and scope."""

from __future__ import annotations

import hashlib
import json
import math
import re
from itertools import islice
from pathlib import Path
from typing import Any
from copy import deepcopy
from agents.base_agent import AgentContext
from agents.execution_graph import EXECUTION_TRACE_SCHEMA
from agents.harness.projection import current_task_event_payload, task_event_type
from agents.core.orchestrator.capabilities import OwnerCatalog
from app.planning_setup import project_setup
from orchestrator.experimental_setup import SetupStore, SetupConflict, SetupValidationError
from orchestrator.setup_application import SetupApplication, pending_setup_blocks
from orchestrator.settings_setup import settings_catalog
from graphs import load_graph_config, load_module_config
from graphs.review_catalog import module_snapshot
from orchestrator.langgraph_runtime import ModuleRuntimeContext
from orchestrator.state import Mode, Stage
from app.control.contracts import (
    PLANNING_TRANSCRIPT_MAX_PAGE_LIMIT,
    PLANNING_TRANSCRIPT_PAGE_LIMIT,
    _DISPLAY_OWNER_CATALOG,
)


def _number(value):
    # JSON numbers read by the browser. Keep booleans distinct from numeric zero.
    return (type(value) is float and math.isfinite(value)
            or type(value) is int and value.bit_length() <= 53)


def _vector(value):
    return isinstance(value, list) and len(value) == 3 and all(_number(n) for n in value)


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,191}", value)


def _display_geometry(request):
    """Select public fields of a normalized geometry request without loading providers."""
    fields = ("schema", "module_id", "geometry_id", "provider_version", "representation", "quality")
    result = {k:request[k] for k in fields if _identifier(request.get(k))}
    for key in ("specimen_size_mm", "orientation_deg"):
        if _vector(request.get(key)):
            result[key] = request[key]
    for key in ("seed", "resolution", "boundary_cleanup"):
        if key in request and (request[key] is None or type(request[key]) is bool or _number(request[key])):
            result[key] = request[key]
    values = request.get("parameters")
    if isinstance(values, dict):
        params = {}
        for name, value in islice(values.items(), 64):
            if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name):
                continue
            # Catalog dimensions may be three-axis vectors. Only enum parameters need text.
            if (_number(value) or type(value) is bool or _vector(value)
                    or name.endswith(("_mode", "_family")) and _identifier(value)):
                params[name] = value
        result["parameters"] = params
    return result


def _current_plan_card(state, summary):
    """Enrich only the current GUI card, never transcript entries or executable state."""
    spec = state.current_experiment_spec
    if (not isinstance(spec, dict) or spec.get("run_id", state.run_id) != state.run_id
            or spec.get("experiment_id", state.experiment_id) != state.experiment_id):
        return {}
    card = dict(summary)
    for key in ("geometry_role", "material", "geometry_type"):
        value = spec.get(key)
        if isinstance(value, str) and re.fullmatch(r"[\w][\w .+()-]{0,95}", value):
            card[key] = value
        else:
            card.pop(key, None)
    if type(spec.get("existing_specimen")) is bool:
        card["existing_specimen"] = spec["existing_specimen"]
    if not _vector(spec.get("specimen_size_mm")):
        card.pop("specimen_size_mm", None)
    request = card.pop("geometry_request", None)
    if isinstance(request, dict):
        card["geometry_request"] = _display_geometry(request)
    # The design owner also records the locked request in the evaluation.
    evaluation = card.get("design_evaluation")
    locks = evaluation.get("locked_parameters") if isinstance(evaluation, dict) else None
    if isinstance(locks, dict) and isinstance(locks.get("geometry_request"), dict):
        locked = dict(locks, geometry_request=_display_geometry(locks["geometry_request"]))
        card["design_evaluation"] = dict(evaluation, locked_parameters=locked)
    trial = spec.get("qm100t_trial")
    method = trial.get("parameters") if isinstance(trial, dict) else None
    if isinstance(method, dict):
        names = ("x_mm", "y_mm", "z_mm", "speed_mm_min", "end_displacement_mm", "load_range_kgf")
        params = {key:method[key] for key in names if _number(method.get(key))}
        if params:
            card["qm100t_trial"] = {"parameters":params}
    rid, sid = state.run_id, spec.get("specimen_id")
    if _identifier(rid) and _identifier(sid):
        root = f"/api/runs/{rid}/artifact-file"
        base = f"{root}/design_geometry/{sid}/"
        for key in ("preview_image_url", "viewer_capture_url", "capture_image_url"):
            url = spec.get(key)
            if isinstance(url, str) and (url in (f"/api/planning/artifacts/{rid}/{sid}/specimen_preview.png",
                                                 f"{root}/planning/{sid}/specimen_preview.png",
                                                 f"{root}/specimens/{sid}/viewer_capture.png")
                    or url.startswith(base) and re.fullmatch(r"final-[a-f0-9]{32}/preview\.png", url[len(base):])):
                card["preview_image_url"] = url
                break
    return card


class PlanningSetup:
    def _planning_transcript_path(self) -> Path:
        """Return the append-only Live GUI transcript file for this run."""
        return getattr(self, "_canonical_planning_transcript_path", self._logger_bundle.run_dir / "live_planning_transcript.jsonl")

    def _setup_store(self) -> SetupStore:
        """Canonical session store, retained across execution logger/state reset.

        Task6 callers bind the server planning session before using this factory.
        The store remains alongside the originating session transcript, not a
        browser's supplied ID or a newly allocated execution directory.
        """
        session = self._planning_session_id or self._state.active_session_id
        if self._planning_session_id is None:
            self._planning_session_id = session
        cached = getattr(self, "_experimental_setup_store", None)
        if cached is not None and getattr(self, "_experimental_setup_session", None) == session:
            return cached
        self._planning_transcript_path().parent.mkdir(parents=True, exist_ok=True)
        store = SetupStore(self._planning_transcript_path().parent, session)
        self._canonical_planning_transcript_path = self._planning_transcript_path()
        self._experimental_setup_store = store
        self._experimental_setup_session = session
        return store

    def _capture_pending_setup(self) -> tuple[SetupStore | None, list[str]]:
        store = getattr(self, "_experimental_setup_store", None)
        if store is None:
            return None, []
        return store, [b["confirmed_proposal_id"] for b in pending_setup_blocks(store.snapshot())]

    def _retained_setup_hold(self) -> dict | None:
        """Keep failed-run inputs available for readback; a retry is not reapproval."""
        snapshot = self._state.run_metadata.get("experimental_setup_snapshot", {})
        admission = snapshot.get("admission", {})
        store = getattr(self, "_experimental_setup_store", None)
        if admission.get("status") != "blocked" or store is None:
            return None
        current_ids = {block.get("confirmed_proposal_id") for block in store.snapshot()["blocks"]}
        if set(admission.get("proposal_ids", [])) <= current_ids:
            return deepcopy(snapshot)
        return None

    async def _setup_admission_rejection(self, snapshot: dict | None) -> dict | None:
        if not snapshot or snapshot.get("admission", {}).get("status") == "admitted":
            return None
        message = "Experimental Setup is on hold. Review stale settings or owner readback, then explicitly confirm any revised proposal. No new work was started."
        await self._append_planning_message({"role": "orchestrator", "content": message, "ok": False})
        return {"ok": False, "status": "blocked", "failure_code": "SETUP_ADMISSION_REQUIRED",
                "message": message, "setup_admission": deepcopy(snapshot["admission"]),
                "session": self.planning_snapshot()}

    def _planning_setup_catalog(self) -> OwnerCatalog:
        display_scope = _DISPLAY_OWNER_CATALOG.get()
        if display_scope is not None and display_scope[0] is self:
            return display_scope[1]
        graph = load_graph_config(self._active_graph_config_path or self._paths.runtime_root / "graphs/configs/atr_closed_loop.yaml")
        # Freeze only this resolution so describe/readback can share bindings.
        # The next call (including after a model await) reads current graph files.
        catalog = OwnerCatalog(self._deps.agent_registry, graph,
                               graph_root=self._active_graph_module_root()).snapshot()
        return settings_catalog(self, catalog)

    def _planning_setup_projection(self) -> dict:
        catalog = self._planning_setup_catalog()
        # This synchronous display operation already resolved active membership.
        # Owner readbacks must use that same resolution, not parse every linked
        # YAML again for each registry lookup. Never cache across calls/awaits.
        token = _DISPLAY_OWNER_CATALOG.set((self, catalog))
        try:
            projection = project_setup(self._setup_store(), catalog, self._state, self._deps.agent_context)
        finally:
            _DISPLAY_OWNER_CATALOG.reset(token)
        from app.planning_dialogue import PREFIX
        # Projection already resolved active graph membership; avoid reading
        # every linked module a second time through the activation callback.
        active_owners = {row["owner"] for row in projection["owners"]} & set(self._deps.agent_registry.names())
        for block in projection["blocks"]:
            # Owner readback seeds are editing capabilities, not a user contract.
            # Retain them for proposal routing, but never present them as Current
            # before the user supplies inputs or an experiment is bound.
            block["internal_default_only"] = (
                not self._state.current_experiment_spec
                and not block["topic_key"].startswith(PREFIX)
                and not block.get("proposal_ids")
                and not block.get("current_draft_proposal_id")
                and not block.get("confirmed_proposal_id")
            )
            if block["topic_key"].startswith(PREFIX):
                active = all(owner in active_owners for owner in block["owners"])
                block.update(active=active, editable=active and not (self._planning_handoff_active() or bool(self._run_task and not self._run_task.done())), conversation_input=True,
                    title=block["topic_key"][len(PREFIX):].replace("_", " ").capitalize(),
                    readonly_reason="Research inputs are reviewed in Chat before execution.")
        projection["session_id"] = self._planning_session_id
        # Read-only comparison: never label a draft as the applied run contract.
        spec = self._state.current_experiment_spec or {}
        projection["current_run_values"] = ({"goal": self._state.active_goal, **{
            key: deepcopy(spec[key]) for key in ("material", "specimen_size_mm", "geometry_type",
                "objective_type", "objective_direction", "cell_size_bounds_mm", "wall_thickness_bounds_mm",
                "fdm_min_wall_thickness_mm") if key in spec}} if spec else {})
        return projection

    async def planning_setup_action(self, action: dict) -> dict:
        if isinstance(action, dict) and action.get("action") == "propose_reviewed":
            from app.planning_setup import propose_reviewed
            return propose_reviewed(self, action)
        required = {"action", "proposal_id", "expected_revision", "request_id", "session_id", "target"}
        if (not isinstance(action, dict) or set(action) != required or action["action"] not in {"confirm", "discard"}
                or action["target"] != "next_run" or type(action["expected_revision"]) is not int
                or action["expected_revision"] < 1
                or any(not isinstance(action[key], str) or not action[key].strip() for key in ("proposal_id", "request_id", "session_id"))):
            raise SetupValidationError("Invalid next-run setup action")
        if not self._planning_session_id or action["session_id"] != self._planning_session_id:
            raise PermissionError("Use the canonical server planning session")
        store = self._setup_store()
        projection = self._planning_setup_projection()
        proposal = store.proposal(action["proposal_id"])
        block = next(b for b in projection["blocks"] if b["block_id"] == proposal["block_id"])
        if block.get("conversation_input"):
            raise SetupValidationError("Review research inputs in Chat; block actions cannot start or approve an experiment")
        # An interrupted local review may leave an unconfirmed draft. Discard
        # is revision-checked by the store and never grants confirmation.
        if not block["active"] or (not block["editable"] and action["action"] != "discard"):
            raise SetupValidationError("Setup owner is inactive or requires a local settings review")
        if action["action"] == "discard":
            store.discard(action["proposal_id"], action["expected_revision"], action["request_id"])
            message = "Draft discarded. No run was started."
        else:
            result = await SetupApplication(store, self._planning_setup_catalog()).confirm(
                action["proposal_id"], action["expected_revision"], action["request_id"], self._state)
            message = "Setup confirmed for the next new run. No run was started."
            if result.get("requires_confirmation"):
                message = "Owner-normalized values are shown in a new draft. Review and confirm again."
        setup = self._planning_setup_projection()
        await self.emit_runtime_event(event_type="planning_setup_changed", message=message, payload={"setup": setup})
        return {"ok": True, "setup": setup, "message": message}

    def _planning_module_approval(self) -> dict | None:
        state = self._state
        if not state.is_paused:
            return None
        blocked = state.run_metadata.get("approval_blocked_stage") or {}
        records = state.run_metadata.get("runtime_approvals") or {}
        gate = records.get(blocked.get("gate_key"))
        if (not gate or gate.get("source") != "module_gate" or gate.get("status") != "pending"
                or gate.get("stage") != state.stage.value or gate.get("approval_id") != blocked.get("approval_id")
                or gate.get("binding", {}).get("run_id") != state.run_id):
            return None
        binding = gate["binding"]
        return {**{k: gate.get(k, "") for k in ("approval_id", "stage", "title", "reason")},
                "binding": {k: binding[k] for k in ("goal", "graph_id", "graph_version", "graph_digest",
                                                    "vision_preparation") if k in binding}}

    def _planning_pending_request(self) -> dict | None:
        metadata = self._state.run_metadata
        refresh = metadata.get("orchestrator_observation_refresh", {})
        if refresh.get("status") == "waiting":
            return {"pending_id": refresh["held_checkpoint"], "kind": "refresh_observation",
                    "description": "Explicitly request a fresh observation for this held checkpoint; ordinary approval is insufficient.",
                    "options": ["Request a fresh observation", "Keep waiting"], "request": deepcopy(refresh)}
        boundary = metadata.get("orchestrator_planning_boundary", {})
        if boundary.get("status") == "deferred":
            return {"pending_id": boundary["task_id"], "kind": "planning_boundary",
                    "description": "Continue the held initial planning review without starting a new series.",
                    "options": ["Continue review", "Keep waiting"], "request": deepcopy(boundary)}
        specimen = metadata.get("pending_specimen_input")
        if not specimen:
            spec = self._state.current_experiment_spec
            if isinstance(spec, dict) and self._is_live_gui_test_handoff_spec(spec) and not self._specimen_printer_path(spec):
                # A server-owned generated specimen with a missing printer path
                # is a recoverable pending choice, not an arbitrary chat approval.
                specimen = {"type": "printer_test_path_choice", "specimen_id": spec.get("specimen_id"),
                    "candidate_id": spec.get("candidate_id"), "spec": deepcopy(spec),
                    "input_request": {"type": "printer_test_path_choice", "choices": ["virtual_bridge", "installed_printer", "physical_print"]}}
        if specimen:
            identity = hashlib.sha256(json.dumps(specimen, sort_keys=True, default=str).encode()).hexdigest()
            return {"pending_id": f"specimen:{identity}", "kind": "specimen", "description": "Reply to the current specimen/printer selection request.",
                    "request": deepcopy(specimen)}
        from orchestrator.operator_followups import checkpoint, review_question
        held = checkpoint(self._state)
        if held:
            record = (metadata.get("orchestrator_checkpoints") or {}).get(str(held)) or {}
            return {"pending_id": str(held), "kind": "runtime_boundary", "description": "Reply to this held runtime review.",
                    "request": review_question(record)}
        store = getattr(self, "_experimental_setup_store", None)
        drafts = [b for b in store.snapshot()["blocks"] if b.get("current_draft_proposal_id")
                  and not b["topic_key"].startswith(("conversation.input.", "settings."))] if store else []
        if len(drafts) == 1:
            block = drafts[0]
            return {"pending_id": block["current_draft_proposal_id"], "kind": "setup_proposal",
                    "description": "Confirm these draft values for the next new run only.", "request": deepcopy(block)}
        dialogue = getattr(self, "_research_dialogue", None)
        if dialogue and dialogue.session_id == self._planning_session_id:
            return deepcopy(dialogue.pending)
        return None

    def _planning_intake_scope(self) -> dict:
        store = getattr(self, "_experimental_setup_store", None)
        return {"run_id": self._state.run_id, "session_id": self._planning_session_id,
                "loop": self._state.loop_count, "stage": self._state.stage.value,
                "experiment_id": self._state.experiment_id, "paused": self._state.is_paused,
                "mode": self._state.mode.value, "goal": self._state.active_goal,
                "specimen": deepcopy(self._state.current_experiment_spec),
                "running": bool(self._run_task and not self._run_task.done()) or self._planning_handoff_active(),
                "pending": self._planning_pending_request(),
                "stop_flags": [self._state.stop_requested, self._state.safe_stop_requested, self._state.emergency_stop_requested],
                "owners": self._planning_setup_catalog().describe(self._state, self._deps.agent_context),
                "stop": {key: deepcopy(value) for key, value in self._state.run_metadata.items() if "stop" in key or "emergency" in key},
                "setup_revision": store.snapshot()["revision"] if store else None}

    def _validate_setup_context(self, context: dict, session_id: str | None) -> dict:
        if session_id != self._planning_session_id:
            raise PermissionError("Use the canonical server planning session")
        if (not isinstance(context, dict) or set(context) != {"block_id", "revision"}
                or not isinstance(context["block_id"], str) or type(context["revision"]) is not int):
            raise SetupValidationError("setup_context requires block_id and integer revision")
        block = next((b for b in self._planning_setup_projection()["blocks"] if b["block_id"] == context["block_id"]), None)
        if block is None or not block["editable"]:
            raise SetupValidationError("Unknown or inactive setup block")
        if block["revision"] != context["revision"]:
            raise SetupConflict("Setup changed; refresh the proposal")
        return block

    def _run_owner_catalog(self) -> OwnerCatalog:
        """Pin graph-linked owners for this execution's existing runtime paths."""
        if getattr(self, "_owner_catalog_run_id", None) != self._state.run_id:
            graph = load_graph_config(self._active_graph_config_path or self._paths.runtime_root / "graphs/configs/atr_closed_loop.yaml")
            root = self._active_graph_module_root()
            self._execution_module_configs = module_snapshot(root / "modules", graph, loader=load_module_config)
            from policies.graph_review import reviewed_program
            self._execution_graph_review = reviewed_program(
                graph, self._execution_module_configs, getattr(self, "_graph_review_lookup", None)
            ) if self._state.mode == Mode.LIVE else {}
            self._execution_owner_catalog = OwnerCatalog(
                self._deps.agent_registry,
                graph,
                graph_root=root,
            ).snapshot(module_configs=self._execution_module_configs)
            self._execution_orchestrator_settings = {}
            self._execution_owner_modules = {}
            for module in self._execution_module_configs.values():
                handler = str(module.get("handler") or "").strip()
                if handler.startswith("agent."):
                    self._execution_owner_modules.setdefault(handler.removeprefix("agent."), deepcopy(module))
                if handler == f"agent.{self._deps.orchestrator_agent_name}":
                    self._execution_orchestrator_settings = deepcopy(module.get("decision_settings", {}))
            self._execution_owner_catalog = settings_catalog(self, self._execution_owner_catalog)
            self._owner_catalog_run_id = self._state.run_id
        return self._execution_owner_catalog

    async def _emit_agent_execution_event(self, event: dict[str, Any]) -> None:
        """Publish one redacted executable-module trace through controller events."""
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        kind = task_event_type(event)
        if kind:
            # Check ownership before the control plane can stamp a different run.
            payload = current_task_event_payload(event, self._state.run_id)
            if payload is None:
                return
        elif payload.get("schema") == EXECUTION_TRACE_SCHEMA and any(
            run and run != self._state.run_id for run in (event.get("run_id"), payload.get("run_id"))
        ):
            return  # A retired operation may still emit its final failure trace.
        if event.get("type") in {"agent.attention_requested", "design.candidate_ready"} and payload.get("run_id") != self._state.run_id:
            return
        status = str(payload.get("status") or "")
        await self._emit_control_event(
            kind or str(event.get("type") or "execution.trace"),
            f"{payload.get('module_id', 'module')} {payload.get('node_id', 'graph')}: {status}",
            deepcopy(payload),
            level="ERROR" if status == "failed" else "WARNING" if status == "cancelled" else "INFO",
        )

    def _execution_context_for_owner(self, agent_name: str, stage: Stage) -> AgentContext | ModuleRuntimeContext:
        """Return the run-pinned module config for planning-side owner calls."""
        from agents.module_discovery import bound_owner
        self._run_owner_catalog()
        module = getattr(self, "_execution_owner_modules", {}).get(agent_name)
        if not isinstance(module, dict) or not isinstance(self._deps.agent_context, AgentContext):
            return self._deps.agent_context
        return ModuleRuntimeContext(
            self._deps.agent_context,
            module,
            stage,
            state=self._state,
            execution_event_emitter=self._emit_agent_execution_event,
            is_current_state=lambda s: s is self._state,
            current_module=lambda: self._execution_owner_modules.get(agent_name),
            bound_owner=bound_owner(self._deps.agent_registry, agent_name),
        )

    async def _activate_captured_setup(self, store: SetupStore | None, proposal_ids: list[str]) -> dict | None:
        if store is None or not proposal_ids or self._state.mode == Mode.REPLAY:
            return
        current = [b["confirmed_proposal_id"] for b in pending_setup_blocks(store.snapshot())]
        if current != proposal_ids:
            raise SetupConflict("Pending setup changed across new-run reset")
        self._state.run_metadata["experimental_setup_source"] = {
            "session_id": self._experimental_setup_session, "proposal_ids": list(proposal_ids)}
        return await SetupApplication(store, self._run_owner_catalog()).activate_for_new_run(self._state)

    def planning_messages_page(
        self,
        *,
        session_id: str | None = None,
        before: int | None = None,
        limit: int = PLANNING_TRANSCRIPT_PAGE_LIMIT,
    ) -> dict[str, Any]:
        """Return a page of transcript messages without loading the full chat history."""
        self._bind_planning_session(session_id)
        self._ensure_planning_intro()
        self._ensure_orchestrator_supervisor_baseline()
        try:
            clean_limit = max(1, min(int(limit), PLANNING_TRANSCRIPT_MAX_PAGE_LIMIT))
        except (TypeError, ValueError):
            clean_limit = PLANNING_TRANSCRIPT_PAGE_LIMIT
        clean_before: int | None
        try:
            clean_before = int(before) if before is not None else None
        except (TypeError, ValueError):
            clean_before = None

        path = self._planning_transcript_path()
        records: list[dict[str, Any]] = []
        total = 0
        def visible(entry):
            scope = entry.get("attachment_scope")
            return scope is None or (session_id == self._planning_session_id and isinstance(scope, dict)
                                     and scope.get("session_id") == session_id and scope.get("run_id") == self._state.run_id)

        if path.exists():
            try:
                with path.open("r", encoding="utf-8") as handle:
                    for line_number, line in enumerate(handle):
                        raw = line.strip()
                        if not raw:
                            continue
                        try:
                            message = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(message, dict):
                            continue
                        index = int(message.get("transcript_index", line_number))
                        message["transcript_index"] = index
                        total = max(total, index + 1)
                        if not visible(message) or (clean_before is not None and index >= clean_before):
                            continue
                        records.append(message)
                        if len(records) > clean_limit:
                            del records[0]
            except OSError:
                records = [m for m in self._planning_messages if visible(m)][-clean_limit:]
                total = max(self._planning_message_total, len(records))
        else:
            records = [m for m in self._planning_messages if visible(m)][-clean_limit:]
            total = max(self._planning_message_total, len(records))
        self._planning_message_total = max(self._planning_message_total, total)
        first_index = int(records[0].get("transcript_index", 0)) if records else 0
        display_records = [self._compact_planning_message_for_display(record) for record in records]
        return {
            "messages": display_records,
            "message_total": total,
            "messages_loaded": len(records),
            "message_limit": clean_limit,
            "message_before": clean_before,
            "has_more_messages": bool(records and first_index > 0),
            "next_before": first_index if records and first_index > 0 else None,
            "transcript_path": str(path),
        }

    def _planning_state_payload(self) -> dict[str, Any]:
        """Return a compact state payload for high-frequency Live GUI refreshes."""
        view = self._ensure_orchestrator_supervisor_baseline()
        # Shallow references are used only synchronously, before any await.
        # Select the display fields first; model_dump of the full state used to
        # copy tens of MB of historical traces for every small UI response.
        from pydantic_core import to_jsonable_python
        state_json = dict(vars(view))
        state_json["agent_status"] = {
            key: value.model_dump(mode="json") if hasattr(value, "model_dump") else value
            for key, value in self._state.agent_status.items()
        }
        compact = self._compact_planning_state_for_display(state_json)
        compact["current_experiment_spec"] = _current_plan_card(view, compact["current_experiment_spec"])
        try:
            compact["setup"] = self._planning_setup_projection()
            step = self._state.run_metadata.get("workcell")
            if isinstance(step, dict) and step.get("run_id") == self._state.run_id:
                compact["setup"]["workcell"] = {k:step[k] for k in (
                    "stage", "operation", "status", "reason", "released", "resources", "specimen_id"
                ) if k in step}
        except Exception:
            # The next-run planning graph may be absent after restoring a run.
            # Keep display controls readable; setup actions still validate independently.
            compact["setup"] = {"status": "unavailable", "session_id": self._planning_session_id,
                                "revision": None, "owners": [], "blocks": [], "current_run_values": {}}
        compact["pending_request"] = self._planning_pending_request()
        if (self._state.stage == Stage.IDLE and not self._state.loop_count and not self._state.is_paused
                and not self._state.current_experiment_spec and not self._planning_handoff_active()
                and not (self._run_task and not self._run_task.done())):
            from app.setup_inputs import draft_card
            pending = compact["pending_request"] or {}
            dialogue = getattr(self, "_research_dialogue", None)
            if (pending.get("kind") == "setup_proposal" and dialogue
                    and dialogue.session_id == self._planning_session_id):
                pending = dialogue.pending
            if preview := draft_card(pending, compact["setup"], self._state.run_id):
                compact["research_draft"] = preview
        runtime_graph = self._state.run_metadata.get("runtime_graph") or {}
        applied = getattr(self, "_experiment_selection", None) or runtime_graph.get("experiment") or {}
        graph_id = applied.get("id") or runtime_graph.get("graph_id") or getattr(self, "_active_graph_id", "")
        if graph_id:
            name = getattr(self, "_selected_experiment_name", "") if getattr(self, "_experiment_selection", None) == applied else ""
            compact["selected_experiment"] = dict(id=graph_id, revision=applied.get("revision"),
                name=name or runtime_graph.get("graph_name") or ("AX4LAB Closed Loop" if graph_id == "atr_closed_loop" else graph_id))
        if self._state.run_metadata.get("rs_preparation_restore") and not getattr(self, "_pending_rs_fabrication", None):
            compact["rs_preparation_review_required"] = True
        if pipeline := self._state.run_metadata.get("specimen_pipeline"):
            compact["specimen_pipeline"] = {**pipeline, "items": [
                {k: v for k, v in item.items() if k != "catalog_observation"}
                for item in pipeline.get("items", [])]}
        from app.workcell_display import project as workcell_display
        if cell := workcell_display(self._state):
            compact["rs_workcell"] = cell
        if ((compact["pending_request"] or {}).get("purpose") == "route_design"
                or getattr(self, "_route_design_activity", None)):
            from app.route_conversation import projection as route_design_projection
            route_design_projection(self, compact)
        gate = self._planning_module_approval()
        if gate:
            compact["module_approval"] = gate
        # Detach the small result, preserving the existing JSON wire types.
        return to_jsonable_python(compact)
