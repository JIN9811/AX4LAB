"""Coordinate graph-ready agent work with equipment events in Live and Test."""

from __future__ import annotations

import asyncio
import json
from contextvars import copy_context
from time import perf_counter

from agents.harness.integration import EndpointBindingChanged, InitialEndpointUnavailable
from agents.harness.owner_decision import NATIVE_INSTRUCTION, OwnerDecision, OwnerInputsChanged
from experiments.equipment_scheduler import EquipmentScheduler
from orchestrator.agent_scheduler import AgentScheduler
from orchestrator.state import Mode, Stage


async def choose(controller, facts):
    """Only a proposal is returned. No device transport or workflow start."""
    state = controller._state
    ctx = controller._deps.agent_context
    agent = OwnerDecision(
        ctx,
        "orchestrator",
        "orchestrator_plan",
        state=state,
        valid=lambda: controller._state is state,
        inputs=lambda: facts,
    )
    if not agent.native:
        raise RuntimeError("Set up the native orchestrator before collecting a new trace.")
    prompt = (
        NATIVE_INSTRUCTION
        + "Select one workcell schedule candidate at this event. Minimize time to the next finished print. "
        "If both options finish at the same time, prefer more measured results. "
        "LHS is independent. BO fits only measured observations and accounts for pending designs via X_pending. "
        "Only local computation may overlap. Reserve an available printer before publishing. Transfers, scale and UTM remain serial. "
        "Return only candidate_id through the tool. Never authorize physical actions. Forecast in seconds: "
        + json.dumps(facts)
    )
    t = perf_counter()
    # This advisory tool has no effects. The forecast is already bound to
    # this request. Requiring it again as generated text added a failure mode.
    choices = facts["choices"]
    offered = {"propose_workcell_schedule": {"candidate_id": list(choices)}}
    for attempt in range(2):
        try:
            reply = await agent.complete(
                prompt, offered, timeout_s=90, priority=10, owner="workflow:workcell-schedule"
            )
            choice = json.loads(reply.text)["arguments"]["candidate_id"]
            break
        except (OwnerInputsChanged, EndpointBindingChanged, InitialEndpointUnavailable):
            raise
        except ValueError:
            if attempt:
                raise
            agent.verify()
            prompt += " Use exactly one argument, candidate_id, with value release or await_result."
    selected = choices[choice]
    other = choices["await_result" if choice == "release" else "release"]
    reason = (
        f"Forecast {selected['estimated_print_finish_s']}s vs "
        f"{other['estimated_print_finish_s']}s. "
        f"{selected['measured']} measured, {selected['pending']} pending."
    )
    return dict(
        **facts,
        choice=choice,
        reason=reason,
        attempts=attempt + 1,
        evidence_refs=["forecast"],
        inference_s=round(perf_counter() - t, 4),
    )


class WorkcellCoordinator:
    """The owning loop commits each handoff once. Advisory work owns no devices."""

    def __init__(self, state, routes, settings, *, memory_root=None):
        self.state = state
        self.equipment = EquipmentScheduler(routes, settings)
        self.report = None
        if settings:
            saved = state.run_metadata.get("workcell_schedule") or {}
            self.report = state.run_metadata["workcell_schedule"] = {
                "run_id": state.run_id,
                "policy": settings["policy"],
                "bo_pending_limit": settings.get("bo_pending_limit", 2),
                "bo_pending_trend": bool(settings.get("adaptive") and settings.get("bo_pending_trend")),
                "decisions": saved.get("decisions", []) if saved.get("run_id") == state.run_id else [],
                "agents": saved.get("agents", []) if saved.get("run_id") == state.run_id else [],
                "equipment": {},
            }
        self.agents = AgentScheduler(self.report, adaptive=bool(settings and settings.get("adaptive")))

        self.operations = None
        self.predictive = bool(settings and settings.get("predictive_preparation"))
        self.adaptive = None
        self.considered_ready = None
        if settings and settings.get("adaptive"):
            from orchestrator.adaptive_schedule import AdaptiveSchedule
            self.adaptive = AdaptiveSchedule(state, self.equipment, self.report, settings,
                                             memory_root if state.mode == Mode.LIVE else None)

            from orchestrator.workcell_operations import Operations
            if saved.get("run_id") == state.run_id:
                for key in ("twin", "assignments", "cost_samples", "cursor", "archived"):
                    if key in saved:
                        self.report[key] = saved[key]
            self.operations = Operations(state, self.adaptive, settings, memory_root)

    async def start(self, first, total):
        if self.operations:
            await self.operations.start(first, total)

    def rank(self, routes, spec, ordinal, *, pinned=False):
        if self.operations:
            return self.operations.rank(routes, spec, ordinal, pinned=pinned)
        return routes

    async def close(self):
        await self.agents.close()
        if self.adaptive:
            await self.adaptive.close()
        if self.operations:
            await self.operations.close()

    async def pickup_window(self, ready, monitoring):
        """One event-driven opportunity before dispatch, never during motion."""
        if (not self.adaptive or not self.adaptive.pickup_window or len(ready) != 1
                or not monitoring or self.equipment.active is not None):
            return None
        ordinal = ready[0]["n"]
        if self.considered_ready == ordinal:
            return None
        await self.adaptive.settle()
        forecast = self.report.get("forecast") or {}
        peer = forecast.get("next_pickup")
        if not forecast.get("pickup_delay_s") or peer not in monitoring:
            return None
        self.considered_ready = ordinal
        return peer, forecast["pickup_delay_s"]

    async def pickup(self, ready):
        if self.adaptive and len(ready) > 1:
            await self.adaptive.settle()
            n = self.report.get("forecast", {}).get("next_pickup")
            for row in ready:
                if row["n"] == n:
                    return row
        return min(ready, key=lambda r: r["changed"])

    def update(self, view, rows=()):
        if self.report is None:
            return
        if self.adaptive:
            if self.operations and rows:
                self.operations.update(view, rows)
            self.adaptive.update(view, rows)
        view["forecast_release"] = True
        self.report["equipment"] = {
            "testing": self.equipment.active,
            "released": self.equipment.released,
            "printers": {
                r["printer"]: r["ordinal"]
                for r in view["items"]
                if r["status"] != "accepted" and r["ordinal"] != self.equipment.released
            },
        }

    def offer(self, worker, row, ordinal, phase, fill, *, proposal_ready=False):
        """Snapshot the candidate once, before installing the next specimen's graph."""
        costs = (self.adaptive.costs(row["route"]["printer"]) if self.adaptive
                 else self.equipment.forecast)
        n = row["n"]
        queue = self.state.run_metadata["specimen_pipeline"]
        measured = queue["completed"]
        unavailable = row["route"].get("unavailable_s", 0)
        facts = {
            "event": "placement_forecast",
            "testing": n,
            "next_specimen": ordinal,
            "phase": phase,
            "printer": row["route"]["station"],
            "printer_unavailable_s": unavailable,
            "proposal_ready": proposal_ready,
            "utm_busy_s": costs.test_s,
            "choices": costs.choices(
                measured=measured,
                pending=len(queue["items"]) - measured,
                adaptive=phase == "BO" and not proposal_ready,
                unavailable_s=unavailable,
            ),
        }
        if self.adaptive:
            forecast = self.report.get("forecast", {})
            facts["horizon"] = dict(pickup=n,
                count=forecast.get("horizon"), predicted_pickup_wait_s=forecast.get("pickup_wait_s"),
                printer_unavailable=forecast.get("unavailable", []))
        return Release(self, worker, facts, fill)


