"""Current idle research decision; transcript and scientific inputs remain in their own stores."""
from collections import deque
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid4

from logging_system.logger_factory import build_logger_bundle
from orchestrator.approval_binding import graph_config_digest
from orchestrator.experimental_setup import SetupConflict, SetupStore, SetupValidationError, atomic_write_json
from orchestrator.state import Mode, Stage


CHECKPOINT = ".live-research-review.json"


class ResearchRecoveryConflict(SetupConflict):
    """The shared Live decision cannot be safely recovered or submitted."""


def _read(path):
    try:
        with path.open(encoding="utf-8") as stream:
            record = json.load(stream)
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as exc:
        raise ResearchRecoveryConflict("Cannot read the Live research checkpoint.") from exc
    if (not isinstance(record, dict) or record.get("version") != 1 or not isinstance(record.get("token"), str)
            or not isinstance(record.get("session_id"), str)
            or record.get("status") not in {"writing", "ready", "closed"}):
        raise ResearchRecoveryConflict("Invalid Live research checkpoint.")
    return record


@contextmanager
def _locked(path):
    with path.with_suffix(".lock").open("a+") as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        yield


def _replace(controller, status, fields=None, *, explicit_reset=False):
    path = controller._deps.run_root / CHECKPOINT
    token = getattr(controller, "_research_checkpoint_token", None)
    with _locked(path):
        old = _read(path)
        if not explicit_reset and old.get("token") != token:
            if not (token is None and old.get("status") == "closed"
                    and old.get("session_id") != controller._planning_session_id):
                raise ResearchRecoveryConflict("The research decision changed. Reload the current session.")
        if not explicit_reset and status == "writing" and old.get("status") == "writing":
            raise ResearchRecoveryConflict("An interrupted research turn requires an explicit new session.")
        if (status in {"writing", "ready"} and old.get("status") in {"ready", "writing"}
                and old.get("review_mode", "live") != controller._state.mode.value):
            raise ResearchRecoveryConflict("The pending review belongs to a different execution mode.")
        if status == "writing" and old.get("status") == "closed" and old.get("session_id") == controller._planning_session_id:
            raise ResearchRecoveryConflict("The prior research decision is closed.")
        if status == "writing" and old.get("status") == "ready" and getattr(controller, "_restored_research_pending_id", None):
            if not journal_matches(controller._logger_bundle.json_log_path, old):
                raise ResearchRecoveryConflict("The restored research evidence changed before submission.")
            with controller._planning_transcript_path().open("rb") as stream:
                if _verify_recorded_turn(stream, old) != controller._planning_message_total:
                    raise ResearchRecoveryConflict("The restored conversation changed in another session.")
        if status == "closed" and old.get("status") == "closed":
            controller._research_checkpoint_token = old["token"]
            return
        record = {"version":1, "token":str(uuid4()), "status":status,
                  "session_id":controller._planning_session_id or old["session_id"], **(fields or {})}
        if status in {"writing", "ready"} and controller._state.mode == Mode.TEST:
            record["review_mode"] = "test"
        try:
            atomic_write_json(path, record)
        except OSError as exc:
            raise ResearchRecoveryConflict("Could not persist the Live research decision.") from exc
        controller._research_checkpoint_token = record["token"]


def verify_measurement_confirmation(controller, pending):
    record = _read(controller._deps.run_root / CHECKPOINT)
    state = controller._state
    if (record.get("status") != "ready" or record.get("token") != getattr(controller, "_research_checkpoint_token", None)
            or (record.get("run_id"), record.get("experiment_id"), record.get("active_session_id")) !=
               (state.run_id, state.experiment_id, state.active_session_id)
            or record.get("review_mode", "live") != state.mode.value
            or record.get("session_id") != controller._planning_session_id or record.get("pending") != pending):
        raise ResearchRecoveryConflict("The measurement review checkpoint requires reconciliation.")


