"""LLM-led research conversation; execution stays in controller admission."""
from contextlib import nullcontext
from copy import deepcopy
import json
import math
import re
from uuid import uuid4
from utils.research_objective import has_research_goal
from utils.gyroid_contract import BOUNDS, POLICY, parameter_space, validate_candidate
from app.planning_research_review import research_review, reviewed_constraints
from app import planning_context, planning_printer, planning_recovery, planning_schedule, planning_trial, workcell_review
from app.test_bo_settings import validate_initial_design_size
from experiments.specimen_source import empty_bed_request, separate_request
from workspaces.design.agent_inputs import SamplingReview, catalog_input_fields, is_catalog_input, resolve_agent_inputs

from agents.base_agent import primary_planning_backend
from agents.core.knowledge.context import build_reference_context, mark_reference_delivered, record_reference_use

PREFIX = "conversation.input."
EXISTING_INPUTS = {
    "existing_specimen": {"type": "bool", "enum": [True]},
    "goal": {"type": "str"},
    "specimen_size_mm": {"type": "list"},
}
_SIZE_MM = re.compile(
    r"(?<![\d.+\-−])(\d+(?:\.\d+)?)\s*(?:mm\s*)?[x×*]\s*"
    r"(\d+(?:\.\d+)?)\s*(?:mm\s*)?[x×*]\s*(\d+(?:\.\d+)?)\s*mm(?![a-z/])", re.I)


def _existing_specimen(message):
    """Only an explicit specimen source can remove the manufacturing questions."""
    text = _SIZE_MM.sub(" ", message)
    if empty_bed_request(text):
        return True
    if re.search(r"시편(?:은|이|을)?\s*(?:말고|아니|대신|제외)|"
                 r"\b(?:not|no|without|instead of)\s+(?:using\s+)?(?:an?\s+|the\s+)?(?:pre[- ]?)?existing\b",
                 text, re.I):
        return False
    return bool(re.search(
        r"(?:기존|준비된|보유한|이미\s*(?:제작된|만든))\s*시편|"
        r"\b(?:existing|pre[- ]?existing|already made|pre[- ]?made)\s+(?:specimen|sample|coupon)\b",
        text, re.I))


def _same_supplied_request(pending, message, reply_to, *, names_source):
    """Keep a reply on its displayed specimen. Selecting a route is not a reset."""
    if not pending or pending.get("purpose") not in {"provide_inputs", "run_review"}:
        return False
    source = pending.get("request") or {}
    if source.get("agreed_inputs", {}).get("existing_specimen") is not True:
        return False
    if separate_request(message):
        return False
    # The Live composer attaches an ID only after a review is displayed.
    bound = (bool(reply_to and reply_to == pending.get("pending_id"))
             or (not reply_to and pending["purpose"] == "provide_inputs"))
    if names_source:
        return bound
    # A short reference can name a loaded draft without naming its source.
    return bool((bound or source.get("saved_setup_id")) and re.fullmatch(
        r"\s*(?:(?:불러온|저장한|이|현재|그)\s*(?:검토한\s*)?(?:실험\s*)?(?:조건|계획|셋업|설정)(?:을|으로|대로)?\s*|"
        r"(?:use\s+)?(?:the\s+)?(?:loaded|saved|current)\s+(?:setup|plan)\s*)?"
        r"(?:그대로\s*)?(?:실험\s*)?(?:(?:실행|시작|진행|검토|계속)(?:해(?:줘)?|하자)?|ㄱㄱ|"
        r"start|run|review|continue|go ahead)(?:\s+(?:the\s+)?(?:loaded|saved|current)\s+(?:setup|plan))?[.! ]*",
        message, re.I))


def _without_review_echoes(message, updates, current):
    """Discard exact copies only on an unmodified reference to a single reviewed run."""
    if not isinstance(updates, list):
        return updates
    match = re.fullmatch(
        r"\s*(?:현재\s*)?(?:검토한\s*)?(?:(왼쪽|오른쪽)\s*)?"
        r"(?:(\d{3,})\s*번\s*)?(?:미출력\s*하강\s*)?(?:계획대로|그대로)\s*"
        r"(?:(1\s*(?:런|회))만?\s*)?(?:실행|진행|시작)(?:해(?:줘)?|하자)?[. !]*", message)
    if not match:
        return updates
    side, number, count = match.groups()
    printer = current.get(planning_printer.KEY) or {}
    if side and printer.get("station") != {"왼쪽": "printer_left", "오른쪽": "printer_right"}[side]:
        raise ResearchReviewChanged("Review the requested printer station before execution.")
    # The regular printer parser still resolves the number against the current fleet.
    if number and number not in re.findall(r"\d{3,}", printer.get("label", "")):
        return updates
    repeated = dict(current)
    if count:
        repeated[planning_schedule.TOTAL] = 1
    return _omit_exact_copies(updates, repeated)


def _without_supplied_repeats(message, updates, current):
    """A draft review can repeat saved fields. Resolve real edits separately from user text."""
    if not isinstance(updates, list):
        return updates
    repeated = dict(current)
    counts = re.findall(r"(?<![\d.−+\-])(\d+)\s*(?:런|회(?!차)|사이클|runs?\b)", message, re.I)
    if counts and set(counts) == {"1"}:
        repeated[planning_schedule.TOTAL] = 1
    return _omit_exact_copies(updates, repeated)


