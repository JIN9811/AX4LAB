"""Bind an operator's new answer to the earlier rejected feedback exchange in this Live session."""
from hashlib import sha256
import json
import re
from time import monotonic

from httpx import HTTPError

from agents.core.orchestrator.feedback_replan import feedback_delta, feedback_packet
from agents.core.orchestrator.feedback_segments import segment_delta, segment_packet
from agents.core.orchestrator.operator_revision import OperatorRevision, read_operator_document
from app.feedback_question import _read as _question_record
from app.feedback_repair import _attempt_path, _findings, _reserve, _terminal_document
from orchestrator.approval_binding import fingerprint
from orchestrator.experimental_setup import atomic_write_json


def quoted_answer(message):
    if not message.startswith("> "):
        return None
    quoted, separator, answer = message.partition("\n\n")
    lines = quoted.splitlines()
    if not separator or not answer.strip() or not all(line.startswith("> ") for line in lines):
        raise ValueError("Quote the complete prior request, then write the new decision in a separate paragraph.")
    prior = "\n".join(line[2:] for line in lines)
    if prior == answer.strip() or not prior.strip() or max(len(prior), len(answer)) > 12000:
        raise ValueError("This review needs the exact prior request and a distinct bounded answer.")
    return prior, answer.strip()


def _read_marker(path):
    try:
        with path.open("rb") as handle:
            data = handle.read(192 * 1024 + 1)
    except OSError:
        raise ValueError("No completed feedback receipt matches that quoted request and the current review.") from None
    if len(data) > 192 * 1024:
        raise ValueError("The previous feedback receipt is too large to verify.")
    out = json.loads(data)
    if not isinstance(out, dict) or out.get("status") != "answered":
        raise ValueError("The previous feedback response is not confirmed.")
    return out


def _source_shape(packet, marker):
    initial = marker["initial_rejection"]
    raw = read_operator_document(initial["provider_text"])
    if (initial["packet_digest"] != fingerprint(packet) or sha256(initial["provider_text"].encode()).hexdigest()
            != initial["provider_text_sha256"] or fingerprint(raw) != initial["provider_json_digest"]):
        raise ValueError("The earlier author response does not match the current review and quoted request.")
    try:
        feedback_delta(packet, raw)
    except ValueError as exc:
        findings = [{"code":"rejected_feedback","detail":str(exc)[:240]}, *_findings(packet, raw)]
    else:
        raise ValueError("The earlier author response was not rejected.")
    if len(findings) < 2 or findings != initial["findings"]:
        raise ValueError("The earlier feedback rejection is incompatible with the current review.")
    prior = segment_packet(packet, rejected={**{k:v for k,v in initial.items() if k != "provider_text"},
                                              "document":raw})
    st = marker["delivery"]
    if (fingerprint(prior) != marker["packet_digest"] or
            sha256(marker["provider_text"].encode()).hexdigest() != marker["provider_text_sha256"]
            or not st.get("response_id") or not initial["delivery"].get("response_id")
            or st["response_id"] == initial["delivery"]["response_id"]
            or any(st.get(k) != initial["delivery"].get(k) for k in ("provider","model","endpoint"))):
        raise ValueError("The previous feedback correction no longer matches its provider and scoped request.")
    doc = read_operator_document(marker["provider_text"])
    if doc.get("kind") != "revise":
        raise ValueError("Only a previously rejected typed plan can be resolved.")
    try:
        segment_delta(prior, doc)
    except ValueError:
        return prior
    raise ValueError("The earlier correction did not leave an unresolved feedback decision.")


