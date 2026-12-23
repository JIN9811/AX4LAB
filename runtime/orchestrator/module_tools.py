"""Stage tool scope, Guardian checks and tool receipts for graph execution."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Callable

from orchestrator.state import OrchestratorState, Stage
from policies.guardian_condition import guardian_review_hold
from policies.guardian_gate import guardian_gate, tool_requires_action_shield
from utils.ids import make_event_id


def _stop_requested(state: OrchestratorState | None) -> bool:
    return bool(state and (state.emergency_stop_requested or state.safe_stop_requested or state.stop_requested))


class ModuleToolRegistryProxy:
    """Stage-scoped tool allowlist view over the shared ToolRegistry."""

    def __init__(
        self,
        base_tools: Any,
        allowed_tools: list[str] | None,
        stage: Stage,
        *,
        module_id: str | None = None,
        is_current: Callable[[], bool] | None = None,
        state: OrchestratorState | None = None,
        gate_recorder: Callable[[dict[str, Any]], None] | None = None,
        tool_event_emitter: Callable[[dict[str, Any]], None] | None = None,
        tool_call_recorder: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._base = base_tools
        self._stage = stage
        self._module_id = module_id
        self._is_current = is_current
        self._ticket = None
        self._state = state
        self._gate_recorder = gate_recorder
        self._tool_event_emitter = tool_event_emitter
        self._tool_call_recorder = tool_call_recorder
        # Only an omitted legacy declaration inherits the registry's names.
        self._allowed = None if allowed_tools is None else {
            tool.strip() for tool in allowed_tools if isinstance(tool, str) and tool.strip()
        }

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)

    def bind_running_step(self, ticket):
        from copy import deepcopy
        self._ticket = deepcopy(ticket)

    def _ensure_allowed(self, name: str) -> None:
        if self._allowed is not None and name not in self._allowed:
            allowed = ", ".join(sorted(self._allowed))
            raise PermissionError(f"Tool not allowed for stage={self._stage.value}: {name}. allowed={allowed}")

    def _record_gate(self, gate: dict[str, Any]) -> None:
        if not callable(self._gate_recorder):
            return
        try:
            self._gate_recorder(gate)
        except Exception:
            return

    @staticmethod
    def _tool_payload_digest(payload: dict[str, Any]) -> str:
        try:
            raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, default=str).encode("utf-8")
        except Exception:
            raw = str(payload).encode("utf-8", errors="replace")
        return hashlib.sha256(raw).hexdigest()

    def _record_tool_call(
        self,
        *,
        call_id: str,
        tool: str,
        status: str,
        payload: dict[str, Any] | None = None,
        result: dict[str, Any] | None = None,
        gate: dict[str, Any] | None = None,
    ) -> None:
        payload = dict(payload or {})
        result = dict(result or {})
        gate = dict(gate or {})
        state = self._state
        record = {
            "schema": "tool_call_record.v1",
            "record_id": make_event_id(),
            "call_id": call_id,
            "run_id": str(getattr(state, "run_id", "")) if state is not None else "",
            "experiment_id": str(getattr(state, "experiment_id", "")) if state is not None else "",
            "loop_id": int(getattr(state, "loop_count", 0) or 0) if state is not None else 0,
            "stage": self._stage.value,
            "tool": tool,
            "status": status,
            "payload_sha256": self._tool_payload_digest(payload) if payload else "",
            "payload_keys": sorted(str(key) for key in payload.keys())[:64],
            "result_ok": result.get("ok") if result else None,
            "result_status": str(result.get("status") or "") if result else "",
            "failure_code": str(result.get("failure_code") or result.get("error_code") or "") if result else "",
            "guardian_gate_id": str(gate.get("gate_id") or ""),
            "guardian_decision": str(gate.get("decision") or ""),
            "guardian_reason_code": str(gate.get("reason_code") or ""),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        if callable(self._tool_call_recorder):
            try:
                self._tool_call_recorder(record)
                return
            except Exception:
                pass
        if state is None:
            return
        metadata = getattr(state, "run_metadata", None)
        if not isinstance(metadata, dict):
            return
        records = metadata.setdefault("tool_call_records", [])
        if not isinstance(records, list):
            records = []
            metadata["tool_call_records"] = records
        from policies.guardian_usage import remember_rollout
        remember_rollout(state, record)
        records.append(record)
        del records[:-200]

    def _emit_tool_shield_event(self, *, tool: str, gate: dict[str, Any], status: str, detail: str = "") -> None:
        if not callable(self._tool_event_emitter):
            return
        try:
            self._tool_event_emitter(
                {
                    "tool": "guardian.tool_shield",
                    "shielded_tool": tool,
                    "step": str(gate.get("action") or "GUARDIAN_TOOL_SHIELD"),
                    "status": status,
                    "detail": detail or gate.get("reason_code", ""),
                    "stage": self._stage.value,
                    "decision": gate.get("decision", ""),
                    "reason_code": gate.get("reason_code", ""),
                    "risk_score": gate.get("risk_score", 0.0),
                    "guardian_gate": gate,
                    "guardian_decision": gate.get("guardian_decision", {}),
                    "guardian_contract": gate.get("guardian_contract", {}),
                    "requires_human_approval": str(gate.get("decision") or "") == "require_human_approval",
                    "blocks_workflow": str(gate.get("decision") or "") in {"block", "safe_stop", "require_human_approval"},
                }
            )
        except Exception:
            return

    @staticmethod
    def _blocked_tool_result(name: str, gate: dict[str, Any]) -> dict[str, Any]:
        decision = str(gate.get("decision") or "block")
        approval_required = decision == "require_human_approval"
        failure_code = "GUARDIAN_TOOL_APPROVAL_REQUIRED" if approval_required else "GUARDIAN_TOOL_SHIELD_BLOCKED"
        return {
            "ok": False,
            "tool": name,
            "status": "approval_required" if approval_required else "blocked",
            "failure_code": failure_code,
            "message": f"Guardian action shield blocked {name}: {gate.get('reason_code') or decision}",
            "requires_human_approval": approval_required,
            "blocks_workflow": True,
            "guardian_gate": gate,
            "guardian_contract": gate.get("guardian_contract", {}),
            "guardian_decision": gate.get("guardian_decision", {}),
            "incident_records": gate.get("incident_records", []),
            "corrective_actions": gate.get("corrective_actions", []),
            "step_trace": [
                {
                    "step": "GUARDIAN_PRE_TOOL_SHIELD",
                    "status": "approval_required" if approval_required else "blocked",
                    "detail": gate.get("reason_code") or decision,
                }
            ],
        }

    def call(self, name: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call only tools declared by the active module config, after Guardian sidecar checks."""
        normalized = dict(payload or {})
        call_id = make_event_id().replace("evt-", "tool-call-", 1)
        self._record_tool_call(call_id=call_id, tool=name, status="requested", payload=normalized)
        try:
            self._ensure_allowed(name)
        except PermissionError:
            self._record_tool_call(call_id=call_id, tool=name, status="blocked", payload=normalized,
                result={"ok": False, "status": "blocked", "failure_code": "MODULE_TOOL_NOT_ALLOWED"})
            raise
        lookup = getattr(self._base, "installed_tool", None)
        extension = lookup(name) if callable(lookup) else None
        if extension and (self._allowed is None or extension.owner != self._module_id):
            raise PermissionError("Installed tool requires explicit owner and scope")

        def verify_post(payload):
            gate = guardian_gate(state=self._state, stage=self._stage.value, phase="action",
                                 payload=payload, tool=name, action="post_tool_call")
            self._record_gate(gate)
            return gate

        post_gate = None

        def accepted(payload):
            nonlocal post_gate
            post_gate = verify_post(payload)
            return post_gate.get("decision") in {"allow", "allow_with_warning"}

        def dispatch():
            if extension is None:
                return self._base.call(name, normalized)
            from device_bridges.dispatch import invoke_installed
            return invoke_installed(extension, self._state, self._stage, normalized, self._base._claim_root,
                                    current=self._is_current, ticket=self._ticket, accepted=accepted)

        if not (tool_requires_action_shield(name) or extension and extension.effect == "device"):
            try:
                result = dispatch()
            except Exception as exc:
                self._record_tool_call(
                    call_id=call_id,
                    tool=name,
                    status="failed",
                    payload=normalized,
                    result={"ok": False, "status": "failed", "failure_code": exc.__class__.__name__},
                )
                raise
            result_payload = result if isinstance(result, dict) else {"ok": False, "status": "failed", "failure_code": "TOOL_RESULT_NON_DICT"}
            result_status = "completed" if result_payload.get("ok", True) is not False and str(result_payload.get("status") or "").lower() not in {"blocked", "failed", "error"} else "failed"
            self._record_tool_call(call_id=call_id, tool=name, status=result_status, payload=normalized, result=result_payload)
            return result

        pre_gate = guardian_gate(
            state=self._state,
            stage=self._stage.value,
            phase="action",
            payload=normalized,
            tool=name,
            action="pre_tool_call",
        )
        # A new policy pass is evidence for Resume, not permission to act
        # inside the interrupted call. Capture the hold before recording it.
        review = guardian_review_hold(self._state)
        self._record_gate(pre_gate)
        if _stop_requested(self._state) and pre_gate["decision"] != "safe_stop":
            # Recording can yield to the controller on a worker thread.
            pre_gate = guardian_gate(state=self._state, stage=self._stage.value, phase="action",
                                     payload=normalized, tool=name, action="pre_tool_call")
            self._record_gate(pre_gate)
        elif review and pre_gate["decision"] in {"allow", "allow_with_warning", "modify"}:
            pre_gate = review["guardian_gate"]
        decision = str(pre_gate.get("decision") or "allow")
        if decision in {"block", "safe_stop", "require_human_approval"}:
            status = "approval_required" if decision == "require_human_approval" else "blocked"
            self._emit_tool_shield_event(tool=name, gate=pre_gate, status=status)
            blocked = self._blocked_tool_result(name, pre_gate)
            self._record_tool_call(call_id=call_id, tool=name, status=status, payload=normalized, result=blocked, gate=pre_gate)
            return blocked
        if decision == "modify":
            patch = pre_gate.get("modified_payload_patch") if isinstance(pre_gate.get("modified_payload_patch"), dict) else {}
            if patch:
                normalized.update(patch)
            self._emit_tool_shield_event(tool=name, gate=pre_gate, status="modified", detail="guardian_payload_patch")
            self._record_tool_call(
                call_id=call_id,
                tool=name,
                status="modified",
                payload=normalized,
                result={"ok": True, "status": "modified", "guardian_payload_patch": patch},
                gate=pre_gate,
            )
        elif decision == "allow_with_warning":
            self._emit_tool_shield_event(tool=name, gate=pre_gate, status="warning")

        if self._state is not None and self._state.is_paused:
            # A passing policy recheck can release an approval hold only via
            # Resume. Stop/status controls are outside the action shield.
            blocked = {"ok": False, "status": "blocked", "tool": name, "failure_code": "RUNTIME_PAUSED"}
            self._record_tool_call(call_id=call_id, tool=name, status="blocked", payload=normalized,
                                   result=blocked, gate=pre_gate)
            return blocked
        try:
            result = dispatch()
        except Exception as exc:
            failed = {"ok": False, "status": "failed", "failure_code": exc.__class__.__name__}
            self._record_tool_call(call_id=call_id, tool=name, status="failed", payload=normalized, result=failed, gate=pre_gate)
            raise
        post_payload = result if isinstance(result, dict) else {"ok": False, "status": "failed", "failure_code": "TOOL_RESULT_NON_DICT"}
        if post_gate is None:
            post_gate = verify_post(post_payload)
        result_status = "completed" if post_payload.get("ok", True) is not False and str(post_payload.get("status") or "").lower() not in {"blocked", "failed", "error"} else "failed"
        self._record_tool_call(call_id=call_id, tool=name, status=result_status, payload=normalized, result=post_payload, gate=post_gate)
        if str(post_gate.get("decision") or "allow") != "allow":
            self._emit_tool_shield_event(tool=name, gate=post_gate, status=str(post_gate.get("status") or "warning"), detail="post_tool_result")
        return result

    def has_saved_transfer(self) -> bool:
        """Vision may check for MAN's registered executor without receiving call permission."""
        name = "lerobot.manipulation.start"
        if self._stage != Stage.VISION or name not in self._base.list_tools():
            return False
        lookup = getattr(self._base, "installed_tool", None)
        extension = lookup(name) if callable(lookup) else None
        return extension is None or extension.owner == "manipulation"

    def list_tools(self) -> list[str]:
        """Expose only declared tools that are available in the shared registry."""
        tools = list(self._base.list_tools())
        lookup = getattr(self._base, "installed_tool", None)
        if callable(lookup):
            tools = [name for name in tools if not (extension := lookup(name))
                     or self._allowed is not None and extension.owner == self._module_id]
        if self._allowed is None:
            return sorted(tools)
        return sorted(tool for tool in tools if tool in self._allowed)

    def queue_status(self) -> dict[str, Any]:
        """Queue status remains visible for dashboard/debugging."""
        return self._base.queue_status()
