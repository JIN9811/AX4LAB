"""Bounded orchestration decisions and semantic chat intake."""

from copy import deepcopy
import json
from agents.harness.owner_decision import NATIVE_INSTRUCTION, OwnerDecision
import math
import re
from uuid import uuid4
from agents.core.knowledge.context import mark_reference_delivered, mark_reference_excluded, record_reference_use
from agents.core.knowledge.runtime_reference import build_execution_reference as build_reference_context, model_role_reference


TOOL_ARGUMENTS = {
    'inspect_context': {'evidence_ids': 'strings'},
    'inspect_availability': {'owner': 'text', 'capability': 'text'},
    'propose_setup_change': {'block_id': 'text', 'revision': 'revision', 'changes': 'object'},
    'request_owner_review': {'owner': 'text', 'issues': 'strings'},
    'prepare_handoff': {'candidate': 'text'},
    'defer': {'condition': 'text'},
}
TERMINAL = {'prepare_handoff': 'prepared', 'propose_setup_change': 'proposed',
            'request_owner_review': 'review_required', 'defer': 'deferred'}


def _json_response(text):
    """Match the single JSON envelope accepted by the other bounded owners.

    Extra prose, multiple blocks and trailing JSON remain invalid; schema and
    authorization validation still run after decoding.
    """
    raw = str(text or '').strip()
    if raw.startswith('```json\n') and raw.endswith('```'):
        raw = raw[8:-3].strip()
    return json.loads(raw)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _strings(value):
    return isinstance(value, list) and bool(value) and all(_text(item) for item in value)


def validate_choice(payload: dict, allowed_tools: set[str], evidence_ids: set[str]) -> dict:
    """Reject all undeclared keys, argument shapes and unregistered references."""
    if not isinstance(payload, dict) or set(payload) != {'tool', 'arguments', 'reason', 'evidence_refs'}:
        raise ValueError('Choice must contain exactly tool, arguments, reason, evidence_refs')
    tool = payload['tool']
    if not isinstance(tool, str) or tool not in TOOL_ARGUMENTS or tool not in allowed_tools:
        raise ValueError('Unregistered tool')
    args = payload['arguments']
    schema = TOOL_ARGUMENTS[tool]
    if not isinstance(args, dict) or set(args) != set(schema):
        raise ValueError('Invalid tool argument keys')
    checks = {'text': _text, 'strings': _strings,
              'revision': lambda v: type(v) is int and v >= 0,
              'object': lambda v: isinstance(v, dict) and bool(v)}
    if not all(checks[kind](args[key]) for key, kind in schema.items()):
        raise ValueError('Invalid tool argument types')
    if not _text(payload['reason']) or not _strings(payload['evidence_refs']):
        raise ValueError('Nonempty reason and evidence references required')
    if not set(payload['evidence_refs']) <= evidence_ids:
        raise ValueError('Unknown evidence reference')
    if tool == 'inspect_context' and not set(args['evidence_ids']) <= evidence_ids:
        raise ValueError('Unknown context evidence')
    return deepcopy(payload)


def _scope(state, context):
    return {'run_id': state.run_id, 'loop': state.loop_count, 'stage': state.stage.value,
            'context': deepcopy(context['current_scope']() if context.get('current_scope') else context.get('scope', {}))}


class InvalidHandoffTarget(ValueError):
    """A model-selected target outside this dispatcher's admitted stage IDs."""


def _validate_target(choice, context, evidence):
    tool, args = choice['tool'], choice['arguments']
    if tool == 'prepare_handoff':
        if args['candidate'] not in context.get('handoff_candidates', []):
            raise InvalidHandoffTarget('Candidate is not admitted by the current dispatcher')
        if not set(context.get('required_evidence', [])) <= set(evidence):
            raise ValueError('Required handoff evidence is missing')
    if tool in {'inspect_availability', 'request_owner_review'}:
        if args['owner'] not in context.get('owners', []):
            raise ValueError('Unknown owner')
    if tool == 'inspect_availability':
        if args['capability'] not in context.get('capabilities', {}).get(args['owner'], []):
            raise ValueError('Unknown capability')
    if tool == 'propose_setup_change':
        block = context.get('setup_blocks', {}).get(args['block_id'])
        if not isinstance(block, dict) or args['revision'] != block.get('revision'):
            raise ValueError('Unknown or stale setup block')
        if not set(args['changes']) <= set(block.get('fields', [])):
            raise ValueError('Undeclared setup field')


