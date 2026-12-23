"""Utm proof: AX4LAB web interface."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from agents.equipment.agent import LabEquipmentAgent
from utils.equipment_profiles import (
    DEFAULT_UTM_PROFILE_ID,
    EquipmentProfileStore,
    scoped_equipment_profile_id,
)


def _windows_proof_image_signature(path: Path) -> tuple[bool, str]:
    """Check that a screen evidence file looks like an actual image artifact."""
    try:
        header = path.read_bytes()[:16]
    except OSError as exc:
        return False, str(exc)
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return True, "png"
    if header.startswith(b"\xff\xd8\xff"):
        return True, "jpeg"
    if header.startswith(b"BM"):
        return True, "bmp"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return True, "gif"
    return False, "unsupported image signature"


def _windows_proof_csv_probe(path: Path) -> dict[str, object]:
    """Re-run the Equipment Agent UTM signal-quality gate for proof packages."""
    probe = dict(LabEquipmentAgent._probe_csv_file(str(path)))
    columns = [str(item) for item in probe.get("columns_probe", [])] if isinstance(probe.get("columns_probe"), list) else []
    probe.setdefault("path", str(path))
    probe["row_count"] = int(probe.get("row_count_probe") or 0)
    probe["headers"] = columns
    probe["has_force_column"] = "force_N" in columns
    probe["has_displacement_column"] = "displacement_mm" in columns
    return probe


def _windows_proof_artifact_records(package: dict[str, object]) -> list[dict[str, object]]:
    """Collect artifact records from all proof-package source packets."""
    records: list[dict[str, object]] = []

    def absorb(payload: object) -> None:
        if not isinstance(payload, dict):
            return
        for key in ("artifact_records", "output_artifacts", "artifacts"):
            values = payload.get(key)
            if isinstance(values, list):
                records.extend([dict(item) for item in values if isinstance(item, dict)])
        nested = payload.get("equipment_report")
        if isinstance(nested, dict):
            absorb(nested)

    absorb(package.get("evidence_audit"))
    absorb(package.get("last_windows_utm_result"))
    source_packets = package.get("source_packets") if isinstance(package.get("source_packets"), dict) else {}
    for value in source_packets.values():
        absorb(value)
    seen: set[str] = set()
    unique: list[dict[str, object]] = []
    for record in records:
        key = str(record.get("artifact_id") or record.get("local_path") or record.get("linux_path") or record.get("path") or record.get("filename") or record)
        if key in seen:
            continue
        seen.add(key)
        unique.append(record)
    return unique


def bind_utm_proof(services):
    def _windows_proof_checkable_path(value: object) -> Path | None:
        """Return a local filesystem path for refs that are checkable on this host."""
        raw = str(value or "").strip()
        if not raw or "://" in raw:
            return None
        if re.match(r"^[A-Za-z]:[\\/]", raw):
            return Path(raw).expanduser()
        if raw.startswith("/") or raw.startswith("~"):
            return Path(raw).expanduser()
        if raw.startswith("artifacts/") or raw.startswith("./artifacts/"):
            return services.resolve_path(raw[2:] if raw.startswith("./") else raw)
        return None

    def _windows_proof_resolved_ref_path(ref: object, artifact_records: list[dict[str, object]]) -> tuple[Path | None, str]:
        """Resolve an evidence ref to a Linux-local file path when the proof package carries one."""
        direct = _windows_proof_checkable_path(ref)
        if direct is not None:
            return direct, "direct"
        ref_text = str(ref or "").strip()
        if not ref_text:
            return None, "empty"
        for record in artifact_records:
            candidates = [
                record.get("artifact_id"),
                record.get("filename"),
                record.get("local_path"),
                record.get("linux_path"),
                record.get("path"),
            ]
            if ref_text not in {str(item) for item in candidates if item not in (None, "")}:
                continue
            for key in ("local_path", "linux_path", "path"):
                path = _windows_proof_checkable_path(record.get(key))
                if path is not None:
                    return path, f"artifact_record.{key}"
        return None, "unresolved"

    def _latest_windows_utm_proof_package_path() -> Path | None:
        """Return the newest persisted Windows UTM proof package under artifacts/equipment."""
        root = (services.RUNTIME_PATHS.artifact_root / "equipment")
        if not root.exists():
            return None
        profile_id = scoped_equipment_profile_id() or EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).selected_id()
        pattern = "*/utm/windows_utm_proof_package_*.json" if profile_id == DEFAULT_UTM_PROFILE_ID else f"*/utm/{profile_id}/windows_utm_proof_package_*.json"
        candidates = sorted(
            root.glob(pattern),
            key=lambda item: item.stat().st_mtime if item.exists() else 0.0,
            reverse=True,
        )
        return candidates[0] if candidates else None

    def _windows_utm_completion_audit(path_value: str = "", *, use_current: bool = True, latest: bool = False) -> dict[str, object]:
        """Strict final audit for Improvement 05 physical UTM completion evidence."""
        selected_path = str(path_value or "").strip()
        latest_path: Path | None = None
        if not selected_path and latest:
            latest_path = _latest_windows_utm_proof_package_path()
            selected_path = str(latest_path or "")
            use_current = False
        package, load_info = _load_windows_utm_proof_package_for_verify(selected_path, use_current=use_current)
        verification = _verify_windows_utm_proof_package(package, load_info=load_info)
        blockers = [str(item) for item in verification.get("blockers", []) if str(item or "").strip()] if isinstance(verification.get("blockers"), list) else []
        ok = bool(verification.get("ok") and verification.get("status") == "verified")
        if not selected_path and not use_current:
            blockers = list(dict.fromkeys([*blockers, "PROOF_PACKAGE_PATH_REQUIRED"]))
            ok = False
        result = {
            "ok": ok,
            "tool": "equipment.pyautogui.improvement05_completion_audit",
            "status": "complete_evidence_verified" if ok else "incomplete",
            "objective": "05_lab_equipment_agent_utm_visual_control_data_loop",
            "proof_package_path": selected_path,
            "latest_search_used": bool(latest and latest_path is not None),
            "runtime_state_used": bool(not selected_path and use_current),
            "completion_rule": "Only status=verified from equipment.pyautogui.live_proof_package.verify can satisfy Improvement 05 physical UTM proof.",
            "verification": verification,
            "blockers": blockers,
            "warnings": verification.get("warnings", []) if isinstance(verification.get("warnings"), list) else [],
            "next_actions": ["Improvement 05 physical UTM evidence is verified for this proof package."]
            if ok
            else [
                "Resolve blockers in verification.blockers.",
                "Run real UTM physical validation, build a proof package, then rerun Completion Audit.",
                "Do not mark Improvement 05 complete until this audit status is complete_evidence_verified.",
            ],
        }
        if not selected_path and not use_current:
            result["next_actions"] = [
                "Run /equipment/windows -> Run Physical Validation with real UTM hardware.",
                "Build /api/equipment/windows/proof-package after validation.",
                "Rerun Completion Audit with latest=true or a specific proof package path.",
            ]
        return result

    def _load_windows_utm_proof_package_for_verify(path_value: str = "", *, use_current: bool = True) -> tuple[dict[str, object], dict[str, object]]:
        """Load a proof package from an artifact path or the active runtime state."""
        load_info: dict[str, object] = {"source": "none", "path": "", "blockers": [], "warnings": []}
        raw_path = str(path_value or "").strip()
        if raw_path:
            candidate = Path(raw_path).expanduser()
            try:
                resolved = candidate.resolve()
                repo_root = services.RUNTIME_PATHS.repository_root
            except Exception as exc:
                load_info["blockers"] = ["PROOF_PACKAGE_PATH_INVALID"]
                load_info["message"] = str(exc)
                return {}, load_info
            equipment_root = (services.RUNTIME_PATHS.artifact_root / "equipment").resolve()
            if not (resolved.is_relative_to(repo_root) or resolved.is_relative_to(equipment_root)):
                load_info["blockers"] = ["PROOF_PACKAGE_PATH_OUTSIDE_PROJECT"]
                load_info["path"] = str(resolved)
                return {}, load_info
            if not resolved.exists():
                load_info["blockers"] = ["PROOF_PACKAGE_FILE_MISSING"]
                load_info["path"] = str(resolved)
                return {}, load_info
            try:
                package = json.loads(resolved.read_text(encoding="utf-8"))
            except Exception as exc:
                load_info["blockers"] = ["PROOF_PACKAGE_JSON_INVALID"]
                load_info["path"] = str(resolved)
                load_info["message"] = str(exc)
                return {}, load_info
            if not isinstance(package, dict):
                load_info["blockers"] = ["PROOF_PACKAGE_JSON_NOT_OBJECT"]
                load_info["path"] = str(resolved)
                return {}, load_info
            profile_id = scoped_equipment_profile_id() or EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).selected_id()
            if str(package.get("equipment_profile_id") or DEFAULT_UTM_PROFILE_ID) != profile_id:
                load_info["blockers"] = ["PROOF_PACKAGE_PROFILE_MISMATCH"]
                return {}, load_info
            load_info["source"] = "path"
            load_info["path"] = str(resolved)
            return package, load_info
        if use_current:
            package = services._equipment_profile_metadata().get("last_windows_utm_proof_package")
            if isinstance(package, dict):
                load_info["source"] = "runtime_state"
                artifact = package.get("package_artifact") if isinstance(package.get("package_artifact"), dict) else {}
                load_info["path"] = str(artifact.get("path") or "")
                return dict(package), load_info
        load_info["blockers"] = ["PROOF_PACKAGE_NOT_AVAILABLE"]
        return {}, load_info

    def _verify_windows_utm_proof_package(package: dict[str, object], *, load_info: dict[str, object] | None = None) -> dict[str, object]:
        """Re-verify package metadata and local artifacts before Analysis handoff."""
        load_info = load_info or {}
        blockers: list[str] = [str(item) for item in load_info.get("blockers", []) if str(item or "").strip()] if isinstance(load_info.get("blockers"), list) else []
        warnings: list[str] = [str(item) for item in load_info.get("warnings", []) if str(item or "").strip()] if isinstance(load_info.get("warnings"), list) else []
        checks: list[dict[str, object]] = []

        def add_check(name: str, status: str, detail: str = "", *, code: str = "") -> None:
            item: dict[str, object] = {"name": name, "status": status}
            if detail:
                item["detail"] = detail
            if code:
                item["code"] = code
            checks.append(item)

        def add_blocker(code: str, name: str, detail: str = "") -> None:
            if code not in blockers:
                blockers.append(code)
            add_check(name, "blocked", detail or code, code=code)

        def add_warning(code: str, name: str, detail: str = "") -> None:
            if code not in warnings:
                warnings.append(code)
            add_check(name, "warning", detail or code, code=code)

        if not package:
            add_blocker("PROOF_PACKAGE_NOT_AVAILABLE", "package_loaded", "No proof package was provided or cached.")
            return {
                "ok": False,
                "tool": "equipment.pyautogui.live_proof_package.verify",
                "status": "blocked",
                "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "load_info": load_info,
                "checks": checks,
                "blockers": blockers,
                "warnings": warnings,
            }

        if str(package.get("tool") or "") == "equipment.pyautogui.live_proof_package":
            add_check("package_schema", "ok", "equipment.pyautogui.live_proof_package")
        else:
            add_blocker("PROOF_PACKAGE_SCHEMA_INVALID", "package_schema", str(package.get("tool") or "missing tool"))

        manifest = package.get("manifest") if isinstance(package.get("manifest"), dict) else {}
        artifact = package.get("package_artifact") if isinstance(package.get("package_artifact"), dict) else {}
        artifact_path = str(artifact.get("path") or manifest.get("proof_package_path") or load_info.get("path") or "")
        if artifact_path:
            local_path = _windows_proof_checkable_path(artifact_path)
            if local_path and local_path.exists():
                add_check("package_artifact_file", "ok", str(local_path))
            elif local_path:
                add_blocker("PROOF_PACKAGE_ARTIFACT_FILE_MISSING", "package_artifact_file", str(local_path))
            else:
                add_warning("PROOF_PACKAGE_ARTIFACT_PATH_NOT_LOCAL", "package_artifact_file", artifact_path)
        else:
            add_warning("PROOF_PACKAGE_ARTIFACT_PATH_MISSING", "package_artifact_file", "package path not recorded")

        if bool(package.get("ready_for_analysis")) and bool(package.get("proof_ready")):
            add_check("ready_for_analysis_claim", "ok", "package claims proof_ready and ready_for_analysis")
        else:
            add_blocker("PROOF_PACKAGE_NOT_READY_FOR_ANALYSIS", "ready_for_analysis_claim", f"status={package.get('status')}")

        source_packets = package.get("source_packets") if isinstance(package.get("source_packets"), dict) else {}
        physical_source = source_packets.get("last_windows_utm_physical_validation") if isinstance(source_packets.get("last_windows_utm_physical_validation"), dict) else {}
        physical_execution = manifest.get("physical_execution") if isinstance(manifest.get("physical_execution"), dict) else {}
        physical_execution_ok = bool(
            physical_execution.get("ok") is True
            and physical_execution.get("requested_physical_execute") is True
            and physical_execution.get("execute_sent") is True
            and physical_execution.get("non_actuating") is False
            and str(physical_execution.get("status") or "") == "verified_complete"
        )
        physical_source_ok = bool(
            physical_source.get("requested_physical_execute") is True
            and physical_source.get("execute_sent") is True
            and physical_source.get("non_actuating") is False
            and str(physical_source.get("status") or "") == "verified_complete"
        )
        identity_keys = ("run_id", "sequence_id", "specimen_id", "program_id")
        physical_identity_present = all(
            str(physical_execution.get(key) or "").strip() and str(physical_source.get(key) or "").strip()
            for key in identity_keys
        )
        physical_identity_match = bool(
            physical_identity_present
            and all(str(physical_execution.get(key) or "") == str(physical_source.get(key) or "") for key in identity_keys)
        )
        if physical_execution_ok and physical_source_ok and physical_identity_match:
            add_check("physical_live_execute", "ok", f"source={physical_execution.get('source', '-')}; sequence={physical_execution.get('sequence_id', '-')}")
        else:
            add_blocker(
                "UTM_PHYSICAL_LIVE_EXECUTE_REQUIRED",
                "physical_live_execute",
                f"manifest_ok={physical_execution_ok}; source_ok={physical_source_ok}; identity_present={physical_identity_present}; identity_match={physical_identity_match}; requested={physical_execution.get('requested_physical_execute')}; execute_sent={physical_execution.get('execute_sent')}; non_actuating={physical_execution.get('non_actuating')}; status={physical_execution.get('status') or '-'}",
            )

        request_log = manifest.get("request_log") if isinstance(manifest.get("request_log"), dict) else {}
        if bool(request_log.get("execute_event_seen")):
            add_check("request_log_execute", "ok", f"execute_event_count={request_log.get('execute_event_count', 1)}")
        else:
            add_blocker("UTM_REQUEST_LOG_EXECUTE_EVENT_REQUIRED", "request_log_execute", "no live /execute event in proof manifest")
        if bool(request_log.get("execute_identity_match")):
            add_check("request_log_execute_identity", "ok", "run/specimen/program identity matched")
        else:
            add_blocker("UTM_REQUEST_LOG_EXECUTE_IDENTITY_REQUIRED", "request_log_execute_identity", "live /execute identity did not match proof manifest run/specimen/program")

        save_export = manifest.get("save_export") if isinstance(manifest.get("save_export"), dict) else {}
        recognized_live_save_methods = {"windows_export_watch", "manual_save_dialog", "export_menu"}
        save_method = str(save_export.get("save_method") or "").strip()
        save_attempted = bool(save_export.get("save_attempted_by_agent")) or save_method == "windows_export_watch"
        save_confirmed = bool(save_export.get("save_confirmation_screen_ok"))
        save_path_present = bool(str(save_export.get("windows_path") or save_export.get("linux_path") or "").strip())
        save_export_ok = bool(
            save_export.get("ok")
            and save_method in recognized_live_save_methods
            and save_attempted
            and save_confirmed
            and save_path_present
        )
        if save_export_ok:
            add_check(
                "save_export_responsibility",
                "ok",
                f"method={save_method}; attempted={save_attempted}; confirmed={save_confirmed}; path_present={save_path_present}",
            )
        else:
            add_blocker(
                "UTM_SAVE_EXPORT_RESPONSIBILITY_REQUIRED",
                "save_export_responsibility",
                f"method={save_method or '-'}; recognized={save_method in recognized_live_save_methods}; save_attempted={save_attempted}; confirmation={save_confirmed}; path_present={save_path_present}; ok_claim={bool(save_export.get('ok'))}",
            )

        artifact_records = _windows_proof_artifact_records(package)
        screen_refs = manifest.get("screen_evidence_refs") if isinstance(manifest.get("screen_evidence_refs"), list) else []
        data_refs = manifest.get("data_evidence_refs") if isinstance(manifest.get("data_evidence_refs"), list) else []

        screen_count = int(manifest.get("screen_evidence_count") or 0)
        verified_screen_files: list[str] = []
        missing_screen_files: list[str] = []
        invalid_screen_files: list[str] = []
        unresolved_screen_refs: list[str] = []
        for ref in screen_refs:
            path, source = _windows_proof_resolved_ref_path(ref, artifact_records)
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
        if screen_count >= 3 and len(unique_screen_files) >= 3 and not missing_screen_files and not invalid_screen_files and not duplicate_screen_files:
            add_check("screen_evidence_files", "ok", f"verified_screen_files={len(unique_screen_files)}")
        else:
            detail = f"screen_evidence_count={screen_count}; verified_files={len(verified_screen_files)}; unique_files={len(unique_screen_files)}"
            if duplicate_screen_files:
                detail += "; duplicate screen files"
            if invalid_screen_files:
                detail += f"; invalid_image={', '.join(invalid_screen_files[:3])}"
            if missing_screen_files:
                detail += f"; missing={', '.join(missing_screen_files[:3])}"
            if unresolved_screen_refs:
                detail += f"; unresolved={', '.join(unresolved_screen_refs[:3])}"
            add_blocker("UTM_SCREEN_EVIDENCE_FILES_REQUIRED", "screen_evidence_files", detail)

        data_count = int(manifest.get("data_evidence_count") or 0)
        verified_data_files: list[str] = []
        missing_data_files: list[str] = []
        unresolved_data_refs: list[str] = []
        for ref in data_refs:
            path, source = _windows_proof_resolved_ref_path(ref, artifact_records)
            if path is None:
                unresolved_data_refs.append(str(ref))
                continue
            if path.exists() and path.is_file():
                verified_data_files.append(str(path))
            else:
                missing_data_files.append(f"{path} ({source})")
        unique_data_files = sorted(set(verified_data_files))
        if data_count >= 1 and unique_data_files and not missing_data_files:
            add_check("data_evidence_files", "ok", f"verified_data_files={len(unique_data_files)}")
        else:
            detail = f"data_evidence_count={data_count}; verified_files={len(verified_data_files)}; unique_files={len(unique_data_files)}"
            if missing_data_files:
                detail += f"; missing={', '.join(missing_data_files[:3])}"
            if unresolved_data_refs:
                detail += f"; unresolved={', '.join(unresolved_data_refs[:3])}"
            add_blocker("UTM_DATA_EVIDENCE_FILES_REQUIRED", "data_evidence_files", detail)

        csv_probe: dict[str, object] = {}
        linux_data_path = str(manifest.get("linux_data_path") or "").strip()
        local_csv_path = _windows_proof_checkable_path(linux_data_path)
        if local_csv_path:
            if local_csv_path.exists():
                csv_probe = _windows_proof_csv_probe(local_csv_path)
                if bool(csv_probe.get("ok")):
                    add_check("linux_csv_parse_probe", "ok", f"rows={csv_probe.get('row_count')} path={local_csv_path}")
                else:
                    failure_code = str(csv_probe.get("failure_code") or "UTM_CSV_PARSE_PROBE_FAILED")
                    add_blocker(failure_code, "linux_csv_parse_probe", str(csv_probe.get("message") or csv_probe))
            else:
                add_blocker("UTM_LINUX_CSV_FILE_MISSING", "linux_csv_parse_probe", str(local_csv_path))
        elif linux_data_path:
            add_warning("UTM_LINUX_DATA_PATH_NOT_LOCAL", "linux_csv_parse_probe", linux_data_path)
        else:
            add_blocker("UTM_LINUX_DATA_PATH_MISSING", "linux_csv_parse_probe", "manifest.linux_data_path is empty")

        vision_count = int(manifest.get("vision_frame_count") or 0)
        if vision_count >= 3:
            add_check("vision_frame_refs", "ok", f"vision_frame_count={vision_count}")
        else:
            add_blocker("VISION_FRAME_IDS_REQUIRED", "vision_frame_refs", f"vision_frame_count={vision_count}; expected fixture/motion/complete frames")

        checks_by_name = {str(item.get("name") or ""): item for item in checks if isinstance(item, dict)}
        checklist = package.get("proof_checklist") if isinstance(package.get("proof_checklist"), list) else []
        checklist_by_id = {str(item.get("id") or ""): item for item in checklist if isinstance(item, dict)}

        def check_ok(name: str) -> bool:
            item = checks_by_name.get(name)
            return bool(item and item.get("status") == "ok")

        def checklist_ok(item_id: str) -> bool:
            item = checklist_by_id.get(item_id)
            return bool(item and item.get("ok") is True)

        def gate_item(key: str, label: str, ok_value: bool, detail: str) -> dict[str, object]:
            return {"key": key, "label": label, "ok": bool(ok_value), "status": "ok" if ok_value else "blocked", "detail": detail}

        gate_summary = [
            gate_item(
                "windows_bridge",
                "Windows Bridge",
                check_ok("request_log_execute") and check_ok("request_log_execute_identity"),
                "requires live /execute request and matching run/specimen/program identity",
            ),
            gate_item(
                "utm_program",
                "UTM Program",
                check_ok("package_schema") and bool(str((package.get("evidence_audit") if isinstance(package.get("evidence_audit"), dict) else {}).get("program_id") or "").startswith("utm_")),
                "requires a UTM protocol evidence package rather than a demo macro",
            ),
            gate_item(
                "vision_preconditions",
                "Vision Preconditions",
                check_ok("vision_frame_refs"),
                "requires fixture/motion/complete Vision frame references",
            ),
            gate_item(
                "physical_execution",
                "Physical Execute",
                check_ok("physical_live_execute"),
                "requires guarded live physical validation dispatch, not preflight or simulator evidence",
            ),
            gate_item(
                "screen_state",
                "Screen State",
                check_ok("screen_evidence_files"),
                "requires before_start, after_start, and after_complete screen evidence files",
            ),
            gate_item(
                "physical_crosscheck",
                "Physical Cross-check",
                check_ok("vision_frame_refs") and checklist_ok("physical_motion"),
                "requires physical motion proof beyond a successful GUI click",
            ),
            gate_item(
                "data_artifact",
                "Data Artifact",
                check_ok("data_evidence_files") and check_ok("linux_csv_parse_probe") and check_ok("save_export_responsibility"),
                "requires Linux-local CSV, save/export responsibility, and parse probe",
            ),
        ]

        ok = not blockers
        gate_summary.append(
            gate_item(
                "analysis_handoff",
                "Analysis Handoff",
                ok and check_ok("ready_for_analysis_claim"),
                "allowed only after every required proof gate verifies",
            )
        )

        return {
            "ok": ok,
            "tool": "equipment.pyautogui.live_proof_package.verify",
            "status": "verified" if ok else "blocked",
            "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "run_id": str(package.get("run_id") or ""),
            "bridge": "windows_pyautogui",
            "load_info": load_info,
            "package_artifact": artifact,
            "ready_for_analysis_claimed": bool(package.get("ready_for_analysis")),
            "proof_ready_claimed": bool(package.get("proof_ready")),
            "checks": checks,
            "gate_summary": gate_summary,
            "csv_probe": csv_probe,
            "blockers": blockers,
            "warnings": warnings,
            "next_actions": ["Proceed to Analysis handoff only after this verification is status=verified."] if ok else ["Resolve blockers, rebuild the proof package, then run Verify Proof Package again."],
        }

    return (
        _windows_proof_resolved_ref_path,
        _latest_windows_utm_proof_package_path,
        _windows_utm_completion_audit,
        _load_windows_utm_proof_package_for_verify,
        _verify_windows_utm_proof_package,
    )
