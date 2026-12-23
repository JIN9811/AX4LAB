"""Execute an approved dependency graph using single-use, fail-closed stage receipts."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path

from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict

from experiments.disconnected_lab import adapters
from experiments.disconnected_lab.commands import CommandLog
from experiments.disconnected_lab.provenance import planning_design, file_digest, fem_evidence
from experiments.disconnected_lab.contracts import LIVE_ARCHIVE_SOURCE, Route, digest, is_fem_result_route
from orchestrator.experimental_setup import atomic_write_json
from tools.repository_layout.sandbox import require_boundary


def persist(path, data):
    atomic_write_json(path,data)
    fd=os.open(path.parent, os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)


def read(path):
    return json.loads(path.read_bytes())


@contextmanager
def access(root):
    root.mkdir(parents=True,exist_ok=True)
    with (root/".lock").open("a+b") as handle:
        try: fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc: raise ValueError("Run is busy") from exc
        yield


def verify(root, state, *, read_receipt=None):
    if digest(state["plan"])!=state["digest"]:
        raise ValueError("Route integrity changed")
    if "design" in state["plan"] and planning_design(root.parent, state["plan"]) != state["plan"]["design"]:
        raise ValueError("Approved design artifact changed")
    fem = None
    if "fem" in state["plan"]:
        pin = state["plan"]["fem"]
        fem = fem_evidence(root.parent, pin["record"], state["plan"]["specimen_id"], state["plan"].get("design"))
        if fem["record_sha256"] != pin["record_sha256"]:
            raise ValueError("Approved FEM result changed")
    previous=None
    for node in state["order"]:
        checksum=state["completed"][node]
        row=read(root/(node+".json"))
        if digest(row)!=checksum or row["parent_sha256"]!=previous:
            raise ValueError("Prior stage artifact changed; reconciliation required")
        if row["action"]=="qm100te.compression":
            if file_digest(root.parent, "disconnected_lab/compression.csv") != row["data"]["raw_sha256"]:
                raise ValueError("Curve integrity changed")
        if read_receipt is not None:
            read_receipt(row)
        previous=checksum
    return fem


def prepare_plan(root, run, req, *, experiment_id, session_id, expected_publication=None, live_archive=False):
    plan={"schema":"ax4lab.disconnected_lab.v1","run_id":run,"cycle":1,"specimen_id":req.specimen_id,
          "goal":req.goal,"route":req.route.model_dump(),"plan_source":"submitted_fixture",
          "transport":"recording_only","evidence":"synthetic","mass_stability_span_kg":1e-6}
    if expected_publication and not req.use_planning_design:
        raise ValueError("This specimen requires its approved Design publication")
    if req.use_planning_design:
        plan.update(experiment_id=experiment_id, session_id=session_id or run)
        plan["design"] = planning_design(root.parent, plan)
        if plan["design"].get("publication_sha256") != expected_publication:
            raise ValueError("Design archive does not match its execution approval")
    if req.sea_proposal_sha256:
        plan["sea_proposal_sha256"] = req.sea_proposal_sha256
    if req.fem_result is not None:
        fem = fem_evidence(root.parent, req.fem_result, req.specimen_id, plan.get("design"))
        plan["fem"] = {key: fem[key] for key in ("record", "record_sha256")}
    if live_archive:
        plan["plan_source"] = LIVE_ARCHIVE_SOURCE
    return plan


def save_review(root, plan):
    key=digest(plan)
    path=root/"checkpoint.json"
    if path.exists():
        old=read(path)
        if old["digest"]==key: return old
        if old["approved"] and old["plan"].get("sea_proposal_sha256"):
            raise ValueError("The approved follow-up route is immutable")
        if old["order"] or old["inflight"]: raise ValueError("Previous stage effects prevent route replacement")
    state={"plan":plan,"digest":key,"approved":None,"status":"awaiting_approval","order":[],
           "completed":{},"inflight":None,"attempts":{}}
    persist(path,state)
    return state


class Cursor(TypedDict):
    last: str


async def advance(root, state, reading, resume, emit, queue, experiment_id, session_id):
    require_boundary()
    if is_fem_result_route(state["plan"]["route"]):
        raise ValueError("This review admits an existing FEM result and has no dispatch operation")
    verify(root,state)
    if state["approved"]!=state["digest"]: raise ValueError("Approve this exact route first")
    if state["inflight"]: raise ValueError("Prior stage outcome unknown; reconcile the claim")
    if state["status"]=="complete" or (state["status"]=="waiting_mass" and not resume):
        return state
    if resume and state["status"]!="waiting_mass": raise ValueError("No matching paused stage")
    plan=state["plan"]
    if "design" in plan and (plan["experiment_id"], plan["session_id"]) != (experiment_id, session_id or plan["run_id"]):
        raise ValueError("Reviewed experiment or session changed")
    path=root/"checkpoint.json"
    route=Route.model_validate(plan["route"])
    run,specimen=plan["run_id"],plan["specimen_id"]

    async def event(kind,node,message,**extra):
        await emit(event_type="lab.stage."+kind,run_id=run,message=message,
                   payload={"node_id":node.id,"stage":node.id,"module_id":node.action,"status":kind,
                            "loop_index":1,"source":"synthetic_rehearsal","detail":message,
                            "route_digest":state["digest"],"specimen_id":specimen,
                            "attempt_index":state.get("attempts", {}).get(node.id),**extra})

    def callback(node):
        async def execute(cursor):
            if node.id in state["completed"]: return {"last":node.id}
            parent=node.after[0] if node.after else None
            if parent and (cursor["last"]!=parent or parent not in state["completed"]):
                raise ValueError("Missing upstream artifact")
            # Older checkpoints have no attempt ledger. Keep their counts unknown.
            if "attempts" in state:
                attempts = state["attempts"]
                attempts[node.id] = attempts.get(node.id, 0) + 1
            state.update(inflight=node.id,status="running")
            persist(path,state)
            await event("claimed",node,"Stage claimed for disconnected rehearsal")
            commands = CommandLog(queue, run, experiment_id, session_id)
            try:
                if node.action=="x2d.prepare":
                    result = commands.call("x2d", node.action, "virtual_preflight",
                                           lambda: adapters.print_fixture(root, run, specimen))
                elif node.action=="b601.transfer":
                    result = adapters.transfer_fixture(run, specimen, commands)
                elif node.action=="cas.mass":
                    result = commands.call("cas", node.action, "synthetic",
                                           lambda: adapters.weigh_fixture(reading, run, specimen))
                else:
                    upstream=read(root/(parent+".json"))
                    result = commands.call("qm100te", node.action, "synthetic",
                                           lambda: adapters.compress_fixture(root, run, specimen, upstream["data"],
                                   **({"sea_context_sha256": digest(plan["sea"])} if "sea" in plan else {})))
            except adapters.MassHold as exc:
                state.update(inflight=None,status="waiting_mass",reason=str(exc))
                persist(path,state)
                await event("waiting",node,str(exc),commands=commands.jobs,job_ids=[job["job_id"] for job in commands.jobs])
                raise
            row={"run_id":run,"cycle":1,"specimen_id":specimen,"stage":node.id,"action":node.action,
                 "approved_digest":state["approved"],"parent_sha256":state["completed"].get(parent),
                 "source":"synthetic_rehearsal","data":result,"commands":commands.jobs,
                 "attempt":state.get("attempts", {}).get(node.id)}
            persist(root/(node.id+".json"),row)
            checksum=digest(row)
            state["completed"][node.id]=checksum
            state["order"].append(node.id)
            state.update(inflight=None,status="running")
            state.pop("reason",None)
            persist(path,state)
            await event("completed",node,"Synthetic stage artifact recorded",artifact_id=checksum,
                        job_ids=[job["job_id"] for job in commands.jobs],
                        artifact_path=f"disconnected_lab/{node.id}.json")
            return {"last":node.id}
        return execute

    graph=StateGraph(Cursor)
    parents={parent for node in route.steps for parent in node.after}
    for node in route.steps:
        graph.add_node(node.id,callback(node))
        graph.add_edge(node.after[0] if node.after else START,node.id)
        if node.id not in parents: graph.add_edge(node.id,END)
    try: await graph.compile().ainvoke({"last":""})
    except adapters.MassHold: return state
    state["status"]="complete"
    persist(path,state)
    await emit(event_type="lab.route.completed", run_id=run, message="Disconnected route completed")
    return state