class Release:
    """Start a proposal on transfer. Only confirmed placement frees the printer."""

    def __init__(self, coordinator, worker, facts, fill):
        self.coordinator = coordinator
        self.worker = worker
        self.facts = facts
        self.fill = fill
        self.consult = None
        self.draft = None
        self.committed = False
        self.ordinal = facts["next_specimen"]
        self.live = coordinator.state.mode == Mode.LIVE
        # Start background agents outside the UTM node's tool and archive scope.
        self.context = copy_context()
        self.ticket = None
        self.prepare = None
        self.prepared = None
        self.preparation = {}

    async def _consult(self):
        decision = await choose(self.worker, self.facts)
        if self.prepare and decision.get("choice") == "release":
            resources = self.coordinator.agents.resources()
            if resources.get("conserve"):
                decision["advance_design"] = False
                decision["deferred_for"] = [k for k in ("cpu_busy", "gpu_busy", "memory_busy")
                                            if resources.get(k)]
                return decision
            # A detached peer may compute the design during transfer. It cannot
            # reserve a printer or publish until the owner calls fill().
            self.prepared = self.coordinator.agents.start(
                "advance_design", self.ordinal, self.prepare, background=True)
            decision["advance_design"] = True
            if self.coordinator.predictive:
                decision["preparation"] = self.preparation
        return decision

    async def prepared_design(self, fallback):
        if self.prepared is None:
            return await fallback()
        task, self.prepared = self.prepared, None
        return await self.coordinator.agents.join(task)

    def before(self, stage):
        if self.committed:
            return
        agents = self.coordinator.agents
        if stage == Stage.MANIPULATION and self.consult is None:
            self.consult = agents.start(
                "orc", self.ordinal, self._consult, background=True
            )
        if stage == Stage.EQUIPMENT and not self.live:
            self._commit()

    def measuring(self, ticket):
        """The live graph calls here only after the equipment receipt has started."""
        from utils.utm_clear_cycle import matches

        state = self.coordinator.state
        if (self.committed or not self.live or not ticket or ticket["operation"] != "measure"
                or not matches(state, ticket) or state.loop_count + 1 != self.facts["testing"]):
            return
        self.ticket = ticket
        self.context.run(self._commit)

    def _commit(self):
        self.committed = True
        if not self.live:
            self.coordinator.equipment.placed(self.facts["testing"])
        self.draft = self.coordinator.agents.start("refill", self.ordinal, self._refill, background=True)

    async def _refill(self):
        schedule = self.coordinator
        decision = {**self.facts, "choice": "await_result"}
        if self.consult is not None and self.consult.done():
            try:
                decision = await schedule.agents.join(self.consult)
            except asyncio.CancelledError:
                if not self.consult.cancelled() or asyncio.current_task().cancelling():
                    raise
                decision["fallback"] = "advice_cancelled"
            except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
                # Keep the ordinary post-measurement path on advisory failure.
                decision["fallback"] = type(exc).__name__
        else:
            decision["fallback"] = "advice_not_ready"
            if self.consult is not None:
                self.consult.cancel()
                await asyncio.gather(self.consult, return_exceptions=True)
                schedule.agents.active.discard(self.consult)
        schedule.report["decisions"].append(decision)
        if decision["choice"] == "release":
            fallback = await self.fill()
            if self.preparation:
                decision["preparation"] = self.preparation
            if fallback:
                decision.update(choice="await_result", fallback=fallback)
        if self.prepared is not None:
            self.prepared.cancel()
            await asyncio.gather(self.prepared, return_exceptions=True)
            schedule.agents.active.discard(self.prepared)
            self.prepared = None

    async def settle(self):
        if self.draft is not None:
            await self.coordinator.agents.join(self.draft)
            self.draft = None
