"""Isolated Design and Specimen lanes for the two workcell transports."""

from copy import copy
from dataclasses import replace

from experiments.specimen_queue import has_lookahead, independent_slot
from orchestrator.state import Mode


def settings_for(owner):
    config = getattr(getattr(owner, "_deps", None), "system_config", {})
    # Older Test installations can still select their previous policy.
    if owner._state.mode == Mode.TEST and "virtual_scheduling" in config:
        return config["virtual_scheduling"] or {}
    return config.get("workcell_scheduling") or {}


def fabrication_peer(owner, parent, *, use_proposal=False):
    peer = copy(owner)
    peer._state = parent.model_copy(deep=True)
    peer._fabrication_peer = True
    if parent.mode == Mode.LIVE:
        peer._state.run_metadata["_workcell_printer_lane"] = True
    if not use_proposal:
        peer._state.run_metadata.pop("next_design_request", None)
    peer._append_planning_message = owner._append_planning_message
    peer._broadcast_event = owner._broadcast_event
    base = owner._deps.agent_context

    def current():
        if (
            owner._state is parent
            and (not base.owner_current_state or base.owner_current_state() is parent)
            and not (
                parent.is_paused
                or parent.stop_requested
                or parent.safe_stop_requested
                or parent.emergency_stop_requested
                or owner._active_safety_sources()
            )
        ):
            return peer._state
        return None

    peer._deps = replace(owner._deps, agent_context=replace(base, owner_current_state=current))
    return peer


def next_release(owner, coordinator, row, fill, *, prepare=None):
    """Capture the outstanding coordinates before switching to the test specimen."""
    state = owner._state
    meta = state.run_metadata
    queue = meta["specimen_pipeline"]
    reserved = len(queue["items"])
    if coordinator.report is None or reserved >= queue["limit"]:
        return None
    contract = meta.get("orchestrator_design_contract") or {}
    proposed = has_lookahead(state)
    initial = independent_slot(contract, reserved)
    if not proposed and not (
        initial
        and (
            not queue["completed"]
            or contract.get("phase")
            in {"fixed_replicate", "orchestrator_defined", "catalog_request"}
        )
    ):
        return None
    peer = fabrication_peer(owner, state, use_proposal=proposed)
    phase = "LHS" if initial else "BO"
    if initial and contract.get("phase") != "initial_design":
        phase = "Scheduled"
    release = coordinator.offer(
        peer, row, reserved + 1, phase, lambda: fill(peer, row["spec"]), proposal_ready=proposed
    )
    if coordinator.adaptive and prepare:
        async def advance():
            spec = await prepare(peer, row["spec"], reserved + 1)
            if coordinator.predictive:
                from app.workcell_preparation import prepare as warm
                try:
                    release.preparation = await warm(peer, spec, row["route"])
                except Exception as exc:
                    # An unavailable optional compiler is a cache miss, not a second design.
                    release.preparation.update(fallback=type(exc).__name__)
            return spec
        release.prepare = advance
    return release
