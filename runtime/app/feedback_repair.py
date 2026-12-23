"""One correction of a completed, scope-bound feedback draft, within its existing Live review."""
import json
import os
from hashlib import sha256
from time import monotonic

from httpx import HTTPError

from agents.core.orchestrator.experiment_route import read_route_reply
from agents.core.orchestrator.feedback_replan import Feedback, feedback_delta, feedback_packet
from agents.core.orchestrator.operator_revision import OperatorRevision, terminal_delivery, read_operator_document
from orchestrator.approval_binding import fingerprint
from orchestrator.experimental_setup import atomic_write_json


def _text_hash(text):
    return sha256(text.encode()).hexdigest()


def _findings(packet, raw):
    """Return addressable representation errors; do not substitute a different measurement or author a link."""
    if not isinstance(raw, dict) or raw.get("kind") != "revise":
        return []
    try:
        draft = Feedback.model_validate(raw)
    except ValueError:
        return []
    size = len(draft.walk.steps)
    bad = [n for n in dict.fromkeys(draft.cycle.visits) if n >= size]
    rows = []
    if bad or draft.cycle.consumer >= size:
        rows.append({"code": "unknown_visit", "field": "cycle.visits", "declared_visits": size,
                     "unresolved_indices": bad, "consumer": draft.cycle.consumer})
    if draft.cycle.consumer in (draft.cycle.visits[0], draft.cycle.visits[-1]):
        rows.append({"code": "observation_consumer_is_origin", "field": "cycle.consumer"})
    prior = packet.get("previous", {})
    basis = prior.get("design_basis", {})
    old_steps = prior.get("steps", [])
    steps = [old_steps[v] if isinstance(v, int) and v < len(old_steps)
             else v.model_dump() if not isinstance(v, int) else {} for v in draft.walk.steps]
    if basis.get("initial_observations") == "new" and draft.cycle.consumer < size:
        consumer = steps[draft.cycle.consumer].get("stage")
        for handoff in basis.get("handoffs", []):
            if (handoff.get("consumer") != consumer or handoff.get("artifact") != draft.cycle.observation
                    or handoff.get("use") != "next_trial"):
                continue
            produced = next((i for i, v in enumerate(steps) if v.get("stage") == handoff["producer"]), None)
            if produced is not None and any(v.get("stage") == consumer and not v.get("operation") for v in steps[:produced]):
                rows.append({"code": "consumer_before_first_observation", "consumer": consumer,
                             "artifact": draft.cycle.observation, "first_producer_visit": produced,
                             "detail": "An earlier visit to this consumer specifies no separate seed operation."})
    overlap = sorted(set(draft.walk.follow_walk).intersection(draft.sources))
    if overlap:
        rows.append({"code": "repeated_source", "field": "walk.follow_walk", "sources": overlap})
    for source, edit in draft.sources.items():
        if edit.fallback >= len(edit.order):
            rows.append({"code": "unknown_fallback_row", "source": source, "row_count":len(edit.order)})
    for failure in packet.get("findings", []):
        source = failure.get("source")
        if (failure.get("code") in {"phase_signals_missing", "guard_decision_missing", "phase_guard_shadowed",
                                    "phase_handoff_shadowed"} and source in packet["source_tables"]
                and source not in draft.sources):
            rows.append({"code":"unaddressed_review_finding","source":source,"finding":failure["code"]})
    return rows[:24]


def _attempt_path(controller, packet):
    pending = controller._planning_pending_request() or {}
    binding = {"run_id": controller._state.run_id, "session_id": controller._planning_session_id,
               "pending_id": pending.get("pending_id"), "base": packet["base"], "operation": "repair_experiment_feedback"}
    if not binding["session_id"] or not binding["pending_id"]:
        raise ValueError("A correction requires the current Live session and pending review.")
    digest = fingerprint(binding)
    return controller._planning_transcript_path().parent / "operator_review_receipts" / f"feedback-{digest}.json"