def ensure_current_writer(controller):
    """A new draft may replace only the displayed decision, never another writer's checkpoint."""
    path = controller._deps.run_root / CHECKPOINT
    with _locked(path):
        record = _read(path)
        if record.get("status") == "writing" or (record.get("status") == "ready"
                and record["token"] != getattr(controller, "_research_checkpoint_token", None)):
            raise ResearchRecoveryConflict("The research decision changed. Reload the current session.")


def close_review(controller, *, reset=False):
    if getattr(controller, "_research_checkpoint_token", None) or (reset and (controller._deps.run_root / CHECKPOINT).exists()):
        _replace(controller, "closed", explicit_reset=reset)


def _idle_for_research(c):
    state = c._state
    return state.stage == Stage.IDLE and not (state.is_paused
            or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested
            or (c._run_task and not c._run_task.done()) or c._planning_handoff_active()
            or state.run_metadata.get("active_safety_sources") or state.run_metadata.get("runtime_approvals")
            or c._test_scenario.active)


def _require_test_review():
    from experiments.disconnected_lab import require_disconnected_review
    try:
        require_disconnected_review()
    except (ValueError, RuntimeError, OSError) as exc:
        raise ResearchRecoveryConflict("Test route review requires a device-disconnected workspace.") from exc


def planning_mode():
    if os.environ.get("AX4LAB_DISCONNECTED_LAB") == "1":
        _require_test_review()
        return Mode.TEST
    return Mode.LIVE


def start_turn(dialogue, *, consuming=False, route_review=False):
    c = dialogue.controller
    disconnected = route_review and c._state.mode == Mode.TEST
    if disconnected:
        _require_test_review()
    if (c._state.mode != Mode.LIVE and not disconnected) or not _idle_for_research(c) or dialogue.test_policy or dialogue.test_bo_defaults:
        if consuming and getattr(c, "_restored_research_pending_id", None):
            raise ResearchRecoveryConflict("The restored decision no longer belongs to an idle research session.")
        close_review(c)
        return False
    # Invalidate the old consent before either store, the transcript, or an owner can change.
    _replace(c, "writing")
    return True


def finish_turn(dialogue, *, consumed):
    c = dialogue.controller
    path = c._planning_transcript_path()
    # The legacy append path can retain a message only in memory after a disk error.
    # Consent requires both messages from this turn to have reached the transcript.
    pair = c._planning_messages[-2:]
    if ([m.get("role") for m in pair] != ["operator", "orchestrator"]
            or pair[-1].get("transcript_index") != c._planning_message_total - 1):
        raise ResearchRecoveryConflict("Incomplete Live research transcript.")
    encoded = "".join(json.dumps(m, ensure_ascii=False, default=str) + "\n" for m in pair).encode("utf-8")
    with path.open("rb") as stream:
        transcript_bytes = os.fstat(stream.fileno()).st_size
        stream.seek(max(0, transcript_bytes - len(encoded)))
        if stream.read(len(encoded)) != encoded:
            raise ResearchRecoveryConflict("Live transcript write was interrupted.")
    if consumed:
        close_review(c)
        return
    _replace(c, "ready", {
        "run_id":c._state.run_id, "experiment_id":c._state.experiment_id,
        "active_session_id":c._state.active_session_id, "goal":c._state.active_goal,
        "experiment_selection":getattr(c, "_experiment_selection", None),
        "origin":str(path.parent.relative_to(c._deps.run_root)), "setup_revision":c._setup_store().revision(),
        "message_total":c._planning_message_total, "transcript_bytes":transcript_bytes,
        "turn_bytes":len(encoded), "turn_sha256":sha256(encoded).hexdigest(),
        "journal_end":_journal_end(c._logger_bundle.json_log_path),
        "pending":dialogue.pending, "language":dialogue.language})


def _prefix_digest(stream, size):
    digest = sha256()
    last = b""
    while size > 0:
        chunk = stream.read(min(size, 128 * 1024))
        if not chunk:
            return None
        digest.update(chunk)
        size -= len(chunk)
        last = chunk[-1:]
    return digest.hexdigest() if last == b"\n" else None