def _omit_exact_copies(updates, repeated):
    retained = []
    for row in updates:
        if (isinstance(row, dict) and set(row) == {"field", "value", "source_quote"}
                and isinstance(row["source_quote"], str) and row["source_quote"].strip()
                and isinstance(row["field"], str) and row["field"] in repeated
                and json.dumps(row["value"], sort_keys=True) == json.dumps(repeated[row["field"]], sort_keys=True)):
            continue
        retained.append(row)
    return retained


class ResearchReviewChanged(ValueError):
    """Execution consent no longer matches the inputs shown for review."""


def missing_inputs(values):
    request = values.get("geometry_request") if isinstance(values.get("geometry_request"), dict) else {}
    profile = values.get("design_profile_id")
    missing = [] if has_research_goal(values.get("goal")) else ["goal"]
    if values.get("existing_specimen") is True:
        if not values.get("specimen_size_mm"):
            missing.append("specimen_size_mm")
        return missing
    if not values.get("material"):
        missing.append("material")
    if not (values.get("specimen_size_mm") or request.get("specimen_size_mm") or profile):
        missing.append("specimen_size_mm")
    if values.get("specimen_series"):
        return missing
    if not (values.get("geometry_type") or values.get("experiment_domain") or request.get("geometry_id") or profile):
        missing.append("geometry_type or experiment_domain (either one, not both)")
    if not is_catalog_input(values) and "gyroid" in str(values.get("geometry_type") or values.get("experiment_domain") or "").lower():
        missing.extend(key for key in BOUNDS if values.get(key) is None)
    return missing


def validate_research_value(key, value, descriptor):
    """Shared value contract. Chat additionally checks each operator quote."""
    if type(value).__name__ != descriptor["type"] and not (descriptor["type"] == "float" and type(value) is int):
        raise ValueError("Invalid input type")
    if isinstance(value, str) and (not value.strip() or len(value) > 500):
        raise ValueError("Invalid input text")
    if type(value) in (int, float) and not math.isfinite(value):
        raise ValueError("Non-finite input")
    if descriptor.get("enum") and value not in descriptor["enum"]:
        raise ValueError("Unsupported input option")
    if key == "initial_design_size":
        validate_initial_design_size(value)
    if key in {"specimen_size_mm", "max_specimen_size_mm", "utm_fixture_limit_mm"}:
        if not isinstance(value, list) or len(value) != 3 or not all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in value):
            raise ValueError("Invalid dimensions")


def plain_message(value):
    """Reject internal envelopes in the public chat, rather than prettifying them."""
    if not isinstance(value, str) or not value.strip() or len(value) > 1800:
        raise ValueError("Expected a short conversational message")
    if any(marker in value for marker in ("```", "[Automatic test input]", '"constraints"', '"operation"')):
        raise ValueError("Internal payload is not a conversational message")
    if value.lstrip().startswith(("{", "[")) or re.search(r"(?m)^\s*(?:[-*#]|\d+[.)])\s", value):
        raise ValueError("Use plain conversational paragraphs")
    return value.strip()


