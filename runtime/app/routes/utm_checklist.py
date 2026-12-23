"""Utm checklist: AX4LAB web interface."""

from __future__ import annotations

from pathlib import Path
from utils.utm_audit import IDENTITY, OPTIONAL_IDENTITY, execution_rows, match_execution, worker_expectation
from app.routes.utm_proof import (
    _windows_proof_artifact_records,
    _windows_proof_csv_probe,
    _windows_proof_image_signature,
)


def _request_audit_log_gate(payload: dict[str, object], *,
                            execution_receipt: dict[str, object] | None = None) -> tuple[dict[str, object], str | None]:
    """Return strict request-audit evidence for a live Windows UTM command path."""
    audit = payload.get("request_audit_log") if isinstance(payload.get("request_audit_log"), dict) else {}
    path = str(
        audit.get("path")
        or audit.get("request_log")
        or payload.get("request_log_path")
        or payload.get("bridge_request_log_ref")
        or payload.get("request_log")
        or ""
    )

    def as_int(value: object) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    raw_count = audit.get("event_count")
    if raw_count in (None, ""):
        raw_count = payload.get("request_log_event_count")
    if raw_count in (None, ""):
        raw_count = payload.get("event_count")
    event_count = as_int(raw_count)
    execute_event_count = as_int(
        audit.get("execute_event_count")
        or payload.get("request_log_execute_count")
        or payload.get("execute_event_count")
    )
    execute_payload_event_count = as_int(
        audit.get("execute_payload_event_count")
        or payload.get("request_log_execute_payload_event_count")
        or payload.get("execute_payload_event_count")
    )
    execute_result_event_count = as_int(
        audit.get("execute_result_event_count")
        or payload.get("request_log_execute_result_event_count")
        or payload.get("execute_result_event_count")
    )
    if event_count <= 0 and execute_event_count > 0:
        event_count = execute_event_count

    recent_paths = audit.get("recent_paths") if isinstance(audit.get("recent_paths"), list) else []
    if not recent_paths and isinstance(payload.get("request_log_recent_paths"), list):
        recent_paths = payload.get("request_log_recent_paths")  # type: ignore[assignment]
    events = audit.get("events", payload.get("events"))
    if not recent_paths and isinstance(events, list):
        recent_paths = [item.get("path") for item in events if isinstance(item, dict)]
    recent_paths = [str(item) for item in recent_paths if str(item or "").strip()]
    execute_from_paths = any(item == "/execute" or item.endswith("/execute") for item in recent_paths)
    execute_event_seen = bool(
        audit.get("execute_event_seen") is True
        or payload.get("request_log_execute_seen") is True
        or payload.get("execute_event_seen") is True
        or execute_event_count > 0
        or execute_from_paths
    )
    last_execute_at = str(
        audit.get("last_execute_at")
        or payload.get("request_log_last_execute_at")
        or payload.get("last_execute_at")
        or ""
    )

    def string_list(*values: object) -> list[str]:
        output: list[str] = []
        for value in values:
            if isinstance(value, list):
                for item in value:
                    text = str(item or "").strip()
                    if text and text not in output:
                        output.append(text)
            else:
                text = str(value or "").strip()
                if text and text not in output:
                    output.append(text)
        return output

    last_context = audit.get("last_execute_context") if isinstance(audit.get("last_execute_context"), dict) else payload.get("request_log_last_execute_context") if isinstance(payload.get("request_log_last_execute_context"), dict) else {}
    execute_run_ids = string_list(audit.get("execute_run_ids"), payload.get("request_log_execute_run_ids"), payload.get("execute_run_ids"), last_context.get("run_id") if isinstance(last_context, dict) else "")
    execute_sequence_ids = string_list(audit.get("execute_sequence_ids"), payload.get("request_log_execute_sequence_ids"), payload.get("execute_sequence_ids"), last_context.get("sequence_id") if isinstance(last_context, dict) else "")
    execute_specimen_ids = string_list(audit.get("execute_specimen_ids"), payload.get("request_log_execute_specimen_ids"), payload.get("execute_specimen_ids"), last_context.get("specimen_id") if isinstance(last_context, dict) else "")
    execute_program_ids = string_list(audit.get("execute_program_ids"), payload.get("request_log_execute_program_ids"), payload.get("execute_program_ids"), last_context.get("program_id") if isinstance(last_context, dict) else "")
    expected_identity = {
        "run_id": str(payload.get("expected_run_id") or audit.get("expected_run_id") or ""),
        "sequence_id": str(payload.get("expected_sequence_id") or audit.get("expected_sequence_id") or ""),
        "specimen_id": str(payload.get("expected_specimen_id") or audit.get("expected_specimen_id") or ""),
        "program_id": str(payload.get("expected_program_id") or audit.get("expected_program_id") or ""),
    }
    detail = audit.get("execute_identity_detail")
    prior = detail.get("expected") if isinstance(detail, dict) else None
    for key in OPTIONAL_IDENTITY:
        value = payload.get(f"expected_{key}")
        if not value and isinstance(prior, dict):
            value = prior.get(key)
        if value:
            expected_identity[key] = value
    expected_identity = worker_expectation(execution_receipt if execution_receipt is not None else payload, expected_identity)
    if isinstance(prior, dict) and (prior.get("dispatch_conflict") or any(
        prior.get(key) and prior[key] != expected_identity.get(key) for key in (*IDENTITY, *OPTIONAL_IDENTITY)
    )):
        expected_identity["dispatch_conflict"] = True
    identity_required = bool(payload.get("require_execute_identity_match") or audit.get("require_execute_identity_match") or any(expected_identity.values()))
    evidence = {**payload, **audit, "last_execute_context": last_context}
    rows = execution_rows(evidence)
    identity_present = bool(rows or execute_payload_event_count > 0 or execute_run_ids or execute_specimen_ids or execute_program_ids)
    matched_event = match_execution(rows, expected_identity)
    identity_match = not identity_required or matched_event is not None
    ok = bool(path and event_count > 0 and execute_event_seen and identity_match)
    failure_code = None
    if not ok:
        if path and event_count > 0 and execute_event_seen and not identity_match:
            failure_code = "UTM_REQUEST_LOG_EXECUTE_IDENTITY_REQUIRED"
        else:
            failure_code = "UTM_REQUEST_LOG_EXECUTE_EVENT_REQUIRED" if path and event_count > 0 else "UTM_REQUEST_LOG_REQUIRED"
    return (
        {
            "ok": ok,
            "path": path,
            "event_count": event_count,
            "recent_paths": recent_paths,
            "execute_event_seen": execute_event_seen,
            "execute_event_count": execute_event_count,
            "execute_payload_event_count": execute_payload_event_count,
            "execute_result_event_count": execute_result_event_count,
            "execute_run_ids": execute_run_ids,
            "execute_sequence_ids": execute_sequence_ids,
            "execute_specimen_ids": execute_specimen_ids,
            "execute_program_ids": execute_program_ids,
            "last_execute_context": last_context,
            "last_execute_at": last_execute_at,
            "execute_identity_required": identity_required,
            "execute_identity_present": identity_present,
            "execute_identity_match": identity_match,
            "execute_identity_detail": {
                "expected": expected_identity,
                "matched_event": matched_event,
                "observed": {
                    "run_ids": execute_run_ids,
                    "sequence_ids": execute_sequence_ids,
                    "specimen_ids": execute_specimen_ids,
                    "program_ids": execute_program_ids,
                },
            },
        },
        failure_code,
    )


