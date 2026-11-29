"""Resolve a paused Live decision using the exact question issued in this session."""
import json
import re
from hashlib import sha256

from agents.core.orchestrator.feedback_resolution import resolution_packet
from agents.core.orchestrator.operator_revision import read_operator_document
from orchestrator.approval_binding import fingerprint


def _named(root, name):
    if not isinstance(name, str) or not re.fullmatch(r"feedback-[0-9a-f]{64}\.json", name):
        raise ValueError("The feedback question has no valid local receipt reference.")
    target = root / name
    if target.is_symlink():
        raise ValueError("A feedback receipt cannot be a link to another workspace.")
    return target


def _read(path):
    with path.open("rb") as stream:
        raw = stream.read(192*1024+1)
    if len(raw) > 192*1024:
        raise ValueError("The feedback receipt exceeds its review limit.")
    return json.loads(raw)


def question_source(controller, pending, earlier, old):
    from app.feedback_resolution import _read_marker, _source_shape
    parent = pending["parent_digest"]
    question = pending["question"]
    root = controller._planning_transcript_path().parent / "operator_review_receipts"
    if root.is_symlink():
        raise ValueError("Question receipts must belong to the canonical session directory.")
    if old["base"]["parent_digest"] != parent or earlier["base"]["parent_digest"] != parent:
        raise ValueError("The pending question belongs to another design revision.")
    point = pending.get("resolution_receipt")
    if point:
        paths = [_named(root, point["marker"])]
    else:
        # Prior Live releases rotated the pending ID without recording its receipt address.
        # Enumerate only bounded markers in the active, canonical, session-specific directory.
        if controller._state.run_id != controller._planning_session_id or root.parent.name != controller._planning_session_id:
            raise ValueError("This earlier question cannot be proven to belong to a single session.")
        paths = []
        for count, item in enumerate(root.iterdir(), start=1):
            if count > 128:
                raise ValueError("This session exceeds the bounded legacy receipt lookup.")
            if re.fullmatch(r"feedback-[0-9a-f]{64}\.json",item.name):
                paths.append(_named(root,item.name))
                if len(paths)>32:
                    raise ValueError("This session has too many unresolved receipts for unindexed question recovery.")
    matches = []
    for path in paths:
        row = _read(path)
        if row.get("status") != "resolution_answered":
            continue
        if not isinstance(row.get("provider_text"),str) or not row.get("delivery",{}).get("response_id"):
            raise ValueError("An existing resolution receipt is incomplete.")
        if sha256(row["provider_text"].encode()).hexdigest() != row.get("provider_text_sha256"):
            raise ValueError("An existing resolution receipt changed after delivery.")
        authored = read_operator_document(row["provider_text"])
        if row.get("view") == "clarification_answer.v2":
            if (set(authored) != {"kind","question","decision"}
                    or authored.get("decision") != row.get("clarification_decision")):
                continue
            authored = {"kind":authored["kind"],"question":authored["question"]}
        if authored != {"kind":"clarify","question":question}:
            continue
        source_path = _named(root, row["resolution_source"])
        source = _read_marker(source_path)
        if fingerprint(source) != row["marker_digest"]:
            raise ValueError("The question lost its original feedback response.")
        prior = _source_shape(old,source)
        produced = resolution_packet(earlier,previous_request=old["request"],previous_packet=prior,
            previous_response=source["provider_text"],previous_delivery=source["delivery"])
        if point:
            # The durable pointer binds exactly this question, original review and accepted operator request.
            if point.get("marker_digest") != fingerprint(row) or point.get("packet_digest") != row["packet_digest"]:
                raise ValueError("The stored pointer does not authenticate this question receipt.")
            if (row.get("parent_digest",parent) != parent or row.get("session_id",controller._planning_session_id) != controller._planning_session_id
                    or row.get("run_id",controller._state.run_id) != controller._state.run_id):
                raise ValueError("The resolution question no longer has the same owner.")
        if fingerprint(produced) != row["packet_digest"] and not (
                point and row.get("root_request_digest")==fingerprint(earlier["request"])
                and row.get("root_validation_digest")==fingerprint(produced)):
            continue
        matches.append((source_path,source,prior,path,row,produced))
    if len(matches) != 1:
        raise ValueError("Cannot identify one completed decision question for this session and reviewed feedback plan.")
    return matches[0]