def _reserve(path, evidence):
    # Exclusive creation precedes inference. A truncated marker also prevents a retry.
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as out:
            json.dump({"status":"reserved","initial_rejection":evidence}, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except FileExistsError as exc:
        raise ValueError("A correction was already reserved for this exact feedback request. Review its result.") from exc


def _terminal_document(response, *, parent_delivery):
    raw, delivery = read_route_reply(response)
    if (not terminal_delivery(response, delivery) or
            (parent_delivery.get("provider") == delivery["provider"]
             and parent_delivery.get("response_id") == delivery["response_id"])):
        raise ValueError("The feedback author did not return a distinct, completed provider response.")
    return raw, delivery


async def review_feedback(controller, owner, ctx, original, previous, inputs, prior, deadline, check):
    from agents.core.orchestrator.feedback_segments import segment_packet, segment_delta
    packet = feedback_packet(original)
    address = fingerprint(packet)
    path = _attempt_path(controller, packet)
    if path.exists():
        raise ValueError("A correction was already reserved for this exact feedback request. Review its result.")
    check()
    primary = getattr(owner, "replan_experiment_feedback", None)
    if not callable(primary):
        raise ValueError("This orchestrator cannot revise the experiment's feedback cycle.")
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ValueError("The feedback authoring deadline expired before its provider call.")
    try:
        response = await primary(ctx, packet=packet, timeout_s=remaining)
    except (HTTPError, OSError) as exc:
        check()
        raise ValueError("The feedback response was not confirmed. The original review remains pending.") from exc
    check()
    if packet != feedback_packet(original) or fingerprint(packet) != address:
        raise ValueError("The scoped feedback request changed during authoring.")
    raw, delivery = _terminal_document(response, parent_delivery=prior.get("delivery") or {})
    try:
        delta = feedback_delta(packet,raw)
    except ValueError as exc:
        findings = _findings(packet,raw)
        if not findings:
            raise
        detail = str(exc)[:240]
    else:
        result = OperatorRevision.materialize_feedback(packet,response,raw,delivery,delta,previous,inputs)
        return result, delta, packet, None
    source = {"packet_digest":address, "provider_text_sha256":_text_hash(response.text),
              "provider_json_digest":fingerprint(raw), "delivery":delivery,
              "findings":[{"code":"rejected_feedback","detail":detail},*findings]}
    # Preserve the author's exact original bytes outside the scientific/approval state.
    evidence = {**source,"provider_text":response.text}
    correction = segment_packet(packet,rejected={**source,"document":raw})
    correction_address = fingerprint(correction)
    remaining = deadline - monotonic()
    repair = getattr(owner, "repair_experiment_feedback", None)
    if remaining <= 0 or not callable(repair):
        raise ValueError("No confirmed correction is available. The current feedback review remains pending.")
    check()
    _reserve(path,evidence)
    try:
        answer = await repair(ctx,packet=correction,timeout_s=remaining)
        check()
        if fingerprint(correction) != correction_address:
            raise ValueError("The feedback correction scope changed.")
        edited, terminal = _terminal_document(answer,parent_delivery=delivery)
        if any(delivery.get(k)!=terminal.get(k) for k in ("provider","model","endpoint")):
            raise ValueError("The correction was returned by a different planning provider.")
        # Record terminal provider bytes before validation: an invalid correction is still an observed outcome.
        atomic_write_json(path, {"status":"answered","initial_rejection":evidence,
                                 "scope":{"request":packet["request"],"base":packet["base"],
                                          "run_id":controller._state.run_id,"session_id":controller._planning_session_id,
                                          "pending_id":(controller._planning_pending_request() or {}).get("pending_id")},
                                 "packet_digest":correction_address, "delivery":terminal,
                                 "provider_text":answer.text, "provider_text_sha256":_text_hash(answer.text)})
        delta = segment_delta(correction,edited)
        result = OperatorRevision.materialize_feedback(correction,answer,edited,terminal,delta,previous,inputs)
    except (HTTPError, OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"The feedback correction was unconfirmed or invalid. The prior review remains current. {str(exc)[:200]}") from exc
    return result, delta, correction, evidence


def verify_repaired(trace, raw, delivery):
    """Rejoin the initial rejection, second request and final, separate provider document on reopen."""
    from agents.core.orchestrator.feedback_segments import rejected_intent, segment_delta
    packet = trace["packet"]
    initial = trace["initial_rejection"]
    original = read_operator_document(initial["provider_text"])
    bound = packet["rejected"]
    if (_text_hash(initial["provider_text"]) != initial["provider_text_sha256"]
            or fingerprint(original) != initial["provider_json_digest"]
            or bound.get("proposal") != rejected_intent(packet, original)
            or any(bound.get(k) != initial[k] for k in ("packet_digest", "provider_text_sha256", "provider_json_digest", "findings"))
            or bound.get("delivery_digest") != fingerprint(initial["delivery"])
            or bound.get("delivery") != {k:initial["delivery"][k] for k in ("provider","model","response_id")}
            or any(delivery.get(k) != initial["delivery"].get(k) for k in ("provider","endpoint","model"))
            or delivery.get("response_id") == initial["delivery"].get("response_id")):
        raise ValueError("The initial rejected feedback document changed.")
    return segment_delta(packet, raw)
