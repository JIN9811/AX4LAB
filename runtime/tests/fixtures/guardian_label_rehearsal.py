"""Inert Guardian acceptance fixture. No production importer, model client, or device handler."""
import asyncio
from contextlib import asynccontextmanager, closing, nullcontext
from copy import deepcopy
from dataclasses import dataclass
from difflib import unified_diff
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from unittest.mock import AsyncMock

from pydantic import BaseModel, ConfigDict, Field

from agents.core.guardian.agent import GuardianAgent
from app.run_recovery import claim_recovery
from orchestrator.approval_binding import fingerprint
from orchestrator.orchestrator_checkpoint import handoff_checkpoint
from orchestrator.state import Mode, Stage
from policies.guardian_condition import open_blocker, recovery_inputs, revision
from policies.guardian_gate import guardian_gate
from policies.guardian_gate_lifecycle import complete_agent_attempt, new_agent_attempt
from policies.validation_policy import validate_agent_output
from tools.repository_layout.sandbox import require_boundary

TARGET = "label_length.sql"
OWNER = "fixture_label_helper"
BROKEN = b"SELECT length(?) + 1\n"
RECIPES = {"count_characters": b"SELECT length(?)\n", "count_bytes": b"SELECT length(CAST(? AS BLOB))\n"}
CASES = (("", 0), ("ABCDE", 5), ("한글", 2))
KEY = "fixture:label-check-to-design"


class Hold(ValueError):
    pass


Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    classification: Literal["local_helper_defect"]
    target: Literal["label_length.sql"]
    recipe: Literal["count_characters", "count_bytes"]
    scope: Digest
    original: Digest
    diff: Digest


def sha(data):
    return hashlib.sha256(data).hexdigest()


def difference(source):
    return "".join(unified_diff(BROKEN.decode().splitlines(True), source.decode().splitlines(True),
                                fromfile="a/" + TARGET, tofile="b/" + TARGET)).encode()


def read_file(path, limit=4096):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise Hold("Unexpected fixture artifact")
        return stream.read(limit + 1)


def write_new(path, data):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def regress(source):
    # Only these host-authored single SELECT expressions can reach an in-memory database.
    if source not in (BROKEN, *RECIPES.values()):
        raise Hold("Unrecognized helper implementation")
    with closing(sqlite3.connect(":memory:")) as db:
        return [{"input": label, "expected": expected, "actual": db.execute(source.decode(), (label,)).fetchone()[0]}
                for label, expected in CASES]


class RecordedGemma:
    """Replay one typed answer to the fixture prompt without contacting a provider."""
    def __init__(self, edits):
        self.edits = edits

    async def complete(self, prompt):
        await asyncio.sleep(0)
        option = self.edits.get("recipe", "count_characters")
        return {"classification": "local_helper_defect", "target": TARGET, "scope": prompt["scope"],
                "original": prompt["original"], "diff": prompt["allowed_diffs"].get(option, ""),
                "recipe": option, **self.edits}


def require_test_loop(controller, loop):
    from tests.unit.test_langgraph_runtime import _ObservedOrchestrator, _StaticStageAgent

    require_boundary()
    if (os.environ.get("AX4LAB_GUARDIAN_LABEL_FIXTURE") != "recording-only"
            or not isinstance(controller._plc_service_start_rejection, AsyncMock)
            or loop._state.mode != Mode.TEST or type(loop._ctx) is not object
            or set(loop._agent_registry.names()) != {"orchestrator_agent", "design_agent"}
            or type(loop._agent_registry.get("design_agent")) is not _StaticStageAgent
            or type(loop._agent_registry.get("orchestrator_agent")) is not _ObservedOrchestrator):
        raise Hold("Only the disconnected two-owner test loop is admitted")


@dataclass(frozen=True)
class TestedPatch:
    scope: str
    source: bytes
    diff: bytes
    report: bytes
    proposal_hash: str