def _windows_utm_proof_checklist(
    *,
    gates: dict[str, object],
    request_audit_log: dict[str, object],
    screen_refs: list[object],
    data_refs: list[object],
    data_acquisition: dict[str, object],
    blockers: list[str],
    source: str,
) -> tuple[list[dict[str, object]], bool]:
    """Build an operator-readable proof checklist for Windows UTM handoff evidence."""
    screen_ref_count = len([item for item in screen_refs if str(item or "").strip()])
    data_ref_count = len([item for item in data_refs if str(item or "").strip()])
    linux_path = str(data_acquisition.get("linux_path") or data_acquisition.get("local_path") or "")
    row_count = data_acquisition.get("row_count_probe")
    try:
        row_count_int = int(row_count or 0)
    except (TypeError, ValueError):
        row_count_int = 0
    checklist = [
        {
            "id": "request_log_execute",
            "label": "Windows bridge /execute audit",
            "ok": bool(request_audit_log.get("ok") and request_audit_log.get("execute_event_seen") and request_audit_log.get("execute_identity_match") is not False),
            "required": True,
            "detail": f"events={request_audit_log.get('event_count', 0)}; execute_count={request_audit_log.get('execute_event_count', 0)}; identity_match={request_audit_log.get('execute_identity_match', '-')}; last_execute_at={request_audit_log.get('last_execute_at', '') or '-'}",
        },
        {
            "id": "physical_live_execute",
            "label": "Physical live /execute dispatch",
            "ok": bool(gates.get("physical_live_execute")),
            "required": True,
            "detail": "The proof must come from a live physical validation run, not preflight, simulator, or a copied report.",
        },
        {
            "id": "screen_evidence",
            "label": "UTM screen-state evidence",
            "ok": bool(gates.get("screen_evidence_complete")),
            "required": True,
            "detail": f"screen_refs={screen_ref_count}; expected before_start/after_start/after_complete screenshots",
        },
        {
            "id": "physical_motion",
            "label": "Physical UTM motion cross-check",
            "ok": bool(gates.get("physical_motion_started")),
            "required": True,
            "detail": "Vision or data-stream evidence must confirm motion; screen running alone is not sufficient.",
        },
        {
            "id": "linux_artifact_pull",
            "label": "Linux-side UTM artifact pull",
            "ok": bool(gates.get("linux_artifact_pulled")),
            "required": True,
            "detail": linux_path or "Linux-local UTM CSV path is not recorded.",
        },
        {
            "id": "save_export_responsibility",
            "label": "UTM save/export responsibility",
            "ok": bool(gates.get("save_export_responsibility_ok")),
            "required": True,
            "detail": f"save_method={data_acquisition.get('save_method', '') or '-'}; save_attempted={bool(data_acquisition.get('save_attempted_by_agent'))}; confirmation={bool(data_acquisition.get('save_confirmation_screen_ok'))}",
        },
        {
            "id": "data_parse_probe",
            "label": "UTM CSV parse probe",
            "ok": bool(gates.get("data_parse_probe_ok")),
            "required": True,
            "detail": f"data_refs={data_ref_count}; row_count_probe={row_count_int}",
        },
        {
            "id": "vision_evidence_frames",
            "label": "Vision frame evidence",
            "ok": bool(gates.get("vision_evidence_complete")),
            "required": True,
            "detail": "Frame IDs must prove fixture/motion/complete physical states before Analysis handoff.",
        },
    ]
    blockers_set = set(blockers)
    if blockers_set:
        checklist.append(
            {
                "id": "blocking_reason_review",
                "label": "Blocking reason review",
                "ok": False,
                "required": False,
                "detail": ", ".join(sorted(blockers_set)[:8]),
            }
        )
    proof_ready = all(bool(item.get("ok")) for item in checklist if item.get("required") is not False)
    for item in checklist:
        item["source"] = source
    return checklist, proof_ready


