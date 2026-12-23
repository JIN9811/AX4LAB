"""Utm vision: AX4LAB web interface."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from urllib.parse import urlencode
from utils.equipment_profiles import (
    DEFAULT_UTM_PROFILE_ID,
    EquipmentProfileStore,
    scoped_equipment_profile_id,
)


_WINDOWS_UTM_VISION_REQUIRED_CHECKS = ("utm_pre_start", "utm_motion_confirm", "utm_test_complete")


_WINDOWS_UTM_VISION_SIGNAL_TO_CHECK = {
    "specimen_on_utm_platen": "utm_pre_start",
    "fixture_alignment_ok": "utm_pre_start",
    "utm_motion_observed": "utm_motion_confirm",
    "utm_home_restored": "utm_test_complete",
}


def _windows_utm_vision_frame_ids(value: object) -> list[str]:
    """Collect frame-like evidence ids from a Vision payload without validating the files."""
    frames: list[str] = []

    def collect(item: object, depth: int = 0) -> None:
        if depth > 10:
            return
        if isinstance(item, dict):
            for key in ("frame_ids", "evidence_frame_ids", "frames"):
                values = item.get(key)
                if isinstance(values, list):
                    frames.extend(str(value) for value in values if str(value or "").strip())
                elif isinstance(values, str) and values.strip():
                    frames.append(values.strip())
            for key in ("frame_id", "observation_id", "image_id", "artifact_id"):
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    frames.append(value.strip())
            for value in item.values():
                collect(value, depth + 1)
        elif isinstance(item, list):
            for value in item:
                collect(value, depth + 1)

    collect(value)
    return list(dict.fromkeys(frames))


def _windows_utm_vision_truthy(value: object) -> bool:
    if value is True:
        return True
    if not isinstance(value, dict):
        return False
    if "ok" in value:
        return value.get("ok") is True
    if "ready" in value:
        return value.get("ready") is True
    status = str(value.get("status") or value.get("state") or "").strip().lower()
    return status in {"ok", "ready", "verified", "complete", "completed", "observed", "passed"}


def _windows_utm_vision_identity(value: object, *, run_id: str, specimen_id: str) -> dict[str, object]:
    payload = value if isinstance(value, dict) else {}
    nested = payload.get("identity") if isinstance(payload.get("identity"), dict) else {}
    observed = {
        "run_id": str(payload.get("run_id") or nested.get("run_id") or "").strip(),
        "specimen_id": str(payload.get("specimen_id") or nested.get("specimen_id") or "").strip(),
    }
    expected = {"run_id": str(run_id or "").strip(), "specimen_id": str(specimen_id or "").strip()}
    mismatched = [key for key, expected_value in expected.items() if expected_value and observed.get(key) and observed[key] != expected_value]
    missing = [key for key, expected_value in expected.items() if expected_value and not observed.get(key)]
    return {
        "expected": expected,
        "observed": observed,
        "match": not mismatched,
        "missing_fields": missing,
        "mismatched_fields": mismatched,
    }


def _windows_utm_normalize_vision_candidate(check_id: str, value: object, *, source: str, run_id: str, specimen_id: str) -> dict[str, object]:
    payload = value if isinstance(value, dict) else {"ok": value}
    confidence_value = payload.get("confidence") if isinstance(payload, dict) else None
    confidence: float | None = None
    if confidence_value not in (None, ""):
        try:
            confidence = float(confidence_value)
        except Exception:
            confidence = None
    identity = _windows_utm_vision_identity(payload, run_id=run_id, specimen_id=specimen_id)
    ok = _windows_utm_vision_truthy(payload)
    if confidence is not None and confidence < 0.6:
        ok = False
    if identity.get("missing_fields") or identity.get("mismatched_fields"):
        ok = False
    evidence = payload.get("evidence") if isinstance(payload.get("evidence"), dict) else {}
    frame_ids = _windows_utm_vision_frame_ids(payload)
    normalized: dict[str, object] = {
        "ok": bool(ok),
        "source": source,
        "confidence": confidence if confidence is not None else payload.get("confidence", ""),
        "identity": identity,
        "evidence": evidence,
        "frame_ids": frame_ids,
    }
    for key in ("timestamp", "expires_at", "freshness_ttl_ms", "signals", "status", "state", "message"):
        if isinstance(payload, dict) and key in payload:
            normalized[key] = payload[key]
    return normalized


def validation_report_path(root, profile_id, validation_id):
    """Each validation owns one report, independent of worker retries and experiment IDs."""
    if not re.fullmatch(r"utm-validation-[0-9a-f]{32}", validation_id) or not re.fullmatch(r"[a-zA-Z0-9_-]+", profile_id):
        raise ValueError("Unknown validation ID")
    return root.resolve() / "equipment" / "live_validation" / profile_id / validation_id / "lab_equipment_utm_live_validation.json"


def bind_utm_vision(services):
    def _windows_utm_vision_proof_draft(
        metadata: dict[str, object],
        *,
        observations: dict[str, object] | None = None,
        run_id: str = "",
        specimen_id: str = "",
    ) -> dict[str, object]:
        """Build a non-actuating Vision proof JSON draft from current runtime evidence."""
        observations = observations if isinstance(observations, dict) else {}

        def nested_value(payload: object, *keys: str) -> str:
            current = payload
            for key in keys:
                if not isinstance(current, dict):
                    return ""
                current = current.get(key)
            return str(current or "").strip()

        resolved_run_id = str(run_id or services.controller._state.run_id or nested_value(metadata.get("equipment_report"), "run_id") or "utm-live-validation").strip() or "utm-live-validation"
        resolved_specimen_id = str(
            specimen_id
            or nested_value(metadata.get("equipment_report"), "specimen_id")
            or nested_value(metadata.get("equipment_handoff"), "specimen_id")
            or nested_value(metadata.get("utm_data_ready"), "specimen_id")
            or nested_value(metadata.get("last_windows_utm_physical_validation"), "specimen_id")
            or "specimen-live-validation"
        ).strip() or "specimen-live-validation"

        candidates: dict[str, list[dict[str, object]]] = {check_id: [] for check_id in _WINDOWS_UTM_VISION_REQUIRED_CHECKS}

        def add_candidate(check_id: str, value: object, source: str) -> None:
            if check_id not in candidates:
                return
            candidates[check_id].append(
                _windows_utm_normalize_vision_candidate(
                    check_id,
                    value,
                    source=source,
                    run_id=resolved_run_id,
                    specimen_id=resolved_specimen_id,
                )
            )

        def scan(value: object, source: str, depth: int = 0) -> None:
            if depth > 10:
                return
            if isinstance(value, dict):
                checks = value.get("checks")
                if isinstance(checks, dict):
                    for check_id in _WINDOWS_UTM_VISION_REQUIRED_CHECKS:
                        if check_id in checks:
                            add_candidate(check_id, checks[check_id], f"{source}.checks.{check_id}")
                check_id = str(value.get("check_id") or "").strip()
                if check_id in candidates:
                    add_candidate(check_id, value, f"{source}.check_id")
                signal = str(value.get("signal") or value.get("signal_id") or "").strip()
                mapped = _WINDOWS_UTM_VISION_SIGNAL_TO_CHECK.get(signal)
                if mapped:
                    add_candidate(mapped, value, f"{source}.signal.{signal}")
                for check_id in _WINDOWS_UTM_VISION_REQUIRED_CHECKS:
                    if check_id in value:
                        add_candidate(check_id, value[check_id], f"{source}.{check_id}")
                for key, child in value.items():
                    scan(child, f"{source}.{key}", depth + 1)
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    scan(child, f"{source}[{index}]", depth + 1)

        scan(metadata, "run_metadata")
        scan(observations, "latest_observations")

        selected_checks: dict[str, dict[str, object]] = {}
        blockers: list[str] = []
        warnings: list[str] = []
        all_frame_ids: list[str] = []
        candidate_counts: dict[str, int] = {}
        for check_id in _WINDOWS_UTM_VISION_REQUIRED_CHECKS:
            values = candidates.get(check_id, [])
            candidate_counts[check_id] = len(values)
            values.sort(
                key=lambda item: (
                    item.get("ok") is True,
                    len(item.get("frame_ids", [])) if isinstance(item.get("frame_ids"), list) else 0,
                    float(item.get("confidence") or 0.0) if str(item.get("confidence") or "").replace(".", "", 1).isdigit() else 0.0,
                ),
                reverse=True,
            )
            selected = dict(values[0]) if values else {"ok": False, "source": "missing", "confidence": "", "identity": {}, "evidence": {}, "frame_ids": []}
            selected_checks[check_id] = selected
            frame_ids = selected.get("frame_ids") if isinstance(selected.get("frame_ids"), list) else []
            all_frame_ids.extend(str(frame_id) for frame_id in frame_ids if str(frame_id or "").strip())
            if selected.get("ok") is not True:
                blockers.append(f"VISION_{check_id.upper()}_REQUIRED")
            identity = selected.get("identity") if isinstance(selected.get("identity"), dict) else {}
            missing_identity = identity.get("missing_fields") if isinstance(identity.get("missing_fields"), list) else []
            if missing_identity and selected.get("source") != "missing":
                warnings.append(f"VISION_{check_id.upper()}_IDENTITY_FIELDS_NOT_PRESENT: {', '.join(str(item) for item in missing_identity)}")

        all_frame_ids = list(dict.fromkeys(all_frame_ids or _windows_utm_vision_frame_ids({"metadata": metadata, "observations": observations})))
        if len(all_frame_ids) < len(_WINDOWS_UTM_VISION_REQUIRED_CHECKS):
            blockers.append("VISION_FRAME_IDS_REQUIRED")

        blockers = list(dict.fromkeys(blockers))
        warnings = list(dict.fromkeys(warnings))
        ready = not blockers
        vision_proof = {
            "ok": ready,
            "run_id": resolved_run_id,
            "specimen_id": resolved_specimen_id,
            "checks": selected_checks,
            "evidence": {"frame_ids": all_frame_ids},
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source": "runtime_vision_proof_draft",
        }
        return {
            "ok": ready,
            "tool": "equipment.pyautogui.vision_proof_draft",
            "status": "ready" if ready else "incomplete",
            "non_actuating": True,
            "run_id": resolved_run_id,
            "specimen_id": resolved_specimen_id,
            "required_checks": list(_WINDOWS_UTM_VISION_REQUIRED_CHECKS),
            "candidate_counts": candidate_counts,
            "vision_proof": vision_proof,
            "blockers": blockers,
            "warnings": warnings,
            "next_actions": ["Paste the generated vision_proof into physical live validation."] if ready else ["Attach real Vision Agent evidence for every required UTM check before physical validation."],
        }

    def _persist_windows_utm_completion_audit(result: dict[str, object]) -> dict[str, object]:
        """Persist the Improvement 05 completion audit as a run-local JSON artifact."""
        verification = result.get("verification") if isinstance(result.get("verification"), dict) else {}
        run_id = str(verification.get("run_id") or services.controller._state.run_id or result.get("run_id") or "run").strip() or "run"
        safe_run_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", run_id).strip("._-")[:96] or "run"
        artifact_dir = (services.RUNTIME_PATHS.artifact_root / "equipment") / safe_run_id / "utm"
        profile_id = scoped_equipment_profile_id() or EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).selected_id()
        if profile_id != DEFAULT_UTM_PROFILE_ID:
            artifact_dir = artifact_dir / profile_id
        artifact_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = artifact_dir / f"windows_utm_completion_audit_{stamp}.json"
        artifact = {
            "kind": "windows_utm_completion_audit",
            "content_type": "application/json",
            "filename": path.name,
            "path": str(path),
            "local_path": str(path),
            "run_id": run_id,
            "status": str(result.get("status") or ""),
            "ok": bool(result.get("ok")),
            "blocker_count": len(result.get("blockers", [])) if isinstance(result.get("blockers"), list) else 0,
        }
        persisted = dict(result)
        persisted["audit_artifact"] = artifact
        persisted["artifact"] = artifact
        path.write_text(json.dumps(persisted, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        try:
            artifact["size_bytes"] = path.stat().st_size
        except OSError:
            artifact["size_bytes"] = 0
        persisted["audit_artifact"] = artifact
        persisted["artifact"] = artifact
        path.write_text(json.dumps(persisted, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        return persisted

    def _persist_windows_utm_live_validation(report: dict[str, object]) -> dict[str, object]:
        """Persist a validation without replacing a previous specimen's report."""
        run_id = report["run_id"]
        profile_id = report["equipment_profile_id"]
        validation_id = report["validation_id"]
        path = validation_report_path(services.RUNTIME_PATHS.artifact_root, profile_id, validation_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        artifact = {
            "kind": "lab_equipment_utm_live_validation",
            "url": f"/api/equipment/windows/live-validation/{validation_id}?" + urlencode({"profile_id": profile_id}),
            "content_type": "application/json",
            "filename": path.name,
            "path": str(path),
            "local_path": str(path),
            "run_id": run_id,
            "status": str(report.get("status") or ""),
            "non_actuating": bool(report.get("non_actuating", True)),
        }
        persisted = dict(report)
        persisted["report_artifact"] = artifact
        persisted["artifact"] = artifact
        path.write_text(json.dumps(persisted, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        try:
            artifact["size_bytes"] = path.stat().st_size
        except OSError:
            artifact["size_bytes"] = 0
        persisted["report_artifact"] = artifact
        persisted["artifact"] = artifact
        path.write_text(json.dumps(persisted, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        return persisted

    return (
        _windows_utm_vision_proof_draft,
        _persist_windows_utm_completion_audit,
        _persist_windows_utm_live_validation,
    )
