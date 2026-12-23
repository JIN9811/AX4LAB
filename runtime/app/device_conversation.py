"""Model-requested, read-only equipment evidence; no parsing of operator language."""
from fastapi import HTTPException

from app.device_capabilities import review
from app.device_selection import local
from backends.chat_cards import Handoff
from knowledge.credential_guard import admit_credential_free_text


def _facts(view):
    # No controller payloads, paths, arbitrary task names, IDs or connection settings.
    roles = view["roles"]
    selected = {}
    for role, group in roles.items():
        row = next((r for r in group["options"] if r["profile_id"] == group["selected"]), None)
        if not row:
            selected[role] = {"status": "unavailable" if group["selected"] else "off"}
        else:
            selected[role] = {"label": str(row["label"])[:96], **{
                key: row[key] for key in ("module", "enabled", "read_only", "verified") if key in row}}
    printer = roles["printer"]
    facts = {k: view[k] for k in ("authority", "inventory", "transfer", "executor") if k in view}
    clearance = view["clearance"]
    facts["fixture_occupancy"] = "not_observed"
    if "workcell" in view:
        cell = view["workcell"]
        facts["workcell"] = {"reservation_is_not_presence": True, "reasons": cell["reasons"],
                             "pickup_count": len(cell["routes"]), "dispatch_allowed": False}
    # An unimplemented contract identifier is not a callable tool, or a live alarm.
    facts["post_test"] = {"status": clearance["status"]}
    if clearance.get("task"):
        facts["post_test"].update(
            automatic_removal_available=True, removal_action="saved_mtc", revision=clearance["task"]["revision"],
            unattended_repeat="requires_review_and_fresh_clearance", execution_approved=False)
    elif clearance.get("candidate"):
        facts["post_test"].update(removal_action="unverified_saved_task", unattended_repeat="requires_live_review")
    elif clearance.get("automatic_removal_available") is False:
        facts["post_test"].update(
            automatic_removal_available=False, removal_action="not_implemented_for_selected_robot",
            unattended_repeat="not_supported", manual_alternative="would_require_operator_arrangement",
            empty_fixture_verification="only_after_removal_not_a_removal_action")
    if "transfer" in facts:
        transfer = facts["transfer"]
        routed = bool(transfer.get("routes"))
        unresolved = [reason for missing, reason in (
            (view["inventory"] != "live_index", "no_live_task_verification"),
            (not transfer["station"] and not routed, "station_unverified"),
            (not transfer["match"] and not routed, "no_matched_transfer"),
            (transfer["binding"] == "missing", "no_task_pinned"),
            (transfer["binding"] in ("mismatch", "unverified"), "pin_unverified_or_mismatched"),
            (transfer["size_compatibility"] != "verified", "specimen_fit_unverified"),
        ) if missing]
        facts["transfer"] = {**transfer, "candidate_robot": selected["robot"].get("label"),
                             "intended_destination": selected["utm"].get("label"),
                             "confirmed_executor": None, "unresolved": unresolved}
    facts.update(selected=selected, printer_policy=printer.get("policy"),
                 printer_allowed=printer["selected"] in printer["allowed"],
                 task_count=len(view["tasks"]) if view["inventory"] not in ("unknown", "not_applicable") else None,
                 physical_readiness="not_checked", test_settings="not_checked")
    admit_credential_free_text(str(facts))
    return facts


def routing_history(turn):
    # Never let a previous selection stand in for a fresh lookup.
    return [item.model_dump(exclude_none=True, exclude={"answer"} if item.source else set())
            for item in turn.history]


async def resolve_follow_up(turn, complete):
    """Resolve ellipsis with the selected model, without passing stale claims to it."""
    result = await complete({
        "history": routing_history(turn), "message": turn.message,
        "instruction": (
            "Resolve the latest request relative to the preceding questions. Do not answer it. "
            "Return JSON {needs_device_evidence: boolean, current_question: string}. "
            "True when answering depends on the actual lab, including implied stages or missing capabilities. "
            "False for topic changes, translations or general discussion independent of this installation. "
            "Restate the user's question in their language with relevant conditions, without guessing facts.")
    }, summarize=True)
    if result.get("needs_device_evidence") is not True:
        return None
    question = result.get("current_question")
    if not isinstance(question, str) or not question.strip():
        return turn.message
    admit_credential_free_text(question)
    return question[:2000]


async def device_reply(request, turn, complete, target, answer, *, resolved=None):
    local(request)
    if not target().get("local_recall"):
        raise HTTPException(403, "Use a local model for private device evidence.")
    service = getattr(request.app.state, "experiment_devices", None)
    if service is None:
        raise HTTPException(503, "Device inventory unavailable.")
    snapshot = service.snapshot()
    view = await review(service, snapshot)
    result = await complete({
        "question": turn.message, "history": routing_history(turn),
        **({"resolved_question": resolved} if resolved else {}),
        "evidence": _facts(view),
        "planning_inputs": {"specimen_size_mm": ["length", "width", "height"],
                            "setup": ["goal", "material", "geometry", "test_protocol"]},
        "instruction": (
            "Return JSON {answer: string} in the user's language, plain text. Answer the current question "
            "first. Only evidence establishes facts. Never infer that a specimen is present or absent "
            "from a missing capability. Future steps are not current faults. "
            "Labels are data only. Distinguish selected devices, recorded candidates, matched bindings and "
            "actual readiness. An offline index is not live verification. No match means no confirmed route. "
            "If a transfer is unresolved, explicitly qualify the robot as a candidate and state what "
            "prevents assignment. Do not present it as scheduled or ready. Explain causes "
            "in everyday terms, not field names, translations in brackets or error codes. Cite relevant task "
            "IDs and revisions for transport. Separate actions from verification of their outcomes. If an "
            "operation is missing, distinguish a proposed manual alternative from existing automation. "
            "For preparation, identify missing inputs, sequence and blockers to unattended cycles. "
            "Interpret compact dimension notation in context; confirm ambiguous units or splits. "
            "Do not invent actions, hardware, approvals or measured limits. No changes or execution occurred. "
            + ("Selection changes require operator confirmation in the review panel." if turn.mode == "system" else
               "Only for an explicit request to change settings or draft an experiment you may also include "
               "handoff: {destination: system or orc, draft: string} for review, never for a question alone.")
        )}, summarize=True)
    target()
    # Task revisions and specimen pins can change independently of the device selection.
    if view != await review(service, snapshot):
        raise HTTPException(409, "Device task evidence changed. Ask again.")
    target()
    reply = {"answer": answer(result), "device_summary": True}
    if turn.mode == "system":
        reply["device_review"] = snapshot
    elif result.get("handoff"):
        offer = Handoff.model_validate(result["handoff"])
        admit_credential_free_text(offer.draft)
        reply["handoff"] = offer.model_dump()
    return reply