def _journal_end(path):
    # An intervening controller event can be a hold, dispatch, or a new approval.
    # Do not infer continued admission from a newer or incomplete journal.
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        digest = _prefix_digest(stream, size)
        if not digest or os.fstat(stream.fileno()).st_size != size:
            raise ResearchRecoveryConflict("Incomplete run journal. Reconciliation is required.")
    return [size, digest]


def display_only(event, payload):
    action = payload.get("action")
    return (action in ("chat_expanded", "chat_collapsed", "backend_opened")
            and event.get("event_type") == payload.get("runtime_event_type") == f"operator.report.{action}"
            and event.get("level") == "INFO" and payload.get("status") == "recorded"
            and payload.get("operator_source") == "live_gui")


def passive_printer_poll(event, payload):
    """Recognize the read-only monitor emitted by the printer status route."""
    if (event.get("level") != "INFO" or event.get("type", event.get("event_type")) != "tool.completed"
            or payload.get("runtime_event_type") != "tool.completed"
            or payload.get("workflow") != "printer_status_monitor"
            or payload.get("workspace") != "printer" or payload.get("tool") != "printer.status"
            or payload.get("agent") != "specimen_agent" or payload.get("status") != "COMMUNICATION_READY"
            or "hardware_alert" in payload or "runtime_artifacts" in payload):
        return False
    for name in ("result", "monitor_snapshot"):
        view = payload.get(name)
        if (not isinstance(view, dict) or view.get("ok") is not True
                or view.get("tool") != payload["tool"] or view.get("status") != payload["status"]
                or view.get("failure_code") or "hardware_alert" in view
                or any(view.get(key) for key in ("published", "motion_started", "will_publish"))):
            return False
    return True


def journal_matches(path, record):
    """Keep the exact checkpoint hash. Permit only passive display events after it."""
    offset, digest = record["journal_end"]
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if type(offset) is not int or not 0 < offset <= size or size - offset > 4 * 1024**2:
            return False
        if not isinstance(digest, str) or _prefix_digest(stream, offset) != digest:
            return False
        for line in stream:
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                return False
            if not line.endswith(b"\n") or not isinstance(event, dict):
                return False
            payload = event.get("payload")
            if (event.get("layer") != "system" or not isinstance(payload, dict)
                    or event.get("run_id") != record["run_id"]):
                return False
            if (event.get("event_type") == "tool.completed"
                    and payload.get("run_id", record["run_id"]) == record["run_id"]
                    and passive_printer_poll(event, payload)):
                continue
            if payload.get("run_id") != record["run_id"] or not display_only(event, payload):
                return False
        return stream.tell() == size == os.fstat(stream.fileno()).st_size


def _verify_recorded_turn(stream, record):
    size = os.fstat(stream.fileno()).st_size
    length = record["turn_bytes"]
    end = record["transcript_bytes"]
    if type(end) is not int or type(length) is not int or not 0 < length <= end <= size:
        raise ResearchRecoveryConflict("Live transcript changed after the last complete decision.")
    stream.seek(end - length)
    digest = sha256()
    while stream.tell() < end:
        chunk = stream.read(min(65536, end - stream.tell()))
        if not chunk:
            raise ResearchRecoveryConflict("Incomplete Live transcript.")
        digest.update(chunk)
    if digest.hexdigest() != record["turn_sha256"]:
        raise ResearchRecoveryConflict("The reviewed turn changed in the Live transcript.")
    # A failure before start_turn() appends a negative chat reply without
    # changing the ready checkpoint. Keep that history, never replay it or
    # derive a decision from it. A started handoff has no ready checkpoint.
    total = record["message_total"]
    if size == end:
        return total
    pending = record.get("pending") or {}
    if (record.get("status") != "ready" or pending.get("kind") != "conversation"
            or pending.get("purpose") not in {"provide_inputs", "run_review"}):
        raise ResearchRecoveryConflict("Live transcript changed after the last complete decision.")
    display = {"role", "content", "message_class", "surface", "visibility", "agent_id",
               "severity", "message_id", "transcript_index"}
    while stream.tell() < size:
        for role, key, value in (("operator", "conversation_input", True), ("orchestrator", "ok", False)):
            line = stream.readline()
            try:
                item = json.loads(line)
            except (ValueError, RecursionError) as exc:
                raise ResearchRecoveryConflict("Incomplete Live research transcript.") from exc
            if (not line.endswith(b"\n") or not isinstance(item, dict) or set(item) - display - {key}
                    or item.get("role") != role or item.get(key) is not value
                    or not isinstance(item.get("content"), str) or item.get("transcript_index") != total):
                raise ResearchRecoveryConflict("Live transcript changed after the last complete decision.")
            total += 1
    if stream.tell() != size or os.fstat(stream.fileno()).st_size != size:
        raise ResearchRecoveryConflict("Live transcript changed during recovery.")
    return total