def _same_json(left, right):
    # Python considers True and 1 equal, even in nested JSON objects.
    if type(left) is not type(right) or left != right:
        return False
    return not isinstance(left, (list, dict)) or json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def _native_guardian(gate):
    """Factor shared fields in the model view only. Keep every distinct decision and alarm."""
    if not isinstance(gate, dict) or gate.get("schema") != "guardian_gate_result.v1":
        return gate
    view = dict(gate)
    decision = gate.get("guardian_decision")
    if isinstance(decision, dict):
        # Keep the verdict at gate level, plus any disagreement in the nested decision.
        same = [k for k in ("agent", "stage", "phase", "decision", "action", "tool", "reason_code",
                            "risk_vector", "risk_score", "modified_payload_patch")
                if k in decision and k in gate and _same_json(decision[k], gate[k])]
        if same:
            view["guardian_decision"] = {**{k: v for k, v in decision.items() if k not in same},
                                         "same_as_gate": same}
    actions = gate.get("corrective_actions")
    if isinstance(actions, list) and len(actions) > 1 and all(isinstance(row, dict) for row in actions):
        common = {key: value for key, value in actions[0].items()
                  if key in {"schema", "stage", "phase", "owner", "created_at", "run_id", "loop_id"}
                  and all(key in row and _same_json(row[key], value) for row in actions[1:])}
        if common:
            view["corrective_actions"] = {
                "shared_fields": common,
                "items": [{k: v for k, v in row.items() if k not in common} for row in actions],
            }
    return view


def _native_handoff(packet):
    """Share exact repeats in the projected model view. The owner retains the full input."""
    # Native functions already carry the complete schemas, including required references.
    view = {k: v for k, v in packet.items() if k not in {"tools", "response_schema"}}
    view["policy"] = (
        "Use only the offered functions and top-level evidence IDs. "
        "For prepare_handoff copy the dispatcher stage ID from context.handoff_candidates. "
        "Give one short factual reason. For routine handoffs name the result in 4–8 words. "
        "Keep material blockers and necessary citations."
    )
    context = packet.get("context", {})
    if isinstance(context.get("reference_only"), dict):
        view["context"] = {**context, "reference_only": model_role_reference(context["reference_only"])}
    evidence = packet["evidence"]["boundary:result"]
    if "guardian_context" in evidence:
        evidence = {**evidence, "guardian_context": _native_guardian(evidence["guardian_context"])}
        view["evidence"] = {**packet["evidence"], "boundary:result": evidence}
    results = evidence.get("result_data")
    if not isinstance(results, dict):
        return view

    outputs = dict(results)
    gate = evidence.get("guardian_context")
    if isinstance(gate, dict) and isinstance(gate.get("guardian_contract"), dict):
        if _same_json(results.get("guardian_contract"), gate["guardian_contract"]):
            outputs["guardian_contract"] = {"same_contract_ref": "guardian_context.guardian_contract"}
    primary = results.get("handoff_packet")
    if isinstance(primary, dict) and primary.get("schema"):
        for name in ("design_candidate", "bo_observation", "utm_data_ready", "equipment_data_ready"):
            if _same_json(results.get(name), primary):
                outputs[name] = {"same_contract_ref": "result_data.handoff_packet"}
    view["evidence"] = {**packet["evidence"], "boundary:result": {**evidence, "result_data": outputs}}
    return view