async def resolve_feedback(controller, owner, ctx, original, previous_original, previous, inputs, deadline, check, *, clarification=None, earlier=None, reviewed_parent=None):
    from agents.core.orchestrator.feedback_resolution import resolution_packet, resolution_delta
    fresh, old = feedback_packet(original), feedback_packet(previous_original)
    if (fresh["base"]["parent_digest"] != old["base"]["parent_digest"]
            or fresh["base"]["effective_digest"] != old["base"]["effective_digest"]
            or fresh["base"]["request_digest"] == old["base"]["request_digest"]):
        raise ValueError("The answer and prior request must be distinct and refer to the same reviewed design.")
    check()
    question_ref = None
    if clarification is None:
        path = _attempt_path(controller, old)
        marker = _read_marker(path)
        marker_digest = fingerprint(marker)
        if "scope" in marker and marker["scope"] != {"request":old["request"], "base":old["base"],
                "run_id":controller._state.run_id, "session_id":controller._planning_session_id,
                "pending_id":(controller._planning_pending_request() or {}).get("pending_id")}:
            raise ValueError("The previous feedback receipt has a different session or review scope.")
        prior = _source_shape(old, marker)
    else:
        from app.feedback_question import question_source
        earlier = feedback_packet(earlier)
        path, marker, prior, question_file, question_receipt, root_packet = question_source(
            controller,clarification,earlier,old)
        marker_digest = fingerprint(marker)
        question_ref = {"question_marker":question_file.name, "question_marker_digest":fingerprint(question_receipt),
                        "question_provider_text_sha256":question_receipt["provider_text_sha256"],
                        "question_packet_digest":question_receipt["packet_digest"]}
    packet = resolution_packet(fresh, previous_request=old["request"], previous_packet=prior,
                               previous_response=marker["provider_text"], previous_delivery=marker["delivery"])
    if clarification:
        from agents.core.orchestrator.review_method import retained_context
        packet["retained_context"] = retained_context(reviewed_parent, clarification, packet,
            original_request=old["request"], boundary_request=earlier["request"])
        if question_receipt.get("view") == "clarification_answer.v2":
            # Reaching here requires a scoped revision intent, verified question receipt and a distinct answer.
            packet["completion"] = {"decision":question_receipt["clarification_decision"],
                                    "question_provider_text_sha256":question_ref["question_provider_text_sha256"]}
    target = _attempt_path(controller, fresh)
    phase_initial_path = None
    if "completion" in packet:
        if target.exists():
            from app.phase_receipt import phase_source
            phase_initial_path = target
            repair = phase_source(target,packet,clarification["question"],seed_name=path.name,seed_digest=marker_digest,
                                  question_delivery=question_receipt["delivery"])
            if (repair["run_id"],repair["session_id"]) != (controller._state.run_id,controller._planning_session_id):
                raise ValueError("The original resolution is not from this session and run.")
            packet["phase_repair"] = repair
            correction_key = fingerprint({"source":target.name,"operation":"repair_feedback_phase"})
            target = target.with_name(f"feedback-{correction_key}.json")
        else:
            packet["phase_family_version"] = 1
    address = fingerprint(packet)
    wire = packet
    if clarification:
        from agents.core.orchestrator.feedback_resolution import clarification_view
        wire = clarification_view(packet, question=clarification["question"])
    wire_digest = fingerprint(wire)
    remaining = deadline - monotonic()
    ask = getattr(owner, "answer_feedback_question" if clarification else "resolve_feedback_decisions", None)
    if not callable(ask) or remaining <= 0:
        raise ValueError("The current planning owner cannot resolve this feedback review.")
    source_ref = {"resolution_source":path.name, "marker_digest":marker_digest, "packet_digest":address}
    _reserve(target, source_ref)
    try:
        response = await ask(ctx, packet=wire, timeout_s=remaining,
                             **({"validation_packet":packet} if clarification else {}))
    except (OSError, HTTPError) as exc:
        raise ValueError("The provider did not confirm a response to the new decision.") from exc
    check()
    if (fingerprint(packet) != address or fingerprint(wire) != wire_digest or fingerprint(_read_marker(path)) != marker_digest
            or (clarification and fingerprint(_question_record(question_file)) != question_ref["question_marker_digest"])):
        raise ValueError("The previous feedback receipt changed before the resolution returned.")
    parent_delivery = question_receipt["delivery"] if clarification else marker["delivery"]
    if phase_initial_path is not None:
        if fingerprint(_question_record(phase_initial_path)) != packet["phase_repair"]["marker_digest"]:
            raise ValueError("The original completed proposal changed while correcting its phase.")
        parent_delivery = packet["phase_repair"]["delivery"]
    raw, delivery = _terminal_document(response, parent_delivery=parent_delivery)
    if phase_initial_path is not None and any(delivery.get(k) != parent_delivery.get(k) for k in ("model","endpoint","provider")):
        raise ValueError("The phase correction requires the same registered provider and model.")
    terminal = {"status":"resolution_answered", **source_ref, "delivery":delivery,
                "provider_text":response.text, "provider_text_sha256":sha256(response.text.encode()).hexdigest(),
                "session_id":controller._planning_session_id,"run_id":controller._state.run_id,
                "parent_digest":old["base"]["parent_digest"], "wire_digest":wire_digest,
                "root_request_digest":fingerprint(earlier["request"] if clarification else fresh["request"]),
                "root_validation_digest":fingerprint(root_packet) if clarification else address}
    if packet.get("phase_family_version") == 1:
        terminal["phase_family_version"] = 1
    if wire.get("view") == "clarification_answer.v2":
        terminal["view"] = wire["view"]
    atomic_write_json(target, terminal)
    if clarification:
        from agents.core.orchestrator.feedback_resolution import validate_clarification_reply
        canonical = validate_clarification_reply(raw, packet=packet)
        if terminal.get("view") and canonical["kind"] == "clarify":
            terminal["clarification_decision"] = raw["decision"]
            atomic_write_json(target, terminal)
    else:
        canonical = raw
    delta = resolution_delta(packet, canonical)
    result = OperatorRevision.materialize_feedback(packet,response,raw,delivery,delta,previous,inputs)
    trace = {"marker":path.name,"marker_digest":marker_digest, "prior_packet_digest":marker["packet_digest"],
             "prior_provider_text_sha256":marker["provider_text_sha256"],
             "initial_provider_text_sha256":marker["initial_rejection"]["provider_text_sha256"]}
    if phase_initial_path is not None:
        trace["phase_repair"] = {k:packet["phase_repair"][k] for k in
                                 ("marker","marker_digest","packet_digest","provider_text_sha256","provider_json_digest","delivery")}
    if question_ref:
        trace.update(question_ref, wire_digest=wire_digest)
    if delta["kind"] == "clarify":
        trace["issued_question"] = {"marker":target.name,"marker_digest":fingerprint(terminal),"packet_digest":address}
    return result, delta, packet, trace