class Rehearsal:
    def __init__(self, controller, loop, approval, directory):
        require_test_loop(controller, loop)
        info = directory.stat()
        private = directory.parent == Path("/tmp") and directory.name.startswith("guardian-label-")
        if directory == Path("/tmp/guardian-fixture-transfer/capsule"):
            private = os.environ.get("AX4LAB_LABEL_PHASE") in {"interrupt", "restore"}
        if (not private or directory.resolve() != directory or info.st_uid != os.getuid()
                or not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700):
            raise Hold("Expected a private, disposable fixture directory")
        self.directory_id = (info.st_dev, info.st_ino)
        self.controller, self.loop, self.approval = controller, loop, approval
        self.state = loop._state
        self.root = directory
        self.helper = directory / TARGET
        self.trace = []
        self.ticket = None
        self.failure = None
        self.permit = asyncio.Event()
        self.repair_lock = asyncio.Lock()
        self.resuming = False

    @staticmethod
    def recorded(**changes):
        return RecordedGemma(changes)

    def checkpoint(self, action="read", payload=None):
        return handoff_checkpoint(self.state.run_metadata, KEY, action=action, payload=payload)

    def scope(self):
        gates = self.state.run_metadata.get("guardian_gates", [])
        failure = next((g for g in gates if self.failure and g["gate_id"] == self.failure), None)
        if not failure:
            raise Hold("Missing original Guardian failure")
        return fingerprint({"run_inputs": recovery_inputs(self.state), "binding": self.loop.approval_binding(Stage.DESIGN),
                            "gate": self.failure, "gate_revision": revision(failure),
                            "attempt": failure["audit_log"]["agent_attempt"], "approval": self.approval,
                            "target": TARGET, "next": "design_agent"})

    def require_owner(self):
        require_test_loop(self.controller, self.loop)
        if (self.controller._state is not self.state or self.loop._state is not self.state
                or self.state.mode != Mode.TEST or self.state.stage != Stage.DESIGN
                or self.controller._active_safety_sources()
                or any((self.state.stop_requested, self.state.safe_stop_requested, self.state.emergency_stop_requested))):
            raise Hold("Inert fixture ownership or safety boundary changed")
        info = self.root.lstat()
        if self.root.resolve() != self.root or (info.st_dev, info.st_ino) != self.directory_id:
            raise Hold("Fixture directory changed")
        binding = self.loop.approval_binding(Stage.DESIGN)
        records = self.state.run_metadata.get("runtime_approvals", {})
        matches = [r for r in records.values() if r.get("approval_id") == self.approval and r.get("source") == "module_gate"
                   and r.get("status") == "approved" and r.get("binding") == binding]
        if len(matches) != 1 or any(r.get("status") == "pending" for r in records.values()):
            raise Hold("Current stage lacks its original exact approval")

    async def fail(self, fault="software"):
        self.require_owner()
        if self.state.is_paused or self.checkpoint().get("status") or read_file(self.helper) != BROKEN:
            return "held"
        tests = regress(read_file(self.helper))
        if all(r["expected"] == r["actual"] for r in tests):
            raise Hold("The expected error was not reproduced")
        codes = {
            "software": "AGENT_RESULT_FAILED",
            "hardware": "DEVICE_UNHEALTHY",
            "data": "MISSING_REQUIRED_INPUT",
            "config": "CONTRACT_SCHEMA_INVALID",
            "unknown": "OUTCOME_UNKNOWN",
        }
        payload = {"failure_code": codes[fault], "status": "failed", "success": False,
                   "evidence_refs": ["fixture:failed-label-test"]}
        gate = guardian_gate(state=self.state, stage="design", phase="post", agent=OWNER, payload=payload)
        attempt = new_agent_attempt(self.state, gate["gate_id"], stage="design")
        gate["audit_log"]["agent_attempt"] = attempt
        await self.loop._record_guardian_gate_result(gate)
        self.failure = gate["gate_id"]
        self.checkpoint("prepare", {
            "owner_diagnosis": fault, "effect": "unconfirmed" if fault == "unknown" else "local_only",
            "scope": self.scope(), "next": "design_agent",
        })
        self.checkpoint("defer", {"gate": self.failure})
        await self.controller.pause()
        self.trace.append({"event": "failed_and_paused", "gate": self.failure, "decision": gate["decision"],
                           "attempt": attempt, "regressions": tests, "checkpoint": "deferred"})
        return "paused"

    def validate(self, *, resolved=False, checkpoint_status="deferred"):
        self.require_owner()
        rec = self.checkpoint()
        expected = {
            "scope": self.scope(), "next": "design_agent",
            "owner_diagnosis": "software", "effect": "local_only",
        }
        if ((not resolved and not self.state.is_paused)
                or rec.get("status") != checkpoint_status
                or rec.get("payload") != expected
                or rec.get("wait") != {"gate": self.failure}):
            raise Hold("Stale scope, non-software fault or unknown effect")
        gates = self.state.run_metadata.get("guardian_gates", [])
        failed = next(g for g in gates if g["gate_id"] == self.failure)
        active = {g["gate_id"] for g in gates if open_blocker(g)}
        if (active != (set() if resolved else {self.failure}) or failed["decision"] != "block"
                or failed["reason_code"] != "AGENT_RESULT_FAILED" or failed.get("tool") or failed.get("action")
                or failed["agent"] != OWNER or any(a["reason_code"] != "AGENT_RESULT_FAILED" for a in failed["alarms"])):
            raise Hold("Independent Guardian condition or unexpected failure")
        return expected["scope"]

    async def stage(self, recording):
        if not self.state.is_paused or type(recording) is not RecordedGemma:
            raise Hold("Only paused local recordings are admitted")
        scope = self.validate()
        if (self.root / "recovery/repair.claim").exists():
            raise Hold("Repair already claimed; reconcile the original attempt")
        if read_file(self.helper) != BROKEN:
            raise Hold("Unexpected original bytes")
        packet = {"operation": "classify_fixture_failure_and_select_patch", "target": TARGET, "scope": scope,
                  "original": sha(BROKEN), "failing_tests": regress(BROKEN),
                  "allowed_diffs": {recipe: sha(difference(code)) for recipe, code in RECIPES.items()}}
        answer = await recording.complete(packet)
        plan = Proposal.model_validate(answer)
        source = RECIPES[plan.recipe]
        diff = difference(source)
        if ((plan.scope, plan.original, plan.diff) != (scope, sha(BROKEN), sha(diff)) or self.validate() != scope):
            raise Hold("Patch binding mismatch")
        claim_recovery(self.root, "repair.claim", {"scope": scope, "proposal": fingerprint(answer)})
        matrix = regress(source)
        self.trace.append({"event": "recorded_proposal", "provider": "Gemma recording fixture (no inference)",
                           "prompt": packet, "answer": answer, "candidate_tests": matrix})
        if any(r["actual"] != r["expected"] for r in matrix):
            raise Hold("A fixed regression failed")
        write_new(self.root / "candidate.sql", source)
        write_new(self.root / "change.diff", diff)
        report = json.dumps(matrix, ensure_ascii=False, sort_keys=True).encode()
        write_new(self.root / "tests.json", report)
        self.ticket = TestedPatch(scope, source, diff, report, fingerprint(answer))
        return "tested"

    def verify_receipts(self, *, installed):
        patch = self.ticket
        if (read_file(self.helper) != (patch.source if installed else BROKEN)
                or (not installed and read_file(self.root / "candidate.sql") != patch.source)
                or read_file(self.root / "change.diff") != patch.diff
                or read_file(self.root / "tests.json") != patch.report
                or json.loads(read_file(self.root / "recovery/repair.claim")) != {
                    "scope": patch.scope, "proposal": patch.proposal_hash}
                or json.loads(patch.report) != regress(patch.source)):
            raise Hold("Source, diff, tests or claim changed")

    async def attest(self):
        patch = self.ticket
        refs = ["diff-sha256:" + sha(patch.diff), "tests-sha256:" + sha(patch.report),
                "helper-sha256:" + sha(patch.source)]
        # The helper substep has no physical output. Attest only its observed output and fixed tests.
        rows = regress(read_file(self.helper))
        payload = {"experiment_spec": deepcopy(self.state.current_experiment_spec), "status": "completed",
                   "label_length": rows[-1]["actual"], "evidence_refs": refs}
        if any(r["actual"] != r["expected"] for r in rows) or not validate_agent_output("design", payload)[0]:
            raise Hold("Corrected output failed validation")
        gate = guardian_gate(state=self.state, stage="design", phase="post", agent=OWNER, payload=payload)
        gate["audit_log"]["agent_attempt"] = new_agent_attempt(self.state, gate["gate_id"], stage="design")
        complete_agent_attempt(gate, payload)
        await self.loop._record_guardian_gate_result(gate)
        failed = next(g for g in self.state.run_metadata["guardian_gates"] if g["gate_id"] == self.failure)
        proof = failed["audit_log"]
        if (proof.get("resolved_by") != gate["gate_id"] or gate.get("decision") != "allow"
                or not set(refs) <= set(gate["guardian_contract"]["artifact_refs"])
                or GuardianAgent._resolve_graph_gate_pressure(self.state)["status"] == "fail"):
            raise Hold("Current Guardian did not resolve the matching failure")
        self.trace.append({"event": "guardian_resolved", "gate": gate["gate_id"], "failed_gate": self.failure,
                           "resolution": proof["resolution"], "proof": proof["resolution_evidence"],
                           "references": refs, "diff": patch.diff.decode(), "scope": patch.scope})

    async def finish(self):
        try:
            return await self._finish()
        finally:
            # Admission lives only in this uninterrupted call; persistent claims never authorize retry.
            self.ticket = None
            if (self.resuming and self.controller._state is self.state
                    and self.state.stage == Stage.DESIGN and not self.state.is_paused):
                await self.controller.pause()
            self.resuming = False

    async def _finish(self):
        if self.ticket is None or not self.state.is_paused:
            raise Hold("No uninterrupted verified proposal")
        self.validate()
        self.verify_receipts(installed=False)
        (self.root / "candidate.sql").replace(self.helper)
        self.verify_receipts(installed=True)
        await self.attest()
        self.validate(resolved=True)
        self.verify_receipts(installed=True)
        if self.controller._run_task is not self.task:
            raise Hold("The waiting execution task changed")
        self.resuming = True
        resumed = await self.controller.resume()
        if not resumed.get("ok") or resumed.get("status") != "resumed":
            raise Hold("Existing resume gate refused")
        self.validate(resolved=True)
        self.verify_receipts(installed=True)
        claim_recovery(self.root, "design.claim", {"scope": self.ticket.scope, "next": "design_agent"})
        self.checkpoint("prepare")
        if not self.checkpoint("consume")["consume_now"]:
            raise Hold("Next step was not claimed")
        self.permit.set()
        await self.task
        self.trace.append({"event": "advanced", "status": resumed["status"], "checkpoint": self.checkpoint()["status"],
                           "next": "design_agent", "ending_stage": self.state.stage.value})
        return "advanced"

    async def repair(self, recording):
        if self.repair_lock.locked():
            return "held"
        async with self.repair_lock:
            try:
                await self.stage(recording)
                return await self.finish()
            except (ValueError, OSError, RuntimeError) as exc:
                self.ticket = None
                self.trace.append({"event": "held", "reason": str(exc)[:240]})
                return "held"

    async def next_step(self):
        await self.permit.wait()
        scope = self.validate(resolved=True, checkpoint_status="consumed")
        self.verify_receipts(installed=True)
        if (scope != self.ticket.scope or self.state.is_paused or self.state.run_metadata.get("orchestrator_pending_handoff")
                or json.loads(read_file(self.root / "recovery/design.claim")) != {"scope": scope, "next": "design_agent"}):
            raise Hold("Next step not authorized")
        design = self.loop._agent_registry.get("design_agent")
        if design.run_count != 0:
            raise Hold("Next synthetic owner already ran")
        await self.loop.step()
        if design.run_count != 1 or self.state.stage != Stage.SPECIMEN:
            raise Hold("Next outcome unconfirmed; reconcile the consumed checkpoint")


@asynccontextmanager
async def rehearsal(controller, loop, approval):
    require_test_loop(controller, loop)
    if controller._run_task is not None:
        raise Hold("A controller task already owns this fixture")
    if os.environ.get("AX4LAB_LABEL_PHASE") == "interrupt":
        capsule = Path("/tmp/guardian-fixture-transfer/capsule")
        capsule.mkdir(mode=0o700)
        directory = nullcontext(capsule)
    else:
        directory = TemporaryDirectory(prefix="guardian-label-", dir="/tmp")
    with directory as private:
        work = Rehearsal(controller, loop, approval, Path(private))
        work.require_owner()
        write_new(work.helper, BROKEN)
        work.task = asyncio.create_task(work.next_step())
        controller._run_task = work.task
        try:
            yield work
        finally:
            if not work.task.done():
                work.task.cancel()
            await asyncio.gather(work.task, return_exceptions=True)
            controller._run_task = None
