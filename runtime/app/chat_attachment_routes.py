"""Admission and destination selection for attachments on the existing Live message route."""
import asyncio
import hashlib
import json
from contextlib import contextmanager
from threading import BoundedSemaphore

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from app.chat_attachment import MAX_BODY, decode, formats
from backends.endpoint_routes import endpoint_token, inference_routes, is_loopback_url, resolve_endpoint
from knowledge.credential_guard import admit_credential_free_text


class LiveMessageRoute(APIRoute):
    """Enforce the envelope limit before FastAPI buffers JSON, including chunked requests."""

    _bulk_turn = BoundedSemaphore(1)

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request: Request):
            received = 0
            reserved = False
            declared = request.headers.get("content-length")
            if declared and declared.isdecimal() and len(declared) < 16 and int(declared) > MAX_BODY:
                raise HTTPException(413, "Live message exceeds the request size limit.")

            async def receive():
                nonlocal received, reserved
                chunk = await request.receive()
                received += len(chunk.get("body", b""))
                if received > MAX_BODY:
                    raise HTTPException(413, "Live message exceeds the request size limit.")
                if received > 32768 and not reserved:
                    # Limit large buffered bodies without blocking ordinary short chat/stop messages.
                    reserved = self._bulk_turn.acquire(blocking=False)
                    if not reserved:
                        raise HTTPException(409, "Another large Live message is in progress.")
                return chunk

            try:
                return await original(Request(request.scope, receive))
            except RequestValidationError as exc:
                # Pydantic's default error response can echo the complete binary envelope.
                raise HTTPException(422, [{"loc": e["loc"], "type": e["type"], "msg": e["msg"]}
                                          for e in exc.errors()]) from None
            finally:
                if reserved:
                    self._bulk_turn.release()

        return handle


def chat_options(controller):
    """Show the same destination admission and delivery will enforce."""
    ctx = controller._deps.agent_context
    try:
        route = inference_routes(ctx, "orchestrator_plan")[0]
    except (AttributeError, ValueError, KeyError, TypeError):
        return {"available": False, "reason": "No registered orchestrator route."}
    return attachment_options(controller, provider=route.provider, reference=route.reference)


@contextmanager
def live_destination(owner, revision):
    from agents.base_agent import live_model_route

    def check():
        target = chat_options(owner)
        if not target.get("available") or target.get("route_revision") != revision:
            raise HTTPException(409, "The Live destination changed. Review it before sending.")
        return target

    check()
    with live_model_route(check):
        yield


def attachment_options(controller, *, provider=None, reference=None):
    ctx = controller._deps.agent_context
    provider = provider or ctx.active_backend
    try:
        selection = ctx.model_routers[provider].select("orchestrator_plan")
        backend = ctx.primary_backends[provider]
        ep = resolve_endpoint(backend, reference or selection.primary)
        if (not ep or provider not in {"openai", "vllm"} or ep["provider"] != provider
                or not all(ep.get(key) for key in ("id", "model", "base_url"))
                or ep["capabilities"].get("text") is not True):
            raise ValueError
        if provider == "openai" and (not getattr(backend, "_api_routing_enabled", True) or not endpoint_token(backend, ep)):
            return {"available": False, "reason": "API routing or credentials are unavailable for the selected endpoint."}
    except (AttributeError, ValueError, KeyError, TypeError):
        return {"available": False, "reason": "The orchestrator needs a registered text-capable endpoint."}
    identity = [provider, ep["id"], ep["model"], ep["base_url"], ep.get("management_id"), ep["capabilities"]]
    revision = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    # The API route has already passed its credential and capability gate.
    # A registered local endpoint may still be starting or offline.
    ready = provider == "openai" or bool(
        hasattr(backend, "is_serving") and backend.is_serving(reference or selection.primary)
    )
    return {"available": True, "ready": ready,
            "local_recall": provider == "vllm" and is_loopback_url(ep["base_url"]),
            "remote_recall": provider == "openai" and (ep["base_url"].lower().startswith("https://")
                                                       or is_loopback_url(ep["base_url"])),
            "provider": provider, "model": ep["model"], "endpoint_id": ep["id"],
            "route_revision": revision, "formats": formats(ep["capabilities"].get("vision") is True)}


async def submit_attachment(owner, turn):
    attachment = turn.attachment
    if (turn.model_fields_set - {"session_id", "message", "attachment"} or not turn.message.strip()
            or len(turn.message) > 2000 or attachment is None):
        raise HTTPException(422, "Send one attachment with a question of up to 2000 characters.")

    def check_target():
        if (not turn.session_id or turn.session_id != owner._planning_session_id
                or attachment.run_id != owner._state.run_id):
            raise HTTPException(409, "The attachment belongs to a different session or run.")
        info = chat_options(owner)
        if not info["available"] or info["route_revision"] != attachment.route_revision:
            raise HTTPException(409, "The attachment destination changed. Review it before sending.")
        return info

    info = check_target()
    lock = owner._planning_request_lock
    if lock.locked():
        raise HTTPException(409, "Live is processing a turn. Keep your file and try again.")
    async with lock:
        try:
            admit_credential_free_text(turn.message)
            meta, images, excerpt = await asyncio.to_thread(decode, attachment, info)
        except (ValueError, OSError) as exc:
            raise HTTPException(422, str(exc)[:220]) from None
        attachment.content_b64 = ""
        check_target()
        from app.session_context import lease
        from app.session_context_window import conversation
        with conversation(owner), lease(owner), live_destination(owner, attachment.route_revision):
            return await owner._planning_knowledge_question(
                message=turn.message.strip(), session_id=turn.session_id, intake_scope=owner._planning_intake_scope(),
                attachment=(meta, images, excerpt, check_target))
