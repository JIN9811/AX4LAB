"""Restore a paused all-virtual queue from its owner state, never a Live journal."""

from __future__ import annotations

import asyncio
from copy import deepcopy

from orchestrator.state import Mode, Stage

KEY = "_virtual_reservations"
HANDOFF = ("orchestrator_design_contract", "design_report", "design_agent", "design_agent_payload",
           "specimen_result", "specimen_fabricated", "fabrication_report", "specimen_fabrication_report")


def capture(state, rows, peers, previous):
    """Retain packets only for outstanding work. Completed rows already have a projection."""
    meta = state.run_metadata
    view = meta["specimen_pipeline"]
    if not view["remaining"]:
        meta.pop(KEY, None)
        return
    pending = []
    for row in rows:
        if row["status"] == "accepted":
            continue
        worker = peers.get(row["n"])
        source = worker._state.run_metadata if worker else meta
        pending.append(dict(row=deepcopy(row), handoff=deepcopy({k: source[k] for k in HANDOFF if k in source})))
    meta[KEY] = dict(run_id=state.run_id, experiment_id=state.experiment_id, pending=pending,
                     previous=deepcopy(previous), limit=view["limit"], completed=view["completed"])


def load(state, total):
    from app.virtual_series import all_virtual

    meta = state.run_metadata
    saved = meta.get(KEY) or {}
    view = meta.get("specimen_pipeline") or {}
    if (state.mode != Mode.TEST or not view.get("virtual") or saved.get("run_id") != state.run_id
            or saved.get("experiment_id") != state.experiment_id or saved.get("limit") != total
            or total != view.get("limit") or saved.get("completed") != view.get("completed")):
        raise ValueError("The paused virtual queue does not match this session.")
    outstanding = {r["row"]["n"]: r for r in saved["pending"]}
    rows, handoffs = [], {}
    for item in view["items"]:
        n = item["ordinal"]
        if item["status"] == "accepted":
            order = item["accepted_order"]
            row = dict(n=n, status="accepted", changed=order, accepted_order=order,
                       route=dict(printer=item["printer"], station=item["station"]),
                       spec=dict(specimen_id=item["specimen_id"], geometry_type=item.get("geometry_type")),
                       design=item["parameters"], timing={k: item[k] for k in (
                           "fabrication_started", "fabrication_finished", "testing_started", "accepted_at") if k in item})
            if item.get("catalog_observation"):
                row["catalog_observation"] = item["catalog_observation"]
        else:
            record = outstanding[n]
            row = record["row"]
            if (not all_virtual(row["spec"], state) or row["spec"]["specimen_id"] != item["specimen_id"]
                    or row["route"]["printer"] != item["printer"] or row["route"]["station"] != item["station"]):
                raise ValueError("The pending virtual reservation has changed.")
            handoffs[n] = record["handoff"]
        rows.append(row)
    return dict(run_id=state.run_id, rows=deepcopy(rows), pending=deepcopy(handoffs),
                previous=saved.get("previous"), stage=state.stage if any(
                    r["status"] == "testing" for r in rows) else None)


async def resume(owner, hold):
    state = owner._state
    context = state.run_metadata.get("_planning_resume_context") or {}
    reason = hold(owner)
    if reason:
        return dict(ok=False, status="blocked", message=reason)
    try:
        saved = load(state, context["total_cycles"])
    except (ValueError, TypeError, KeyError) as exc:
        return dict(ok=False, status="blocked", message=str(exc))

    async def execute():
        from app.virtual_series import run
        try:
            return await run(owner, context["current_spec"], context["design_constraints"],
                             context["total_cycles"], checkpoint=saved)
        except Exception:
            if owner._state is state:
                state.is_paused = True
            raise

    state.is_paused = False
    owner._set_planning_handoff_task(asyncio.create_task(execute()))
    return dict(ok=True, status="resumed", run_id=state.run_id)