def _recent_transcript(path, record, limit):
    tail = deque(maxlen=limit)
    with path.open("rb") as stream:
        total = _verify_recorded_turn(stream, record)
        stream.seek(0)
        count = 0
        for line in stream:
            message = json.loads(line)
            if not line.endswith(b"\n") or not isinstance(message, dict) or message.get("transcript_index") != count:
                raise ResearchRecoveryConflict("Live transcript contains an incomplete or ambiguous turn.")
            count += 1
            tail.append(message)
        if count != total or not tail or tail[-1].get("role") != "orchestrator":
            raise ResearchRecoveryConflict("Live transcript and research checkpoint do not match.")
    return list(tail)


def _restored_graph(c, record):
    """Recover a pinned experiment only on a fresh server and at its original revision."""
    selected = getattr(c, "_experiment_selection", None)
    saved = record.get("experiment_selection")
    if selected == saved:
        return None
    changed = "The selected experiment changed. Start a new review for this package."
    if (selected is not None or c._active_graph_id != "atr_closed_loop"
            or c._active_graph_config_path is not None or not isinstance(saved, dict)):
        raise ResearchRecoveryConflict(changed)
    from app import experiment_library, main
    from fastapi import HTTPException
    try:
        ref = experiment_library.Reference.model_validate(saved).model_dump()
        graph, row = experiment_library.checked(ref)
        compiler = main._runtime_graph_compiler(graph)
        if row["review_only"] or compiler.validate():
            raise ResearchRecoveryConflict(changed)
        compiler.compile()
        return graph, main._graph_config_path(graph.id), ref, row["graph_digest"]
    except (KeyError, ValueError, OSError, HTTPException) as exc:
        raise ResearchRecoveryConflict(changed) from exc