def verify_resolution(controller, packet, trace, raw, delivery=None):
    from agents.core.orchestrator.feedback_resolution import _choice_context, resolution_delta
    if not controller or not re.fullmatch(r"feedback-[0-9a-f]{64}\.json", trace.get("marker", "")):
        raise ValueError("The feedback resolution requires its original scoped receipt.")
    ref = controller._planning_transcript_path().parent / "operator_review_receipts" / trace["marker"]
    marker = _read_marker(ref)
    retained = packet["retained"]
    if (fingerprint(marker) != trace["marker_digest"]
            or marker["packet_digest"] != trace["prior_packet_digest"] or retained["packet_digest"] != marker["packet_digest"]
            or marker["provider_text_sha256"] != trace["prior_provider_text_sha256"]
            or retained["provider_text_sha256"] != sha256(marker["provider_text"].encode()).hexdigest()
            or retained["document"] != read_operator_document(marker["provider_text"])
            or marker["initial_rejection"]["provider_text_sha256"] != trace["initial_provider_text_sha256"]
            or retained["delivery_digest"] != fingerprint(marker["delivery"])):
        raise ValueError("The resolved decisions no longer match the earlier rejected feedback proposal.")
    # A durable JSON checkpoint may sort object keys. Rebuild order-sensitive source edits
    # from the authenticated provider bytes; edges and visit arrays retain their order.
    authored = read_operator_document(marker["provider_text"])
    restored = {**packet, "retained":{**retained, "document":authored},
                "phase_choices":_choice_context(packet, authored)}
    if fingerprint(restored) != fingerprint(packet):
        raise ValueError("The retained observations or phase choices changed after this review.")
    if "question_marker" in trace:
        from app.feedback_question import _named
        from agents.core.orchestrator.feedback_resolution import clarification_view, validate_clarification_reply
        questioned = _question_record(_named(ref.parent,trace["question_marker"]))
        question = read_operator_document(questioned["provider_text"])
        if (fingerprint(questioned) != trace["question_marker_digest"] or questioned.get("status") != "resolution_answered"
                or questioned["resolution_source"] != trace["marker"] or questioned["marker_digest"] != trace["marker_digest"]
                or sha256(questioned["provider_text"].encode()).hexdigest() != trace["question_provider_text_sha256"]
                or questioned["packet_digest"] != trace["question_packet_digest"] or question.get("kind") != "clarify"
                or packet.get("answer_to") != {"kind":"clarification","text":question.get("question")}
                or fingerprint(clarification_view(restored,question=question["question"])) != trace.get("wire_digest")):
            raise ValueError("The graph no longer matches the question answered or the scoped provider input.")
        if "phase_repair" in restored:
            from app.phase_receipt import phase_source
            shown = trace["phase_repair"]
            source_path = _named(ref.parent,shown["marker"])
            verified = phase_source(source_path,restored,question["question"],seed_name=ref.name,
                                    seed_digest=trace["marker_digest"],question_delivery=questioned["delivery"])
            actor = verified["delivery"]
            if (verified != restored["phase_repair"] or any(verified[k] != v for k,v in shown.items())
                    or any(delivery.get(k) != actor.get(k) for k in ("provider","endpoint","model"))
                    or delivery.get("response_id") == actor["response_id"]):
                raise ValueError("The resolved phase lost its original model proposal or distinct correcting receipt.")
        raw = validate_clarification_reply(raw, packet=restored)
    return resolution_delta(restored, raw)
