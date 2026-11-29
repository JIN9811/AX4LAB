"""Complete a primary itinerary's missing native connections within one review-only model turn."""
from hashlib import sha256
from time import monotonic

from httpx import HTTPError

from agents.core.orchestrator.canvas_connections import FORMAT as LEGACY_FORMAT, canvas_delta, missing_sources
from agents.core.orchestrator.handoff_edits import FORMAT as HANDOFF_FORMAT, handoff_delta, handoff_packet
from agents.core.orchestrator.experiment_route import read_route_reply
from agents.core.orchestrator.operator_revision import compose_canvas, read_operator_document, terminal_delivery
from backends.llm_backend import LLMResponse
from graphs.agent_edits import Connect
from graphs.agent_route_preview import MissingAuthoredConnection
from orchestrator.approval_binding import fingerprint


def _short_error(exc):
    return str(exc).splitlines()[0][:200] if str(exc) else "Invalid typed response."


async def complete_missing_connections(*, owner, ctx, primary, previous, original, inputs, compiler_error,
                                       inspect_candidate, deadline, unchanged, recheck_science):
    if (not isinstance(compiler_error, MissingAuthoredConnection) or not primary.terminal or primary.correction
            or not any(edit["op"] == "itinerary" for edit in primary.operations)):
        return None
    sources = missing_sources(primary.candidate)
    if not sources:
        return None
    program = primary.candidate.graph_edit.model_dump(exclude_none=True)
    visits = [step.model_dump(exclude_none=True) for step in primary.candidate.steps]
    trace = {"format": HANDOFF_FORMAT, "status": "held", "sources": sources,
             "primary_digest": fingerprint(primary.candidate.model_dump(exclude_none=True)),
             "primary_program_digest": fingerprint(program), "itinerary_digest": fingerprint(visits),
             "initial_response_sha256": primary.provider_text_sha256,
             "initial_packet_digest": primary.packet_digest, "initial_delivery": primary.receipt}
    emit = getattr(owner, "complete_canvas_connections", None)
    if not callable(emit) or monotonic() >= deadline:
        trace["reason"] = "The planning owner or remaining time was unavailable for a canvas completion."
        return trace, None
    unchanged()
    recheck_science()
    try:
        packet = handoff_packet(original, primary, sources)
    except ValueError as exc:
        trace["reason"] = _short_error(exc)
        return trace, None
    trace["packet"], trace["packet_digest"] = packet, fingerprint(packet)
    remaining = deadline - monotonic()
    if remaining <= 0:
        trace["reason"] = "The current planning turn ended before the canvas request was sent."
        return trace, None
    try:
        response = await emit(ctx, packet=packet, timeout_s=remaining)
    except (ValueError, RuntimeError, HTTPError, OSError):
        unchanged()
        recheck_science()
        trace.update(status="unconfirmed", reason="The canvas completion did not return a confirmed provider response.")
        return trace, None
    unchanged()
    recheck_science()
    if (fingerprint(packet) != trace["packet_digest"]
            or fingerprint(primary.candidate.model_dump(exclude_none=True)) != trace["primary_digest"]):
        raise ValueError("The issued canvas request or its primary proposal changed in flight.")
    try:
        if not isinstance(response, LLMResponse) or not isinstance(response.raw, dict):
            raise ValueError("The planning provider did not return a verified canvas response.")
        raw, delivery = read_route_reply(response)
        if (not terminal_delivery(response, delivery) or delivery["response_id"] == primary.receipt["response_id"]
                or any(delivery[k] != primary.receipt[k] for k in ("provider", "model", "endpoint"))):
            raise ValueError("The planning provider did not confirm a distinct terminal canvas response.")
    except (ValueError, TypeError, KeyError) as exc:
        trace.update(status="unconfirmed", reason=_short_error(exc))
        return trace, None
    trace.update(provider_text=response.text, provider_text_sha256=sha256(response.text.encode()).hexdigest(),
                 provider_json_digest=fingerprint(raw), delivery=delivery)
    try:
        delta = handoff_delta(packet, raw)
        if delta["kind"] == "clarify":
            trace.update(status="clarification", question=delta["question"],
                         reason="The planning agent requested clarification: " + delta["question"])
            return trace, None
        trace.update(operations=delta["changes"], goals=delta["goals"])
        candidate, actions, removed = compose_canvas(previous, primary, delta["changes"], inputs)
        graph, bindings, findings, error = inspect_candidate(candidate, inputs)
        if error is not None or graph is None:
            trace["reason"] = "The proposed native connections did not compile: " + _short_error(error)
            return trace, None
    except (ValueError, TypeError, KeyError) as exc:
        trace.update(status="invalid", reason="The proposed canvas connections could not be admitted: " + _short_error(exc))
        return trace, None
    trace.update(status="applied", final_program_digest=graph["program_digest"])
    return trace, (candidate, bindings, graph, findings, actions, removed)


