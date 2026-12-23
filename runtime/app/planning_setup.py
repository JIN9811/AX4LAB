"""Graph-derived setup views and bounded draft proposals; no execution authority."""
from copy import deepcopy
import hashlib
import json
from uuid import uuid4

from agents.core.orchestrator.decision import decide_orchestration
from orchestrator.experimental_setup import SetupConflict, SetupValidationError
from orchestrator.setup_application import SetupApplication
from graphs import load_module_config


def _numerical_offer(field, value, observed):
    """Expand only reviewed numerical keys; preserve other current owner values."""
    import math
    def finite(x):
        return type(x) in (int, float) and math.isfinite(x)
    unit = field.get('unit')
    if isinstance(unit, str) and unit.strip():
        if not finite(value):
            raise SetupValidationError('Only finite numerical settings can be proposed')
        return value, unit
    units = field.get('units')
    if field.get('type') != 'object' or not isinstance(units, dict) or not units:
        return None
    if (not isinstance(value, dict) or not value or not isinstance(observed, dict)
            or set(value) - set(units) or set(value) - set(observed)):
        raise SetupValidationError('Numerical keys need current owner values and declared units')
    for key, quantity in value.items():
        numbers = quantity if isinstance(quantity, list) else [quantity]
        if (not 1 <= len(numbers) <= 2 or not all(finite(n) for n in numbers)
                or not isinstance(units[key], str) or not units[key].strip()):
            raise SetupValidationError('Expected finite fixed values or bounds in declared units')
    return {**deepcopy(observed), **deepcopy(value)}, {key: units[key] for key in value}


def propose_reviewed(controller, action):
    """Offer only unit-declared owner settings; confirmation remains a separate action."""
    from app.reviewed_run import ReviewedPlanRequest, reviewed_route
    from orchestrator.approval_binding import fingerprint
    if set(action) != {'action', 'session_id', 'review_digest'}:
        raise SetupValidationError('Unexpected reviewed Setup fields')
    ref = ReviewedPlanRequest(session_id=action['session_id'], review_digest=action['review_digest'])
    draft, inputs, native, _, _ = reviewed_route(controller, ref, draft_only=True, package_draft=True)
    from graphs import GraphConfig
    from agents.core.orchestrator.capabilities import OwnerCatalog
    graph = GraphConfig.model_validate(native["graph"])
    values = inputs.get('setup') or {}
    catalog = OwnerCatalog(controller._deps.agent_registry, graph, graph_root=controller._active_graph_module_root()).snapshot()
    state, store = controller._state, controller._setup_store()
    selected = []
    for row in catalog.describe(state, None):
        descriptor = row.get('setup') or {}
        if not descriptor.get('write_enabled'):
            continue
        observed = catalog.readback(row['owner'], state)
        if not isinstance(observed, dict):
            raise SetupValidationError('Owner readback is unavailable')
        for field in descriptor.get('fields', []):
            name = field['field']
            if name not in values:
                continue
            offer = _numerical_offer(field, values[name], observed.get(name))
            if offer is None:
                continue
            value, units = offer
            check = catalog.validate(row['owner'], {name: value}, state)
            if check['values'].get(name) != value:
                raise SetupValidationError('Owner normalization requires a separate scoped review')
            selected.append((row['owner'], field, value, observed.get(name), units))
    if not selected or len(selected) > 8 or len({x[1]['id'] for x in selected}) != len(selected):
        raise SetupValidationError('No unambiguous unit-declared numerical owner settings are available')
    # Validate the complete proposed set before writing any draft. The existing
    # next_run contract is deliberately not reinterpreted as an apply-now action.
    if store.revision() != draft['setup_revision']:
        raise SetupConflict('Setup changed during proposal validation')
    proposals = []
    for owner, field, value, observed, units in selected:
        block = store.ensure_block(field['id'], owner, {field['id']: observed})
        request_id = 'route-setup:' + fingerprint([draft['digest'], field['id']])
        proposed = store.propose(block['block_id'], block['block_revision'], {field['id']: value}, request_id)
        source = {'review_digest': draft['digest'], 'inputs_digest': fingerprint(inputs),
                  'values_digest': fingerprint({field['id']: value}), 'units': {field['id']: units}}
        result = store.record_validation(proposed['proposal_id'], proposed['block_revision'],
                                        {'status': 'requires_confirmation', 'source': source})
        proposals.append(result)
    return {'ok': True, 'status': 'draft_only', 'target': 'next_run', 'proposals': proposals,
            'run_id': state.run_id, 'session_id': state.active_session_id}


def planning_decision_settings(catalog, owner):
    """Use the graph-linked Orchestrator budget and existing model route timeout."""
    for row in catalog.describe(None, None):
        if row["owner"] == owner and row.get("module_id"):
            path = catalog.graph_root / row["module_id"] / "module.yaml"
            if path.is_file():
                module = load_module_config(path).model_dump(mode="json", exclude_none=True)
                if str(module.get("handler") or "").strip() == f"agent.{owner}":
                    return deepcopy(module.get("decision_settings", {}))
    return {}


