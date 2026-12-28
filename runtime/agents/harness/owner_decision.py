"""Transport a bounded owner proposal. This layer never executes a proposed tool."""
from __future__ import annotations

import json
from copy import deepcopy
from contextlib import nullcontext
from dataclasses import replace

from agents.execution_graph import current_execution_identity
from agents.harness.integration import OwnerEndpointPin, before_harness_send
from agents.harness.tasks import task_metrics
from backends.tool_calling import NativeToolRequest
from mcp_tools.operation_checkpoint import Checkpoint

NATIVE_INSTRUCTION = ("Call exactly one offered native function. Use its declared parameters directly. "
                      "Do not return a text JSON object or Markdown. "
                      "Keep routine reasons to one short, specific clause. Preserve issues and citations. ")
_ALIASES = {
    "lerobot.rollout.start": "propose_configured_rollout",
    "lerobot.replay.start": "propose_configured_replay",
    "robot.pick_place": "propose_configured_pick_place",
    "lerobot.manipulation.start": "propose_saved_task",
}
# Typed fields for non-frozen tools. Operational proposals instead supply exact
# immutable values (including their JSON types) through their owner checkpoints.
_STRINGS = set("evidence_ref specimen_id owner capability block_id candidate condition record_id "
               "query corpus title body ontology_type evidence_kind summary no_knowledge_reason "
               "acquisition candidate_id".split())
_ARRAYS = set("evidence_ids issues source_ids tags input_stage_ids staged_note_ids".split())
_OPTIONAL = {
    "search_knowledge": {"scope", "top_k", "corpus"}, "search_existing": {"scope", "top_k"},
    "write_knowledge_note": {"tags", "evidence_kind"}, "publish_context": {"source_ids"},
    "run_optimizer": {"acquisition", "kappa", "xi", "exploration_weight", "exploitation_weight"},
}


def _field(tool, key, hint):
    if tool == "propose_workcell_schedule" and key in {"parallel_printers", "first_station"}:
        kind = int if key == "parallel_printers" else str
        if not isinstance(hint, list) or not hint or any(type(item) is not kind for item in hint):
            raise ValueError("Invalid reviewed workcell choices")
        schema = {"type": "integer" if kind is int else "string", "enum": list(hint)}
    elif key in _STRINGS:
        schema = {"type": "string"}
        if isinstance(hint, list):
            schema["enum"] = list(hint)
        elif key == "no_knowledge_reason" and isinstance(hint, dict):
            schema.update(minLength=hint["minLength"], description=hint["description"])
    elif key in _ARRAYS:
        schema = {"type": "array", "items": {"type": "string"}}
        if isinstance(hint, dict) and "exact_value" in hint:
            schema["enum"] = [hint["exact_value"]]
    elif key in {"top_k", "offset", "limit", "revision"}:
        schema = {"type": "integer"}
    elif key in {"scope", "changes"}:
        schema = {"type": "object"}
    elif key in {"kappa", "xi", "exploration_weight", "exploitation_weight"}:
        schema = {"type": "number"}
    elif key == "notes":
        strings = {"type": "array", "items": {"type": "string"}}
        note = {k: {"type": "string"} for k in ("title", "body", "category", "ontology_type")}
        note.update(tags=strings, applicability={"type": "object"})
        if tool != "consolidate_notes":
            note["source_block_ids"] = strings
        schema = {"type": "array", "minItems": 1, "maxItems": 1, "items": {
            "type": "object", "properties": note, "required": sorted(note), "additionalProperties": False}}
    else:
        raise ValueError(f"No native schema for owner field {key}")
    if isinstance(hint, str):
        schema["description"] = hint
    return schema


def _state_identity(state):
    return tuple(getattr(state, key, None) for key in
                 ("run_id", "loop_count", "experiment_id", "stage", "mode"))


class OwnerInputsChanged(ValueError):
    """Do not publish or act on this superseded invocation."""