def canvas_display(draft, edit):
    trace = edit["canvas_completion"]
    record = draft["inverse_design"]
    state = trace["status"]
    if (trace["format"] not in (LEGACY_FORMAT, HANDOFF_FORMAT) or state not in {
            "applied", "held", "invalid", "clarification", "unconfirmed"}
            or sha256(edit["provider_text"].encode()).hexdigest() != trace["initial_response_sha256"]
            or fingerprint(read_operator_document(edit["provider_text"])) != edit["provider_json_digest"]
            or trace["initial_response_sha256"] != edit["provider_text_sha256"]
            or trace["initial_packet_digest"] != edit["packet_digest"] or trace["initial_delivery"] != edit["delivery"]
            or trace["itinerary_digest"] != fingerprint(record["proposed_itinerary"])):
        raise ValueError("The canvas completion belongs to another proposal.")
    display = {k: trace[k] for k in ("format", "status", "sources", "primary_digest", "initial_response_sha256",
                                     "reason", "question") if k in trace}
    if "packet" in trace:
        packet = trace["packet"]
        origin = packet["prior"]
        if (packet.get("repair_format") != trace["format"] or trace["packet_digest"] != fingerprint(packet)
                or packet["request"] != record["operator_request"]
                or packet["required_sources"] != trace["sources"] or origin["effective_digest"] != trace["primary_digest"]
                or origin["receipt_id"] != edit["delivery"]["response_id"] or origin["parent_digest"] != edit["parent_digest"]
                or origin["initial_packet_digest"] != edit["packet_digest"]
                or origin["preceding_packet_digest"] != edit["packet_digest"]
                or origin["provider_text_sha256"] != edit["provider_text_sha256"]
                or origin["provider_json_digest"] != edit["provider_json_digest"]):
            raise ValueError("The canvas evidence belongs to another request or first response.")
    if "provider_text" in trace:
        raw = read_operator_document(trace["provider_text"])
        if (fingerprint(raw) != trace["provider_json_digest"]
                or sha256(trace["provider_text"].encode()).hexdigest() != trace["provider_text_sha256"]
                or any(trace["delivery"][k] != edit["delivery"][k] for k in ("provider", "model", "endpoint"))
                or trace["delivery"]["response_id"] == edit["delivery"]["response_id"]):
            raise ValueError("Cannot verify the distinct canvas response.")
        display.update(response_sha256=trace["provider_text_sha256"], response_id=trace["delivery"]["response_id"])
    if state != "applied":
        if fingerprint(record["program"]) != trace["primary_program_digest"] or trace["primary_digest"] != record["response_digest"]:
            raise ValueError("The original uncompiled graph changed after completion was held.")
        if state == "clarification" and trace["format"] == HANDOFF_FORMAT:
            if "packet" not in trace or "provider_text" not in trace:
                raise ValueError("A handoff clarification needs its authenticated request and response.")
            held = handoff_delta(trace["packet"], raw)
            if held["kind"] != "clarify" or held["question"] != trace.get("question"):
                raise ValueError("The question does not match the held model response.")
            display.update(visit=raw["visit"], missing=raw["missing"])
        return display
    if "provider_text" not in trace or "packet" not in trace:
        raise ValueError("An applied canvas completion requires its exact request and response.")
    decoder = handoff_delta if trace["format"] == HANDOFF_FORMAT else canvas_delta
    delta = decoder(trace["packet"], raw)
    if (delta["kind"] != "revise" or delta["changes"] != trace["operations"] or delta["goals"] != trace["goals"]
            or fingerprint(record["program"]) != trace["final_program_digest"]):
        raise ValueError("The canvas receipt does not match the final graph.")
    for source in delta["changes"]:
        actual = [Connect.model_validate(op) for op in record["program"]["actions"]
                  if op.get("op") == "connect" and op["source"] == source["source"]]
        authored = [(r["target"], r.get("when"), r["default_route"], r["reason"]) for r in source["routes"]]
        if [(e.target, e.when, e.is_default, e.reason) for e in actual] != authored:
            raise ValueError("An authored outbound branch or its priority changed.")
    display.update(operations=[{"op": op["op"], "source": op["source"]} for op in delta["changes"]], goals=delta["goals"])
    if trace["format"] == HANDOFF_FORMAT:
        display["handoffs"] = delta["handoffs"]
    return display


def pending_handoff_question(draft):
    record = draft.get("inverse_design") or {}
    edit = record.get("operator_edit") or {}
    receipt = edit.get("canvas_completion") or {}
    if receipt.get("format") != HANDOFF_FORMAT or receipt.get("status") != "clarification":
        return None
    # The pending question binds to this held review; the raw provider evidence stays in its original receipt.
    verified = canvas_display(draft, edit)
    return {"parent_digest": draft["digest"], "requested_change": record["operator_request"],
            "question": verified["question"], "canvas_receipt": verified["response_sha256"]}
