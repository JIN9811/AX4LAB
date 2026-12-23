"""Protect a prepared UTM command at the transport boundary."""
from utils.equipment_runtime_service import EquipmentRuntimeContractError, EquipmentDispatchConflict
from utils.utm_audit import worker_request


def send_once(store, mode, profile_id, worker, command, send):
    try:
        state, owner = store.claim_dispatch(
            run_id=command.get("run_id"), specimen_id=command.get("specimen_id"),
            sequence_id=command.get("sequence_id"), profile_id=profile_id, mode=mode,
            command={"program_id": command.get("program_id"), "worker": worker, "payload": command},
            **({"lookup_only": True} if send is None else {}))
    except EquipmentDispatchConflict as exc:
        return dict(ok=False, status="blocked", failure_code="UTM_DISPATCH_CONFLICT",
                    execution_id=exc.execution_id, retryable=False, message=str(exc))
    except EquipmentRuntimeContractError as exc:
        return dict(ok=False, status="blocked", failure_code="UTM_DISPATCH_CONFLICT", message=str(exc))
    if send is None and (not state or owner):
        return None
    identity = state["execution_id"]
    if not owner:
        receipt = state.get("completion") or {}
        acknowledged = receipt.get("status") == "worker_acknowledged"
        return {
            "ok": False,
            "status": "already_dispatched" if acknowledged else "effect_unknown",
            "worker_status": receipt.get("worker_status"),
            "execution_id": identity,
            "dispatch_replayed": True,
            "retryable": False,
            "operator_intervention_required": not acknowledged,
        }
    request = worker_request(command)
    # A crash on either side of send() leaves the durable claim in place.
    try:
        result = send()
    except Exception as exc:
        result = dict(ok=False, failure_code="UTM_TRANSPORT_INTERRUPTED", error_type=type(exc).__name__)

    if result.get("ok") is True:
        store.transition(identity, "VERIFYING")
        store.transition(identity, "COMPLETED", completion={
            "scope": "dispatch", "status": "worker_acknowledged", "worker_status": result.get("status")
        })
    else:
        store.transition(identity, "EFFECT_UNKNOWN")
        result.update(status="effect_unknown", retryable=False, operator_intervention_required=True)
    return {**result, "execution_id": identity, "dispatch_replayed": False,
            "worker_execution_id": result.get("execution_id"), "dispatch_request": request}