def _windows_utm_evidence_audit_from_raw_result(result: dict[str, object], *, run_id: str = "") -> dict[str, object]:
    """Audit a direct /equipment/windows UTM protocol-test result without hardware calls."""
    screen_checks = result.get("screen_checks") if isinstance(result.get("screen_checks"), list) else []
    artifacts = result.get("output_artifacts") if isinstance(result.get("output_artifacts"), list) else []
    data_acquisition = result.get("data_acquisition") if isinstance(result.get("data_acquisition"), dict) else {}
    cross_checks = result.get("cross_checks") if isinstance(result.get("cross_checks"), dict) else {}
    # The protocol endpoint has no agent state. Its Windows success response
    # echoes sequence and program but leaves specimen and run in the sent request.
    sent = result.get("dispatch_request")
    sent = sent if isinstance(sent, dict) else {}
    request_audit_log, request_audit_failure = _request_audit_log_gate({
        **result,
        "expected_run_id": str(run_id or result.get("run_id") or sent.get("run_id") or ""),
        "expected_sequence_id": str(result.get("sequence_id") or ""),
        "expected_specimen_id": str(result.get("specimen_id") or sent.get("specimen_id") or ""),
        "expected_program_id": str(result.get("program_id") or ""),
        "require_execute_identity_match": True,
    })

    required_checkpoints = ["before_start", "after_start", "after_complete"]
    screen_by_checkpoint = {
        str(item.get("checkpoint") or ""): item
        for item in screen_checks
        if isinstance(item, dict)
    }
    missing_checkpoints = [
        checkpoint
        for checkpoint in required_checkpoints
        if not (
            isinstance(screen_by_checkpoint.get(checkpoint), dict)
            and bool(screen_by_checkpoint[checkpoint].get("ok"))
            and bool(str(screen_by_checkpoint[checkpoint].get("screenshot_artifact") or "").strip())
        )
    ]

    screen_ids = {
        str(item.get("screenshot_artifact") or "")
        for item in screen_checks
        if isinstance(item, dict) and item.get("screenshot_artifact")
    }
    screen_refs: list[str] = []
    data_refs: list[str] = []
    artifact_refs: list[str] = []
    data_row_count_probe = data_acquisition.get("row_count_probe")
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        ref = str(artifact.get("local_path") or artifact.get("linux_path") or artifact.get("path") or artifact.get("artifact_id") or artifact.get("windows_path") or "")
        if ref:
            artifact_refs.append(ref)
        kind = str(artifact.get("kind") or "")
        artifact_id = str(artifact.get("artifact_id") or "")
        if kind == "screen_png" or artifact_id in screen_ids:
            screen_refs.append(ref)
        if kind == "utm_csv":
            data_refs.append(ref)
            if data_row_count_probe in (None, 0, "") and artifact.get("row_count_probe") not in (None, 0, ""):
                data_row_count_probe = artifact.get("row_count_probe")
    result_file = str(result.get("result_file") or result.get("utm_csv_path") or data_acquisition.get("linux_path") or data_acquisition.get("local_path") or "")
    if result_file:
        data_refs.insert(0, result_file)
        artifact_refs.insert(0, result_file)

    screen_evidence_complete = not missing_checkpoints
    linux_artifact_pulled = bool(
        str(data_acquisition.get("status") or "") == "pulled_to_linux"
        and bool(result_file)
        and bool(data_acquisition.get("linux_path") or data_acquisition.get("local_path") or result.get("result_file"))
    )
    data_parse_probe_ok = bool(cross_checks.get("data_parse_probe_ok", result_file and data_row_count_probe not in (None, 0, "")))
    save_completed = bool(cross_checks.get("save_completed", data_acquisition.get("save_confirmation_screen_ok") or linux_artifact_pulled))
    data_file_created = bool(cross_checks.get("data_file_created", bool(result_file)))
    save_method = str(data_acquisition.get("save_method") or "").strip()
    recognized_save_methods = {"windows_export_watch", "manual_save_dialog", "export_menu", "simulated_bridge_export", "simulated_auto_export", "synthetic_test_export"}
    save_export_responsibility_ok = bool(
        cross_checks.get(
            "save_export_responsibility_ok",
            linux_artifact_pulled
            and data_parse_probe_ok
            and save_method in recognized_save_methods
            and (bool(data_acquisition.get("save_attempted_by_agent")) or save_method in {"windows_export_watch", "simulated_bridge_export", "simulated_auto_export"})
            and (bool(data_acquisition.get("save_confirmation_screen_ok")) or bool(data_acquisition.get("windows_path")) or bool(result_file)),
        )
    )

    gate_values = {
        "screen_started": bool(cross_checks.get("screen_started", screen_evidence_complete)),
        "physical_motion_started": bool(cross_checks.get("physical_motion_started", False)),
        "save_completed": save_completed,
        "data_file_created": data_file_created,
        "data_parse_probe_ok": data_parse_probe_ok,
        "screen_evidence_complete": bool(screen_evidence_complete),
        "linux_artifact_pulled": bool(linux_artifact_pulled),
        "save_export_responsibility_ok": bool(save_export_responsibility_ok),
        "vision_evidence_complete": False,
        "request_audit_log_available": bool(request_audit_log.get("ok")),
        "physical_live_execute": False,
    }
    blockers: list[str] = []
    for gate, ok in gate_values.items():
        if not ok:
            if gate == "request_audit_log_available" and request_audit_failure:
                blockers.append(request_audit_failure)
            elif gate == "save_export_responsibility_ok":
                blockers.append("UTM_SAVE_EXPORT_RESPONSIBILITY_REQUIRED")
            else:
                blockers.append(f"{gate.upper()}_REQUIRED")
    if not data_refs:
        blockers.append("UTM_DATA_EVIDENCE_REF_REQUIRED")
    if len(screen_refs) < 3:
        blockers.append("UTM_SCREEN_EVIDENCE_REFS_INCOMPLETE")
    if request_audit_failure:
        blockers.append(request_audit_failure)
    blockers.append("UTM_VISION_EVIDENCE_FRAMES_REQUIRED")
    if result.get("failure_code"):
        blockers.append(str(result["failure_code"]))
    blockers = list(dict.fromkeys(item for item in blockers if item))

    live_evidence_audit = {
        "required_for_handoff": True,
        "source": "windows_equipment_run_program",
        "screen_evidence": {
            "ok": bool(screen_evidence_complete),
            "required_checkpoints": required_checkpoints,
            "observed_checkpoints": [checkpoint for checkpoint in required_checkpoints if checkpoint not in missing_checkpoints],
            "missing_checkpoints": missing_checkpoints,
        },
        "linux_artifact_pull": {
            "ok": bool(linux_artifact_pulled),
            "status": data_acquisition.get("status", ""),
            "linux_path": result_file,
            "parse_probe_ok": bool(data_parse_probe_ok),
        },
        "save_export": {
            "ok": bool(save_export_responsibility_ok),
            "save_method": save_method,
            "save_attempted_by_agent": bool(data_acquisition.get("save_attempted_by_agent")),
            "save_confirmation_screen_ok": bool(data_acquisition.get("save_confirmation_screen_ok")),
            "windows_path": str(data_acquisition.get("windows_path") or ""),
            "linux_path": result_file,
            "recognized_save_method": save_method in recognized_save_methods,
        },
        "vision_evidence": {
            "ok": False,
            "all_required_ok": False,
            "evidence_frame_ids": [],
        },
        "request_audit_log": request_audit_log,
    }
    proof_checklist, proof_ready = _windows_utm_proof_checklist(
        gates=gate_values,
        request_audit_log=request_audit_log,
        screen_refs=list(screen_refs),
        data_refs=list(data_refs),
        data_acquisition=data_acquisition,
        blockers=blockers,
        source="windows_equipment_run_program",
    )

    return {
        "ok": False,
        "tool": "equipment.pyautogui.live_evidence_audit",
        "status": "blocked",
        "run_id": run_id or str(result.get("run_id") or result.get("sequence_id") or ""),
        "bridge": str(result.get("bridge") or "windows_pyautogui"),
        "program_id": str(result.get("program_id") or ""),
        "handoff_status": "blocked",
        "equipment_status": str(result.get("status") or ""),
        "failure_code": blockers[0] if blockers else None,
        "required_for_handoff": True,
        "gates": gate_values,
        "live_evidence_audit": live_evidence_audit,
        "request_audit_log": request_audit_log,
        "proof_checklist": proof_checklist,
        "proof_ready": proof_ready,
        "decision": {
            "handoff_status": "blocked",
            "equipment_status": str(result.get("status") or ""),
            "blocking_reasons": blockers,
            "recommended_next_agent": "equipment_agent",
        },
        "data_acquisition": data_acquisition,
        "evidence_refs": list(dict.fromkeys(str(item) for item in artifact_refs if str(item or "").strip())),
        "screen_evidence_refs": list(dict.fromkeys(str(item) for item in screen_refs if str(item or "").strip())),
        "data_evidence_refs": list(dict.fromkeys(str(item) for item in data_refs if str(item or "").strip())),
        "blockers": blockers,
        "warnings": ["WINDOWS_GUI_PROTOCOL_TEST_REQUIRES_LABEQUIPMENT_AGENT_VISION_PACKAGE_FOR_ANALYSIS_HANDOFF"],
        "next_actions": [
            "Use the full Lab Equipment Agent stage to add Vision frame evidence before Analysis handoff.",
            "If this was a setup test, review screen and CSV pull gates, then run the autonomous equipment stage.",
        ] + (
            ["Inspect the Windows bridge request log and confirm the live /execute request was recorded."]
            if request_audit_failure
            else []
        ),
    }