async def decide_orchestration(state, ctx, *, context: dict, handlers: dict) -> dict:
    """Run one bounded decision. Handlers own atomic endpoint validation and effects.

    No model/tool retries here. Cancellation propagates; tool errors are terminal.
    Required evidence means trusted, already-validated admission evidence IDs, not
    blanket availability requirements. A prepared handoff never declares readiness.

    Terminal handler dictionaries may contain status, success, ok and reason.
    Either explicit boolean success=False or ok=False overrides other fields and
    means failed. Negative status rejected/unknown/stale/blocked means failed;
    failed/deferred/review_required propagates. Otherwise a successfully returned
    dictionary maps to the selected terminal tool's status. Omitted success/ok
    flags are permitted for existing packet/store adapters. Adapters must expose
    owner denials using these normalized fields, not arbitrary nested payloads.
    """
    scope = {'run_id': state.run_id, 'loop': state.loop_count, 'stage': state.stage.value,
             'context': deepcopy(context.get('scope', {}))}
    result = dict(decision_id=str(uuid4()), status='failed', tool=None, arguments={},
                  reason='', evidence_refs=[], model=None, trace=[], scope=scope)
    evidence = deepcopy(context.get('evidence', {}))
    settings = context.get('settings', {})
    max_steps = settings.get('max_steps', 4)
    timeout = settings.get('timeout_s')
    if (type(max_steps) is not int or max_steps < 1 or
        (timeout is not None and (type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0))):
        result['reason'] = 'Invalid decision budget'
        return result
    public_context = {key: deepcopy(context[key]) for key in (
        'handoff_candidates', 'owners', 'capabilities', 'setup_blocks', 'required_evidence', 'request') if key in context}
    reference = build_reference_context(ctx, consumer="orchestrator_agent",
        query=str(context.get("request", {}).get("message") or getattr(state, "active_goal", "") or "Orchestrator contract"),
        run_id=state.run_id, loop_id=str(state.loop_count))
    public_context["reference_only"] = reference["pack"]
    result["knowledge_delivery"] = reference["delivery"]
    for _ in range(max_steps):
        try:
            if not result["trace"]:
                model = OwnerDecision(ctx, "orchestrator", "orchestrator_plan", state=state,
                                      active=getattr(state, "mode", None) != "test" or getattr(ctx, "force_real_llm_in_test", True),
                                      valid=lambda: _scope(state, context) == scope)
            prompt_packet = {
                'operation': 'decide_orchestration', 'scope': scope, 'context': public_context,
                'evidence': evidence, 'trace': result['trace'],
                'policy': (NATIVE_INSTRUCTION if model.native else 'Return only the decision JSON schema, never intake intent/classification fields. ') +
                          'For prepare_handoff, copy an exact stage ID from context.handoff_candidates. '
                          'candidate means the dispatcher stage, not a specimen candidate ID or agent name. '
                          'Cite only enumerated top-level evidence keys; nested provenance references are not registered IDs.',
                'tools': {name: TOOL_ARGUMENTS[name] for name in handlers if name in TOOL_ARGUMENTS},
                'response_schema': {'tool': 'registered name', 'arguments': 'exact tool arguments',
                                    'reason': 'short explanation',
                                    'evidence_refs': {'type': 'array', 'items': {'enum': sorted(evidence)}}},
            }
            offered = prompt_packet["tools"] = model.prompt_tools(prompt_packet["tools"])
            if model.native and "prepare_handoff" in offered:
                candidates = public_context.get("handoff_candidates")
                if candidates:
                    offered["prepare_handoff"] = {"candidate": list(candidates)}
                else:
                    del offered["prepare_handoff"]
            if projection := context.get('prompt_projection'):
                if model.native:
                    prompt_packet = projection(prompt_packet, user_byte_limit=model.user_prompt_budget(offered, refs=evidence))
                else:
                    prompt_packet = projection(prompt_packet)
            projected_reference = prompt_packet.get("context", {}).get("reference_only")
            original_citations = {str(item.get("citation_id") or item.get("record_id") or "")
                                  for item in reference["pack"].get("items", []) if isinstance(item, dict)}
            presented_citations = [str(item.get("citation_id") or item.get("record_id") or "")
                                   for item in projected_reference.get("items", []) if isinstance(item, dict)] if isinstance(projected_reference, dict) else []
            excluded = bool(original_citations) and (not isinstance(projected_reference, dict)
                        or projected_reference.get("presentation", {}).get("status") == "excluded"
                        or not presented_citations)
            def delivered():
                result['knowledge_delivery'] = mark_reference_delivered(ctx, reference,
                    citation_ids=presented_citations if original_citations else None)

            if excluded:
                result["knowledge_delivery"] = mark_reference_excluded(ctx, reference,
                    reason="presentation_budget_exhausted")
            elif not model.native:
                delivered()
            if (model.native and context.get("prompt_projection") and "prepare_handoff" in offered
                    and isinstance(prompt_packet.get("evidence", {}).get("boundary:result"), dict)):
                prompt_packet = _native_handoff(prompt_packet)
            response = await model.complete(json.dumps(prompt_packet, ensure_ascii=False,
                                                       separators=(",", ":") if model.native else None),
                offered, refs=evidence, on_send=None if excluded else delivered,
                timeout_s=settings.get('timeout_s'))
            result['model'] = response.model
            selected = validate_choice(_json_response(response.text), set(handlers), set(evidence))
            _validate_target(selected, context, evidence)
            if _scope(state, context) != scope:
                raise ValueError('Decision scope changed before effect')
        except InvalidHandoffTarget as exc:
            # No handler has run: allow the model to repair its target within
            # this invocation's existing budget, without widening admission.
            result['reason'] = f'{type(exc).__name__}: {exc}'
            result['trace'].append({'choice': selected, 'error': result['reason'],
                'result': {'allowed_stage_ids': list(context.get('handoff_candidates', []))}})
            if len(result['trace']) >= max_steps:
                return result
            continue
        except Exception as exc:
            result['reason'] = f'{type(exc).__name__}: {exc}'
            if not result['trace']:
                if isinstance(exc, TimeoutError):
                    result['review_timeout'] = True
                elif isinstance(exc, (ConnectionError, json.JSONDecodeError)):
                    result['review_transient'] = True
            return result
        result.update(selected)
        result['knowledge_delivery'] = record_reference_use(ctx, reference, selected['reason'])
        try:
            effect = await handlers[selected['tool']](deepcopy(selected['arguments']))
            if not isinstance(effect, dict):
                raise ValueError('Tool result must be an object')
        except Exception as exc:
            result['reason'] = f'Tool failed: {type(exc).__name__}: {exc}'
            result['trace'].append({'choice': selected, 'error': result['reason']})
            return result
        result['trace'].append({'choice': selected, 'result': deepcopy(effect)})
        if _scope(state, context) != scope:
            result['reason'] = 'Decision scope changed during effect; do not consume handoff'
            return result
        tool = selected['tool']
        if tool in TERMINAL:
            result['effect'] = deepcopy(effect)
            if (effect.get('status') in {'rejected', 'unknown', 'stale', 'blocked'}
                    or effect.get('success') is False or effect.get('ok') is False):
                result['status'] = 'failed'
                result['reason'] = str(effect.get('reason') or 'Handler did not authorize effect')
            elif effect.get('status') in {'failed', 'deferred', 'review_required'}:
                result['status'] = effect['status']
            else:
                result['status'] = TERMINAL[tool]
            return result
        additions = effect.get('evidence', {})
        if not isinstance(additions, dict) or not all(_text(key) for key in additions):
            result['reason'] = 'Invalid inspection evidence'
            return result
        evidence.update(deepcopy(additions))
    result.update(status='deferred', reason='Decision inspection budget exhausted')
    return result


