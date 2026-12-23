"""Link post-test owners to one measurement and its verified workcell release."""
from __future__ import annotations

from pathlib import Path
import hashlib
import json

from experiments import transfer_mass
from orchestrator.approval_binding import fingerprint
from orchestrator.runtime_payload import compact_runtime_payload
from orchestrator.state import Stage
from utils.utm_clear_cycle import clearance_missing, current_clear, matches


def require(ok, detail):
    if not ok:
        raise ValueError(f"Result continuation requires {detail}")


def checksum(path):
    path = Path(path)
    require(path.is_file() and path.resolve() == path, "the original evidence file")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def loop_path(run, state):
    return run / "runtime" / "loops" / f"loop-{state.loop_count + 1:06d}"


def attempts(run, state):
    """An empty new attempt or a changed status invalidates an earlier checkpoint."""
    folder = loop_path(run, state)
    require(folder.resolve() == folder and folder.is_dir(), "the original cycle archive")
    return fingerprint([
        (str(p.relative_to(folder)), checksum(p / "manifest.json") if (p / "manifest.json").exists() else None,
         checksum(p / "result.json") if (p / "result.json").exists() else None)
        for p in sorted(folder.glob("*_agent/attempt-*"))
    ])


def _archived(state, run, stage):
    owner = f"{stage}_agent"
    folder = loop_path(run, state) / owner
    paths = sorted(folder.glob("attempt-*"))
    require(paths and paths[-1].resolve() == paths[-1], f"an archived {stage} result")
    path = paths[-1]
    manifest = path / "manifest.json"
    result = path / "result.json"
    require(manifest.resolve() == manifest and result.resolve() == result, "local owner receipts")
    row = json.loads(manifest.read_bytes())
    body = json.loads(result.read_bytes())
    require(row["run_id"] == state.run_id == run.name and row["experiment_id"] == state.experiment_id
            and row["specimen_id"] == state.current_experiment_spec["specimen_id"]
            and row["loop_index"] == state.loop_count and row["agent"] == owner and row["stage"] == stage
            and row["status"] == body["status"] == "completed", f"a successful {stage} for this specimen")
    return body["data"]


def _measurement(state, run):
    m, spec = state.run_metadata, state.current_experiment_spec
    data = _archived(state, run, "equipment")
    report = data["equipment_report"]
    raw, handoff, result = data["raw_data_export"], m["equipment_handoff"], m["equipment_result"]
    source = Path(raw["path"])
    require(report["llm_workflow_review"]["accepted"] is True
            and handoff["ready_for_analysis"] is True and handoff["status"] == "ready_for_analysis"
            and raw["validated"] is True and matches(state, raw)
            and result["status"] == "verified_complete" and result["ok"] is True and result["mode"] == "live"
            and source.is_relative_to(run.parent.parent / "artifacts") and source.suffix.lower() == ".csv"
            and source == Path(handoff["path"]) and checksum(source) == raw["sha256"] == handoff["sha256"]
            and raw == m["equipment_agent_payload"]["raw_data_export"]
            and all(matches(state, m[k]) and m[k] == data[k] == m["equipment_agent_payload"][k]
                    for k in ("equipment_result", "equipment_handoff", "utm_data_ready")),
            "an accepted live Equipment result with the unchanged CSV")
    identity = result.get("identity") or {}
    trial = spec.get("qm100t_trial")
    if trial:
        require(trial["confirmed"] is True and trial["test_no"] and identity["test_no"] == trial["test_no"],
                "the confirmed trial number")
    return {"csv_sha256": raw["sha256"], "test_no": identity.get("test_no"),
            "sample_no": identity.get("sample_no"), "workflow": data["equipment_workflow_execution_id"]}


def _clearance(state, run):
    m = state.run_metadata
    clear, release = current_clear(state), m["fixture_release"]
    marks = m["utm_verifications"]
    require(matches(state, release) and release["released"] is True and not clearance_missing(state)
            and matches(state, marks) and marks["verification_1"]["confirmed"] is True
            and marks["verification_2"]["confirmed"] is True and clear.get("state") == "done"
            and clear["success"] is True and clear["visual_clearance_confirmed"] is True,
            "placement, removal and confirmed clearance of this fixture")
    vision = _archived(state, run, "vision")
    removal = _archived(state, run, "manipulation")["utm_clear_execution"]
    require(vision["requested_next_stage"] == "analysis" and vision["utm_clear_execution"] == clear
            and vision["utm_verification_2"]["record"] == marks["verification_2"]
            and matches(state, removal) and removal["session_id"] == clear["session_id"]
            and removal["removal_evidence"] == clear["removal_evidence"], "matching Vision and Manipulation receipts")
    if state.current_experiment_spec.get("removal") or m.get("mtc_clear_execution"):
        record = m["mtc_clear_execution"]
        receipt, scope = record["receipt"], record["research"]
        require(scope["experiment_id"] == state.experiment_id and scope["run_id"] == state.run_id
                and scope["specimen_id"] == state.current_experiment_spec["specimen_id"]
                and scope["loop_id"] == f"loop-{state.loop_count}"
                and record["mtc_task"] == state.current_experiment_spec["removal"]
                and record["status"] == receipt["status"] == "SUCCEEDED"
                and receipt["execution_target"] == "physical" and receipt["plan_only"] is False
                and receipt["utm_removal"] == clear["removal_evidence"]
                and receipt["robot_run_id"] == clear["removal_evidence"]["robot_run_id"] == record["robot_run_id"],
                "the completed physical removal receipt")
    return clear["session_id"]


