"""Dispatch installed bridge extensions after graph scope and Guardian review."""
from copy import deepcopy
import hashlib
import json

from experiments.resource_claims import ClaimStore
from orchestrator.state import Mode
from policies.guardian_condition import guardian_review_hold
from utils.agent_artifact_archive import record_tool_artifact


def _permission(tool, state, stage, request):
    if (state is None or state.mode != Mode.LIVE or state.stage != stage or not state.run_id
            or state.is_paused or state.emergency_stop_requested or state.safe_stop_requested
            or state.stop_requested or guardian_review_hold(state)):
        raise PermissionError("No active device scope")
    receipt = tool.approval(state, deepcopy(request))
    if type(receipt) is not str or not receipt.strip():
        raise PermissionError("A verified, single-use approval is required")
    return receipt


def invoke_installed(tool, state, stage, payload, root, *, current, ticket, accepted):
    """Only installed code resolves approvals. Never accept a flag as evidence."""
    request = deepcopy(payload)
    if current and not current():
        raise PermissionError("Retired module binding")
    if tool.effect == "read":
        return tool.handler(request)

    identity = (state.run_id, state.experiment_id, state.loop_count) if state else None
    receipt = _permission(tool, state, stage, request)
    # One authorization cannot be reused with a different payload or on a retry.
    key = json.dumps([tool.name, receipt], ensure_ascii=False).encode()
    authorization = "bridge:" + hashlib.sha256(key).hexdigest()
    claims = ClaimStore(root)
    from utils.utm_clear_cycle import matches
    if ticket and (not matches(state, ticket) or ticket["operation"] not in
                   ({"measure"} if stage.value == "equipment" else {"transfer", "remove"}
                    if stage.value == "manipulation" else set())):
        raise PermissionError("Foreign workcell step")
    borrowed = claims.begin_extension(authorization, tool.resources, ticket)
    # An error after intent is deliberately not a release. Even a lost reply can
    # represent physical completion and must never cause a second dispatch.
    record_tool_artifact("tool_started", tool.name, request)
    try:
        if (_permission(tool, state, stage, request) != receipt or
                (state.run_id, state.experiment_id, state.loop_count) != identity
                or (ticket and not matches(state, ticket)) or (current and not current())):
            raise PermissionError("Approval changed before dispatch")
        result = tool.handler(deepcopy(request))
        if (not isinstance(result, dict) or not accepted(result)
                or result.get("ok") is not True or result.get("terminal") is not True
                or result.get("safe_stop_recommended") or result.get("failure_code") or result.get("error")
                or str(result.get("status", "completed")).lower() not in {"completed", "success", "ok", "done", "executed", "verified"}
                or tool.verify(receipt, request, deepcopy(result)) is not True):
            raise ValueError("Missing or inconsistent terminal evidence")
        record_tool_artifact("tool_result", tool.name, result)
        claims.finish_extension(authorization, tool.resources, ticket, borrowed)
        return result
    except Exception as exc:
        record_tool_artifact("tool_failed", tool.name, {"error_type": type(exc).__name__})
        raise
