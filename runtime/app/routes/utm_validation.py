"""Utm validation: AX4LAB web interface."""

from __future__ import annotations

from datetime import datetime, timezone
from app.routes.utm_checklist import (
    _physical_validation_identity_gate,
    _request_audit_log_gate,
    _windows_utm_evidence_audit_from_raw_result,
    _windows_utm_proof_checklist,
)
from app.routes.utm_vision import _windows_utm_vision_frame_ids


def bind_utm_validation(services):
    def _windows_utm_evidence_audit_from_live_validation_report(report: dict[str, object], *, run_id: str = "") -> dict[str, object]:
        """Convert a lab_equipment_utm_live_validation.v1 report into the proof-package audit contract."""
        evidence = report.get("evidence") if isinstance(report.get("evidence"), dict) else {}
        execution = evidence.get("execution") if isinstance(evidence.get("execution"), dict) else {}
        data_acquisition = execution.get("data_acquisition") if isinstance(execution.get("data_acquisition"), dict) else {}
        request_audit_source = report.get("request_audit_log") if isinstance(report.get("request_audit_log"), dict) else evidence.get("request_log_after") if isinstance(evidence.get("request_log_after"), dict) else {}
        expected_run_id = str(run_id or report.get("run_id") or execution.get("run_id") or "")
        expected_sequence_id = str(report.get("sequence_id") or execution.get("sequence_id") or "")
        expected_specimen_id = str(report.get("specimen_id") or execution.get("specimen_id") or "")
        expected_program_id = str(report.get("program_id") or execution.get("program_id") or "")
        request_audit_log, request_audit_failure = _request_audit_log_gate({
            **dict(request_audit_source),
            "request_audit_log": request_audit_source,
            "expected_run_id": expected_run_id,
            "expected_sequence_id": expected_sequence_id,
            "expected_specimen_id": expected_specimen_id,
            "expected_program_id": expected_program_id,
            "require_execute_identity_match": True,
        }, execution_receipt=execution)

        gates_by_name = {
            str(item.get("name") or ""): item
            for item in report.get("gates", [])
            if isinstance(item, dict)
        }

        def gate_ok(name: str) -> bool:
            return bool(isinstance(gates_by_name.get(name), dict) and gates_by_name[name].get("ok") is True)

        screen_gate = gates_by_name.get("screen_state_evidence") if isinstance(gates_by_name.get("screen_state_evidence"), dict) else {}
        screen_evidence = screen_gate.get("evidence") if isinstance(screen_gate.get("evidence"), dict) else {}
        observed_screens = screen_evidence.get("observed") if isinstance(screen_evidence.get("observed"), list) else execution.get("screen_checks") if isinstance(execution.get("screen_checks"), list) else []
        screen_refs = [
            str(item.get("screenshot_artifact") or item.get("artifact") or item.get("path") or "")
            for item in observed_screens
            if isinstance(item, dict) and str(item.get("screenshot_artifact") or item.get("artifact") or item.get("path") or "").strip()
        ]

        data_refs: list[str] = []
        result_file = str(execution.get("result_file") or execution.get("utm_csv_path") or data_acquisition.get("linux_path") or data_acquisition.get("local_path") or "").strip()
        if result_file:
            data_refs.append(result_file)
        artifacts = execution.get("output_artifacts") if isinstance(execution.get("output_artifacts"), list) else []
        artifact_refs: list[str] = []
        for artifact in artifacts:
            if not isinstance(artifact, dict):
                continue
            ref = str(artifact.get("local_path") or artifact.get("linux_path") or artifact.get("path") or artifact.get("artifact_id") or artifact.get("windows_path") or "").strip()
            if ref:
                artifact_refs.append(ref)
                if str(artifact.get("kind") or "") == "utm_csv":
                    data_refs.append(ref)
        report_artifact = report.get("report_artifact") if isinstance(report.get("report_artifact"), dict) else report.get("artifact") if isinstance(report.get("artifact"), dict) else {}
        if report_artifact.get("path"):
            artifact_refs.append(str(report_artifact["path"]))

        file_evidence = services._windows_utm_intermediate_file_evidence_gate(
            list(dict.fromkeys(screen_refs)),
            list(dict.fromkeys(data_refs)),
            execution,
            report,
            evidence,
        )

        physical_execute_ok, physical_execute_evidence = _physical_validation_identity_gate(
            report,
            expected_run_id=expected_run_id,
            expected_sequence_id=expected_sequence_id,
            expected_specimen_id=expected_specimen_id,
            expected_program_id=expected_program_id,
        )
        gate_values = {
            "physical_live_execute": physical_execute_ok,
            "screen_started": gate_ok("screen_state_evidence"),
            "physical_motion_started": gate_ok("vision_physical_cross_check"),
            "save_completed": gate_ok("save_export_responsibility"),
            "data_file_created": bool(gate_ok("linux_data_artifact") and file_evidence["data_ok"]),
            "data_parse_probe_ok": bool(gate_ok("utm_csv_parse_probe") and file_evidence["data_probe_ok"]),
            "screen_evidence_complete": bool(gate_ok("screen_state_evidence") and file_evidence["screen_ok"]),
            "linux_artifact_pulled": bool(gate_ok("linux_data_artifact") and file_evidence["data_ok"]),
            "save_export_responsibility_ok": gate_ok("save_export_responsibility"),
            "vision_evidence_complete": gate_ok("vision_physical_cross_check"),
            "request_audit_log_available": bool(request_audit_log.get("ok")),
            "request_audit_execute_identity_match": bool(request_audit_log.get("execute_identity_match")),
        }
        blockers: list[str] = []
        for item in report.get("blockers", []):
            if isinstance(item, dict):
                blockers.append(str(item.get("failure_code") or item.get("name") or item.get("detail") or ""))
            elif str(item or "").strip():
                blockers.append(str(item))
        if request_audit_failure:
            blockers.append(request_audit_failure)
        if not physical_execute_ok:
            blockers.append("UTM_PHYSICAL_LIVE_EXECUTE_REQUIRED")
            if physical_execute_evidence.get("missing_identity_fields"):
                blockers.append("UTM_PHYSICAL_LIVE_EXECUTE_IDENTITY_REQUIRED")
            if physical_execute_evidence.get("mismatched_identity_fields"):
                blockers.append("UTM_PHYSICAL_LIVE_EXECUTE_IDENTITY_MISMATCH")
        if not data_refs:
            blockers.append("UTM_DATA_EVIDENCE_REF_REQUIRED")
        if len(screen_refs) < 3:
            blockers.append("UTM_SCREEN_EVIDENCE_REFS_INCOMPLETE")
        blockers.extend(str(item) for item in file_evidence.get("blockers", []) if str(item or "").strip())
        blockers = list(dict.fromkeys(item for item in blockers if str(item or "").strip()))

        vision_gate = gates_by_name.get("vision_physical_cross_check") if isinstance(gates_by_name.get("vision_physical_cross_check"), dict) else {}
        vision_evidence = vision_gate.get("evidence") if isinstance(vision_gate.get("evidence"), dict) else evidence.get("vision_proof") if isinstance(evidence.get("vision_proof"), dict) else {}
        vision_frame_ids = _windows_utm_vision_frame_ids(vision_evidence)

        live_evidence_audit = {
            "required_for_handoff": True,
            "source": "lab_equipment_utm_live_validation",
            "screen_evidence": {
                "ok": bool(gate_values["screen_evidence_complete"]),
                "observed_checkpoints": [str(item.get("checkpoint") or "") for item in observed_screens if isinstance(item, dict)],
                "screen_refs": list(dict.fromkeys(screen_refs)),
                "file_evidence": file_evidence,
            },
            "linux_artifact_pull": {
                "ok": bool(gate_values["linux_artifact_pulled"]),
                "status": data_acquisition.get("status", ""),
                "linux_path": result_file,
                "parse_probe_ok": bool(gate_values["data_parse_probe_ok"]),
                "file_evidence": {
                    "ok": bool(file_evidence["data_ok"]),
                    "verified_data_files": file_evidence.get("verified_data_files", []),
                    "csv_probes": file_evidence.get("csv_probes", []),
                    "failed_csv_probes": file_evidence.get("failed_csv_probes", []),
                    "missing_data_files": file_evidence.get("missing_data_files", []),
                    "unresolved_data_refs": file_evidence.get("unresolved_data_refs", []),
                },
            },
            "save_export": {
                "ok": bool(gate_values["save_export_responsibility_ok"]),
                "save_method": str(data_acquisition.get("save_method") or ""),
                "save_attempted_by_agent": bool(data_acquisition.get("save_attempted_by_agent")),
                "save_confirmation_screen_ok": bool(data_acquisition.get("save_confirmation_screen_ok")),
                "windows_path": str(data_acquisition.get("windows_path") or ""),
                "linux_path": result_file,
                "recognized_save_method": bool(gate_values["save_export_responsibility_ok"]),
            },
            "vision_evidence": {
                "ok": bool(gate_values["vision_evidence_complete"]),
                "all_required_ok": bool(gate_values["vision_evidence_complete"]),
                "evidence_frame_ids": list(dict.fromkeys(vision_frame_ids)),
                "source_report_gate": vision_evidence,
            },
            "request_audit_log": request_audit_log,
            "physical_execution": physical_execute_evidence,
        }
        proof_checklist, proof_ready = _windows_utm_proof_checklist(
            gates=gate_values,
            request_audit_log=request_audit_log,
            screen_refs=list(screen_refs),
            data_refs=list(data_refs),
            data_acquisition=data_acquisition,
            blockers=blockers,
            source="lab_equipment_utm_live_validation",
        )
        ready_for_analysis = bool(report.get("ok") is True and str(report.get("status") or "") == "verified_complete" and proof_ready and not blockers)
        status = "ready_for_analysis" if ready_for_analysis else "blocked"
        return {
            "ok": ready_for_analysis,
            "tool": "equipment.pyautogui.live_evidence_audit",
            "status": status,
            "run_id": expected_run_id,
            "bridge": "windows_pyautogui",
            "program_id": expected_program_id,
            "handoff_status": "ready_for_analysis" if ready_for_analysis else "blocked",
            "equipment_status": str(report.get("status") or ""),
            "failure_code": blockers[0] if blockers else None,
            "required_for_handoff": True,
            "gates": gate_values,
            "live_evidence_audit": live_evidence_audit,
            "request_audit_log": request_audit_log,
            "proof_checklist": proof_checklist,
            "proof_ready": proof_ready,
            "decision": {
                "handoff_status": "ready_for_analysis" if ready_for_analysis else "blocked",
                "equipment_status": str(report.get("status") or ""),
                "blocking_reasons": blockers,
                "recommended_next_agent": "analysis_agent" if ready_for_analysis else "equipment_agent",
            },
            "data_acquisition": data_acquisition,
            "evidence_refs": list(dict.fromkeys([*artifact_refs, *screen_refs, *data_refs])),
            "screen_evidence_refs": list(dict.fromkeys(screen_refs)),
            "data_evidence_refs": list(dict.fromkeys(data_refs)),
            "source_live_validation_report": report,
            "blockers": blockers,
            "warnings": [] if ready_for_analysis else ["LIVE_VALIDATION_REPORT_NOT_READY_FOR_ANALYSIS"],
            "next_actions": ["Proof package can be built for Analysis handoff review."] if ready_for_analysis else ["Resolve blocked live validation gates, then rerun physical validation."],
        }

    def _windows_utm_runtime_metadata_from_live_validation_report(report: dict[str, object], *, run_id: str = "") -> dict[str, object]:
        """Promote a successful physical live-validation report into Analysis-readable runtime packets."""
        audit = _windows_utm_evidence_audit_from_live_validation_report(report, run_id=run_id)
        evidence = report.get("evidence") if isinstance(report.get("evidence"), dict) else {}
        execution = evidence.get("execution") if isinstance(evidence.get("execution"), dict) else {}
        data_acquisition = execution.get("data_acquisition") if isinstance(execution.get("data_acquisition"), dict) else {}
        request_audit_log = audit.get("request_audit_log") if isinstance(audit.get("request_audit_log"), dict) else {}
        live_evidence_audit = audit.get("live_evidence_audit") if isinstance(audit.get("live_evidence_audit"), dict) else {}
        cross_checks = audit.get("gates") if isinstance(audit.get("gates"), dict) else {}
        decision = audit.get("decision") if isinstance(audit.get("decision"), dict) else {}
        run_id_value = str(run_id or report.get("run_id") or execution.get("run_id") or "").strip()
        sequence_id = str(report.get("sequence_id") or execution.get("sequence_id") or "").strip()
        specimen_id = str(report.get("specimen_id") or execution.get("specimen_id") or "").strip()
        program_id = str(report.get("program_id") or execution.get("program_id") or "").strip()
        created_at = str(report.get("created_at") or datetime.now(timezone.utc).isoformat())
        result_file = str(
            execution.get("result_file")
            or execution.get("utm_csv_path")
            or data_acquisition.get("linux_path")
            or data_acquisition.get("local_path")
            or ""
        ).strip()
        artifact_refs = [str(item) for item in audit.get("evidence_refs", []) if str(item or "").strip()] if isinstance(audit.get("evidence_refs"), list) else []
        screen_refs = [str(item) for item in audit.get("screen_evidence_refs", []) if str(item or "").strip()] if isinstance(audit.get("screen_evidence_refs"), list) else []
        data_refs = [str(item) for item in audit.get("data_evidence_refs", []) if str(item or "").strip()] if isinstance(audit.get("data_evidence_refs"), list) else []
        if result_file and result_file not in data_refs:
            data_refs.append(result_file)
        if result_file and result_file not in artifact_refs:
            artifact_refs.append(result_file)

        vision_evidence = live_evidence_audit.get("vision_evidence") if isinstance(live_evidence_audit.get("vision_evidence"), dict) else {}
        evidence_frame_ids = (
            [str(item) for item in vision_evidence.get("evidence_frame_ids", []) if str(item or "").strip()]
            if isinstance(vision_evidence.get("evidence_frame_ids"), list)
            else []
        )
        screen_evidence = live_evidence_audit.get("screen_evidence") if isinstance(live_evidence_audit.get("screen_evidence"), dict) else {}
        save_export = live_evidence_audit.get("save_export") if isinstance(live_evidence_audit.get("save_export"), dict) else {}
        verified = bool(audit.get("ok") is True and audit.get("status") == "ready_for_analysis" and result_file)
        status = "ready_for_analysis" if verified else "blocked"
        equipment_status = "verified_complete" if verified else "blocked"
        failure_code = None if verified else str(audit.get("failure_code") or "LIVE_VALIDATION_NOT_READY_FOR_ANALYSIS")

        physical_checks = {
            "vision_motion_confirmed": bool(cross_checks.get("physical_motion_started")),
            "specimen_alignment_ok": bool(cross_checks.get("vision_evidence_complete")),
            "fixture_safe_to_access": bool(cross_checks.get("vision_evidence_complete")),
            "evidence_frame_ids": evidence_frame_ids,
        }
        visual_verification = {
            "screen_started": bool(cross_checks.get("screen_started")),
            "screen_evidence_complete": bool(cross_checks.get("screen_evidence_complete")),
            "screen_evidence_refs": screen_refs,
            "observed_checkpoints": screen_evidence.get("observed_checkpoints", []),
        }
        physical_verification = {
            "all_required_ok": bool(cross_checks.get("vision_evidence_complete")),
            **physical_checks,
            "checks": vision_evidence.get("source_report_gate", {}),
        }
        data_ledger = {
            "status": data_acquisition.get("status", ""),
            "save_method": data_acquisition.get("save_method", ""),
            "save_attempted_by_agent": bool(data_acquisition.get("save_attempted_by_agent")),
            "save_confirmation_screen_ok": bool(data_acquisition.get("save_confirmation_screen_ok")),
            "save_export_responsibility_ok": bool(cross_checks.get("save_export_responsibility_ok")),
            "recognized_save_method": bool(save_export.get("recognized_save_method")),
            "windows_path": data_acquisition.get("windows_path", ""),
            "linux_path": result_file,
            "row_count_probe": data_acquisition.get("row_count_probe", 0),
            "columns_probe": data_acquisition.get("columns_probe", []),
            "parse_ready": bool(cross_checks.get("data_parse_probe_ok")),
            "data_evidence_refs": data_refs,
        }
        handoff_gate = {
            "handoff_status": status,
            "equipment_status": equipment_status,
            "failure_code": failure_code,
            "ready_for_analysis": verified,
            "required_gates": dict(cross_checks),
            "blocking_reasons": list(decision.get("blocking_reasons", [])) if isinstance(decision.get("blocking_reasons"), list) else [],
            "recommended_next_agent": "analysis_agent" if verified else "guardian_agent",
            "live_evidence_audit": live_evidence_audit,
        }
        safety_gate = {
            "guardian_status": "allow" if verified else "block",
            "blocks_workflow": not verified,
            "requires_human_approval": not verified,
            "hardware_alert_count": 0,
            "active_hardware_alert": {},
            "incident_records": [],
            "blocked_commands": [] if verified else [failure_code],
        }
        bridge_report = {
            "provider": "windows_pyautogui",
            "connection_status": "ready" if verified else "blocked",
            "live_execute_enabled": True,
            "request_log_path": request_audit_log.get("path", ""),
            "request_log_event_count": request_audit_log.get("event_count", 0),
            "request_log_recent_paths": request_audit_log.get("recent_paths", []),
            "request_log_execute_seen": bool(request_audit_log.get("execute_event_seen")),
            "request_log_execute_count": request_audit_log.get("execute_event_count", 0),
            "request_log_execute_payload_event_count": request_audit_log.get("execute_payload_event_count", 0),
            "request_log_execute_result_event_count": request_audit_log.get("execute_result_event_count", 0),
            "request_log_execute_run_ids": request_audit_log.get("execute_run_ids", []),
            "request_log_execute_sequence_ids": request_audit_log.get("execute_sequence_ids", []),
            "request_log_execute_specimen_ids": request_audit_log.get("execute_specimen_ids", []),
            "request_log_execute_program_ids": request_audit_log.get("execute_program_ids", []),
            "request_log_last_execute_context": request_audit_log.get("last_execute_context", {}),
            "request_log_last_execute_at": request_audit_log.get("last_execute_at", ""),
            "request_log_execute_identity_required": bool(request_audit_log.get("execute_identity_required")),
            "request_log_execute_identity_present": bool(request_audit_log.get("execute_identity_present")),
            "request_log_execute_identity_match": bool(request_audit_log.get("execute_identity_match")),
            "request_log_execute_identity_detail": request_audit_log.get("execute_identity_detail", {}),
        }
        report_packet = {
            "schema": "equipment_report.v1",
            "report_version": "lab_equipment_utm_visual_control_v1",
            "source": "lab_equipment_utm_live_validation",
            "run_id": run_id_value,
            "mode": "live",
            "task_id": "utm_compression_test",
            "bridge": bridge_report,
            "control_plan": {
                "program_id": program_id,
                "macro_version": "v1" if program_id else "",
                "profile": report.get("execution_payload_preview") if isinstance(report.get("execution_payload_preview"), dict) else {},
            },
            "screen_checks": execution.get("screen_checks") if isinstance(execution.get("screen_checks"), list) else [],
            "physical_checks": physical_checks,
            "data_acquisition": data_acquisition,
            "cross_checks": dict(cross_checks),
            "artifact_refs": artifact_refs,
            "screen_evidence_refs": screen_refs,
            "data_evidence_refs": data_refs,
            "artifact_pull": execution.get("artifact_pull") if isinstance(execution.get("artifact_pull"), dict) else {},
            "live_evidence_audit": live_evidence_audit,
            "visual_verification": visual_verification,
            "physical_verification": physical_verification,
            "data_ledger": data_ledger,
            "handoff_gate": handoff_gate,
            "safety_gate": safety_gate,
            "decision": {
                "equipment_status": equipment_status,
                "handoff_status": status,
                "failure_code": failure_code,
                "blocking_reasons": handoff_gate["blocking_reasons"],
                "recommended_next_agent": "analysis_agent" if verified else "guardian_agent",
            },
        }
        packet = {
            "schema": "utm_data_ready.v1",
            "run_id": run_id_value,
            "specimen_id": specimen_id,
            "producer_agent": "lab_equipment_agent",
            "consumer_agent": "analysis_agent",
            "created_at": created_at,
            "status": "ready" if verified else "blocked",
            "evidence_refs": artifact_refs,
            "data_evidence_refs": data_refs,
            "screen_evidence_refs": screen_refs,
            "live_evidence_audit": live_evidence_audit,
            "save_export_responsibility_ok": bool(cross_checks.get("save_export_responsibility_ok")),
            "save_export": save_export,
            "artifact_pull": execution.get("artifact_pull") if isinstance(execution.get("artifact_pull"), dict) else {},
            "bridge_request_log_ref": request_audit_log.get("path", ""),
            "bridge_request_log_execute_event_seen": bool(request_audit_log.get("execute_event_seen")),
            "bridge_request_log_execute_run_ids": request_audit_log.get("execute_run_ids", []),
            "bridge_request_log_execute_sequence_ids": request_audit_log.get("execute_sequence_ids", []),
            "bridge_request_log_execute_specimen_ids": request_audit_log.get("execute_specimen_ids", []),
            "bridge_request_log_execute_program_ids": request_audit_log.get("execute_program_ids", []),
            "bridge_request_log_execute_identity_match": bool(request_audit_log.get("execute_identity_match")),
            "bridge_request_log_execute_identity_detail": request_audit_log.get("execute_identity_detail", {}),
            "guardian_status": "allow" if verified else "block",
            "decisions": [report_packet["decision"]],
            "warnings": [] if verified else [failure_code],
            "next_action": "analysis_agent" if verified else "guardian_review",
            "equipment_report": report_packet,
            "control_trace": {
                "bridge_provider": "windows_pyautogui",
                "connection_status": bridge_report["connection_status"],
                "program_id": program_id,
                "sequence_id": sequence_id,
                "macro_version": report_packet["control_plan"]["macro_version"],
                "source": "lab_equipment_utm_live_validation",
            },
            "visual_verification": visual_verification,
            "physical_verification": physical_verification,
            "data_ledger": data_ledger,
            "handoff_gate": handoff_gate,
            "safety_gate": safety_gate,
            "result_file": result_file,
            "utm_csv_path": result_file,
        }
        handoff = {
            "schema": "utm_data_ready.v1",
            "status": status,
            "bridge": "windows_pyautogui",
            "program_id": program_id,
            "sequence_id": sequence_id,
            "result_file": result_file,
            "utm_csv_path": result_file,
            "failure_code": failure_code,
            "data_parse_probe_ok": bool(cross_checks.get("data_parse_probe_ok")),
            "artifact_refs": artifact_refs,
            "screen_evidence_refs": screen_refs,
            "data_evidence_refs": data_refs,
            "live_evidence_audit": live_evidence_audit,
            "save_export_responsibility_ok": bool(cross_checks.get("save_export_responsibility_ok")),
            "save_export": save_export,
            "data_ledger": data_ledger,
            "handoff_gate": handoff_gate,
            "safety_gate": safety_gate,
            "bridge_request_log_ref": request_audit_log.get("path", ""),
            "bridge_request_log_execute_event_seen": bool(request_audit_log.get("execute_event_seen")),
            "bridge_request_log_execute_run_ids": request_audit_log.get("execute_run_ids", []),
            "bridge_request_log_execute_sequence_ids": request_audit_log.get("execute_sequence_ids", []),
            "bridge_request_log_execute_specimen_ids": request_audit_log.get("execute_specimen_ids", []),
            "bridge_request_log_execute_program_ids": request_audit_log.get("execute_program_ids", []),
            "bridge_request_log_execute_identity_match": bool(request_audit_log.get("execute_identity_match")),
            "bridge_request_log_execute_identity_detail": request_audit_log.get("execute_identity_detail", {}),
        }
        equipment_result = dict(execution)
        equipment_result.update(
            {
                "ok": verified,
                "tool": str(execution.get("tool") or "equipment.pyautogui.run"),
                "status": equipment_status,
                "failure_code": failure_code,
                "bridge": "windows_pyautogui",
                "program_id": program_id,
                "sequence_id": sequence_id,
                "result_file": result_file,
                "utm_csv_path": result_file,
                "data_acquisition": data_acquisition,
                "cross_checks": dict(cross_checks),
                "equipment_report": report_packet,
                "utm_data_ready": packet,
                "equipment_handoff": handoff,
            }
        )
        return {
            "verified": verified,
            "equipment_result": equipment_result,
            "equipment_report": report_packet,
            "utm_data_ready": packet,
            "equipment_handoff": handoff,
            "evidence_audit": audit,
        }

    def _windows_utm_evidence_audit_from_metadata(metadata: dict[str, object], *, run_id: str = "") -> dict[str, object]:
        """Return post-run UTM evidence gates without touching live hardware."""
        equipment_report = metadata.get("equipment_report") if isinstance(metadata.get("equipment_report"), dict) else {}
        equipment_result = metadata.get("equipment_result") if isinstance(metadata.get("equipment_result"), dict) else {}
        equipment_handoff = metadata.get("equipment_handoff") if isinstance(metadata.get("equipment_handoff"), dict) else {}
        utm_packet = metadata.get("utm_data_ready") if isinstance(metadata.get("utm_data_ready"), dict) else {}

        if not equipment_report:
            physical_validation = metadata.get("last_windows_utm_physical_validation") if isinstance(metadata.get("last_windows_utm_physical_validation"), dict) else {}
            if physical_validation and physical_validation.get("execute_sent") is True:
                return _windows_utm_evidence_audit_from_live_validation_report(physical_validation, run_id=run_id)
            raw_result = metadata.get("last_windows_utm_protocol_result") if isinstance(metadata.get("last_windows_utm_protocol_result"), dict) else metadata.get("last_windows_equipment_run_result") if isinstance(metadata.get("last_windows_equipment_run_result"), dict) else {}
            if raw_result and str(raw_result.get("program_id") or "").startswith("utm_"):
                return _windows_utm_evidence_audit_from_raw_result(raw_result, run_id=run_id)
            return {
                "ok": False,
                "tool": "equipment.pyautogui.live_evidence_audit",
                "status": "missing",
                "run_id": run_id,
                "bridge": "windows_pyautogui",
                "blockers": ["EQUIPMENT_REPORT_NOT_AVAILABLE"],
                "warnings": [],
                "gates": {},
                "live_evidence_audit": {},
                "proof_checklist": [],
                "proof_ready": False,
                "decision": {},
                "evidence_refs": [],
                "next_actions": ["Run the Lab Equipment Agent stage or load a completed run with equipment_report.v1."],
            }

        bridge = equipment_report.get("bridge") if isinstance(equipment_report.get("bridge"), dict) else {}
        cross_checks = equipment_report.get("cross_checks") if isinstance(equipment_report.get("cross_checks"), dict) else {}
        decision = equipment_report.get("decision") if isinstance(equipment_report.get("decision"), dict) else {}
        audit = equipment_report.get("live_evidence_audit") if isinstance(equipment_report.get("live_evidence_audit"), dict) else {}
        data_acquisition = equipment_report.get("data_acquisition") if isinstance(equipment_report.get("data_acquisition"), dict) else {}
        request_audit_source = audit.get("request_audit_log") if isinstance(audit.get("request_audit_log"), dict) else {}
        if not request_audit_source and isinstance(bridge, dict) and bridge.get("request_log_path"):
            request_audit_source = {
                "path": str(bridge.get("request_log_path") or ""),
                "event_count": bridge.get("request_log_event_count", 0),
                "recent_paths": bridge.get("request_log_recent_paths", []),
            }
        expected_specimen_id = str(
            equipment_handoff.get("specimen_id")
            or utm_packet.get("specimen_id")
            or equipment_report.get("specimen_id")
            or ""
        )
        request_audit_log, request_audit_failure = _request_audit_log_gate({
            **dict(request_audit_source),
            "request_audit_log": request_audit_source,
            "expected_run_id": str(run_id or equipment_report.get("run_id") or ""),
            "expected_sequence_id": str(equipment_handoff.get("sequence_id") or equipment_report.get("sequence_id") or ""),
            "expected_specimen_id": expected_specimen_id,
            "expected_program_id": str(equipment_handoff.get("program_id") or (equipment_report.get("control_plan") if isinstance(equipment_report.get("control_plan"), dict) else {}).get("program_id") or ""),
            "require_execute_identity_match": bool(audit.get("required_for_handoff")),
        }, execution_receipt=equipment_result)
        screen_refs = equipment_report.get("screen_evidence_refs") if isinstance(equipment_report.get("screen_evidence_refs"), list) else []
        data_refs = equipment_report.get("data_evidence_refs") if isinstance(equipment_report.get("data_evidence_refs"), list) else []
        artifact_refs = equipment_report.get("artifact_refs") if isinstance(equipment_report.get("artifact_refs"), list) else []

        blockers: list[str] = [str(item) for item in decision.get("blocking_reasons", []) if str(item or "").strip()] if isinstance(decision.get("blocking_reasons"), list) else []
        warnings: list[str] = []
        required_for_handoff = bool(audit.get("required_for_handoff"))

        save_export_audit = audit.get("save_export") if isinstance(audit.get("save_export"), dict) else {}
        source_live_validation_report = metadata.get("last_windows_utm_physical_validation") if isinstance(metadata.get("last_windows_utm_physical_validation"), dict) else {}
        file_evidence = services._windows_utm_intermediate_file_evidence_gate(
            [str(item) for item in screen_refs],
            [str(item) for item in data_refs],
            equipment_report,
            equipment_result,
            source_live_validation_report,
        )
        required_screen_files_ok = bool(file_evidence["screen_ok"]) if required_for_handoff else True
        required_data_files_ok = bool(file_evidence["data_ok"]) if required_for_handoff else True
        physical_execute_ok, physical_execute_evidence = _physical_validation_identity_gate(
            source_live_validation_report,
            expected_run_id=str(run_id or equipment_report.get("run_id") or ""),
            expected_sequence_id=str(equipment_handoff.get("sequence_id") or equipment_report.get("sequence_id") or ""),
            expected_specimen_id=expected_specimen_id,
            expected_program_id=str(equipment_handoff.get("program_id") or (equipment_report.get("control_plan") if isinstance(equipment_report.get("control_plan"), dict) else {}).get("program_id") or ""),
        )
        gate_values = {
            "physical_live_execute": physical_execute_ok,
            "screen_started": bool(cross_checks.get("screen_started")),
            "physical_motion_started": bool(cross_checks.get("physical_motion_started")),
            "save_completed": bool(cross_checks.get("save_completed")),
            "data_file_created": bool(cross_checks.get("data_file_created") and required_data_files_ok),
            "data_parse_probe_ok": bool(cross_checks.get("data_parse_probe_ok") and (not required_for_handoff or file_evidence["data_probe_ok"])),
            "screen_evidence_complete": bool(cross_checks.get("screen_evidence_complete", not required_for_handoff) and required_screen_files_ok),
            "linux_artifact_pulled": bool(cross_checks.get("linux_artifact_pulled", not required_for_handoff) and required_data_files_ok),
            "save_export_responsibility_ok": bool(cross_checks.get("save_export_responsibility_ok", save_export_audit.get("ok", not required_for_handoff))),
            "vision_evidence_complete": bool(cross_checks.get("vision_evidence_complete", not required_for_handoff)),
            "request_audit_log_available": bool(request_audit_log.get("ok")),
            "request_audit_execute_identity_match": bool(request_audit_log.get("execute_identity_match")),
        }
        if required_for_handoff:
            for gate, ok in gate_values.items():
                if not ok:
                    if gate == "request_audit_log_available" and request_audit_failure:
                        blockers.append(request_audit_failure)
                    elif gate == "save_export_responsibility_ok":
                        blockers.append("UTM_SAVE_EXPORT_RESPONSIBILITY_REQUIRED")
                    else:
                        blockers.append(f"{gate.upper()}_REQUIRED")
            if str(data_acquisition.get("status") or "") != "pulled_to_linux":
                blockers.append("UTM_LINUX_ARTIFACT_PULL_REQUIRED")
            if not data_refs:
                blockers.append("UTM_DATA_EVIDENCE_REF_REQUIRED")
            if len(screen_refs) < 3:
                blockers.append("UTM_SCREEN_EVIDENCE_REFS_INCOMPLETE")
            blockers.extend(str(item) for item in file_evidence.get("blockers", []) if str(item or "").strip())
            if not physical_execute_ok:
                blockers.append("UTM_PHYSICAL_LIVE_EXECUTE_REQUIRED")
                if physical_execute_evidence.get("missing_identity_fields"):
                    blockers.append("UTM_PHYSICAL_LIVE_EXECUTE_IDENTITY_REQUIRED")
                if physical_execute_evidence.get("mismatched_identity_fields"):
                    blockers.append("UTM_PHYSICAL_LIVE_EXECUTE_IDENTITY_MISMATCH")
        else:
            warnings.append("LIVE_WINDOWS_UTM_AUDIT_NOT_REQUIRED_FOR_THIS_REPORT")

        handoff_status = str(decision.get("handoff_status") or equipment_handoff.get("status") or "")
        equipment_status = str(decision.get("equipment_status") or equipment_result.get("status") or "")
        failure_code = str(decision.get("failure_code") or equipment_result.get("failure_code") or "")
        blockers = list(dict.fromkeys(item for item in blockers if item))
        status = "ready_for_analysis" if not blockers and handoff_status == "ready_for_analysis" else "blocked" if blockers else handoff_status or equipment_status or "unknown"

        proof_checklist, proof_ready = _windows_utm_proof_checklist(
            gates=gate_values,
            request_audit_log=request_audit_log,
            screen_refs=list(screen_refs),
            data_refs=list(data_refs),
            data_acquisition=data_acquisition,
            blockers=blockers,
            source="equipment_report",
        )

        next_actions = []
        if "UTM_SCREEN_EVIDENCE_INCOMPLETE" in blockers or "SCREEN_EVIDENCE_COMPLETE_REQUIRED" in blockers or "UTM_SCREEN_EVIDENCE_REFS_INCOMPLETE" in blockers:
            next_actions.append("Verify UTM locators and rerun the protocol until before/start/complete screenshots are captured.")
        if "UTM_LINUX_ARTIFACT_PULL_REQUIRED" in blockers or "LINUX_ARTIFACT_PULLED_REQUIRED" in blockers or "UTM_DATA_EVIDENCE_REF_REQUIRED" in blockers:
            next_actions.append("Pull the UTM CSV through the Windows artifact endpoint and confirm a Linux-local path is recorded.")
        if "UTM_SAVE_EXPORT_RESPONSIBILITY_REQUIRED" in blockers or "SAVE_EXPORT_RESPONSIBILITY_OK_REQUIRED" in blockers:
            next_actions.append("Confirm the UTM save/export method, save attempt, and Windows/Linux export paths before Analysis handoff.")
        if "UTM_VISION_EVIDENCE_FRAMES_REQUIRED" in blockers or "VISION_EVIDENCE_COMPLETE_REQUIRED" in blockers:
            next_actions.append("Refresh Vision cross-checks and preserve frame IDs for pre-start, motion, and complete states.")
        if "UTM_REQUEST_LOG_REQUIRED" in blockers or "UTM_REQUEST_LOG_EXECUTE_EVENT_REQUIRED" in blockers:
            next_actions.append("Inspect the Windows bridge request log and confirm the live /execute request was recorded.")
        if failure_code and not next_actions:
            next_actions.append("Review the Equipment report failure/recovery table before retrying.")

        return {
            "ok": not blockers and status == "ready_for_analysis",
            "tool": "equipment.pyautogui.live_evidence_audit",
            "status": status,
            "run_id": run_id,
            "bridge": bridge.get("provider", "windows_pyautogui"),
            "program_id": (equipment_report.get("control_plan") or {}).get("program_id", equipment_result.get("program_id", "")) if isinstance(equipment_report.get("control_plan"), dict) else equipment_result.get("program_id", ""),
            "handoff_status": handoff_status,
            "equipment_status": equipment_status,
            "failure_code": failure_code or None,
            "required_for_handoff": required_for_handoff,
            "gates": gate_values,
            "live_evidence_audit": audit,
            "request_audit_log": request_audit_log,
            "physical_execution": physical_execute_evidence,
            "file_evidence": file_evidence,
            "proof_checklist": proof_checklist,
            "proof_ready": proof_ready,
            "decision": decision,
            "data_acquisition": data_acquisition,
            "evidence_refs": list(dict.fromkeys(str(item) for item in [*artifact_refs, *screen_refs, *data_refs] if str(item or "").strip())),
            "screen_evidence_refs": [str(item) for item in screen_refs],
            "data_evidence_refs": [str(item) for item in data_refs],
            "source_live_validation_report": source_live_validation_report,
            "blockers": blockers,
            "warnings": warnings,
            "next_actions": next_actions,
        }

    return (
        _windows_utm_runtime_metadata_from_live_validation_report,
        _windows_utm_evidence_audit_from_metadata,
    )
