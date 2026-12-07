"""Replay FIFO candidate events against recorded offline checkpoints without dispatching."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from experiments.disconnected_lab.contracts import Route, digest

Units = Annotated[int, Field(ge=0)]
Checksum = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class _Limits(_Record):
    cost_units: dict[str, Units]
    budget_units: Units


class _Checkpoint(_Record):
    digest: Checksum
    approved: Checksum | None
    status: Literal["awaiting_approval", "ready", "running", "waiting_mass", "complete"]
    order: list[str]
    completed: dict[str, Checksum]
    inflight: str | None
    attempts: dict[str, Annotated[int, Field(gt=0)]] | None = None
    reason: str | None = None
    plan: dict | None = None


class _Capture(_Record):
    review: _Checkpoint
    result: _Checkpoint
    stages: list[dict]
    trace: list[dict]


class _Event(_Record):
    seq: Annotated[int, Field(gt=0)]
    run_id: str
    node_id: str | None
    available_actions: list[str]
    checkpoint: _Checkpoint


class _Schedule:
    def __init__(self, capture, limits):
        capture = _Capture.model_validate(capture)
        self.limits = _Limits.model_validate(limits)
        final = capture.result
        plan = final.plan
        if not isinstance(plan, dict) or capture.review.plan != plan:
            raise ValueError("Review and result refer to different plans")
        if (plan.get("schema"), plan.get("transport"), plan.get("evidence")) != (
                "ax4lab.disconnected_lab.v1", "recording_only", "synthetic"):
            raise ValueError("Expected a disconnected synthetic plan")
        if not all(isinstance(plan.get(k), str) and plan[k] for k in ("run_id", "specimen_id")):
            raise ValueError("Missing run or specimen identity")
        if type(plan.get("cycle")) is not int or plan["cycle"] < 1:
            raise ValueError("Invalid cycle")
        self.run_id = plan["run_id"]
        self.plan_digest = digest(plan)
        self.steps = {step.id: step for step in Route.model_validate(plan.get("route")).steps}
        self.actions = {s.action for s in self.steps.values()}
        if set(self.limits.cost_units) != self.steps.keys():
            raise ValueError("Stage costs must cover precisely the submitted route")
        if final.digest != self.plan_digest or capture.review.digest != self.plan_digest:
            raise ValueError("Recorded plan digest mismatch")
        if final.approved is not None and final.approved != self.plan_digest:
            raise ValueError("Recorded approval belongs to a different plan")
        self.approval = final.approved
        receipts = {row.get("stage"): row for row in capture.stages if isinstance(row.get("stage"), str)}
        if len(receipts) != len(capture.stages) or receipts.keys() != final.completed.keys():
            raise ValueError("Capture has missing, duplicate or unexpected stage receipts")
        expected_trace = [{"node_id": n, "artifact_id": final.completed.get(n)} for n in final.order]
        if capture.trace != expected_trace:
            raise ValueError("Completion events do not match the recorded results")
        self.captured = final.completed
        self.order = tuple(final.order)
        self.terminal_status = final.status
        self.selected = set()
        self.final_attempts = final.attempts
        self.completed_count = 0
        self.reconcile = final.inflight is not None
        self._check_progress(final)
        self._verify_receipts(plan, receipts)
        # Future evidence verifies the capture but cannot satisfy an earlier dependency.
        self.completed_count = 0

    def _check_progress(self, checkpoint):
        done = checkpoint.completed
        count = len(done)
        attempts = checkpoint.attempts
        if attempts is not None:
            if (not attempts.keys() <= self.steps.keys() or not done.keys() <= attempts.keys()
                    or any(value > (self.final_attempts or {}).get(node, 0) for node, value in attempts.items())
                    or any(attempts[node] != self.final_attempts[node] for node in done)):
                raise ValueError("Attempt counters disagree with the sealed route")
        if (tuple(checkpoint.order) != self.order[:count] or set(checkpoint.order) != done.keys()
                or not done.items() <= self.captured.items() or count < self.completed_count):
            raise ValueError("Invalid or regressing checkpoint history")
        if checkpoint.status == "complete" and (done.keys() != self.steps.keys() or checkpoint.inflight is not None):
            raise ValueError("Incomplete terminal checkpoint")
        if done and checkpoint.approved != self.plan_digest:
            raise ValueError("Completion without matching approval")
        self.completed_count = count

    def _verify_receipts(self, plan, receipts):
        """Verify bulky stage evidence once. Event processing keeps only its immutable hashes."""
        visited = set()
        for node in self.order:
            row = receipts.get(node)
            step = self.steps.get(node)
            if step is None or row is None or not set(step.after) <= visited:
                raise ValueError("Missing stage evidence or dependency")
            if self.final_attempts is not None and row.get("attempt") != self.final_attempts[node]:
                raise ValueError("Completed receipt does not match the final attempt")
            if (row.get("parent_sha256") != (self.captured[step.after[0]] if step.after else None)
                    or row.get("approved_digest") != self.plan_digest or row.get("stage") != node
                    or row.get("action") != step.action or row.get("source") != "synthetic_rehearsal"
                    or any(row.get(k) != plan[k] for k in ("run_id", "cycle", "specimen_id"))
                    or digest(row) != self.captured[node]):
                raise ValueError("Stage evidence does not match checkpoint")
            visited.add(node)

    def decide(self, event):
        cp, node = event.checkpoint, event.node_id
        if (event.run_id != self.run_id or cp.digest != self.plan_digest
                or (cp.plan is not None and digest(cp.plan) != self.plan_digest)):
            raise ValueError("Event belongs to a different run or route")
        if ((node is not None and node not in self.steps) or set(event.available_actions) - self.actions
                or (cp.inflight is not None and cp.inflight not in self.steps)):
            raise ValueError("Unregistered candidate, capability or claim")
        self._check_progress(cp)
        # Reserve selected work immediately. A later receipt consumes that same reservation.
        costs = self.limits.cost_units
        remaining = self.limits.budget_units - sum(costs[n] for n in self.selected | cp.completed.keys())
        self.reconcile |= cp.inflight is not None
        if self.reconcile:
            return "reconciliation_required", remaining
        if self.approval is None or cp.approved != self.approval or cp.status == "awaiting_approval":
            return "approval_required", remaining
        if remaining < 0:
            return "recorded_cost_exceeds_budget", remaining
        if self.terminal_status == "waiting_mass" and self.completed_count == len(self.captured):
            return "waiting_mass", remaining
        if cp.status in {"complete", "waiting_mass"}:
            return cp.status, remaining
        if node is None:
            return "no_candidate", remaining
        if node in cp.completed:
            return "already_completed", remaining
        if node in self.selected:
            return "already_selected", remaining
        step = self.steps[node]
        if not set(step.after) <= cp.completed.keys():
            return "dependency_pending", remaining
        if step.action not in event.available_actions:
            return "resource_unavailable", remaining
        if costs[node] > remaining:
            return "budget_exhausted", remaining
        self.selected.add(node)
        return "selected", remaining - costs[node]


def replay_trace(capture, limits, events, *, resume=None):
    """Rebuild reservations from the sealed trace and yield only decisions after the cursor."""
    schedule = _Schedule(capture, limits)
    chain = digest([schedule.plan_digest, schedule.approval, schedule.captured, schedule.terminal_status, schedule.reconcile, limits])
    if resume is not None and not re.fullmatch(r"[1-9][0-9]*:[0-9a-f]{64}", resume):
        raise ValueError("Invalid replay cursor")
    cursor_seen = resume is None
    last_seq, last_hash = 0, ""
    for raw in events:
        event = _Event.model_validate(raw)
        event_hash = digest(raw)
        if event.seq == last_seq and event_hash == last_hash:
            continue
        if event.seq != last_seq + 1:
            raise ValueError("Conflicting or missing event sequence")
        last_seq, last_hash = event.seq, event_hash
        reason, remaining = schedule.decide(event)
        chain = digest([chain, event_hash])
        cursor = f"{last_seq}:{chain}"
        if cursor_seen:
            yield {"seq": last_seq, "node_id": event.node_id, "reason": reason,
                   "remaining_units": remaining, "cursor": cursor}
        elif cursor == resume:
            cursor_seen = True
    if not cursor_seen:
        raise ValueError("Replay cursor does not match this trace")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="Existing disconnected-lab JSON export")
    parser.add_argument("trace", type=Path, help="JSONL cost policy followed by candidate events")
    parser.add_argument("--resume", metavar="CURSOR", help="Verify the prefix and print only subsequent decisions")
    args = parser.parse_args()
    try:
        with args.capture.open("rb") as source:
            raw = source.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("Capture exceeds 1 MiB")
            capture = json.loads(raw)
        with args.trace.open("rb") as stream:
            def records():
                while line := stream.readline(1024 * 1024 + 1):
                    if len(line) > 1024 * 1024:
                        raise ValueError("Trace record exceeds 1 MiB")
                    yield json.loads(line)
            lines = records()
            for decision in replay_trace(capture, next(lines, None), lines, resume=args.resume):
                print(json.dumps(decision, sort_keys=True))
    except ValidationError as exc:
        fields = [".".join(map(str, e["loc"])) or "record" for e in exc.errors(include_input=False)]
        parser.exit(2, "Invalid offline trace fields: " + ", ".join(fields) + "\n")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Invalid offline trace: {exc}\n")


if __name__ == "__main__":
    main()
