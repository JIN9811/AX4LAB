"""Review and admit the immutable rehearsal snapshot in its planning session."""
import fcntl
import json

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from orchestrator.experimental_setup import SetupStore, SetupConflict, atomic_write_json
from orchestrator.offline_airless_cycle import digest, review_plan, run_graph
from orchestrator.state import Mode
from tools.repository_layout.sandbox import require_boundary


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=256)


class StudyReview(ReviewRequest):
    strategy: Literal["multi_fidelity_bo"]


class PlanReference(ReviewRequest):
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


def make_router(current):
    router = APIRouter(prefix="/api/planning/offline-cycle")
    def context(req):
        try:
            require_boundary()
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(403, "Rehearsal requires a device-free verification namespace") from exc
        controller = current()
        if req.session_id != controller._planning_session_id:
            raise HTTPException(403,"Planning session changed")
        if controller._state.mode != Mode.TEST:
            raise HTTPException(409, "Rehearsal requires test mode")
        try:
            plan = review_plan(controller)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
        identity = digest(plan)
        if isinstance(req,PlanReference) and req.digest != identity:
            raise HTTPException(409,"Reviewed route or setup changed")
        root = controller._deps.run_root.resolve() / "offline-rehearsals" / digest([req.session_id, plan["run_id"]])
        if root.resolve() != root or any((root / f).is_symlink() for f in (".cycle.lock", "experimental_setup.json")):
            raise HTTPException(409, "Unexpected rehearsal archive location")
        root.mkdir(parents=True, exist_ok=True)
        return plan,identity,root,SetupStore(root,req.session_id)

    @router.post("/review")
    def review(req: StudyReview):
        plan,identity,_,store = context(req)
        block = store.ensure_block("offline.plan","orchestrator_agent",{})["block"]
        if block["draft_values"] != plan:
            try:
                store.propose(block["block_id"],block["revision"],plan,f"review-{block['revision']}-{identity}")
            except SetupConflict as exc:
                raise HTTPException(409,"Refresh the review") from exc
        return {"plan":plan,"digest":identity}

    @router.post("/approve")
    def approve(req: PlanReference):
        plan,identity,_,store = context(req)
        blocks = store.snapshot()["blocks"]
        if not blocks or blocks[0]["draft_values"] != plan:
            raise HTTPException(409,"Review this plan before approval")
        block = blocks[0]
        if block["agreement_status"] != "confirmed":
            try:
                store.confirm(block["current_draft_proposal_id"],block["revision"],f"approve-{identity}","next_run")
            except SetupConflict as exc:
                raise HTTPException(409,"Review changed during approval") from exc
        return {"status":"approved","digest":identity}

    @router.post("/run")
    def run(req: PlanReference):
        plan,identity,root,store = context(req)
        with (root/".cycle.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            # Re-read both stores at admission, then execute only the approved local snapshot.
            plan,identity,_,store = context(req)
            blocks = store.snapshot()["blocks"]
            if not blocks or blocks[0]["confirmed_values"] != plan or blocks[0]["agreement_status"] != "confirmed":
                raise HTTPException(409,"Approve this exact route and setup before running")
            result_path = root / (identity+".json")
            if result_path.is_symlink():
                raise HTTPException(409, "Unexpected rehearsal result location")
            if result_path.exists():
                result = json.loads(result_path.read_text())
                if result.get("approved_digest") != identity or result.get("provenance") != "synthetic_rehearsal":
                    raise HTTPException(409, "Rehearsal receipt does not match the approved plan")
                return result
            try:
                result = run_graph(blocks[0]["confirmed_values"])
            except ValueError as exc:
                raise HTTPException(409,str(exc)) from exc
            result.update(approved_digest=identity, provenance="synthetic_rehearsal")
            atomic_write_json(result_path,result)
            return result
    return router
