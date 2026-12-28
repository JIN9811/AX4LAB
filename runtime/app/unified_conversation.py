"""Accept one Live turn once, then project the original owner response and receipts."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
from collections import OrderedDict
from datetime import UTC, datetime
from time import monotonic
from typing import Annotated, Literal

from fastapi import HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from agents.harness.turn_trace import TurnTrace
from agents.harness.native_runtime import native_scope
from app import live_conversation as chat
from app.conversation_journal import Journal
from app.device_selection import local
from app.runtime_requests import (
    PlanningMessageRequest,
    PlanningSetupActionRequest,
    ReviewedSetupProposalRequest,
)

BASE = "/api/planning/chat"
COOKIE = "ax4lab_conversation"
ID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
_TARGET = Literal[
    "auto",
    "chat",
    "system",
    "orc",
    "recorded",
    "operation",
    "settings_review",
    "settings_apply",
    "settings_cancel",
    "setup_action",
    "system_apply",
    "device_apply",
]
_LOG = logging.getLogger(__name__)
SETUP = TypeAdapter(PlanningSetupActionRequest | ReviewedSetupProposalRequest)
GENERATORS = {"chat", "system", "recorded"}


class CatalogSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1)
    arguments: dict


class RoutingQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    message: str = Field(min_length=1)


def destination(message):
    """Choose a known owner without an extra model turn or an inferred tool call."""
    from app.control.dialogue import _SAVED_REVIEW
    from app.planning_live_status import progress_question

    question = message.strip()
    if progress_question(question) or _SAVED_REVIEW.fullmatch(question):
        return "orc"
    if any(path.rsplit("/", 1)[-1] in question for path in chat.changes.CATALOG):
        return "system"
    if re.match(
        r"(?i)^(?:(?:please )?(?:draft|plan|prepare|review|revise) (?:an? |the |my )?(?:next |new )?(?:experiment|run|trial)\b|"
        r"(?:다음\s*|새\s*)?실험\s*(?:계획|셋업|조건)(?:을|를)?\s*(?:짜|작성|준비|검토|수정|변경))",
        question,
    ):
        return "orc"
    return "chat"


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    thread_id: ID
    client_turn_id: ID
    session_id: str = Field(min_length=1, max_length=160)
    run_id: str = Field(min_length=1, max_length=160)
    route_revision: str | None = Field(default=None, max_length=128)
    target: _TARGET = "auto"
    payload: dict = Field(default_factory=dict)
    text: str | None = None


def browser(request, response):
    response.headers["Cache-Control"] = "private, no-store"
    key = request.cookies.get(COOKIE, "")
    if not re.fullmatch("[a-f0-9]{64}", key):
        key = secrets.token_hex(32)
        response.set_cookie(
            COOKIE,
            key,
            path=BASE,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
            max_age=31536000,
        )
    return hashlib.sha256(key.encode()).hexdigest(), key


def bind(body):
    payload = dict(body.payload)
    if body.text is not None:
        payload.setdefault("message", body.text)
    target = body.target
    if target == "auto":
        message = payload.get("message")
        prefix = (
            re.match(r"^@(chat|system|orc)\s+(.+)$", message, re.IGNORECASE | re.DOTALL)
            if isinstance(message, str)
            else None
        )
        if prefix:
            target, payload["message"] = prefix[1].lower(), prefix[2]
        elif payload.get("mode") == "system":
            target = "system"
        elif any(
            k in payload
            for k in (
                "goal",
                "setup_context",
                "expected_pending_id",
                "campaign_review_action",
                "constraints",
                "experiment",
            )
        ):
            target = "orc"
        elif "cycle" in payload and "question" in payload:
            target = "recorded"
        elif isinstance(message, str) and not (payload.get("attachment") or payload.get("lookup")):
            target = destination(message)
        else:
            target = "chat"
        if target != "chat":
            payload.pop("memory_revision", None)
    scope = body.model_dump(include={"session_id", "run_id", "route_revision"})
    for field, value in scope.items():
        if (
            field in payload
            and payload[field] != value
            and not (target == "recorded" and field == "run_id")
        ):
            raise HTTPException(409, "Submission and owner destination differ.")
    if target in ("chat", "system"):
        payload = {**scope, **payload, "mode": target}
    elif target == "orc":
        payload.setdefault("session_id", body.session_id)
        if body.route_revision and "attachment" not in payload:
            payload.setdefault("route_revision", body.route_revision)
    elif target == "setup_action":
        payload.setdefault("session_id", body.session_id)
    elif target not in ("recorded", "operation"):
        payload = {**scope, **payload}
    return target, payload


def project(target, result, message):
    """Only owner-issued references and bounded outcome codes enter the journal."""
    refs, details = {}, []
    answer = result.get("answer") or result.get("message") or ""
    temporary = True
    if target == "orc":
        messages = (result.get("session") or {}).get("messages") or []
        start = next(
            (
                i
                for i in reversed(range(len(messages)))
                if messages[i].get("role") == "operator" and messages[i].get("content") == message
            ),
            None,
        )
        if start is not None:
            for item in reversed(messages[start:]):
                if item.get("role") == "orchestrator" and item.get("content"):
                    answer = item["content"]
                    if type(item.get("transcript_index")) is int:
                        refs["transcript_index"] = item["transcript_index"]
                        temporary = False
                    break
    elif target == "operation":
        for field in ("operation", "receipt_id"):
            value = result.get(field)
            if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]+", value):
                refs[field] = value
        refs["receipt"] = {"ok": result.get("ok") is True, **refs}
        details.append(("tool.completed" if result.get("ok") else "tool.failed", refs["receipt"]))
    elif target == "recorded":
        refs.update(recorded_run_id=result["run_id"], cycle=result["cycle"])
        for task in result.get("tasks", []):
            details.append(
                (
                    "task.assigned",
                    {k: task[k] for k in ("task_id", "parent_task_id", "owner") if k in task},
                )
            )
        links = {e["call_id"]: e for e in result.get("evidence", [])}
        for call in result.get("calls", []):
            item = {k: call[k] for k in ("task_id", "call_id", "tool", "owner") if k in call}
            if evidence := links.get(call.get("call_id")):
                item.update(card=evidence["card"], receipt_id=call["call_id"])
            details.append(("tool." + call["status"], item))
        refs["evidence_refs"] = [
            {k: e[k] for k in ("call_id", "card", "url", "artifact", "owner") if e.get(k)}
            for e in links.values()
        ]
    elif target.endswith("_apply") or target in {"setup_action", "settings_cancel"}:
        receipt = {k: result[k] for k in ("applied", "ok") if type(result.get(k)) is bool}
        if result.get("status") in (
            "pending",
            "saved",
            "unknown",
            "cancelled",
            "confirmed",
            "discarded",
        ):
            receipt["status"] = result["status"]
        refs["receipt"] = receipt
    return refs, details, {"answer": answer, "temporary": temporary}


def register(router, get_owner, planning, conversation, settings, apply_devices, apply_review):
    # Raw owner responses stay in a bounded process-local cache. Private context,
    # settings tickets and attachments never become part of the global event log.
    completed = OrderedDict()
    observing = {}
    tasks = {}
    pending = {}

    def storage(request):
        endpoint = getattr(request.app.state, "operation_endpoint", None)
        return Journal(get_owner()._paths.memory_root, getattr(endpoint, "receipts", None))

    def cache(turn_id, data, cookies):
        completed[turn_id] = (monotonic() + 1800, data, cookies)
        while len(completed) > 128:
            completed.popitem(last=False)

    def validate(target, payload):
        try:
            if target == "operation":
                return CatalogSelection.model_validate(payload)
            if target in ("chat", "system"):
                return chat.Turn.model_validate(payload)
            if target == "orc":
                return PlanningMessageRequest.model_validate(payload)
            if target == "setup_action":
                return SETUP.validate_python(payload)
            if target == "recorded":
                from app.recorded_review import ReviewQuestion

                values = dict(payload)
                run = values.pop("run_id", None)
                if not isinstance(run, str) or not run:
                    raise HTTPException(422, "Select a recorded run.")
                return (run, ReviewQuestion.model_validate(values))
            if target in settings:
                return settings[target][0].model_validate(payload)
            model = chat.DeviceApproval if target == "device_apply" else chat.Approval
            return model.model_validate(payload)
        except ValidationError as exc:
            raise HTTPException(
                422, [{"loc": e["loc"], "type": e["type"], "msg": e["msg"]} for e in exc.errors()]
            ) from None

    async def dispatch(request, response, row, command):
        owner = get_owner()
        target = row["target"]
        if row["session_id"] != owner._planning_session_id or row["run_id"] != owner._state.run_id:
            raise HTTPException(409, "The Live session or run changed.")
        if target == "operation":
            return await request.app.state.operation_endpoint.call(
                name=command.name, arguments=command.arguments, key="turn:" + row["turn_id"]
            )
        if target in ("chat", "system"):
            return await conversation(request, command, response)
        if target == "orc":
            return await planning(command)
        if target in settings:
            return await settings[target][1](request, response, command)
        if target == "setup_action":
            from app.routes.run_control import apply_setup_action

            return await apply_setup_action(owner, command)
        if target == "recorded":
            from agents.harness.native_gateway import local_inference
            from app.recorded_review import answer_recorded

            if (
                row["route_revision"]
                and chat.chat_options(owner).get("route_revision") != row["route_revision"]
            ):
                raise HTTPException(409, "The endpoint changed. Review the destination.")
            run, question = command
            return await answer_recorded(
                owner._deps.run_root,
                run,
                question,
                lambda: local_inference(owner._deps.agent_context),
            )
        if target == "device_apply":
            return await apply_devices(request, command)
        return await apply_review(request, command)

    async def run(journal, request, row, command, message, principal):
        key = row["turn_id"]
        trace = TurnTrace()
        reply = Response()
        data = {"message": message, "temporary": True, "result": None, "error": None, "answer": ""}
        status, refs, details = "failed", {}, []
        try:
            row = await asyncio.to_thread(journal.record, row, "running")
            if pending[key] is False:
                raise asyncio.CancelledError
            observing[key] = (principal, row, trace)
            operation = None
            if row["target"] == "operation":
                operation = trace.start("tool", command.name)
            with trace.bind(), native_scope(row["target"]):
                generation = asyncio.create_task(dispatch(request, reply, row, command))
            pending[key] = generation
            result = await generation
            if operation:
                trace.end(operation, "completed" if result.get("ok") else "failed")
            refs, details, view = project(row["target"], result, message)
            data.update(result=result, **view)
            status = "answered"
        except asyncio.CancelledError:
            data["message"] = ""
            status = "cancelled"
        except HTTPException as exc:
            data.update(message="", error={"status": exc.status_code, "detail": exc.detail})
            refs["error_status"] = exc.status_code
        except Exception as exc:  # noqa: BLE001 - record an opaque failure across the owner boundary.
            _LOG.error("Live owner %s failed (%s)", row["target"], type(exc).__name__)
            data.update(
                message="",
                error={
                    "status": 500,
                    "detail": "The owner did not return a result. Check its status before retrying.",
                },
            )
        finally:
            observing.pop(key, None)
            refs["trace"] = trace.finish(status)
            pending.pop(key, None)
        cookies = (
            [v for k, v in reply.raw_headers if k == b"set-cookie"] if status == "answered" else []
        )
        cache(key, data, cookies)
        await asyncio.to_thread(journal.record, row, status, refs, details)
        notify = getattr(get_owner(), "_broadcast_event", None)
        if notify:
            await notify(
                {
                    "event_type": "conversation.updated",
                    "event_id": secrets.token_hex(16),
                    "level": "INFO",
                    "message": "Conversation updated.",
                    "ts": datetime.now(UTC).isoformat(),
                    "payload": {},
                }
            )

    def finished(task):
        tasks.pop(task.get_name(), None)
        if not task.cancelled() and (error := task.exception()):
            _LOG.error("Live response delivery failed (%s)", type(error).__name__)

    @router.post(BASE + "/route")
    def route(body: RoutingQuestion):
        return {"target": destination(body.message)}

    @router.post(BASE + "/turns", status_code=202)
    async def submit(request: Request, response: Response, body: Submission):
        principal, secret = browser(request, response)
        target, payload = bind(body)
        if target == "operation":
            local(request)
        command = validate(target, payload)
        fields = body.model_dump(exclude={"payload", "text"})
        fields["target"] = target
        normalized = json.dumps([target, payload], sort_keys=True, ensure_ascii=False).encode()
        digest = hmac.digest(secret.encode(), normalized, "sha256").hex()
        journal = storage(request)
        row, created = await asyncio.to_thread(journal.reserve, principal, fields, digest)
        if created:
            key = row["turn_id"]
            pending[key] = None
            message = (
                command.name
                if target == "operation"
                else payload.get("message") or payload.get("question") or ""
            )
            task = asyncio.create_task(run(journal, request, row, command, message, principal), name=key)
            tasks[key] = task
            task.add_done_callback(finished)
        return row

    @router.get(BASE + "/threads/{thread_id}/events")
    async def events(
        thread_id: ID,
        request: Request,
        response: Response,
        after: int = Query(0, ge=0, le=2**63 - 1),
    ):
        journal = storage(request)
        principal = browser(request, response)[0]
        page = await asyncio.to_thread(journal.events, principal, thread_id, after)
        # Live snapshots are observational. They never advance the durable reconnect cursor.
        live = [
            {**row, "trace": trace.snapshot()}
            for subject, row, trace in observing.values()
            if subject == principal and row["thread_id"] == thread_id
        ]
        if live:
            page["active"] = live
        return page

    async def lookup(turn_id, request, response):
        journal = storage(request)
        return await asyncio.to_thread(journal.get, browser(request, response)[0], turn_id)

    @router.get(BASE + "/turns/{turn_id}")
    async def read(turn_id: ID, request: Request, response: Response):
        row = await lookup(turn_id, request, response)
        while completed and next(iter(completed.values()))[0] < monotonic():
            completed.popitem(last=False)
        owner = get_owner()
        current = (
            row["session_id"] == owner._planning_session_id and row["run_id"] == owner._state.run_id
        )
        if current and turn_id in completed and row["status"] not in ("running", "queued"):
            _, view, cookies = completed[turn_id]
            if (
                row["target"] == "operation"
                or cookies
                or any(
                    (view.get("result") or {}).get(k)
                    for k in ("settings", "proposal", "device_review")
                )
            ):
                local(request)
            for header in cookies:
                response.raw_headers.append((b"set-cookie", header))
            cookies.clear()
            return {**row, **view}
        if current and row.get("transcript_index") is not None:
            index = row["transcript_index"]
            source = owner.planning_messages_page(
                session_id=row["session_id"], before=index + 1, limit=2
            )
            records = source.get("messages", [])
            if (
                records
                and records[-1].get("transcript_index") == index
                and records[-1].get("role") == "orchestrator"
            ):
                result = {"message": records[-1].get("content", "")}
                question = (
                    records[0].get("content", "") if records[0].get("role") == "operator" else ""
                )
                return {
                    **row,
                    "message": question,
                    "answer": result["message"],
                    "result": result,
                    "temporary": False,
                }
        result = row.get("receipt")
        if row.get("evidence_refs"):
            result = {
                "evidence": row["evidence_refs"],
                "cycle": row["cycle"],
                "run_id": row["recorded_run_id"],
            }
        error = None
        if row["status"] == "failed":
            error = {
                "status": row.get("error_status", 500),
                "detail": (
                    "Delivery interrupted. Check the original owner's receipt before retrying."
                    if row.get("interrupted")
                    else "Owner response expired. Review the original record."
                ),
            }
        return {
            **row,
            "result": result,
            "error": error,
            "message": "",
            "answer": "",
            "expired": row["status"] in ("answered", "failed") and not result,
        }

    @router.post(BASE + "/turns/{turn_id}/cancel")
    async def cancel(turn_id: ID, request: Request, response: Response):
        row = await lookup(turn_id, request, response)
        if row["status"] not in ("queued", "running"):
            return row
        if row["target"] not in GENERATORS:
            raise HTTPException(
                409, "This operation belongs to its existing owner. Use the run controls."
            )
        if turn_id not in pending:
            raise HTTPException(
                409, "Generation is no longer active here. Refresh the conversation."
            )
        generation = pending[turn_id]
        if generation:
            generation.cancel()
        else:
            pending[turn_id] = False
        await asyncio.shield(tasks[turn_id])
        return await lookup(turn_id, request, response)
