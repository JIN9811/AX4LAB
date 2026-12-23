"""Persist Guardian snapshots, incidents and pending approvals."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from orchestrator.state import Stage
from utils.ids import make_event_id


class GateRecords:
    def _run_dir(self) -> Path:
        """Return the filesystem directory for the active run."""
        log_path = getattr(self._logger, "_jsonl_path", None)
        if log_path:
            return Path(log_path).expanduser().resolve().parent
        return (Path(__file__).resolve().parent.parent / "runs" / self._state.run_id).resolve()

    def _append_guardian_event(self, event: dict[str, Any]) -> None:
        """Persist Guardian-readable incident evidence for replay and report recovery."""
        try:
            path = self._run_dir() / "guardian_events.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=True, default=str) + "\n")
        except Exception:
            return

    def _record_incident_records(self, records: list[dict[str, Any]] | tuple[dict[str, Any], ...]) -> None:
        stored = self._state.run_metadata.setdefault("incident_records", [])
        if not isinstance(stored, list):
            stored = []
            self._state.run_metadata["incident_records"] = stored
        seen = {str(item.get("incident_id") or item.get("id") or "") for item in stored if isinstance(item, dict)}
        for record in records:
            if not isinstance(record, dict):
                continue
            copied = dict(record)
            incident_id = str(copied.get("incident_id") or copied.get("id") or "")
            if incident_id and incident_id in seen:
                continue
            stored.append(copied)
            if incident_id:
                seen.add(incident_id)
            self._append_guardian_event(copied)
        from policies.guardian_condition import open_incident, trim_recent
        trim_recent(stored, 100, open_incident)

    @staticmethod
    def _guardian_gate_event_level(gate: dict[str, Any]) -> str:
        decision = str(gate.get("decision") or "")
        if decision in {"block", "safe_stop"}:
            return "ERROR"
        if decision in {"allow_with_warning", "require_human_approval"}:
            return "WARNING"
        return "INFO"

    def _queue_guardian_approval(self, gate: dict[str, Any]) -> dict[str, Any] | None:
        """Persist an approval interrupt record for Guardian decisions needing an operator."""
        if str(gate.get("decision") or "") != "require_human_approval":
            return None
        self._state.is_paused = True
        approvals = self._state.run_metadata.setdefault("runtime_approvals", {})
        if not isinstance(approvals, dict):
            approvals = {}
            self._state.run_metadata["runtime_approvals"] = approvals
        gate_id = str(gate.get("gate_id") or make_event_id())
        from policies.guardian_condition import condition_id, evaluated_at, revision
        identity, evidence = condition_id(gate), revision(gate)
        stage = self._state.stage if gate.get("phase") == "pre_run" else Stage(gate.get("stage") or self._state.stage.value)
        binding = self.approval_binding(stage)
        gate_key = f"guardian:{identity}"
        existing = approvals.get(gate_key)
        if isinstance(existing, dict):
            old_time = evaluated_at(existing.get("guardian_gate") or {})
            new_time = evaluated_at(gate)
            if (old_time is not None and (new_time is None or new_time <= old_time)
                    or existing.get("status") == "pending" and existing.get("revision") == evidence
                    and existing.get("binding") == binding):
                return existing
        approval_id = gate_id.replace("guardian-gate-", "approval-", 1) if gate_id.startswith("guardian-gate-") else make_event_id().replace("evt-", "approval-", 1)
        record = {
            "approval_id": approval_id,
            "gate_key": gate_key,
            "source": "guardian_gate",
            "condition_id": identity, "revision": evidence, "binding": binding,
            "stage": stage.value,
            "phase": gate.get("phase", ""),
            "tool": gate.get("tool", ""),
            "agent": gate.get("agent", "guardian_agent"),
            "action": gate.get("action", ""),
            "status": "pending",
            "title": f"Guardian approval required: {gate.get('tool') or gate.get('stage')}",
            "reason": gate.get("reason_code", "HUMAN_APPROVAL_REQUIRED"),
            "risk_score": gate.get("risk_score", 0.0),
            "guardian_gate_id": gate_id,
            "guardian_gate": gate,
            "requested_at": datetime.now(timezone.utc).isoformat(),
        }
        approvals[gate_key] = record
        # Legacy dashboards consume this short projection. Runtime approvals own review state.
        self._state.run_metadata["guardian_approval_queue"] = [
            item for item in approvals.values() if isinstance(item, dict) and item.get("source") == "guardian_gate"
        ][-100:]
        return record

    def _record_tool_call_snapshot(self, record: dict[str, Any]) -> None:
        """Persist a Guardian-readable tool call request/result record."""
        if not isinstance(record, dict):
            return
        copied = dict(record)
        records = self._state.run_metadata.setdefault("tool_call_records", [])
        if not isinstance(records, list):
            records = []
            self._state.run_metadata["tool_call_records"] = records
        from policies.guardian_usage import remember_rollout
        remember_rollout(self._state, copied)
        records.append(copied)
        del records[:-200]
        self._append_guardian_event(copied)

    def _record_guardian_gate_snapshot(self, gate: dict[str, Any]) -> tuple[bool, dict | None]:
        """Persist a Guardian gate from synchronous tool-call sidecars."""
        gates = self._state.run_metadata.setdefault("guardian_gates", [])
        if not isinstance(gates, list):
            gates = []
            self._state.run_metadata["guardian_gates"] = gates
        from policies.guardian_condition import evaluated_at, open_blocker, revision, trim_recent
        gate_id = gate.get("gate_id")
        previous = next((row for row in reversed(gates) if isinstance(row, dict) and gate_id and row.get("gate_id") == gate_id), None)
        if previous is not None:
            if revision(previous) != revision(gate):
                self._state.safe_stop_requested = self._state.is_paused = True
                raise ValueError("Conflicting Guardian evidence for the same evaluation ID")
            return False, None
        input_revision = (gate.get("audit_log") or {}).get("input_revision")
        if open_blocker(gate) and input_revision:
            evidence = revision(gate)
            for prior in reversed(gates):
                if isinstance(prior, dict) and open_blocker(prior) and (prior.get("audit_log") or {}).get("input_revision") == input_revision and revision(prior) == evidence:
                    return False, None
        if gate.get("decision") == "allow":
            from policies.guardian_condition import condition_id
            reviews = self._state.run_metadata.get("runtime_approvals") or {}
            reviewed = reviews.get(f"guardian:{condition_id(gate)}")
            if isinstance(reviewed, dict):
                from orchestrator.approval_binding import fingerprint
                gate.setdefault("audit_log", {})["reviewed_route_digest"] = fingerprint(self.approval_binding(Stage(reviewed["stage"])))
        gates.append(gate)
        from policies.guardian_gate_lifecycle import resolve_image_rechecks
        resolve_image_rechecks(gates, self._state.run_metadata.get("incident_records", []))
        if (gate.get("audit_log") or {}).get("agent_completion"):
            from policies.guardian_gate_lifecycle import resolve_completed_retries
            resolve_completed_retries(gates, self._state.run_metadata.get("incident_records", []),
                                      self._state.run_metadata.get("corrective_actions", []))
        metadata = self._state.run_metadata
        reviews = metadata.get("error_reviews") or []
        if reviews and gate_id:
            resolved = {row["gate_id"] for row in gates if isinstance(row, dict) and row.get("gate_id")
                        and (row.get("audit_log") or {}).get("resolved_by") == gate_id}
            # The latest review can be a separate object after checkpoint restore.
            for review in [*reviews, metadata.get("latest_error_review")]:
                if (isinstance(review, dict) and (review.get("evidence") or {}).get("gate_id") in resolved
                        and review.get("status") in {"retrying", "unavailable", "reviewed"}):
                    review.update(status="resolved", resolved_by=gate_id, resolved_at=gate.get("created_at"))
        trim_recent(gates, 200, open_blocker)
        latest = self._state.run_metadata.get("latest_guardian_gate") or {}
        previous_time, current_time = evaluated_at(latest), evaluated_at(gate)
        if not latest or previous_time is None or (current_time is not None and current_time >= previous_time):
            self._state.run_metadata["latest_guardian_gate"] = gate
            self._state.run_metadata["latest_guardian_gate_decision"] = gate.get("guardian_decision") or {}
        contract = gate.get("guardian_contract")
        if isinstance(contract, dict):
            contracts = self._state.run_metadata.setdefault("guardian_contracts", [])
            if not isinstance(contracts, list):
                contracts = []
                self._state.run_metadata["guardian_contracts"] = contracts
            contracts.append(contract)
            del contracts[:-200]
        corrective_actions = gate.get("corrective_actions") if isinstance(gate.get("corrective_actions"), list) else []
        if corrective_actions:
            stored_actions = self._state.run_metadata.setdefault("corrective_actions", [])
            if not isinstance(stored_actions, list):
                stored_actions = []
                self._state.run_metadata["corrective_actions"] = stored_actions
            stored_actions.extend(item for item in corrective_actions if isinstance(item, dict))
            del stored_actions[:-200]
        incidents = gate.get("incident_records") if isinstance(gate.get("incident_records"), list) else []
        incident_records = [item for item in incidents if isinstance(item, dict)]
        if incident_records:
            self._record_incident_records(incident_records)
        return True, self._queue_guardian_approval(gate)

    async def _record_guardian_gate_result(self, gate: dict[str, Any]) -> None:
        """Persist and emit one Guardian graph-wide gate decision."""
        recorded, approval_record = self._record_guardian_gate_snapshot(gate)
        if not recorded:
            return
        decision = gate.get("guardian_decision")
        contract = gate.get("guardian_contract")
        incident_records = [item for item in gate.get("incident_records") or [] if isinstance(item, dict)]
        level = self._guardian_gate_event_level(gate)
        await self._emit(
            event_type="guardian.gate",
            message=f"Guardian {gate.get('phase', 'gate')} gate {gate.get('decision', 'allow')} for stage={gate.get('stage', '')}",
            payload={
                "agent": "guardian_agent",
                "node_id": str(gate.get("stage") or self._state.stage.value),
                "module_id": "guardian",
                "status": gate.get("status", ""),
                "guardian_gate": gate,
                "guardian_decision": decision if isinstance(decision, dict) else {},
                "guardian_contract": contract if isinstance(contract, dict) else {},
                "incident_count": len(incident_records),
                "approval_request": approval_record if isinstance(approval_record, dict) else {},
                "risk_score": gate.get("risk_score", 0.0),
                "reason_code": gate.get("reason_code", ""),
            },
            level=level,
        )
        for incident in incident_records:
            await self._emit(
                event_type="incident.recorded",
                message=f"Guardian incident recorded: {incident.get('summary') or incident.get('failure_code') or incident.get('incident_id')}",
                payload={
                    "agent": "guardian_agent",
                    "node_id": str(incident.get("stage") or gate.get("stage") or self._state.stage.value),
                    "module_id": "guardian",
                    "status": incident.get("status", "open"),
                    "incident_record": incident,
                    "guardian_gate_id": gate.get("gate_id", ""),
                },
                level=level,
            )