def _physical_validation_identity_gate(
    source: dict[str, object],
    *,
    expected_run_id: str = "",
    expected_sequence_id: str = "",
    expected_specimen_id: str = "",
    expected_program_id: str = "",
) -> tuple[bool, dict[str, object]]:
    """Require the physical validation packet itself to identify the live UTM command."""
    expected = {
        "run_id": str(expected_run_id or "").strip(),
        "sequence_id": str(expected_sequence_id or "").strip(),
        "specimen_id": str(expected_specimen_id or "").strip(),
        "program_id": str(expected_program_id or "").strip(),
    }
    observed = {key: str(source.get(key) or "").strip() for key in expected}
    missing = [key for key, value in observed.items() if not value]
    mismatched = [key for key, value in expected.items() if value and observed.get(key) and observed.get(key) != value]
    dispatch_ok = bool(
        source.get("requested_physical_execute") is True
        and source.get("execute_sent") is True
        and source.get("non_actuating") is False
        and str(source.get("status") or "") == "verified_complete"
    )
    identity_ok = bool(not missing and not mismatched)
    evidence = {
        "dispatch_ok": dispatch_ok,
        "identity_ok": identity_ok,
        "expected": expected,
        "observed": observed,
        "missing_identity_fields": missing,
        "mismatched_identity_fields": mismatched,
        "requested_physical_execute": bool(source.get("requested_physical_execute")),
        "execute_sent": bool(source.get("execute_sent")),
        "non_actuating": bool(source.get("non_actuating", True)),
        "status": str(source.get("status") or ""),
    }
    return bool(dispatch_ok and identity_ok), evidence