def project_setup(store, catalog, state, ctx, *, initialize=True):
    owners = catalog.describe(state, ctx)
    descriptors = {}
    unknown_readbacks = set()
    for row in owners:
        descriptor = row["setup"]
        if descriptor.get("write_enabled"):
            descriptors[row["owner"]] = descriptor
    if initialize:
        for owner, descriptor in descriptors.items():
            try:
                observed = catalog.readback(owner, state)
            except Exception:
                observed = None
            if not isinstance(observed, dict):
                unknown_readbacks.add(owner)
                observed = {}
            for field in descriptor.get("fields", []):
                if field.get("review_only"):
                    continue
                store.ensure_block(field["id"], owner, {field["id"]: observed.get(field["field"])})
    snapshot = store.snapshot()
    for block in snapshot["blocks"]:
        fields = [field for owner in block["owners"] for field in descriptors.get(owner, {}).get("fields", [])
                  if field["id"] in block["draft_values"] or field["id"] == block["topic_key"]]
        block.update(active=bool(fields) and all(owner in descriptors for owner in block["owners"]),
                     fields=fields, target="next_run")
        block["editable"] = block["active"] and not any(f.get("review_only") for f in fields)
        if any(owner in unknown_readbacks for owner in block["owners"]):
            block["readback_status"] = "unknown"
    snapshot.update(schema="experimental_setup.v1", owners=owners)
    snapshot["projection_id"] = hashlib.sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest()
    return snapshot


async def propose_from_chat(*, store, catalog, projection, state, ctx, message, scope, current_scope, settings, block_id=None):
    """Only declared next-run draft writes, guarded before and after model/tool awaits."""
    blocks = {b["block_id"]: b for b in projection["blocks"] if b["editable"]
              and (block_id is None or b["block_id"] == block_id)}
    expected_revision = store.snapshot()["revision"]
    expected_pending = deepcopy(scope["pending"])

    def checked_scope():
        current = current_scope()
        # The synchronous store mutation below is our one admitted effect. All
        # unrelated revisions and runtime scope changes still invalidate decisions.
        if store.snapshot()["revision"] == expected_revision:
            current["setup_revision"] = scope["setup_revision"]
            if current["pending"] == expected_pending:
                current["pending"] = deepcopy(scope["pending"])
        return current

    async def propose(arguments):
        nonlocal expected_revision, expected_pending
        if checked_scope() != scope:
            raise SetupConflict("Setup request scope changed")
        block = blocks[arguments["block_id"]]
        changes = arguments["changes"]
        if not changes or not set(changes) <= {field["id"] for field in block["fields"]}:
            raise SetupValidationError("Undeclared setup field")
        values = {**block["draft_values"], **changes}
        application = SetupApplication(store, catalog)
        owner_changes, _, bindings = application._split({"values": values}, block, state)
        # Validation is side-effect-free. Keep original draft values so owner
        # normalization still requires its separate explicit confirmation.
        normalized, warnings = application._validate(owner_changes, state)
        if checked_scope() != scope:
            raise SetupConflict("Setup request scope changed during owner validation")
        # A repeated edit must not replace the pending question or reopen a
        # valid confirmation. Defaults, stale decisions and past runs still
        # need a fresh proposal, even if their displayed values happen to match.
        if values == block["draft_values"] and arguments["revision"] == block["revision"]:
            draft = block.get("current_draft_proposal_id")
            if draft:
                return {"status": "unchanged", "proposal_id": draft,
                        "reason": "The existing draft already contains these values."}
            confirmed = block.get("confirmed_proposal_id")
            if (confirmed and block["application_status"] == "scheduled"
                    and block.get("validation_status") == "valid" and values == block["confirmed_values"]):
                validation = store.proposal(confirmed).get("validation", {})
                if (validation.get("origin_run_id") == state.run_id and validation.get("bindings") == bindings
                        and validation.get("changes") == normalized == owner_changes
                        and validation.get("warnings") == warnings
                        and validation.get("dependencies") == application._dependencies(block, projection)):
                    return {"status": "unchanged", "proposal_id": confirmed,
                            "reason": "These values are already confirmed for the next run."}
        result = store.propose(block["block_id"], arguments["revision"],
                               values, str(uuid4()))
        expected_revision = result["revision"]
        expected_pending = current_scope()["pending"]
        return result

    async def defer(arguments):
        return {"status": "deferred", "reason": arguments["condition"]}

    # The model needs editable values and their complete field constraints, not
    # the UI's unrelated owner graph, event history or execution presentation.
    # Store/scope validation still uses the full original projection above.
    proposal_evidence = {
        "schema": projection["schema"], "revision": projection["revision"],
        "projection_id": projection["projection_id"],
        "blocks": [{key: deepcopy(block[key]) for key in (
            "block_id", "revision", "topic_key", "owners", "draft_values", "fields", "target")}
            for block in blocks.values()],
    }
    if block_id and blocks.get(block_id, {}).get("topic_key") == "bo.parameter_space" and getattr(ctx, "paths", None):
        from workspaces.design.setup_domain import edit_context
        profile = edit_context(message, ctx.paths.memory_root)
        if profile is not None:
            proposal_evidence["catalog_profile"] = profile
    decision = await decide_orchestration(state, ctx, context={"scope": deepcopy(scope),
        "current_scope": checked_scope, "settings": settings,
        "request": {"message": message, "target": "next_run", "instruction":
            "Propose a draft only; never confirm or execute. Use only declared fields, enum values, and nested parameter keys in the current setup. For unsupported settings use defer and explain; do not invent nested keys or return an intake classification."},
        "evidence": {"chat:request": {"message": message, "setup": proposal_evidence}},
        "setup_blocks": {key: {"revision": b["revision"], "fields": [f["id"] for f in b["fields"]]} for key, b in blocks.items()}},
        handlers={"propose_setup_change": propose, "defer": defer})
    if decision["status"] == "proposed" and decision["effect"].get("status") == "unchanged":
        decision.update(status="unchanged", reason=decision["effect"]["reason"])
    return decision
