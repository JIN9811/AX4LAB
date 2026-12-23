"""Manual access: AX4LAB web interface."""

from __future__ import annotations

from fastapi import HTTPException
from utils.operator_teleop_handoff import OperatorTeleopHandoffError


def bind_manual_access(services):
    def _check_manual_entry(action: str, payload: dict, *, reserve=False):
        from experiments.workcell import Busy, Workcell

        handoff = None
        try:
            if action == "lerobot.teleoperate.start" and (payload.get("handoff_token") or payload.get("handoff_run_id")):
                handoff = services.controller.teleop_handoff_status(run_id=payload.get("handoff_run_id"),
                                                           handoff_token=payload.get("handoff_token"))
                if handoff.get("status") != "pending_operator_teleop_handoff":
                    raise Busy("TELEOP_HANDOFF_BINDING_INVALID")
            cell = Workcell(services.RUNTIME_PATHS.memory_root)
            binding = dict(state=services.controller._state if handoff else None, handoff=handoff)
            if reserve:
                return cell, cell.begin_manual(action, **binding)
            cell.check_manual_entry(action, **binding)
        except (Busy, OperatorTeleopHandoffError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def _manual_windows_run(bridge, payload):
        try:
            cell, entry = _check_manual_entry("equipment.pyautogui.run", payload, reserve=True)
        except HTTPException as exc:
            if exc.detail == "WORKCELL_OCCUPIED" and hasattr(bridge, "existing_dispatch"):
                existing = bridge.existing_dispatch(payload)
                if existing:
                    return existing
            raise
        result = bridge.run(payload)
        cell.record_manual(entry, result, synchronous=True)
        return result

    return (
        _check_manual_entry,
        _manual_windows_run,
    )