class OwnerDecision:
    """One original owner invocation, using its existing lease only during inference.

    Under native mode every request is pinned before and after HTTP. Owner
    validation and any resulting effects occur outside this inference boundary.
    """
    def __init__(self, ctx, owner, task_type, *, state=None, valid=None, inputs=None, active=True):
        self.ctx, self.task_type, self.owner = ctx, task_type, owner
        settings = getattr(ctx, "owner_decision_settings", None)
        self.settings = settings(owner) if active and callable(settings) else None
        self.native = bool(self.settings and self.settings.enabled and self.settings.tool_protocol == "native")
        self.contract = None
        if self.native:
            from agents.module_discovery import installed_contracts
            self.contract = installed_contracts().get(owner)
            if self.contract is None:
                raise ValueError("Unknown native decision owner")
        if state is None and self.native and callable(getattr(ctx, "owner_decision_state", None)):
            state = ctx.owner_decision_state()
        self.state, self.identity, self.valid = state, _state_identity(state), valid
        self.node = current_execution_identity() if self.native else None
        self.inputs = inputs
        self.frozen = deepcopy(inputs()) if self.native and inputs else None
        self.pin = None
        self.used_ids = set()
        self.history = []
        self.last_call = None

    def verify(self):
        if not self.native:
            return
        if self.state is not None and (_state_identity(self.state) != self.identity or any(
                getattr(self.state, key, False) for key in ("stop_requested", "safe_stop_requested", "emergency_stop_requested"))):
            raise OwnerInputsChanged("Decision cycle changed or stopped")
        if current_execution_identity() != self.node:
            raise OwnerInputsChanged("Owner decision execution node changed")
        try:
            current = (self.valid is None or self.valid()) and (self.inputs is None or self.inputs() == self.frozen)
        except (ValueError, TypeError, KeyError) as exc:
            raise OwnerInputsChanged("Owner decision inputs are no longer valid") from exc
        if not current:
            raise OwnerInputsChanged("Owner decision inputs changed")

    def observe(self, result):
        """Append a paired read result (only where catalogs and initial prompt stay fixed)."""
        if self.native:
            call = self.last_call
            self.history.extend([{"role": "assistant", "content": None, "tool_calls": [call.wire()]},
                                 {"role": "tool", "tool_call_id": call.id, "content": json.dumps(
                                     result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))}])

    def _bindings(self, offered):
        allowed = offered.keys() & set(self.settings.allowed_tools)
        bindings = {_ALIASES.get(tool, tool): tool for tool in sorted(allowed)}
        if len(bindings) != len(allowed):
            raise ValueError("Conflicting native tool alias")
        return bindings

    def prompt_tools(self, offered):
        """Present only callable names. Keep internal executor IDs in the owner contract."""
        if not self.native:
            return offered
        return {name: offered[tool] for name, tool in self._bindings(offered).items()}

    def _native_request(self, offered, refs, exact, options):
        defs, logical = [], self._bindings(offered)
        for name, tool in logical.items():
            types = {str: "string", int: "integer", float: "number", bool: "boolean",
                     dict: "object", list: "array", type(None): "null"}
            model = dict(self.contract.native_inputs).get(tool)
            if model and not exact:
                schema = model.model_json_schema()
                fields = schema["properties"]
                if fields.keys() != offered[tool].keys() or "$defs" in schema:
                    raise ValueError("Offered arguments differ from installed flat schema")
                required = set(schema.get("required", ()))
            else:
                fields = {k: ({"type": types[type(v)], "enum": [v]} if exact else _field(tool, k, v))
                          for k, v in offered[tool].items()}
                required = set(fields) - _OPTIONAL.get(tool, set())
            if tool == "search_knowledge" and "markdown" not in fields.get("corpus", {}).get("enum", ("markdown",)):
                # Omitting the corpus implies markdown, which is not always in scope.
                required.add("corpus")
            if refs is not None or options:
                fields["reason"] = {"type": "string", "minLength": 1, "maxLength": 2000}
                required.add("reason")
            if refs is not None:
                fields["evidence_refs"] = {"type": "array", "minItems": 1, "items": {"type": "string", "enum": sorted(refs)}}
                if self.owner == "equipment" and exact and tool != "request_operator":
                    # Equipment's validator requires every offered reference once.
                    # Present the complete array on the wire, not an arbitrary subset.
                    fields["evidence_refs"].update(
                        enum=[list(refs)], minItems=len(refs), maxItems=len(refs),
                    )
                required.add("evidence_refs")
            defs.append({"type": "function", "function": {"name": name,
                "description": f"Propose the current {self.owner} owner action: {tool}.",
                "parameters": {"type": "object", "properties": fields, "required": sorted(required),
                               "additionalProperties": False}}})
        if not defs:
            raise ValueError("No configured native tool is available for this owner checkpoint")
        return NativeToolRequest(defs, self.history, parallel_tool_calls=False), logical

    def user_prompt_budget(self, offered, *, refs, exact=False, options=False, images=None):
        """Remaining UTF-8 user bytes after the full request frame and image reservations."""
        from agents.harness.context import request_usage

        request, _ = self._native_request(offered, refs, exact, options)
        system, prefix = self.ctx.owner_native_prompt_frame(self.task_type, "")
        text, reserved, capacity = request_usage(
            self.settings.budget(), system, prefix, images=images, tool_request=request,
        )
        return capacity - text - reserved

    async def complete(self, prompt, offered, *, refs=None, exact=False, options=False, on_send=None, **kwargs):
        if not self.native:
            return await self.ctx.complete(self.task_type, prompt, **kwargs)
        request, logical = self._native_request(offered, refs, exact, options)
        if self.pin is None:
            self.pin = OwnerEndpointPin(lambda: self.ctx.harness_decision_endpoint(self.task_type), self.verify)
        sending = before_harness_send(on_send) if on_send is not None else nullcontext()
        with self.pin.inference(self.settings.budget()), sending:
            reply = await self.ctx.complete(self.task_type, prompt, tool_request=request, **kwargs)
            await self.pin.recheck_local_provider(self.ctx, self.task_type)
        metrics = task_metrics()
        try:
            result = await self._validate(reply, request, offered, logical, refs, exact, options)
        except OwnerInputsChanged:
            # A superseded cycle says nothing about the validity of the tool proposal.
            if metrics is not None:
                metrics.failure = "inputs_changed"
            raise
        except ValueError:
            if metrics is not None:
                metrics.proposal(False)
            raise
        if metrics is not None:
            metrics.proposal(True)
        return result

    async def _validate(self, reply, request, offered, logical, refs, exact, options):
        if reply.raw.get("mock") or len(reply.tool_calls) != 1:
            raise ValueError("A native owner decision requires exactly one real tool call")
        call, = request.validate_calls([c.wire() for c in reply.tool_calls])
        if call.id in self.used_ids or len(call.arguments.encode()) > (65000 if self.owner == "knowledge" else 16000):
            raise ValueError("Repeated or oversized native owner proposal")
        self.used_ids.add(call.id)
        self.last_call = call

        def accept(tool, arguments):
            fields = dict(arguments)
            envelope = {}
            if refs is not None or options:
                envelope["reason"] = fields.pop("reason", None)
            if refs is not None:
                envelope["evidence_refs"] = fields.pop("evidence_refs", None)
            if tool in dict(self.contract.native_inputs):
                self.contract.check_arguments(tool, fields)
                if exact and json.dumps(fields, sort_keys=True) != json.dumps(offered[tool], sort_keys=True):
                    raise ValueError("Changed frozen owner arguments")
            elif fields.keys() - offered[tool].keys() or (offered[tool].keys() - fields.keys()) - _OPTIONAL.get(tool, set()):
                raise ValueError("Invalid native owner arguments")
            if options:
                envelope["option_id"] = tool
            else:
                envelope.update(tool=tool, arguments=fields)
            return envelope

        checkpoint = Checkpoint(self.owner, request, accept, aliases=logical)
        envelope = await checkpoint.invoke(call)
        self.verify()
        return replace(reply, text=json.dumps(envelope, allow_nan=False, ensure_ascii=False))