class ResearchDialogue:
    """Session-scoped dialogue decisions; no bridge access or alternate pipeline."""

    def __init__(self, controller):
        self.controller = controller
        self.session_id = controller._planning_session_id
        self.pending = None
        self.language = None
        self.test_policy = {}
        self.test_bo_defaults = {}
        controller._research_dialogue = self

    def values(self):
        values = {}
        for block in self.controller._setup_store().snapshot()["blocks"]:
            if block["topic_key"].startswith(PREFIX):
                values.update(deepcopy(block["draft_values"]))
        return values

    def context(self):
        from app.device_capabilities import planning_review
        c = self.controller
        catalog = c._planning_setup_catalog()
        owners = catalog.describe(c._state, c._deps.agent_context)
        active = set(c._deps.agent_registry.names())
        graph_owners = {row["owner"] for row in owners} & active
        owners = [{k: row[k] for k in ("owner", "stage", "role", "availability")}
                  for row in owners if row["owner"] in active]
        modules = [{k: m.describe().get(k) for k in ("id", "agent_name", "capabilities", "contract_version")}
                   for m in c._deps.agent_registry.modules() if m.agent_name in graph_owners]
        return {"graph": {"id": catalog.graph_config.id, "label": catalog.graph_config.name},
                "owners": owners, "agent_packages": modules, **planning_review(c),
                "state": c._planning_state_context(),
                "availability_note": "Registered capabilities are not proof of connected or idle hardware. Only supplied fresh owner evidence can establish readiness."}

    def fields(self):
        """Use installed Design input names; never accept transport/approval flags."""
        c = self.controller
        try:
            agent = c._deps.agent_registry.get("design_agent")
            defaults = agent.DEFAULT_CONSTRAINTS
            geometries = list(agent.SUPPORTED_GEOMETRIES)
        except (KeyError, AttributeError):
            defaults, geometries = {}, []
        fields = {key: {"type": type(value).__name__} for key, value in defaults.items()}
        fields.update(goal={"type": "str"}, specimen_size_mm={"type": "list"},
                      geometry_type={"type": "str", "enum": geometries},
                      experiment_domain={"type": "str"}, objective_type={"type": "str"},
                      objective_direction={"type": "str", "enum": ["maximize", "minimize"]})
        fields["initial_design_size"] = {"type": "int", "description": "Number of initial LHS designs (at least 2)"}
        # Minimal controller admission fields remain valid in test-only registries.
        fields.setdefault("material", {"type": "str"})
        fields.update({key: {"type": "list", "description": "Continuous [lower, upper] bounds"} for key in BOUNDS})
        fields.pop("max_print_time_min", None)
        fields.pop("relative_density", None)
        fields.pop("relative_density_bounds", None)
        fields.update(catalog_input_fields(memory_root=c._paths.memory_root))
        fields.update(planning_schedule.FIELDS)
        fields["specimen_series"] = {
            "type": "list", "description": (
                "Ordered, fixed catalog specimens. One object per specimen. Each object is either "
                "{geometry_type, geometry_parameters, optional representation, resolution, orientation_deg, seed}, "
                "{geometry_request} or {design_profile_id, design_profile_revision}. "
                "Use the separately reviewed common specimen_size_mm and material for the full series.")}
        return fields

    def _model_fields(self, message, current):
        fields = self.fields()
        if planning_printer.mentions_bed(message) and not re.search(
                r"기종|슬라이서|프로필|모델|\b(?:model|slicer|profile)\b", message, re.I):
            for name in planning_printer.SLICER_FIELDS:
                fields.pop(name, None)
        return planning_context.relevant_fields(fields, message, current)

    def _updates(self, updates, message, intent, *, existing=False):
        if not isinstance(updates, list) or (updates and intent in {"question", "out_of_scope", "unclear"}):
            raise ValueError("A question cannot change experiment inputs")
        fields = EXISTING_INPUTS if existing else self.fields()
        planning = intent in {"plan_active_workflow", "change_setup", "confirm_pending", "start_run"}
        result = planning_printer.spoken(self.controller, message) if planning else {}
        for update in updates:
            if not isinstance(update, dict) or set(update) != {"field", "value", "source_quote"}:
                raise ValueError("Invalid input provenance")
            key, value, quote = update["field"], update["value"], update["source_quote"]
            if not isinstance(quote, str) or not quote.strip() or quote.casefold() not in message.casefold():
                raise ValueError("Input must be grounded in this operator message")
            if planning_printer.echoed_station(result.get(planning_printer.KEY, {}), key, value, quote):
                continue
            if key not in fields:
                raise ValueError("Input must be grounded in this operator message")
            validate_research_value(key, value, fields[key])
            if key in {"specimen_size_mm", "max_specimen_size_mm", "utm_fixture_limit_mm"}:
                if existing and not any(m[0].casefold() in quote.casefold() and list(map(float, m.groups())) == value
                                        for m in _SIZE_MM.finditer(message)):
                    raise ValueError("Existing specimen dimensions must match the supplied size")
            result[key] = value
        if existing:
            planning_printer.requested(self.controller, {**result, "existing_specimen": True})
            return result
        previous = self.values()
        if planning:
            choice = result.get(planning_printer.KEY, {})
            if choice.get("profile_id") and result.get(planning_schedule.WIDTH) == 1:
                # One named machine already selects its single route. The model
                # sometimes repeats this as a quantity even without a count unit.
                result.pop(planning_schedule.WIDTH)
            result.update(planning_schedule.spoken(message, result, paired=bool(choice.get("profiles"))))
            if choice.get("profile_id") and previous.get(planning_schedule.WIDTH) == 2:
                result.setdefault(planning_schedule.WIDTH, 1)
            if "initial_design_size" in result:
                validate_initial_design_size(result["initial_design_size"])
        merged = {**previous, **result}
        try:
            planning_schedule.requested({**previous, **self.test_bo_defaults, **result})
        except ValueError as exc:
            raise ResearchReviewChanged(str(exc)) from exc
        planning_printer.requested(self.controller, merged)
        if "design_profile_id" in result and "design_profile_revision" not in result:
            merged.pop("design_profile_revision", None)
        if "specimen_series" in merged:
            from workspaces.design.series import pin
            if "specimen_size_mm" in merged:
                series = pin(merged, self.controller._paths.memory_root)
                if "specimen_series" in result:
                    result["specimen_series"] = series["specimen_series"]
            elif not isinstance(merged["specimen_series"], list) or not 2 <= len(merged["specimen_series"]) <= 100:
                raise ValueError("Review the ordered list of catalog specimens.")
        elif is_catalog_input(merged):
            resolved = resolve_agent_inputs(merged, memory_root=self.controller._paths.memory_root)
            if "design_profile_id" in result:
                # Derived selection identity, not an inferred experiment variable.
                result["design_profile_revision"] = resolved["design_profile_revision"]
        else:
            parameter_space(result)
            validate_candidate(result)
        return result

    async def turn(self, message, *, intent, goal=None, constraints=None, scope=None, editing=False, profile_selection=None,
                   virtual_trigger=False, allocation=None, reply_to=None):
        c = self.controller
        # A new test selection replaces old session BO inputs. Accepted updates
        # below amend this selection, so only this request's chat wins over it.
        current = {**self.values(), **deepcopy(self.test_bo_defaults)}
        # Keep the specimen source local to this review. Never inherit a previous
        # fabrication profile, an automatic scenario or a client-supplied bypass.
        planning = intent in {"plan_active_workflow", "start_run"}
        supplied = planning and _existing_specimen(message)
        source = (self.pending or {}).get("request", {})
        prior = source.get("agreed_inputs", {})
        saved_review = intent == "review_saved_setup"
        if saved_review and (current != prior or missing_inputs(current)):
            return {"ok": False, "message": "Review the missing or changed setup inputs first.",
                    "session": c.planning_snapshot()}
        reuse = (planning and not (allocation or profile_selection or virtual_trigger or editing)
                 and _same_supplied_request(self.pending, message, reply_to, names_source=supplied))
        selected = supplied and not reuse
        existing = selected or reuse or (not planning and not profile_selection and prior.get("existing_specimen") is True)
        if selected:
            current = {"existing_specimen": True}
        elif existing:
            current = {k: current[k] for k in (*EXISTING_INPUTS, planning_trial.KEY, planning_printer.KEY) if k in current and k in prior}
        else:
            current.pop("existing_specimen", None)
        before = scope or c._planning_intake_scope()
        reference = build_reference_context(c._deps.agent_context, consumer="orchestrator_agent", query=message,
            include_private=True, run_id=c._state.run_id, loop_id=str(c._state.loop_count))
        allowed_actions = ["answer", "invite", "collect", "review", "decline"]
        if saved_review:
            allowed_actions = ["review", "answer"]
        elif intent == "question":
            allowed_actions = ["answer"] if self.pending else ["answer", "invite", "decline"]
        elif intent in {"unclear", "out_of_scope"}:
            allowed_actions = ["answer", "decline"]
        elif not editing and intent == "confirm_pending" and (self.pending or {}).get("purpose") == "run_review":
            allowed_actions.append("execute")
        if profile_selection or virtual_trigger:
            # Input selection never confirms a pending run.
            allowed_actions = ["collect", "review"]
        if supplied or reuse:
            allowed_actions = ["review", "decline"] if allocation else ["collect", "review", "decline"]
        if not editing and not missing_inputs(current) and (reuse or intent in {"confirm_pending", "change_setup"}):
            allowed_actions.remove("collect")
        packet = {"operation": "research_conversation", "message": message, "semantic_intent": intent,
            **({"selected_workspace_profile": profile_selection} if profile_selection else {}),
            "allowed_actions": allowed_actions,
            "admission_status": {"missing_inputs": missing_inputs(current),
                "instruction": "If missing_inputs is empty, research conditions are complete: review or answer, do not request optional fields. geometry_type and experiment_domain are alternatives."},
            "language": self.language, "pending": self.pending, "agreed_inputs": current, "editing_only": bool(editing),
            "selected_input": {k: editing[k] for k in ("block_id", "revision", "topic_key", "draft_values")} if editing else None,
            "input_contract": EXISTING_INPUTS if existing else self._model_fields(message, current),
            **({} if existing else {"gyroid_research_policy": POLICY}), "registered_context": self.context(),
            "conversation": c._planning_memory_context(limit=10, max_chars=500),
            "reference_only": reference["pack"], "selected_test_policy": self.test_policy,
            "selected_test_bo_defaults": deepcopy(self.test_bo_defaults),
            "policy": "Converse as AX4LAB's orchestrator, not as a form or a machine log. Determine the language from the user's messages and continue in it (ko/en); a greeting alone is bilingual. "
                "Answer in one or two short sentences (at most 90 words); do not repeatedly announce non-execution or repeat mode/readiness caveats. "
                "Explain the experiment enabled by the ACTIVE GRAPH as a whole, based on its owners and supplied knowledge. Agent packages are components, NOT separate experiment packages. "
                "Describe the experiment and principal equipment in everyday terms, not a catalog of software stages or internal identifiers. "
                "Distinguish an available workflow from live device readiness. Do not invent another package or claim connection readiness. "
                "For package questions answer briefly and optionally invite the researcher to plan that experiment (action invite). Agreement to that invitation begins condition collection, NOT execution. "
                "Action must match the answer: invite when asking whether to plan; collect when asking for values; review when asking whether to run; execute only on execution consent; answer for explanation without a new question. "
                "Example: available-package question -> action invite, answer briefly describes the available experiment and asks whether to plan, updates []. "
                "Example: yes to begin_planning -> action collect, ask the goal and material, updates []. "
                "Example: PLA in response to a material question -> action collect or review with an update {field:material,value:PLA,source_quote:PLA}. "
                "Ask one or two relevant questions at a time, dynamically based on the registered input contract and agreed_inputs. Do not assume saved defaults are the user's research choices. "
                "Only in an explicitly selected test scenario, selected_test_bo_defaults are the selected preset; user statements override them. Include the LHS count and both ranges in the run review when provided. "
                "For initial Design admission collect goal, material, specimen_size_mm, and geometry_type or experiment_domain. Use geometry_parameters with the installed geometry/representation variant for family-specific inputs. An explicitly selected design_profile_id supplies geometry and size; do not infer a profile. The legacy Gyroid BO path also needs both continuous ranges in gyroid_research_policy; a fixed geometry_request or geometry_parameters request does not. Catalog defaults are starting values, not optimized designs; disclose omitted defaults in review. Use specimen_series only for an explicit ordered list of fixed designs sharing one size and material. Include one entry per requested specimen, preserving explicit repeats. Ask for order or count if unclear. Use no other top-level shape or BO fields with specimen_series. Multi-family BO is not supported. A comparison or measurement objective is a valid goal, even without optimization. "
                "Preserve the exact objective as goal. Do not ask again if a comparison is requested. Omit resolution unless specified. When required inputs are present, REVIEW. Manufacturing review is separate from geometry generation. Do not ask again for accepted inputs. "
                "Extract updates only from actual statements in this message with exact source_quote; never fill unstated values. Questions never change values or authorize execution. "
                "Accept terse answers using the preceding question. Handle system questions mid-discussion and preserve the pending question/inputs. "
                "When required values are agreed, summarize them briefly and ask whether to execute (action review). Execute ONLY with a pending run_review and current execution consent, even if all values were supplied in a first start request. Planning consent never means execution. Editing_only forbids execution. "
                "Do not use JSON, code, internal key names, headers, bullets, emoji, asterisks, arrows or bracketed status tags in answer. Use short natural paragraphs. "
                "For planned QM100T speed, load range or end travel edits, review the labelled values in your answer. "
                "Their typed values are read directly from the operator text. Do not include requested_trial fields in updates. "
                "Keep total specimen count, initial LHS count and parallel printer count separate. "
                "Use exact source quotes including the unit or label. Only include explicit quantities. "
                "The total includes the LHS. Parallel printers overlap fabrication only. Never infer quantities from dimensions or station identifiers. "
                "A numbered printer is resolved locally against the registered fleet. Never put a bed number in printer_model or other updates. "
                "Do not request raw printer/bridge settings or fixed trigger keywords. Do not claim measurements, transfers, completed work, or tool execution. "
                "Return the structured response privately; answer alone is displayed.",
            "response_schema": {"action": "answer|invite|collect|review|execute|decline", "answer": "short natural reply",
                "language": "ko|en", "updates": [{"field": "input_contract key", "value": "typed value", "source_quote": "exact text from message"}]}}
        if existing:
            from app.workcell_review import existing_printer_target
            context = packet["registered_context"]
            if {"design_agent", "specimen_agent", "vision_agent", "manipulation_agent",
                "equipment_agent", "analysis_agent", "guardian_agent"} <= {r["owner"] for r in context["owners"]}:
                # Describe the installed handoff, not private device IDs or approval receipts.
                context["existing_specimen_intake"] = {
                    "supported_by_active_graph": True, "printing": False, "heating": False, "ejection": False,
                    "design_stl": "reference_only",
                    "post_print_action": "lower_bed", "specimen_count": 1,
                    "printer_selected_for_run": bool(existing_printer_target(c)),
                    "workcell_review_required": ["RS_transfer_fit", "CAS_empty_pan",
                                                  "QM100T_parameters", "removal_and_collection_area"],
                    "hardware_readiness": "not_established",
                }
            packet["admission_status"]["instruction"] = (
                "Test one already-made specimen without fabrication, printing, heating or automatic print ejection. "
                "An independently reviewed design-only Gyroid candidate may follow the test. Keep the supplied "
                "specimen measurement separate from LHS candidates and BO training data. A candidate does not "
                "authorize another print or test. Explain only the parts that the active graph cannot support. "
                "Only goal and the three measured dimensions in mm are required. "
                "A single compression test is a goal. Quote the complete size expression. "
                "When both are supplied or agreed, review unless confirming the pending run_review. "
                "Preserve the requested constraints, explain unsupported steps without substitutions, "
                "and do not ask for material, geometry, printer settings or BO ranges.")
            packet["policy"] = (
                "Continue in the operator's language (ko/en). Review an existing physical specimen using "
                "the active graph and its registered owners, not a new route. Follow admission_status. "
                "Design selects a reference design and generates its STL at the reviewed size. Do not infer "
                "the supplied specimen's material or internal geometry from this file. "
                "Workcell review is separate from capability. Do not infer device readiness. "
                "Use only grounded updates with exact source_quote. Do not claim hardware readiness, "
                "observation or execution. Action review summarizes the plan without starting anything. "
                "Ask only for missing required inputs with collect. Questions are answer only. "
                "Use execute only on fresh explicit execution consent for the pending run_review if allowed. "
                "Return exactly one JSON object matching response_schema. Write answer as one short "
                "paragraph of at most two sentences. No numbered steps, bullets, headings, markdown, "
                "internal keys or JSON inside answer. Keep goal short. specimen_size_mm is a numeric "
                "array of three values. Quote the original size including mm exactly.")
        if existing and "execute" in allowed_actions:
            packet["policy"] += (
                " For explicit confirmation of this unchanged run_review, use execute with updates []. "
                "One run is already agreed. Do not repeat agreed values. Questions or changes never execute.")
        if allocation:
            packet["scheduled_pickup"] = dict(label=allocation["choice"]["label"],
                station=allocation["choice"]["station"], ordinal=allocation["ordinal"])
            packet["policy"] += (" Review this single supplied specimen on the scheduled pickup printer. "
                                 "Use its label in your answer. The ordinal is not a specimen count.")
        planning_context.compact_series(packet)
        packet["policy"] += (
            " The host resolves numbered printers directly from the message, including changes. "
            "Acknowledge that selection in the answer. Omit requested_printer, profile_id and "
            "printer_model from updates for these numbers. A bed number is never a specimen count. "
            "For QM100T, labelled instrument values in mm/min, mm travel and kgf range are collected "
            "by the workcell review. Do not put them in updates or infer permission from them. "
            "A material name such as PLA suffices. Save it as material when stated for new prints. "
            "Do not ask for a grade, supplier or other optional clarification. Distinguish external dimensions "
            "from strut diameter and wall thickness in geometry parameters."
        )
        if virtual_trigger:
            input_revision = c._test_input_revision
            packet["policy"] += (
                " This first human virtual-test command supplies research conditions. Extract every explicit "
                "input with its exact source_quote. Do not introduce preset values as user inputs. "
                "Collect missing conditions or review if complete. No automatic answers have been generated yet.")
        reason_code = "dialogue_response"
        try:
            mark_reference_delivered(c._deps.agent_context, reference)
            for attempt in range(2):
                # Use the same provider-scoped JSON budget as intake, not the short
                # greeting budget. Never propagate this context into the run task.
                backend = c._deps.agent_context.active_backend
                with (primary_planning_backend(backend) if backend in {"vllm", "openai"}
                      else nullcontext()):
                    response, _ = await c._complete_live_planning_prompt(prompt=json.dumps(packet, ensure_ascii=False))
                try:
                    decision = json.loads(response.text)
                    if supplied and isinstance(decision, dict) and decision.get("action") in allowed_actions:
                        plain_message(decision.get("answer"))
                except ValueError:
                    if not supplied or attempt or before != c._planning_intake_scope():
                        raise
                    packet["correction"] = {"reason": "Return complete JSON with a short answer in one plain "
                                            "paragraph. No lists. Preserve exact source quotes and allowed_actions."}
                    continue
                if not isinstance(decision, dict) or decision.get("action") in allowed_actions or attempt:
                    break
                # Correct the model decision before recording messages or values;
                # never translate a planning request into execution ourselves.
                packet["correction"] = {"rejected_action": decision.get("action"),
                    "reason": "Choose only from allowed_actions. Execution requires current execution consent. Questions cannot advance planning. Completed inputs do not require optional fields. If execution is unavailable, review agreed conditions and ask for approval instead; never say a run has started."}
            if not isinstance(decision, dict):
                raise ValueError("Invalid dialogue response")
            if set(decision) != {"action", "answer", "language", "updates"} or decision["language"] not in {"ko", "en"}:
                raise ValueError("Invalid dialogue response")
            action = decision["action"]
            if action not in {"answer", "invite", "collect", "review", "execute", "decline"}:
                raise ValueError("Invalid dialogue action")
            answer = plain_message(decision["answer"])
            if intent == "question" and action == "answer":
                answer = planning_context.series_readback(message, self.pending, decision["language"]) or answer
            reason_code = "dialogue_inputs"
            proposed = decision["updates"]
            if saved_review and action in {"answer", "review"}:
                if isinstance(proposed, list):
                    proposed = _omit_exact_copies(proposed, current)
                if proposed != []:
                    raise ResearchReviewChanged("Open the loaded plan without changing its inputs.")
                # Keep the explicit review request even when the model only describes it.
                if action == "answer":
                    action = "review"
                    answer = ("불러온 실험 계획을 검토할 수 있습니다." if decision["language"] == "ko"
                              else "The loaded experiment plan is ready for review.")
            if (action == "execute" and "execute" in allowed_actions and existing
                    and reply_to and reply_to == self.pending["pending_id"] and current == prior):
                proposed = _without_review_echoes(message, proposed, current)
            elif action == "review" and reuse and current == prior:
                proposed = _without_supplied_repeats(message, proposed, current)
            if profile_selection:
                if not isinstance(proposed, list) or any(
                    not isinstance(update, dict) or update.get("field") not in profile_selection
                    or update.get("value") != profile_selection[update["field"]] for update in proposed
                ):
                    raise ValueError("Workspace selection only accepts the submitted profile revision")
                proposed = [{"field": key, "value": value, "source_quote": message}
                            for key, value in profile_selection.items()]
            read_only = action in {"answer", "decline", "invite"}
            trial = {}
            if action in {"collect", "review", "execute"} and not editing and not profile_selection:
                trial = planning_trial.spoken(message)
                proposed = planning_trial.filter_matching_echoes(proposed, message, trial)
            updates = self._updates(proposed, message, "question" if read_only else intent, existing=existing)
            if virtual_trigger:
                from app.test_scenario import cited_lengths
                if existing or not cited_lengths(message, proposed, updates):
                    raise ResearchReviewChanged("Review your original specimen measurements before automatic Test Mode.")
            if trial:
                updates[planning_trial.KEY] = {**planning_trial.requested(current), **trial}
                planning_trial.requested({**current, **updates})
            if selected:
                updates["existing_specimen"] = True
            if allocation and action == "review":
                named = updates.get(planning_printer.KEY)
                if (not selected or named not in (None, {"policy": "auto"}, allocation["choice"])
                        or updates.get("specimen_size_mm") != allocation["reference"]["request"]["size"]):
                    raise ResearchReviewChanged("Review the scheduled printer and the same supplied specimen size.")
                updates[planning_printer.KEY] = deepcopy(allocation["choice"])
            if editing and not set(updates) <= set(editing["draft_values"]):
                raise ValueError("Edit only the selected research input")
            reason_code = "dialogue_decision"
            pending = self.pending
            if action == "execute" and (editing or not (intent == "confirm_pending" and pending and pending["purpose"] == "run_review")):
                raise ValueError("No current execution consent")
            if action not in allowed_actions:
                raise ValueError("Action does not match the current conversation state")
            if action in {"collect", "review"} and intent == "question":
                raise ValueError("Questions do not advance input collection")
            if intent == "question" and pending and action != "answer":
                raise ValueError("A question must preserve the pending research decision")
            if intent in {"unclear", "out_of_scope"} and action not in {"answer", "decline"}:
                raise ValueError("No actionable research request")
            if before != c._planning_intake_scope():
                raise ValueError("Conversation scope changed")
            reason_code = "dialogue_review"
            merged = {**current, **updates}
            if c._test_scenario.is_submitting() and any(
                    merged.get(key) != value for key, value in c._test_scenario.operator_inputs.items()):
                raise ResearchReviewChanged("Review the original inputs in Chat. An automatic reply changed the requested experiment.")
            if action in {"review", "execute"}:
                admitted = reviewed_constraints(constraints, merged, self.test_policy)
                # Pin the reviewed total before hashing and recheck it at consent.
                # An automatic test reply may repeat the preset, never resize a run.
                if self.test_policy.get("test_mode_autofill") and planning_schedule.TOTAL in admitted:
                    requested = admitted[planning_schedule.TOTAL]
                    if c._test_scenario.is_submitting() and requested != self.test_policy.get("test_total_cycles"):
                        raise ResearchReviewChanged("Review the requested specimen count in Chat before changing the test budget.")
                    admitted["test_total_cycles"] = requested
            confirmation = None
            if action == "execute":
                from app.scientific_review import verify_displayed_plan
                reviewed = pending["request"]["review"]
                verify_displayed_plan(reviewed)
                confirmation = reviewed["identity"].get("measurement_plan_sha256")
            if confirmation and reviewed["identity"]["measurement_status"] == "hold":
                raise ResearchReviewChanged("Measurement requirements are on hold. Request a new review after correction.")
            if action == "execute" and (merged != pending["request"].get("agreed_inputs")
                    or research_review(c, merged, admitted, include_route=False) != pending["request"].get("review", {}).get("identity")):
                # Consent covers the reviewed values, including edits made in another tab.
                raise ResearchReviewChanged("Research inputs, setup or route changed. Request a new review before execution.")
            workcell_inputs = {}
            if action == "execute" and not confirmation and not c._is_planning_test_spec(admitted):
                try:
                    workcell_inputs = await workcell_review.for_execution(c, pending, admitted)
                except workcell_review.PrinterMotionUnavailable:
                    raise
                except ValueError as exc:
                    raise ResearchReviewChanged(str(exc)) from exc
                if before != c._planning_intake_scope():
                    raise ResearchReviewChanged("Setup changed during workcell review. Review again.")
            # Automatic operator prose is model output, not authority to change
            # the scenario's objective. Reject drift before writing Setup/admission.
            driver = c._test_scenario
            if driver.is_submitting() and "goal" in updates:
                from utils.research_objective import uses_sea
                if uses_sea({}, getattr(driver, "goal", "")) and not uses_sea({}, updates["goal"]):
                    raise ValueError("Automatic test reply changed the SEA research objective")
            if "specimen_series" in merged:
                if "specimen_size_mm" in merged:
                    from workspaces.design.series import pin
                    pin(merged, c._paths.memory_root)
            elif is_catalog_input(merged):
                resolve_agent_inputs(merged, memory_root=c._paths.memory_root)
            else:
                parameter_space(merged)
                validate_candidate(merged)
            if action in {"execute", "review"} and missing_inputs(merged):
                raise ValueError("Required research inputs are missing")
            if confirmation and reviewed.get("confirmed_measurement_sha256") == confirmation:
                planning_recovery.verify_measurement_confirmation(c, pending)
                return {"ok": True, "status": "measurement_plan_confirmed", "session": c.planning_snapshot()}
            reason_code = "dialogue_record"
            persist = planning_recovery.start_turn(self, consuming=action == "execute" and not confirmation)
            if confirmation and not persist:
                raise ResearchReviewChanged("A recoverable idle review is required before confirming a measurement plan.")
            if confirmation:
                answer = ("측정 계획을 확인했습니다. 수집 작업은 별도 실행 승인이 필요합니다." if decision["language"] == "ko" else
                          "Measurement plan confirmed. Acquisition requires a separate execution approval.")
            self.language = decision["language"]
            for key, value in updates.items():
                store = c._setup_store()
                block = store.ensure_block(PREFIX + key, c._deps.orchestrator_agent_name, {key: None})["block"]
                if block["draft_values"].get(key) != value:
                    store.propose(block["block_id"], block["revision"], {key: value}, str(uuid4()))
            self.test_bo_defaults.update({key: deepcopy(value) for key, value in updates.items()
                                          if key in self.test_bo_defaults})
            recorded_entry = c._record_planning_message({"role": "operator", "content": message, "conversation_input": True,
                "goal": merged.get("goal"), "constraints": {k:v for k,v in updates.items() if k != "goal"}})
            if action in {"invite", "collect", "review"}:
                purpose = {"invite": "begin_planning", "collect": "provide_inputs", "review": "run_review"}[action]
                request = {"agreed_inputs": deepcopy(merged)}
                if allocation:
                    request["supplied_schedule"] = deepcopy(allocation["reference"])
                elif existing and not selected and "supplied_schedule" in source:
                    request["supplied_schedule"] = deepcopy(source["supplied_schedule"])
                if (saved_review or (existing and not selected)) and source.get("saved_setup_id"):
                    request["saved_setup_id"] = source["saved_setup_id"]
                if action == "review":
                    request["review"] = research_review(c, merged, admitted, include_route=True)
                # The workcell revision includes pending_id. Regenerate it for
                # changed inputs, route, allocation or setup, never for prose alone.
                unchanged = ((saved_review or (existing and not selected)) and action == "review" and pending
                             and pending["purpose"] == "run_review" and request == source)
                if not unchanged:
                    self.pending = {"kind": "conversation", "pending_id": str(uuid4()), "purpose": purpose,
                        "description": answer, "request": request}
            elif action == "decline":
                self.pending = None
            # A system question/answer retains the prior pending request unchanged.
            committed_scope = c._planning_intake_scope()
            record_reference_use(c._deps.agent_context, reference, answer, citation_ids=[])
            await c._append_planning_message({"role": "orchestrator", "content": answer,
                "model": response.model, "ok": True, "requires_design_inputs": action == "collect"})
            await c.emit_runtime_event(event_type="planning_setup_changed", message="Conversation inputs updated.",
                payload={"setup": c._planning_setup_projection()})
            if persist:
                try:
                    if confirmation:
                        if research_review(c, merged, admitted, include_route=False) != reviewed["identity"]:
                            raise ResearchReviewChanged("Measurement evidence changed during confirmation. Request a new review.")
                        # Only a completed conversation checkpoint may carry the planning receipt.
                        reviewed["confirmed_measurement_sha256"] = confirmation
                    planning_recovery.finish_turn(self, consumed=action == "execute" and not confirmation)
                except (OSError, ValueError, RuntimeError):
                    if confirmation:
                        reviewed.pop("confirmed_measurement_sha256", None)
                    raise
        except (ValueError, TypeError, KeyError, RuntimeError) as exc:
            if isinstance(exc, workcell_review.PrinterMotionUnavailable):
                reason_code = exc.code
            self.last_error = {"reason": str(exc), "reason_code": reason_code}
            # Only fixed stage names reach the transcript for unknown exceptions.
            failure = f"Could not complete this conversation turn. [{reason_code}]"
            if isinstance(exc, workcell_review.PrinterMotionUnavailable):
                failure = exc.explanation
            if isinstance(exc, ResearchReviewChanged):
                failure = str(exc)
            if isinstance(exc, (planning_trial.TrialReview, planning_printer.PrinterReview)):
                failure = str(exc)
            if isinstance(exc, SamplingReview):
                failure = exc.guidance(decision.get("language", self.language))
            if self.session_id == c._planning_session_id:
                if "recorded_entry" not in locals():
                    c._record_planning_message({"role": "operator", "content": message, "conversation_input": True})
                await c._append_planning_message({"role": "orchestrator", "content": failure, "ok": False})
            return {"ok": False, "message": failure,
                    "error_type": type(exc).__name__, "reason_code": reason_code, "session": c.planning_snapshot()}
        if confirmation:
            return {"ok": True, "status": "measurement_plan_confirmed", "message": answer, "session": c.planning_snapshot()}
        if action == "execute" or virtual_trigger:
            if (committed_scope != c._planning_intake_scope()
                    or (virtual_trigger and input_revision != c._test_input_revision)):
                return {"ok": False, "message": "Request changed before execution; review the current conversation."}
            if virtual_trigger:
                return {"ok": True, "operator_inputs": deepcopy(updates)}
            self.pending = None
            return await c._planning_message_locked(message=message, goal=merged.get("goal") or goal,
                constraints=admitted, session_id=c._planning_session_id,
                intake={"intent": "start_run"}, research_identity=pending["request"]["review"]["identity"],
                **({"workcell_inputs": workcell_inputs} if workcell_inputs else {}),
                intake_scope=c._planning_intake_scope(), recorded_entry=recorded_entry)
        return {"ok": True, "message": answer, "session": c.planning_snapshot()}


def dialogue_for(controller):
    current = getattr(controller, "_research_dialogue", None)
    if current is None or current.session_id != controller._planning_session_id:
        current = ResearchDialogue(controller)
    return current
