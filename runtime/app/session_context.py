"""Bounded per-session permissions for reusing attachment answers in Live model inputs."""
from contextlib import contextmanager
from hashlib import sha256
import json
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app import session_context_window as window

MAX_EXCLUSIONS = 32
MAX_POLICY_BYTES = 4096
HASH = re.compile(r"[0-9a-f]{64}")


class ContextVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=256)
    run_id: str = Field(min_length=1, max_length=256)
    route_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_revision: int = Field(ge=0, strict=True)


class ClearContext(ContextVersion):
    action: Literal["clear"]
    expected_message_total: int = Field(ge=0, le=window.MAX_INDEX, strict=True)


class EvidenceChange(ContextVersion):
    source_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal["exclude", "include"]


def policy_path(owner):
    identity = [owner._planning_session_id, owner._state.run_id]
    if not all(isinstance(value, str) and value for value in identity):
        raise HTTPException(409, "No active Live evidence scope.")
    tag = sha256(json.dumps(identity, ensure_ascii=True).encode()).hexdigest()
    return owner._planning_transcript_path().with_name(".live-evidence-" + tag + ".json")


def read(owner):
    path = policy_path(owner)
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_POLICY_BYTES + 1)
        if len(raw) > MAX_POLICY_BYTES:
            raise ValueError
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"revision", "excluded"}:
            raise ValueError
        rev, keys = data["revision"], data["excluded"]
        if (type(rev) is not int or rev < 1 or not isinstance(keys, list) or len(keys) > MAX_EXCLUSIONS
                or not all(isinstance(k, str) and HASH.fullmatch(k) for k in keys) or keys != sorted(set(keys))):
            raise ValueError
        return data
    except FileNotFoundError:
        return {"revision": 0, "excluded": []}
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "The saved context settings cannot be verified. Prior attachment reuse is blocked.") from exc


@contextmanager
def lease(owner, *, editing=False):
    # A successful edit cannot race a scoped model delivery even from another local process.
    path = policy_path(owner)
    with window.locked(path.with_suffix(".lock"), editing=editing):
        yield path


def local_scope(owner, session, run):
    from app.chat_attachment_routes import attachment_options
    if not session or session != owner._planning_session_id or not run or run != owner._state.run_id:
        raise HTTPException(409, "This context belongs to another session or run.")
    opts = attachment_options(owner)
    if not opts.get("local_recall"):
        raise HTTPException(409, "Earlier evidence requires an authorized local model.")
    principal = owner._deps.agent_context.knowledge_principal
    if principal is not None:
        session_ok, run_ok = session in principal.session_ids, run in principal.run_ids
        if (not principal.local_model_consent or not (session_ok or run_ok)
                or (principal.session_ids and not session_ok) or (principal.run_ids and not run_ok)):
            raise HTTPException(409, "This principal cannot reuse evidence in the current conversation.")
    return {"session_id": session, "run_id": run, "route_revision": opts["route_revision"]}


def eligibility(row, excluded):
    key = row["attachment"].get("sha256") if isinstance(row.get("attachment"), dict) else None
    if not isinstance(key, str) or not HASH.fullmatch(key):
        raise HTTPException(409, "The recorded attachment identity cannot be verified.")
    if key in excluded:
        return "excluded"
    # Earlier interpretations may incorporate other files. Only a checked document span
    # or an answer produced without scoped history can survive an unrelated exclusion.
    if excluded and not row.get("document_span") and row.get("standalone_attachment_answer") is not True:
        return "held"
    return "available"


def inspect(owner, session, run):
    local_scope(owner, session, run)
    with window.conversation(owner), lease(owner):
        return _inspect(owner, session, run)


def _inspect(owner, session, run):
    from app.planning_evidence import recent_origins, _source
    scope = local_scope(owner, session, run)
    policy = read(owner)
    first = window.floor(owner)
    origins = recent_origins(owner, session, first=first)
    sources = []
    if origins and origins[0]["attachment_scope"] == scope:
        for row in origins:
            if row["attachment_scope"] != scope:
                continue
            source = _source(row)
            status = eligibility(row, policy["excluded"])
            sources.append({"key": source["attachment_sha256"], "filename": source["filename"],
                            "message_id": source["source_id"], "kind": source["kind"], "status": status,
                            "preview": source["text"][:160] if status == "available" else ""})
    rows = window.reusable_rows(owner, owner._planning_messages[-12:], first=first)
    recent = [{"message_id": m.get("message_id"), "role": m.get("role"), "preview": str(m.get("content", ""))[:120]}
              for m in rows if not m.get("attachment_scope") and m.get("content")]
    wiki = []
    for row in reversed(rows):
        if row.get("attachment_scope") not in (None, scope):
            continue
        for source in row.get("sources") or []:
            key = source.get("citation_id")
            if isinstance(key, str) and key.startswith("wiki:") and key not in wiki and len(wiki) < 6:
                wiki.append(key)
    return {**scope, "recent_wiki_citations": wiki, "revision": policy["revision"] + first, "message_total": owner._planning_message_total,
            "cleared_before": first, "sources": sources, "excluded_keys": policy["excluded"],
            "recent_turns": recent, "max_exclusions": MAX_EXCLUSIONS}


def change(owner, edit):
    local_scope(owner, edit.session_id, edit.run_id)
    clearing = isinstance(edit, ClearContext)
    with window.conversation(owner, editing=clearing) as gate, lease(owner, editing=True) as locked_path:
        view = _inspect(owner, edit.session_id, edit.run_id)
        if (view["route_revision"], view["revision"]) != (edit.route_revision, edit.expected_revision):
            raise HTTPException(409, "Session context or destination changed. Refresh before editing.")
        if clearing:
            if (owner._test_scenario.active or owner._planning_request_lock.locked() or owner._planning_handoff_active()
                    or (owner._run_task and not owner._run_task.done())):
                raise HTTPException(409, "Wait for the active Live operation before clearing context.")
            window.verify_cursor(owner, edit.expected_message_total)
            if edit.expected_message_total < view["cleared_before"] or policy_path(owner) != locked_path:
                raise HTTPException(409, "The original conversation is unavailable.")
            window.save_floor(edit.expected_message_total, gate)
            return _inspect(owner, edit.session_id, edit.run_id)
        keys = set(view["excluded_keys"])
        if edit.action == "exclude":
            if edit.source_key not in {s["key"] for s in view["sources"]}:
                raise HTTPException(409, "This source is no longer in the inspected attachment window.")
            keys.add(edit.source_key)
        else:
            if edit.source_key not in keys:
                raise HTTPException(409, "This source is not currently excluded.")
            keys.remove(edit.source_key)
        if len(keys) > MAX_EXCLUSIONS:
            raise HTTPException(409, "The session exclusion limit was reached. Existing exclusions are retained.")
        if keys != set(view["excluded_keys"]):
            if policy_path(owner) != locked_path:
                raise HTTPException(409, "The active evidence scope changed. Refresh before editing.")
            window.persist(locked_path, {"revision": view["revision"] - view["cleared_before"] + 1,
                                         "excluded": sorted(keys)})
        return _inspect(owner, edit.session_id, edit.run_id)
