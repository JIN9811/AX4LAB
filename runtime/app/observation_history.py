"""Follow consumed observation reviews without granting further work from those claims."""
import hashlib
import json
from pathlib import Path
import re
import stat

from agents.manipulation.decision import _digest
from agents.manipulation.startup_retry import _scope
from app import scene_recovery as scene
from app.scene_recovery import require
from orchestrator.state import OrchestratorState, Stage, Mode


def stem(source, repeated):
    if not repeated:
        return "return_review"
    require(re.fullmatch("[0-9a-f]{32}", source))
    return "return_review-" + source


def pending(folder):
    """Never pick by recency and never reopen a consumed claim."""
    require(not folder.is_symlink())
    names = [p for p in folder.glob("return_review*.json")
             if re.fullmatch(r"return_review(-[0-9a-f]{32})?\.json", p.name)
             and not p.with_suffix(".claim").exists()]
    require(len(names) == 1)
    return names[0]


def proof_for(terminal):
    return terminal.get("observation_retry_proof" if terminal.get("retry_of") else "observation_return_proof")


def _check_prefix(path, expected):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for line in stream:
            value.update(line)
            if value.hexdigest() == expected:
                return
    raise ValueError("Reviewed journal prefix changed")


def _previous(run, state, review):
    """Reconcile one failed replacement to its issued proof and consumed claim."""
    m = state.run_metadata
    record = m["mtc_execution"]
    receipt = record["receipt"]
    chain = review.get("observation_history", [])
    name = stem(review["source"], bool(chain))
    packet, ticket = (run / "recovery" / (name + ext) for ext in (".json", ".claim"))
    require(all(p.resolve() == p and stat.S_IMODE(p.stat().st_mode) == 0o600 for p in (packet, ticket)))
    envelope = json.loads(packet.read_bytes())
    claim = json.loads(ticket.read_bytes())
    doc = envelope["document"]
    require(doc["schema"] == "return_review.v1" and _digest(doc) == envelope["digest"]
            and claim["operator_confirmed"] is True and claim["status"] == "confirmed"
            and "observation_return_proof" in claim and claim.get("observation_history", []) == chain
            and all(review.get(k) == v for k,v in claim.items() if k != "status"))
    before = OrchestratorState.model_validate(doc["snapshot"]["state"])
    prior, proposal = before.run_metadata, doc["review"]
    scene.verify_proposal(before, proposal)
    old = prior["mtc_execution"]
    gate, = [g for g in prior["guardian_gates"] if g["gate_id"] == claim["failed_gate_id"]]
    require(gate in m["guardian_gates"])
    scene.verify_gate(gate, old["receipt"]["error"])
    previous = m["return_review_wait"]
    placement = m["vision_operator_intervention"]
    checks = claim["checks"]
    require(before.mode == state.mode == Mode.LIVE and before.stage == Stage.GUARDIAN and before.is_paused
            and (before.run_id, before.loop_count, before.experiment_id) ==
                (state.run_id, state.loop_count, state.experiment_id)
            and prior["specimen_result"] == m["specimen_result"]
            and all(prior.get(k) == m.get(k) for k in ("rs_preparation", "runtime_graph", "execution_policy"))
            and previous["status"] == "consumed" and previous["review"] == proposal
            and previous["step"] == claim["step"] and previous["placement"]["placement_id"] ==
                placement["placement_id"] == claim["approval"] == checks["placement_id"] == receipt["retry_approval"]
            and placement["status"] == "resolved" and placement["hands_clear"] is True
            and placement["specimen_placed"] is True and all(checks[k] is True for k in (
                "empty_return_confirmed","specimen_placed","empty_pan","clear_platen","hands_clear"))
            and claim["failed_gate_id"] == proposal["evidence"]["gate_id"]
            and claim["recovery_call_id"] == proposal["call_id"]
            and claim["observation_return_proof"] == doc["observation_return_proof"] ==
                proposal["capability"]["proof"] == receipt["observation_return_proof"]
            and checks["robot_run_id"] == claim["source"] == receipt["retry_of"] ==
                old["robot_run_id"] == old["receipt"]["id"] != receipt["id"] == record["robot_run_id"]
            and old["status"] == old["receipt"]["status"] == record["status"] == receipt["status"] == "FAILED"
            and old == review["prior_execution"] and old["mtc_task"] == record["mtc_task"]
            and old["research"] == record["research"] and old["receipt"]["research"] == receipt["research"]
            and old["receipt"]["xml_sha256"] == receipt["xml_sha256"]
            and review["status"] == "submitted" and review.get("decision") == "pending_guardian_review"
            and review["scope"] == _scope(state)
            and claim["session"] == prior["manipulation_result"]["session_id"]
            and claim["session"] + "-" + claim["approval"] == review["retry_session"] ==
                m["manipulation_result"]["session_id"]
            and not any(k in receipt for k in ("measurements","attachment","measurement_error","pickup_execution",
                                                "utm_placement","empty_return_review","platen_return_review"))
            and prior["guardian_recovery_wait"]["graph_gate_pressure"]["active_gates"] ==
                m["guardian_recovery_wait"]["graph_gate_pressure"]["active_gates"][:-1])
    if "vision_operator_intervention" in prior:
        require(claim["prior_placement"] == prior["vision_operator_intervention"]
                and claim["approval"] != claim["prior_placement"]["placement_id"])
    else:
        require(claim["prior_pickup"] == scene.staged_source(before))
    expected = dict(before.current_experiment_spec, cas_scale=claim["scale"])
    if checks.get("removal_confirmed") is True:
        expected["removal_review"] = state.current_experiment_spec["removal_review"]
    require(expected == state.current_experiment_spec and claim["prior_scale"] == before.current_experiment_spec["cas_scale"]
            and all(claim["scale"][k] == claim["prior_scale"][k] for k in ("profile_id","revision")))
    plan = doc["planning"]
    transcript = scene._transcript_folder(run.parent, state.run_id, doc["snapshot"]["state"], plan)
    journals = [run / "workcell.jsonl", run / "guardian_events.jsonl", transcript / "live_planning_transcript.jsonl"]
    for path, expected_digest in zip(journals, doc["files"], strict=True):
        _check_prefix(path, expected_digest)
    archive = run / f"runtime/loops/loop-{before.loop_count+1:06d}/manipulation_agent/attempt-{len(chain)+1:06d}/result.json"
    archived = json.loads(archive.read_bytes())
    require(archived["status"] == "failed" and archived["data"]["manipulation"] == prior["manipulation_result"])
    summary = {key: review[key] for key in ("source","approval","session","step","failed_gate_id",
                                            "observation_return_proof","replacement_step","retry_session","resources")}
    return before, summary


def verified(run, state):
    """Oldest to newest, traversing only the original immutable per-source documents."""
    history, seen = [], {state.run_metadata["mtc_execution"]["robot_run_id"]}
    while review := state.run_metadata.get("scene_retry"):
        require(review.get("observation_return_proof") and review["source"] not in seen)
        seen.add(review["source"])
        state, item = _previous(run, state, review)
        require(review.get("observation_history", []) ==
                ([*(state.run_metadata["scene_retry"].get("observation_history", [])),
                  {k:state.run_metadata["scene_retry"][k] for k in item}] if state.run_metadata.get("scene_retry") else []))
        history.insert(0, item)
    first = state.run_metadata["mtc_execution"]["receipt"]
    require("retry_of" not in first and "retry_approval" not in first)
    for key in ("source","approval","step","failed_gate_id","observation_return_proof"):
        require(len({link[key] for link in history}) == len(history))
    return history