FEEDBACK_EDIT = "feedback_cycle.v1"
_FEEDBACK_FINDINGS = frozenset({
    "handoff_unreachable", "adaptive_feedback_unproven", "acquisition_cycle_unproven",
    "guard_terminal_outcome", "guard_decision_missing", "phase_signals_missing",
    "phase_handoff_shadowed", "phase_guard_shadowed",
})


def feedback_review_codes(draft):
    """Offer a control-flow edit only for an adaptive, compiled proposal with a corresponding review finding."""
    record = draft.get("inverse_design") or {}
    graph = draft.get("authored_graph") or {}
    if (draft.get("kind") != "plan" or graph.get("schema_version") != "agent_route_preview.v1"
            or graph.get("execution_enabled") is not False or (record.get("design_basis") or {}).get("sampling_mode") != "adaptive"):
        return []
    findings = [*(record.get("structured_review") or {}).get("findings", ()), *draft.get("branch_review_findings", ())]
    return sorted({row["code"] for row in findings if row.get("code") in _FEEDBACK_FINDINGS})


def _uses_active_workflow(message, graph_id, *, supplied_reply=False):
    """An explicit plan on the applied graph is not a request to author its connections."""
    from experiments.specimen_source import empty_bed_request
    target = r"경로|그래프|연결|루프|워크플로우?|route|graph|connections|workflow"
    if graph_id:
        target += "|" + re.escape(graph_id)
    if re.search(rf"(?:{target})(?:을|를)?\s*(?:새로\s*)?(?:설계|수정|변경|복사)|"
                 rf"\b(?:design|edit|copy|modify|redesign|rewire|create)\b.{{0,35}}\b(?:{target})\b", message, re.I):
        return False
    if not supplied_reply and empty_bed_request(message):
        return not re.search(rf"(?:새(?:로운)?|별도(?:의)?)\s*(?:실험\s*)?(?:{target})|"
                             rf"\bnew\s+(?:experiment(?:al)?\s+)?(?:{target})\b", message, re.I)
    if not re.search(r"계획|\bplan(?:ning)?\b", message, re.I):
        return False
    return bool(re.search(r"(?:기존|기본|현재|적용된|우리)\s*(?:AX4LAB\s*)?(?:실험\s*)?(?:워크플로우?|그래프|경로|루프)|"
                          r"\b(?:existing|default|active|current|installed)\s+(?:experiment(?:al)?\s+)?(?:workflow|graph|route)\b",
                          message, re.I)
                or graph_id and re.search(rf"(?<![a-z0-9_]){re.escape(graph_id)}(?![a-z0-9_])", message, re.I))