def bind_utm_checklist(services):
    def _windows_utm_intermediate_file_evidence_gate(
        screen_refs: list[str],
        data_refs: list[str],
        *artifact_sources: object,
    ) -> dict[str, object]:
        """Verify local screen/data evidence before the final proof-package audit."""
        package = {
            "source_packets": {
                f"source_{index}": value
                for index, value in enumerate(artifact_sources)
                if isinstance(value, dict)
            }
        }
        artifact_records = _windows_proof_artifact_records(package)

        verified_screen_files: list[str] = []
        missing_screen_files: list[str] = []
        invalid_screen_files: list[str] = []
        unresolved_screen_refs: list[str] = []
        for ref in screen_refs:
            path, source = services._windows_proof_resolved_ref_path(ref, artifact_records)
            if path is None:
                unresolved_screen_refs.append(str(ref))
                continue
            if path.exists() and path.is_file():
                image_ok, image_detail = _windows_proof_image_signature(path)
                if image_ok:
                    verified_screen_files.append(str(path))
                else:
                    invalid_screen_files.append(f"{path} ({image_detail}; {source})")
            else:
                missing_screen_files.append(f"{path} ({source})")
        unique_screen_files = sorted(set(verified_screen_files))
        duplicate_screen_files = len(unique_screen_files) != len(verified_screen_files)
        screen_ok = bool(
            len(screen_refs) >= 3
            and len(unique_screen_files) >= 3
            and not missing_screen_files
            and not invalid_screen_files
            and not unresolved_screen_refs
            and not duplicate_screen_files
        )

        verified_data_files: list[str] = []
        missing_data_files: list[str] = []
        unresolved_data_refs: list[str] = []
        for ref in data_refs:
            path, source = services._windows_proof_resolved_ref_path(ref, artifact_records)
            if path is None:
                unresolved_data_refs.append(str(ref))
                continue
            if path.exists() and path.is_file():
                verified_data_files.append(str(path))
            else:
                missing_data_files.append(f"{path} ({source})")
        unique_data_files = sorted(set(verified_data_files))
        csv_probes = [_windows_proof_csv_probe(Path(item)) for item in unique_data_files]
        failed_csv_probes = [probe for probe in csv_probes if not bool(probe.get("ok"))]
        data_ok = bool(data_refs and unique_data_files and not missing_data_files and not unresolved_data_refs)
        data_probe_ok = bool(data_ok and csv_probes and not failed_csv_probes)

        blockers: list[str] = []
        if not screen_ok:
            blockers.append("UTM_SCREEN_EVIDENCE_FILES_REQUIRED")
        if not data_ok:
            blockers.append("UTM_DATA_EVIDENCE_FILES_REQUIRED")
        if data_ok and not data_probe_ok:
            for probe in failed_csv_probes:
                code = str(probe.get("failure_code") or "UTM_CSV_PARSE_PROBE_FAILED")
                if code not in blockers:
                    blockers.append(code)
        return {
            "screen_ok": screen_ok,
            "data_ok": data_ok,
            "data_probe_ok": data_probe_ok,
            "verified_screen_files": unique_screen_files,
            "verified_data_files": unique_data_files,
            "csv_probes": csv_probes,
            "failed_csv_probes": failed_csv_probes,
            "missing_screen_files": missing_screen_files,
            "invalid_screen_files": invalid_screen_files,
            "unresolved_screen_refs": unresolved_screen_refs,
            "duplicate_screen_files": duplicate_screen_files,
            "missing_data_files": missing_data_files,
            "unresolved_data_refs": unresolved_data_refs,
            "blockers": blockers,
        }

    return _windows_utm_intermediate_file_evidence_gate