def _analysis(state, run, evidence):
    archived = _archived(state, run, "analysis")
    raw = state.run_metadata["equipment_handoff"]["path"]
    current = state.latest_analysis
    report = Path(current["analysis_artifacts"]["analysis_report"])
    require(report.name == "analysis_report.json" and report.is_relative_to(run / "analysis"),
            "the run's Analysis report")
    evidence["analysis_sha256"] = checksum(report)
    analysis = compact_runtime_payload(json.loads(report.read_bytes()))
    for source in (archived["analysis"], analysis):
        require(source["ok"] is True and source["source"]["fingerprint"]["path"] == raw
                and source["source"]["fingerprint"]["sha256"] == evidence["csv_sha256"],
                "Analysis based on this exact measurement")
    require(all(current[k] == v for k, v in analysis.items()), "the persisted Analysis inputs")
    if state.stage == Stage.KNOWLEDGE:
        payload = state.run_metadata["analysis_agent_payload"]
        data = compact_runtime_payload(archived)
        require(all(payload[k] == v for k, v in data.items())
                and state.experiment_evaluations[-1] == data["experiment_evaluation"]
                and state.run_metadata["analysis_handoff_packet"] == data["handoff_packet"],
                "the completed Analysis handoff")
    geometry = analysis.get("specimen_geometry") or {}
    evidence.update(mass_g=geometry.get("mass_g"), mass_source=geometry.get("mass_source"))


def _knowledge(state, run, evidence):
    m = state.run_metadata
    data = _archived(state, run, "knowledge")
    path = run / "knowledge/experiment_knowledge_record.json"
    evidence["knowledge_sha256"] = checksum(path)
    record = json.loads(path.read_bytes())
    require(data["knowledge"]["decision"]["status"] == "accepted" and record["run_id"] == state.run_id
            and record["experiment_id"] == state.experiment_id
            and record["record_id"] == data["knowledge_context"]["record_id"], "the accepted Knowledge record")
    if m.get("knowledge_quality_review"):
        # A reviewed sidecar may amend diagnostics, never identity or the owner's decision.
        revision = run / "knowledge/quality_review_v2/result.json"
        evidence["knowledge_revision_sha256"] = checksum(revision)
        sidecar = json.loads(revision.read_bytes())
        result = sorted((loop_path(run, state) / "knowledge_agent").glob("attempt-*/result.json"))[-1]
        require(sidecar["original_sha256"] == checksum(result)
                and sidecar["original_gate"] == m["knowledge_quality_review"]["original_gate"]
                and sidecar["data"]["knowledge"]["decision"] == data["knowledge"]["decision"]
                and sidecar["data"]["knowledge_context"]["record_id"] == record["record_id"]
                and sidecar["gate"] == m["knowledge_agent_payload"]["guardian_gate"], "the reviewed Knowledge record")
        data = sidecar["data"]
    require(all(m["knowledge_agent_payload"][k] == v for k, v in compact_runtime_payload(data).items()),
            "the original Knowledge handoff")
    evidence["record_id"] = record["record_id"]


def _bo(state, run, evidence):
    archived = _archived(state, run, "bo")
    decision = archived["bo_result"]
    require(decision["ok"] is True and not decision.get("next_design_request")
            and decision["optimization_phase"] == "final_report"
            and state.run_metadata["bo_agent_payload"]["bo_result"] == compact_runtime_payload(archived)["bo_result"],
            "a final BO report with no new candidate")
    path = run / "bo/bo_decision.json"
    evidence["bo_sha256"] = checksum(path)
    require(decision["decision"] == json.loads(path.read_bytes()), "the final BO decision for this experiment")


def verify(state, run, completed, memory):
    """Verify immutable inputs, then check only the downstream owners already executed."""
    evidence = _measurement(state, run)
    evidence["clearance_session"] = _clearance(state, run)
    for stage, inspect in (("analysis", _analysis), ("knowledge", _knowledge), ("bo", _bo)):
        if stage in completed:
            status = state.agent_status[f"{stage}_agent"]
            require(status.success is True and status.run_id == state.run_id and status.loop_id == state.loop_count,
                    f"a successful {stage} owner")
            inspect(state, run, evidence)
    if transfer_mass.required(state):
        sealed = transfer_mass.require(state, memory)
        if "analysis" in completed:
            require(state.latest_analysis["specimen_geometry"]["mass_evidence"] == sealed
                    and evidence["mass_g"] == sealed["mass_g"] and evidence["mass_source"] == sealed["source"],
                    "Analysis using this specimen's sealed CAS mass")
        evidence["mass_sha256"] = sealed["sha256"]
    if state.stage == Stage.COMPLETE:
        archived = _archived(state, run, "guardian")
        guardian = archived["guardian"]
        status = state.agent_status["guardian_agent"]
        require(status.success is True and status.run_id == state.run_id and status.loop_id == state.loop_count
                and compact_runtime_payload(archived)["guardian"] == state.run_metadata["guardian_agent_payload"]["guardian"],
                "the supervisor's final Guardian receipt")
        evidence["guardian_sha256"] = fingerprint(guardian)
    return evidence