def _review_question(message):
    """Only a readback about the still-pending experiment, never an edit or a new run."""
    if re.search(r"변경|수정|추가|바꿔|새로|지난|이전|다른\s*실험|첨부|기록|재설계|"
                 r"\b(?:edit|start|change|new|previous|earlier|other|results?|attachment|history)\b", message, re.I):
        return False
    subject = r"시편|두께|형상|순서|재료|치수|변위|하중|수량|병렬|프린터|계획|조건|LHS|\bBO\b|" \
              r"\b(?:specimens?|thickness|shape|order|material|count|plan|parameters?|printers?)\b"
    question = r"알려|몇\s*(?:개|번|대)|어떤|얼마|정리해|보여|설명|[?？]|\b(?:what|how many|list|describe|show|tell me)\b"
    return bool(re.search(subject, message, re.I) and re.search(question, message, re.I))


def _intake_review(pending):
    """Routing needs the question and agreed fields, never full geometry or event payloads."""
    request = pending.get("request") or {}
    agreed = request.get("agreed_inputs") or {}
    brief = {k:v for k,v in agreed.items() if k != "specimen_series" and len(str(v)) <= 500}
    if isinstance(agreed.get("specimen_series"), list):
        brief["ordered_specimen_count"] = len(agreed["specimen_series"])
    return {**{k:pending[k] for k in ("kind","purpose","pending_id","description") if k in pending},
            "request": {"agreed_inputs": brief}}