def restore_review(c, requested_session, *, limit):
    state = c._state
    if getattr(c, "_research_checkpoint_token", None) or c._planning_messages or not _idle_for_research(c):
        return
    path = c._deps.run_root / CHECKPOINT
    record = _read(path)
    if not record:
        return
    session = record["session_id"]
    # On successive restarts the browser may hold a newer ID than the last
    # closed review. Reject that stale ID with the same closed-review 409
    # so Live can verify the current server identity before switching.
    if record["status"] == "closed":
        current = c._planning_session_id or state.active_session_id
        if requested_session == session or (
            requested_session and requested_session != current and not requested_session.startswith("live-")
        ):
            raise ResearchRecoveryConflict("This research review is closed. Its outcome cannot be resumed from chat.")
        return
    if requested_session and requested_session != session and not requested_session.startswith("live-"):
        raise ResearchRecoveryConflict("This session does not own the current research decision.")
    if record["status"] != "ready":
        raise ResearchRecoveryConflict("An interrupted research turn requires reconciliation or an explicit new session.")
    binding = _restored_graph(c, record)
    mode = record.get("review_mode", Mode.LIVE.value)
    if mode not in (Mode.TEST.value, Mode.LIVE.value):
        raise ResearchRecoveryConflict("Invalid research checkpoint mode.")
    if mode == Mode.TEST.value:
        if state.mode != Mode.TEST:
            raise ResearchRecoveryConflict("A disconnected route cannot be restored into Live mode.")
        _require_test_review()
    elif state.mode == Mode.TEST and os.environ.get("AX4LAB_DISCONNECTED_LAB") == "1":
        raise ResearchRecoveryConflict("A Live decision cannot authorize a disconnected session.")
    try:
        root = c._deps.run_root.resolve()
        origin = Path(record["origin"])
        if (origin.is_absolute() or ".." in origin.parts or len(origin.parts) not in {1,3}
                or (len(origin.parts) == 3 and origin.parts[1:] != ("planning_sessions", session))):
            raise ResearchRecoveryConflict("Invalid research session location.")
        folder = root / origin
        if folder.resolve() != folder or root not in folder.parents:
            raise ResearchRecoveryConflict("Research session location is ambiguous.")
        transcript = folder/"live_planning_transcript.jsonl"
        setup = folder/"experimental_setup.json"
        if not setup.is_file() or setup.is_symlink() or transcript.is_symlink():
            raise ResearchRecoveryConflict("Required research evidence is unavailable.")
        journal = root / origin.parts[0] / c._logger_bundle.json_log_path.relative_to(c._logger_bundle.run_dir)
        if journal.resolve() != journal or not journal_matches(journal, record):
            raise ResearchRecoveryConflict("The run journal changed after the reviewed turn. Reconciliation is required.")
        if (record["run_id"] != origin.parts[0] or record["language"] not in {"en", "ko"}
                or not isinstance(record["goal"], str) or not all(isinstance(record.get(key), str) and record[key]
                for key in ("experiment_id", "active_session_id"))):
            raise ResearchRecoveryConflict("Invalid research run identity.")
        store = SetupStore(folder, session)
        if store.revision() != record["setup_revision"]:
            raise ResearchRecoveryConflict("The experimental setup changed after the last complete research turn.")
        pending = record["pending"]
        if pending is not None:
            if pending["kind"] != "conversation" or not pending["pending_id"] or pending["purpose"] not in {
                    "provide_inputs", "begin_planning", "run_review", "route_design"}:
                raise ResearchRecoveryConflict("Invalid pending research decision.")
            if pending["purpose"] == "route_design":
                from app.route_authoring import verify_draft
                draft = pending["request"]["draft"]
                verify_draft(draft)
                if pending["request"].get("reviewed_digest") not in (None, draft["digest"]):
                    raise ResearchRecoveryConflict("The recorded experiment route review is inconsistent.")
            if pending["purpose"] == "run_review":
                from app.scientific_review import verify_displayed_plan
                verify_displayed_plan(pending["request"]["review"])
                identity = pending["request"]["review"]["identity"]
                graph = binding[0] if binding else c._active_graph_config()
                if (graph is None or identity["graph_digest"] != graph_config_digest(graph)
                        or identity["setup_revision"] != record["setup_revision"]):
                    raise ResearchRecoveryConflict("The proposed route or setup changed. A new review is required.")
        messages = _recent_transcript(transcript, record, limit)
        with _locked(path):
            if _read(path).get("token") != record["token"]:
                raise ResearchRecoveryConflict("Research decision changed during recovery.")
            logger = build_logger_bundle(run_id=origin.parts[0], run_root=root, logging_config=c._deps.logging_config)
            state.run_id, state.experiment_id, state.active_session_id = record["run_id"], record["experiment_id"], record["active_session_id"]
            state.active_goal, state.mode = record["goal"], Mode(mode)
            if binding:
                c.bind_planning_graph(*binding)
            c._logger_bundle = logger
            c._planning_session_id = c._experimental_setup_session = session
            c._canonical_planning_transcript_path, c._experimental_setup_store = transcript, store
            c._planning_messages, c._planning_message_total = messages, messages[-1]["transcript_index"] + 1
            c._research_checkpoint_token = record["token"]
            c._planning_bootstrapped = True
            from app.planning_dialogue import dialogue_for
            dialogue = dialogue_for(c)
            dialogue.pending, dialogue.language = pending, record["language"]
            c._restored_research_pending_id = pending["pending_id"] if pending else None
    except ResearchRecoveryConflict:
        raise
    except (KeyError, TypeError, ValueError, OSError, SetupValidationError, SetupConflict) as exc:
        raise ResearchRecoveryConflict("Incomplete Live research checkpoint or transcript.") from exc
