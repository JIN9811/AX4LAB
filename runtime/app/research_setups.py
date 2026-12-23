"""Named research inputs shared by Live sessions. A load only creates a planning draft."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app import experiment_library, planning_printer, planning_recovery, planning_schedule, planning_trial, setup_inputs
from app.device_selection import ensure_idle, local
from app.planning_dialogue import EXISTING_INPUTS, PREFIX, dialogue_for, missing_inputs, validate_research_value
from orchestrator.approval_binding import fingerprint
from orchestrator.experimental_setup import SetupConflict, SetupValidationError
from utils.gyroid_contract import parameter_space, validate_candidate
from workspaces.design.agent_inputs import is_catalog_input, resolve_agent_inputs

BASE = "/api/planning/setups"


class Save(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    scope: str = Field(pattern=r"^[0-9a-f]{64}$")


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: str = Field(pattern=r"^[0-9a-f]{64}$")
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class Load(Reference):
    current_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


def _db(owner):
    root = Path(owner._paths.memory_root) / "private_live_chat"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    connection = sqlite3.connect(root / "setups.sqlite3", timeout=2)
    connection.execute("""CREATE TABLE IF NOT EXISTS research_setup (
        id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, payload TEXT NOT NULL, digest TEXT NOT NULL)""")
    return connection


def _decode(row):
    payload, digest = row
    try:
        doc = json.loads(payload)
    except (TypeError, ValueError) as exc:
        raise HTTPException(409, "The stored setup is unreadable.") from exc
    if (not isinstance(doc, dict) or doc.get("schema") != "ax4lab.research_setup.v1"
            or fingerprint(doc) != digest):
        raise HTTPException(409, "The saved setup has changed. Check the original plan.")
    return {**doc, "digest": digest}


def _current(owner):
    try:
        owner.restore_live_research(None)
    except SetupConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    snapshot = owner._setup_store().snapshot()
    fields = {}
    pending = owner._planning_pending_request() or {}
    if pending.get("kind") == "conversation":
        fields = pending.get("request", {}).get("agreed_inputs") or {}
    if not fields:
        for block in snapshot["blocks"]:
            topic = block["topic_key"]
            if topic.startswith(PREFIX):
                key = topic[len(PREFIX):]
                value = block["draft_values"].get(key)
                if value is not None:
                    fields[key] = deepcopy(value)
    binding = experiment_library.current()
    try:
        details = setup_inputs.snapshot(owner, snapshot["blocks"])
    except (SetupConflict, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    scope = fingerprint([owner._state.run_id, owner._planning_session_id, owner._state.stage.value,
                         owner._state.mode.value, owner._state.loop_count, snapshot["revision"],
                         pending.get("pending_id"), fields, binding, details])
    return scope, fields, binding, details


def _validated(owner, fields, details):
    """Accept only research fields owned by this installation, with pinned design identities."""
    if not fields:
        if details.get("owner_inputs") or details.get("pinned"):
            return {}
        raise ValueError("Choose an experiment or enter inputs in Chat or Experimental Setup before saving.")
    existing = fields.get("existing_specimen") is True
    allowed = EXISTING_INPUTS if existing else dialogue_for(owner).fields()
    for key, value in fields.items():
        if key in (planning_printer.KEY, planning_trial.KEY):
            continue
        descriptor = allowed.get(key)
        if not descriptor:
            raise ValueError(f"Review the unavailable research input {key}.")
        validate_research_value(key, value, descriptor)
    planning_printer.requested(owner, fields)
    planning_trial.requested(fields)
    if not existing:
        planning_schedule.requested(fields)
        if "specimen_series" in fields:
            from workspaces.design.series import pin
            if not 2 <= len(fields["specimen_series"]) <= 100:
                raise ValueError("Review the ordered list of catalog specimens.")
            if ("specimen_size_mm" in fields and
                    pin(fields, owner._paths.memory_root)["specimen_series"] != fields["specimen_series"]):
                raise ValueError("Review the series and its design revisions again.")
        elif is_catalog_input(fields):
            resolved = resolve_agent_inputs(fields, memory_root=owner._paths.memory_root)
            if "design_profile_id" in fields and fields.get("design_profile_revision") != resolved["design_profile_revision"]:
                raise ValueError("Review the Design Workspace revision again.")
        else:
            parameter_space(fields)
            validate_candidate(fields)
    return deepcopy(fields)


def _open(owner, doc):
    """Use the same revision checks and graph compiler as Run Control."""
    from app import main
    ensure_idle(owner)
    if not experiment_library._switchable(owner):
        raise HTTPException(409, "Finish or recover the current experiment before opening a new draft.")
    planning_recovery.ensure_current_writer(owner)
    graph, row = experiment_library.checked(doc["experiment"])
    if row["review_only"]:
        raise HTTPException(409, "Open the original route review to use this experiment.")
    setup_inputs.validate(owner, graph, doc)
    fields = _validated(owner, doc["inputs"], doc)
    compiler = main._runtime_graph_compiler(graph)
    if compiler.validate():
        raise HTTPException(409, "Check the selected graph and installed modules in Runtime IDE.")
    compiler.compile()
    # Keep the built-in Live workflow unpinned only when both sessions use it.
    # A selected package must retain Run Control's exact revision and admission.
    reference = doc["experiment"]
    if (not doc["pinned"] and not getattr(owner, "_experiment_selection", None)
            and owner._active_graph_id == graph.id == "atr_closed_loop" and owner._active_graph_config() == graph):
        reference = None
    mode = planning_recovery.planning_mode()
    owner.select_experiment(graph, main._graph_config_path(graph.id), reference, row["graph_digest"])
    owner._selected_experiment_name = row["name"]
    owner._state.mode = mode
    return fields


async def _populate(owner, doc, fields):
    dialogue = dialogue_for(owner)
    persist = planning_recovery.start_turn(dialogue)
    store = owner._setup_store()
    for row in doc.get("owner_inputs", []):
        key = row["topic"]
        block = store.ensure_block(key, row["owners"], {key: None})["block"]
        store.propose(block["block_id"], block["revision"], {key: deepcopy(row["value"])}, str(uuid4()))
    for key, value in fields.items():
        block = store.ensure_block(PREFIX + key, owner._deps.orchestrator_agent_name, {key: None})["block"]
        store.propose(block["block_id"], block["revision"], {key: value}, str(uuid4()))
    missing = missing_inputs(fields)
    name = doc["name"]
    answer = f"‘{name}’ 조건을 새 실험 초안에 불러왔습니다. "
    answer += ("추가로 필요한 항목은 " + ", ".join(missing) + "입니다." if missing else
               "조건을 수정하거나 실험 계획 검토를 요청해 주세요.")
    if doc.get("owner_inputs"):
        answer += " Experimental Setup에서 불러온 초안을 검토해 주세요. 이전 승인은 이월되지 않습니다."
    if doc.get("review_required"):
        answer += " 장비별 설정은 다시 확인해 주세요."
    if doc.get("updated_binding"):
        answer += " 실험 장비와 경로는 현재 선택을 기준으로 다시 검토합니다."
    dialogue.language = "ko"
    dialogue.pending = {"kind": "conversation", "pending_id": str(uuid4()), "purpose": "provide_inputs",
                        "description": answer, "request": {"agreed_inputs": fields, "saved_setup_id": doc["id"]}}
    owner._record_planning_message({"role": "operator", "content": f"실험 셋업 불러오기 · {name}",
                                    "conversation_input": True, "setup_id": doc["id"]})
    await owner._append_planning_message({"role": "orchestrator", "content": answer, "ok": True,
                                          "requires_design_inputs": bool(missing), "setup_id": doc["id"]})
    await owner.emit_runtime_event(event_type="planning_setup_changed", message="Saved inputs loaded.",
                                   payload={"setup": owner._planning_setup_projection(), "setup_id": doc["id"]})
    if persist:
        planning_recovery.finish_turn(dialogue, consumed=False)
    owner._planning_bootstrapped = True


def register(router, get_owner):
    @router.get(BASE)
    async def index(request: Request, response: Response):
        local(request)
        response.headers["Cache-Control"] = "no-store"
        owner = get_owner()
        scope, fields, binding, details = _current(owner)
        rows, unavailable = [], 0
        with closing(_db(owner)) as db:
            for row in db.execute("SELECT payload,digest FROM research_setup ORDER BY rowid DESC"):
                try:
                    rows.append(_decode(row))
                except HTTPException:
                    unavailable += 1
        return {"ok": True, "scope": scope, "experiment": binding, "current": fields, "setups": rows,
                "planning_session_id": owner._planning_session_id, "unavailable": unavailable, "details": details}

    @router.post(BASE)
    async def save_setup(request: Request, command: Save):
        local(request)
        owner = get_owner()
        scope, fields, binding, details = _current(owner)
        if scope != command.scope or owner._planning_request_lock.locked():
            raise HTTPException(409, "Research inputs changed. Refresh before saving.")
        if not command.name.isprintable():
            raise HTTPException(422, "Use a single line for the setup name.")
        try:
            graph, row = experiment_library.checked(binding)
            if row["review_only"]:
                raise HTTPException(409, "Open the original route review to use this experiment.")
            setup_inputs.validate(owner, graph, details)
            fields = _validated(owner, fields, details)
            doc = {"schema": "ax4lab.research_setup.v1", "id": str(uuid4()), "name": command.name,
                   **details, "saved_at": datetime.now(timezone.utc).isoformat(), "experiment": binding, "inputs": fields}
            digest = fingerprint(doc)
            with closing(_db(owner)) as db, db:
                db.execute("INSERT INTO research_setup VALUES(?,?,?,?)",
                           (doc["id"], command.name, json.dumps(doc, ensure_ascii=False), digest))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "An existing setup has this name. Enter a new name.") from exc
        except (ValueError, SetupValidationError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"ok": True, "setup": {**doc, "digest": digest}, "non_actuating": True}

    @router.post(BASE + "/{setup_id}/remove")
    async def remove_setup(request: Request, setup_id: UUID, command: Reference):
        local(request)
        if _current(get_owner())[0] != command.scope:
            raise HTTPException(409, "The active session changed. Refresh the list.")
        with closing(_db(get_owner())) as db, db:
            row = db.execute("DELETE FROM research_setup WHERE id=? AND digest=?", (str(setup_id), command.digest))
            if row.rowcount != 1:
                raise HTTPException(409, "Review the selected setup again.")
        return {"ok": True, "non_actuating": True}

    @router.post(BASE + "/{setup_id}/load")
    async def load_setup(request: Request, setup_id: UUID, command: Load):
        local(request)
        owner = get_owner()
        ensure_idle(owner)
        scope, _, current, _ = _current(owner)
        if scope != command.scope:
            raise HTTPException(409, "The active session changed. Refresh the list.")
        with closing(_db(owner)) as db:
            row = db.execute("SELECT payload,digest FROM research_setup WHERE id=?", (str(setup_id),)).fetchone()
        if not row:
            raise HTTPException(404, "Saved setup not found.")
        doc = _decode(row)
        if doc["digest"] != command.digest or doc["id"] != str(setup_id):
            raise HTTPException(409, "Review the selected setup again.")
        if command.current_revision is not None:
            # Carry only the inputs onto the explicitly selected revision of the
            # same experiment. Validate the graph and each pinned input again.
            if (current["id"] != doc["experiment"]["id"] or current["revision"] != command.current_revision
                    or current == doc["experiment"]):
                raise HTTPException(409, "Review the current experiment and device choices again.")
            doc = {**doc, "experiment": current, "updated_binding": True,
                   "pinned": bool(getattr(owner, "_experiment_selection", None))}
        try:
            fields = _open(owner, doc)
            async with owner._planning_request_lock:
                await _populate(owner, doc, fields)
        except (SetupConflict, SetupValidationError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True, "planning_session_id": owner._planning_session_id,
                "experiment": doc["experiment"], "non_actuating": True}