async def classify_chat_request(state, ctx, *, message: str, pending_id: str | None = None,
                                context: dict | None = None) -> dict:
    """Semantic intake only; never performs actions or grants unbound approval."""
    context = context or {}
    unclear = {'intent': 'unclear', 'reason': 'Unable to establish a scoped request', 'pending_id': None}
    intents = ["question", "change_setup", "start_run", "confirm_pending", "out_of_scope", "unclear"]
    request_context = context.get("request", {})
    pending = request_context.get("pending_request") or {}
    in_review = (pending.get("kind") == "conversation" and
                 pending.get("purpose") in {"provide_inputs", "run_review"})
    request = pending.get("request") or {}
    supplied_review = (in_review and pending.get("purpose") == "run_review"
                       and bool(pending_id) and pending.get("pending_id") == pending_id
                       and request.get("agreed_inputs", {}).get("existing_specimen") is True
                       and request.get("review", {}).get("settings", {}).get("existing_specimen") is True)
    if in_review:
        request_context = {**request_context, "pending_request": _intake_review(pending)}
    previous = request.get("draft") or {}
    editing = bool(context.get("route_design") and pending.get("purpose") == "route_design"
                   and (previous.get("inverse_design") or {}).get("program"))
    feedback_issues = feedback_review_codes(previous) if editing else []
    # Missing or excluded evidence must reach the same explicit hold as stale evidence.
    intents.append("evidence_question")
    if context.get("route_design"):
        if editing:
            intents.extend(("revise_route_draft", "new_route_draft"))
            # Classification needs the identity of the review, not its prior provider receipts or graph program.
            independent = (previous.get("inverse_design") or {}).get("input_contract_version") == 5
            fields = ("kind", "revision", "digest", "summary") if independent else ("kind", "revision", "digest")
            review = {key: previous[key] for key in fields if key in previous}
            clarification = pending["request"].get("edit_question") or {}
            if clarification:
                # A short acceptance can select the agent's proposal, but cannot release work.
                intents = [intent for intent in intents if intent not in {"start_run", "confirm_pending", "change_setup"}]
            request_context = {**request_context, "pending_request": {
                **{key: pending[key] for key in ("kind", "purpose", "pending_id") if key in pending},
                "request": {"draft": review, **({"edit_question": clarification["question"]}
                                                if independent and clarification.get("parent_digest") == previous.get("digest") else {})}}}
        else:
            intents.extend(("infer_experiment_route", "design_experiment_route"))
            if not pending or (pending.get("kind") == "conversation" and pending.get("purpose") != "route_design"):
                intents.append("plan_active_workflow")
            if pending.get("purpose") == "route_design":
                # A clarification needs only the displayed question. Stored provider receipts and comparisons are private to review.
                brief = {key: previous[key] for key in ("kind", "revision") if key in previous}
                if (previous.get("inverse_design") or {}).get("input_contract_version") == 5:
                    brief["summary"] = previous.get("summary", "")
                request_context = {**request_context, "pending_request": {"purpose": "route_design",
                                   "pending_id": pending_id, "request": {"draft": brief}}}
        if (context.get("request", {}).get("pending_request") or {}).get("purpose") == "route_design":
            intents.append("discard_route_draft")
    bound_intents = "confirm_pending, revise_route_draft or new_route_draft" if editing else "confirm_pending"
    if "confirm_pending" not in intents:
        bound_intents = "revise_route_draft or new_route_draft"
    if context.get("planning_questions"):
        intents.append("planning_question")
    if context.get("runtime_note") and not pending and not pending_id:
        intents.append("runtime_note")
    if context.get("research_advice"):
        intents.extend(("research_advice", "revise_research_advice", "measurement_preference"))
    if context.get("campaign_objective"):
        intents.append("research_objective")
    if context.get("route_design"):
        planning_intent = ("revise_route_draft for this review or new_route_draft for a separate design"
                           if editing else "infer_experiment_route")
        planning_rule = (f"Designing an experiment, asking the operator for missing requirements, and "
                         f"answering the designer's question select {planning_intent}. "
                         "Use start_run only for a positive request to start a run or an established scenario command. ")
        if "plan_active_workflow" in intents:
            planning_rule += (
                "Exception: planning with the existing/default workflow or active_graph_id as-is is "
                "plan_active_workflow. '현재 실험 경로로', '우리 AX4LAB 경로 그대로' and 'using the current experiment workflow' "
                "select this intent. A request to lower the bed without printing (미출력 하강) "
                "uses that workflow for a supplied specimen. Keep this intent for a specified sequence, an existing "
                "specimen, or says not to execute. Preserve all graph owners. This is setup review only, "
                "not graph design, execution, or confirmation. A request to change connections is different. ")
            if supplied_review:
                planning_rule += (
                    "The reviewed specimen already uses this no-print route. Naming the same route in a reply "
                    "does not request a new plan. Use confirm_pending only for explicit consent to this exact "
                    "review, change_setup for edits, and planning_question for readback. ")
    else:
        planning_rule = "Natural requests to begin research planning are start_run; this is not execution approval. "
    try:
        response = await ctx.complete('orchestrator_plan', json.dumps({
            'operation': 'classify_chat_request', 'message': message,
            **({"runtime_note": "A run is active. Use runtime_note only for an explicit request to pass "
                 "a note or analysis preference to the next orchestrator review on this specimen. "
                 "A question, setting edit, approval, start, stop or device command is not a note. "
                 "A note is advisory evidence only, never an instruction to dispatch or change parameters."}
               if "runtime_note" in intents else {}),
            'pending_id': pending_id, 'run_id': state.run_id,
            'context': request_context,
            **({"route_design_policy":
                "Use revise_route_draft for an explicit request to change or extend this experiment plan, "
                "including redesigning its full route from current device contracts. Use new_route_draft only "
                "when the operator requests a separate experiment from scratch. Echo the supplied pending_id "
                "for either. A preference, value or short option selection answering the displayed proposal "
                "is a design input. Interpret it in the context of the agent's actual question. "
                "If it could select several options, ask for clarification through revise_route_draft. "
                "An informational question remains planning_question. If it is unclear whether "
                "to revise or replace this plan, use unclear. confirm_pending only reviews the exact draft. "
                "None of these intents authorize physical execution."} if editing else
                ({"route_design_policy":
                    "A conversation about inputs to the applied experiment is pending. "
                    "Requests to read back quantities, dimensions, parameters or the order of specimens are "
                    "planning_question. Edits or supplied values for this conversation are change_setup. "
                    "Confirmation applies only to the displayed pending_id. Infer a new route only on an "
                    "explicit request for a different experiment. This is not a route draft."} if in_review else
                {"route_design_policy": "An answer to the current experimental route clarification (even a short value and unit) continues the design via infer_experiment_route. An unrelated informational question stays a question. A clarification answer never approves or starts work. Choose infer_experiment_route for designing an experiment from a goal, recreating a previous study from its conditions, selecting steps from available equipment, revising the scientific goal, or replanning after conditions change. Use design_experiment_route only for an explicit request to edit or copy the connections of a named installed template. Mentioning a previous study does not ask to copy its graph. A normal question about a route is planning_question. An explicit request to design a route takes precedence over generic start_run. For pending route_design, confirm_pending reviews only that draft, never execution. Use discard_route_draft only for an explicit request to discard this route proposal."}
               if context.get("route_design") else {})),
            'command_contract': {
                'scenario_start': ['테스트 모드', '테스트 모드, 가상 브릿지',
                                   '테스트 모드, 실제 프린터', '테스트 모드, 설치 프린터',
                                   '테스트 모드, 실제 출력'],
                'meaning': 'These established standalone commands request starting an automatically generated '
                           'research scenario through ordinary orchestration: start_run. They are not setup '
                           'edits, unsupported settings, or direct device commands. No research goal needs '
                           'to be supplied with a test command; scenario generation supplies it. Bare test '
                           'mode still leaves printer selection to admission. An explicit 실험 수행 also '
                           'means start_run; admission collects missing inputs before execution. '
                           + planning_rule + 'When replying to a '
                           'current printer-selection pending request, classify its selected option as '
                           'confirm_pending with that server pending_id instead of starting another run. '
                           'This contract does not override questions, negations, quotations, hypotheticals, '
                           'or requests only to edit saved settings. Classification never grants hardware '
                           'approval and never substitutes for completion evidence.',
                'virtual_scenario': 'A positive Test Mode command explicitly selecting 가상 브릿지 (virtual bridge) '
                    'can also specify a total, initial LHS points, subsequent BO and specimen dimensions. '
                    'Classify it as start_run. The human supplies the counts. Negative precedence still applies. '
                    'This never authorizes a physical device.',
                'negative_precedence': 'Evaluate the WHOLE message before matching a start example. '
                    '"테스트 모드, 실제 프린터 실행하지 마" negates that test run: unclear, NOT start_run. '
                    'Never reinterpret a negated physical test as permission to start a virtual test. '
                    '"지금 실험 수행하지 마" is also not start_run. By contrast, '
                    '"실행하지 말고 다음 실험 목표 설정만 수정해줘" is change_setup because it '
                    'explicitly requests editing only. A positive command substring never overrides its negation.',
            },
            **({'question_routing': 'Use planning_question only for a question about which registered experiments can be '
                'planned or about the particular setup or route under discussion. Use question for general knowledge, '
                'agent roles, system status and source or memory questions, including while a plan is waiting. '
                + planning_rule + 'Neither type of question consents to anything.'}
               if context.get('planning_questions') else {}),
            'policy': 'Classify semantics, not keyword substrings. Questions, negations, quoted commands '
                      'and hypothetical examples never authorize execution. An arbitrary yes/approval '
                      'without a server pending_id is unclear. pending_id MUST be null for every '
                      f'intent except {bound_intents}, even when asking about a pending task. '
                      'A conditional pending request is not ordinary approval: confirm_pending requires '
                      'the operator to explicitly request its described action. If fresh observation is '
                      'required, generic yes/continue is unclear; only an explicit fresh observation '
                      'request can confirm that pending action. '
                      'For pending_request.kind conversation, use its purpose and recent conversation: '
                      'agreement to begin_planning, a value answering provide_inputs, or agreement to run_review '
                      'is confirm_pending with the current pending_id. begin_planning consent is not execution consent. '
                      'With pending run_review, a request to start the AGREED experiment is confirm_pending; '
                      'a request to plan a DIFFERENT experiment is start_run, never execution consent for the old review. '
                      'Use evidence_question for a follow-up about a prior attachment, including when the evidence is unavailable. General system questions remain question. Both preserve the pending request. '
                      'Do not extract execution arguments.',
            **({"feedback_edit": {"contract": FEEDBACK_EDIT, "current_findings": feedback_issues,
                 "use": "Select this contract only to redesign how a scientific observation feeds another trial "
                        "or how the campaign decides to continue or stop. A local device handoff, phase signal, "
                        "sample exchange or recovery within one trial uses ordinary revise_route_draft without "
                        "edit_contract. An open finding about the campaign does not expand the user's request. Questions, approvals, "
                        "or a new experiment do not select this edit contract."}} if feedback_issues else {}),
            'intent_value_type': 'Return one intent string selected from response_schema.intent.',
            'response_schema': {'intent': intents,
                                **({"edit_contract": "optional: feedback_cycle.v1 to change the scientific loop between trials, otherwise omit or null"}
                                   if feedback_issues else {}),
                                'reason': 'short explanation', 'pending_id': 'server pending ID or null'},
        }, ensure_ascii=False), timeout_s=context.get('settings', {}).get('timeout_s'),
            **({'reference_check': context['reference_check']} if context.get('reference_check') else {}))
        value = _json_response(response.text)
        keys = {'intent', 'reason', 'pending_id'}
        if feedback_issues and isinstance(value, dict) and value.get('edit_contract') is None:
            value.pop('edit_contract', None)
        if isinstance(value, dict) and 'edit_contract' in value:
            if (not feedback_issues or value.get('edit_contract') != FEEDBACK_EDIT
                    or value.get('intent') != 'revise_route_draft'):
                return unclear
            keys.add('edit_contract')
        if not isinstance(value, dict) or set(value) != keys:
            return unclear
        if value['intent'] not in intents or not _text(value['reason']):
            return unclear
        if value['intent'] == 'confirm_pending':
            if not _text(pending_id) or value['pending_id'] != pending_id:
                return unclear
        elif value['intent'] in ('revise_route_draft', 'new_route_draft'):
            if not editing or pending_id is None or value['pending_id'] != pending_id:
                return unclear
        elif value['pending_id'] is not None:
            return unclear
        if (in_review and "planning_question" in intents and _review_question(message)
                and value["intent"] in {"infer_experiment_route", "design_experiment_route",
                                        "change_setup", "start_run", "confirm_pending", "question"}):
            return {"intent": "planning_question", "pending_id": None,
                    "reason": "Read back the pending conditions without changing the plan."}
        # The source alone is not a new plan when the provider has already
        # identified an explicit response to this exact supplied review.
        # Never promote any other intent to confirmation.
        from experiments.specimen_source import separate_request
        supplied_reply = (supplied_review and value["intent"] == "confirm_pending"
                          and not separate_request(message))
        if ("plan_active_workflow" in intents
                and value["intent"] in {"infer_experiment_route", "design_experiment_route", "start_run", "confirm_pending"}
                and _uses_active_workflow(message, request_context.get("active_graph_id"), supplied_reply=supplied_reply)):
            return {"intent": "plan_active_workflow", "pending_id": None,
                    "reason": "Review conditions on the applied workflow without starting it."}
        return value
    except Exception:
        return unclear
