"""Reconcile a pre-fix endpoint warning without rerunning an agent or overwriting its evidence."""
from copy import deepcopy
import json
from pathlib import Path

from agents.analysis.agent import AnalysisAgent
from app.qm_knowledge import require
from app.compression_recovery import digest, read
from orchestrator.gate_records import GateRecords
from orchestrator.runtime_payload import compact_runtime_payload
from policies.guardian_gate import guardian_gate


def prepare(state, root):
    """Build a replacement handoff only for an isolated, proven planned endpoint."""
    m = state.run_metadata
    old = m["guardian_gates"][-1]
    previous = state.latest_analysis
    tags = ["peak_at_curve_boundary"]
    if (previous["failure_tags"] != tags or previous["quality_gate"]["warnings"] != tags
            or "peak_at_planned_end" in previous["utm_metrics"]["curve_quality"]
            or old["decision"] != "allow_with_warning" or old["reason_code"] != "PEAK_AT_CURVE_BOUNDARY"
            or old["ok_for_bo"] is not True or not old["alarms"]
            or not all(alarm["severity"] == "warning" and (
                alarm["reason_code"] == "PEAK_AT_CURVE_BOUNDARY" or
                (alarm["reason_code"] == "RESULT_NOT_OK" and alarm["message"] == "ok=false"
                 and alarm["source_path"].endswith(".curve_quality"))) for alarm in old["alarms"])):
        return None
    agent = AnalysisAgent()
    geometry = agent._specimen_geometry(state)
    if not geometry.get("planned_end_displacement_mm"):
        return None
    require(dict(previous["specimen_geometry"], planned_end_displacement_mm=geometry["planned_end_displacement_mm"]) == geometry)
    raw = Path(m["equipment_handoff"]["path"])
    curve, source = agent._read_curve_file(raw)
    signal = agent._curve_signal_quality(curve)
    require(signal["ok"] and signal == previous["data_quality_gate"]
            and digest(raw) == source["fingerprint"]["sha256"] == m["equipment_handoff"]["sha256"])
    metrics = agent._metrics(curve, geometry)
    require(dict(previous["utm_metrics"], curve_quality=metrics["curve_quality"]) == metrics)
    if not metrics["curve_quality"]["peak_at_planned_end"]:
        return None
    quality = agent._quality_gate(signal, metrics, source, True)
    require(not quality["warnings"] and quality["ok_for_metrics"] and quality["ok_for_bo"])

    run = root / state.run_id
    original = Path(previous["analysis_artifacts"]["analysis_report"])
    require(original.resolve() == original and original.is_relative_to(run / "analysis"))
    folder = original.parent / "quality_review_v2"
    require(not folder.exists() and not folder.is_symlink())
    analysis = read(original)
    require(compact_runtime_payload(analysis) == m["analysis_agent_payload"]["analysis"])
    files = analysis["analysis_artifacts"]
    for key in ("analysis_report", "metrics", "quality_report", "bo_handoff", "experiment_evaluation"):
        files[key] = str(folder / (key + ".json"))
    analysis.update(
        specimen_geometry=geometry, utm_metrics=metrics, quality_gate=quality,
        summary=(f"계획된 {geometry['planned_end_displacement_mm']:g} mm에서 측정이 끝났습니다. "
                 f"{metrics['peak_force_limit_mm']:g} mm까지의 평가값은 기존과 같습니다."),
        quality_review={"original_report": str(original), "original_sha256": digest(original),
                        "original_gate": old["gate_id"], "rule": "verified_planned_endpoint.v2"},
    )
    handoff = agent._handoff_payloads(state=state, analysis=analysis, metrics=metrics,
                                      source_meta=analysis["source"], equipment_result=agent._equipment_result(state))
    require(not handoff["failure_tags"] and all(
        handoff["bo_observation"][k] == previous["bo_observation"][k]
        for k in ("observation_id", "candidate_id", "objective_score", "observed_metrics", "ok_for_bo", "feasible")))
    for key in ("artifact_refs", "failure_tags", "bo_observation", "bo_handoff", "knowledge_payload"):
        analysis[key] = handoff[key]
    data = {k: handoff[k] for k in ("bo_observation", "bo_handoff", "knowledge_payload", "experiment_evaluation")}
    data.update(analysis=analysis, metrics=metrics, handoff_packet=handoff["bo_observation"])
    gate = guardian_gate(state=state, stage="analysis", phase="post", agent="analysis_agent", payload=data)
    require(gate["decision"] == "allow" and gate["ok_for_next_stage"] and gate["ok_for_bo"] and not gate["alarms"])
    gate["audit_log"]["quality_review"] = analysis["quality_review"]
    return folder, data, gate


def apply(state, revision):
    """Publish a sidecar revision and resolve only the exact gate just re-evaluated."""
    folder, data, gate = revision
    m = state.run_metadata
    old = m["guardian_gates"][-1]
    require(old["gate_id"] == gate["audit_log"]["quality_review"]["original_gate"])
    folder.mkdir(mode=0o700)
    for name, value in dict(metrics=data["metrics"], analysis_report=data["analysis"],
                            quality_report=data["analysis"]["quality_gate"], bo_handoff=data["bo_handoff"],
                            experiment_evaluation=data["experiment_evaluation"], guardian_gate=gate).items():
        with (folder / (name + ".json")).open("x") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)

    records = GateRecords()
    records._state = state
    recorded, approval = records._record_guardian_gate_snapshot(gate)
    require(recorded and not approval)
    resolved = dict(resolved_by=gate["gate_id"], resolved_at=gate["created_at"],
                    resolution="verified_planned_endpoint")
    old["audit_log"].update(lifecycle="resolved", **resolved)
    action_ids = {item["action_id"] for item in old["corrective_actions"]}
    for item in [*old["incident_records"], *m.get("incident_records", [])]:
        if item.get("incident_id") == old["gate_id"]:
            item.update(status="resolved", **resolved)
    for item in [*old["corrective_actions"], *m.get("corrective_actions", [])]:
        if item.get("action_id") in action_ids:
            item.update(status="resolved", **resolved)

    data.update(guardian_gate=gate, guardian_contract=gate["guardian_contract"],
                incident_records=gate["incident_records"], corrective_actions=gate["corrective_actions"])
    payload = m["analysis_agent_payload"]
    payload.update(compact_runtime_payload(data))
    state.latest_analysis.update(payload["analysis"])
    state.experiment_evaluations[-1] = payload["experiment_evaluation"]
    m["analysis_metrics"] = payload["metrics"]
    m["analysis_handoff_packet"] = payload["handoff_packet"]
    m["handoff_packets"][-1]["packet"] = payload["handoff_packet"]
    m["last_stage_payload"]["data"] = payload
    return deepcopy(gate["audit_log"]["quality_review"])
