"""Admit sealed scientific reviews to the existing Run loop in disconnected tests."""
import asyncio
import os
from pathlib import Path

from pydantic import BaseModel, Field

from orchestrator.approval_binding import fingerprint, graph_config_digest, pending_module_gate
from orchestrator.state import Mode, Stage
from graphs.schema import GraphConfig


class ReviewedPlanRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    session_id: str = Field(min_length=1, max_length=192)
    review_digest: str = Field(pattern=r'^[0-9a-f]{64}$')
    approval_id: str | None = Field(default=None, min_length=1, max_length=192)
    package_id: str | None = Field(default=None, pattern=r'^exp_[a-f0-9]{24}_v[1-9][0-9]{0,8}$')


def _boundary(controller):
    from tools.repository_layout.sandbox import require_boundary
    state = controller._state
    if os.environ.get('AX4LAB_DISCONNECTED_LAB') != '1' or state.mode != Mode.TEST:
        raise ValueError('Reviewed Run admission is limited to the disconnected test boundary.')
    require_boundary()
    task = getattr(controller, '_run_task', None)
    if (state.stage != Stage.IDLE or state.loop_count or state.experiment_evaluations
            or controller._planning_handoff_active() or task and not task.done()):
        raise ValueError('This exact Run is no longer at its unused idle boundary.')
    if (state.is_paused or controller._active_safety_sources() or any(getattr(state, key) for key in
            ('stop_requested', 'safe_stop_requested', 'emergency_stop_requested'))):
        raise ValueError('Resolve existing safety or pause state before reviewing execution.')
    for key, record in (state.run_metadata.get('runtime_approvals') or {}).items():
        if key != 'reviewed_run' and record.get('status') != 'approved':
            raise ValueError('Another execution or Guardian approval is unresolved.')
    from app.resume_routing import _guardian_resume_hold
    hold = _guardian_resume_hold(controller)
    if hold:
        raise ValueError(hold)
    if controller._research_goal_rejection():
        raise ValueError('A defined research goal is required by the existing Run contract.')



def _matches_owner_value(key, value, values, bo_space):
    from utils.gyroid_contract import BOUNDS, parameter_space, validate_candidate

    choices = [fields[key] for fields in (values, values.get('geometry_request') or {}) if key in fields]
    if any(fingerprint(item) != fingerprint(value) for item in choices):
        return False
    parameter = BOUNDS.get(key, key)
    if parameter not in BOUNDS.values() or parameter not in bo_space:
        return bool(choices)
    domain = bo_space[parameter]
    # Approved BO bounds and fixed values have different meanings even with the same unit.
    if key in BOUNDS:
        selected = parameter_space({key: value}).get(parameter)
        return selected is not None and selected == parameter_space({key: domain}).get(parameter)
    validate_candidate({parameter: value})
    if not isinstance(domain, list) or len(domain) != 1:
        return False
    validate_candidate({parameter: domain[0]})
    return domain[0] == value


def _setup(controller, inputs):
    state = controller._state
    store = controller._setup_store()
    snapshot = state.run_metadata.get('experimental_setup_snapshot') or {}
    current = store.snapshot()
    if (snapshot.get('run_id') != state.run_id or snapshot.get('revision') != current['revision']
            or snapshot.get('admission', {}).get('status') != 'admitted'):
        raise ValueError('This Run needs the exact already-applied approved Setup snapshot.')
    from app.planning_dialogue import PREFIX
    values, receipts, dialogue_values, bo_space = {}, [], {}, {}

    catalog = controller._planning_setup_catalog()
    for block in current['blocks']:
        if block['topic_key'].startswith(PREFIX):
            key = block['topic_key'][len(PREFIX):]
            proposed = block.get('draft_values') or {}
            # A conversation records intent. Independent applied owner receipts below must corroborate it.
            if (block['owners'] != [controller._deps.orchestrator_agent_name] or set(proposed) != {key}
                    or proposed[key] is None or block.get('receipts') or block.get('confirmed_proposal_id')):
                raise ValueError('Conversation input needs an independent reviewed Setup.')
            dialogue_values[key] = proposed[key]
            continue
        if block.get('current_draft_proposal_id') or not block.get('confirmed_proposal_id'):
            raise ValueError('Unconfirmed Setup values cannot enter a Run.')
        proposal = store.proposal(block['confirmed_proposal_id'])
        if proposal.get('status') != 'confirmed' or proposal.get('validation', {}).get('status') != 'valid':
            raise ValueError('The Setup confirmation is no longer valid.')
        saved = next((row for row in snapshot.get('blocks', []) if row['block_id'] == block['block_id']), {})
        if (saved.get('receipts') != block['receipts'] or not block['receipts']
                or set(block['receipts']) != set(block['owners']) or block['application_status'] != 'applied'):
            raise ValueError('Setup receipts are absent, changed or incomplete.')
        for owner, receipt in block['receipts'].items():
            expected = proposal['validation']['changes'].get(owner)
            observed = catalog.readback(owner, state)
            if (receipt.get('run_id') != state.run_id or receipt.get('status') != 'applied'
                    or not expected or receipt.get('expected') != expected or receipt.get('readback') != expected
                    or not isinstance(observed, dict) or {k: observed.get(k) for k in expected} != expected):
                raise ValueError('Setup owner readback no longer matches the approved values.')
            for key, value in expected.items():
                if key in values and values[key] != value:
                    raise ValueError('Conflicting owner values need a new Setup review.')
                values[key] = value
            if owner == 'bo_agent' and isinstance(expected.get('parameter_space'), dict):
                bo_space = expected['parameter_space']
            receipts.append(receipt['request_id'])
    selected = inputs.get('setup') or {}
    if not selected or not receipts:
        raise ValueError('Typed numerical Setup and current applied receipts are required.')
    for fields in (dialogue_values, selected):
        for key, value in fields.items():
            if not _matches_owner_value(key, value, values, bo_space):
                raise ValueError(f'Reviewed Setup field is not backed by approved owner values: {key}')
    return {'revision': current['revision'], 'snapshot_digest': fingerprint(snapshot),
            'values': selected, 'receipts': sorted(receipts)}


def _modules_digest(controller, graph):
    from graphs import load_module_config
    from utils.runtime_paths import _resolve_reference
    root = controller._active_graph_module_root()
    ids = sorted({node.module_id for node in graph.nodes if node.module_id})
    return fingerprint({name: load_module_config(_resolve_reference(f'{name}/module.yaml', root)).model_dump(mode='json')
                        for name in ids})


def _recheck_measurement(controller, requirements):
    if not isinstance(requirements, dict) or not requirements:
        raise ValueError('Missing reviewed measurement requirements.')
    from app.scientific_preflight import recheck
    from app.main import existing_serial_owner, _equipment_profile_state
    recheck(controller, requirements, existing_serial_owner, _equipment_profile_state)



def _source_context(controller, compiled):
    from experiments.disconnected_lab import sea
    if sea.METRIC not in compiled.validation.metric_ids:
        return None
    return sea.source_context(Path(controller._logger_bundle.run_dir), controller._state, compiled)


def check_started(controller):
    """Recheck the accepted inputs before constructing any execution handler."""
    from tools.repository_layout.sandbox import require_boundary
    state = controller._state
    saved = state.run_metadata['reviewed_run']
    require_boundary()
    from app.resume_routing import _guardian_resume_hold
    if _guardian_resume_hold(controller):
        raise ValueError('Guardian state changed before loop entry; reconcile without replay.')
    requirements_digest = saved.get('measurement_requirements_digest')
    if not requirements_digest:
        raise ValueError('Missing measurement evidence before loop entry; review again.')
    from app.scientific_review import measurement_plan
    current = measurement_plan(controller, controller._active_graph_config(), {})
    if (not current or current.get('holds')
            or fingerprint(current.get('requirements')) != requirements_digest):
        raise ValueError('Measurement readiness changed before loop entry; review again.')
    _recheck_measurement(controller, current['requirements'])
    approved = (state.run_metadata.get('runtime_approvals') or {}).get('reviewed_run') or {}
    values = {key: value for block in state.run_metadata.get('experimental_setup_snapshot', {}).get('blocks', [])
              for key, value in block.get('effective_values', {}).items()}
    try:
        _setup(controller, {'setup': values})
    except (ValueError, KeyError, RuntimeError) as exc:
        raise ValueError('Approved Setup changed before loop entry; reconcile without replay.') from exc
    service = controller._deps.agent_context.tools.resource('objective.service')
    active = service.store.load_binding(state.run_id)
    compiled = service.approved_definition(active.objective_id, active.version) if active else None
    if (os.environ.get('AX4LAB_DISCONNECTED_LAB') != '1' or state.mode != Mode.TEST
            or state.stage != Stage.IDLE or state.loop_count or state.experiment_evaluations
            or approved.get('status') != 'approved' or approved.get('approval_id') != saved['approval_id']
            or approved.get('binding', {}).get('contract_digest') != saved['contract_digest']
            or state.experiment_id != saved['experiment_id']
            or state.is_paused or controller._active_safety_sources()
            or any(getattr(state, k) for k in ('stop_requested', 'safe_stop_requested', 'emergency_stop_requested'))
            or compiled is None or compiled.objective_hash != saved['objective_hash']
            or active.objective_hash != saved['objective_hash']
            or state.run_id != saved['run_id'] or state.active_session_id != saved['session_id']
            or state.active_goal != saved['goal']
            or fingerprint(state.current_experiment_spec) != saved['specimen_digest']
            or fingerprint(state.current_experiment_objective) != saved['legacy_objective_digest']
            or fingerprint(state.run_metadata.get('experimental_setup_snapshot')) != saved['setup_digest']
            or controller._setup_store().revision() != saved['setup_revision']
            or graph_config_digest(controller._active_graph_config()) != saved['graph_digest']
            or _modules_digest(controller, controller._active_graph_config()) != saved['modules_digest']):
        raise ValueError('Approved Run inputs changed before loop entry; reconcile without replay.')
    if fingerprint(_source_context(controller, compiled)) != saved['source_context_digest']:
        raise ValueError('Approved Design or loading interval changed before loop entry; review again.')


def reviewed_route(controller, request, *, draft_only=False, package_draft=False):
    from app.route_authoring import environment_digest, inventory, verify_draft
    from app.route_conversation import current
    from app.inverse_route import verify_scope, _effective_parent
    from app.planning_dialogue import dialogue_for
    from graphs.authored_binding import materialize_review
    from graphs.review_catalog import module_ids
    if not draft_only:
        _boundary(controller)
    state = controller._state
    if request.session_id != controller._planning_session_id or request.session_id != state.active_session_id:
        raise ValueError('The review does not belong to the current Run session.')
    pending = controller._planning_pending_request()
    if (pending or {}).get("request", {}).get("edit_question"):
        raise ValueError("Answer the current route question before requesting execution review.")
    draft = current(pending)
    if not draft:
        raise ValueError('No current reviewed plan is available.')
    verify_draft(draft)
    if (draft['digest'] != request.review_digest or draft['run_id'] != state.run_id
            or draft['session_id'] != request.session_id or draft.get('objective_holds') or draft.get('protocol_holds')):
        raise ValueError('The requested review is stale, foreign or held.')
    record = draft.get('inverse_design') or {}
    if record.get('input_contract_version') != 5 or not draft.get('authored_graph'):
        raise ValueError('An independently authored, compiled current review is required.')
    registry = controller._deps.agent_registry
    if record.get('author_agent') != controller._deps.orchestrator_agent_name or record['author_agent'] not in registry.active_names():
        raise ValueError('The reviewing owner is no longer active.')
    _, environment, _ = inventory(controller, include_measurement_plan=not draft_only)
    environment = dict(environment)
    # Keep execution evidence on the backend. The existing review seal already covers its plan hash.
    measurement = environment.pop('execution_measurement_plan', None)
    if draft['environment'] != environment_digest(environment) or draft['setup_revision'] != controller._setup_store().revision():
        raise ValueError('Environment or Setup changed after review.')
    inputs = verify_scope(controller, draft, environment, dialogue_for(controller).values())
    candidate = _effective_parent(draft, record['author_agent'])
    base = controller._active_graph_config()
    if request.package_id or (draft_only and package_draft):
        from app.experiment_library import project_stages
        base = project_stages(base, draft['authored_graph'])
    native = materialize_review(base, candidate, inputs,
        review_digest=draft['digest'], agent_names=registry.names(),
        module_ids=module_ids(controller._paths.runtime_root / 'graphs/modules'))
    if native['operation_holds']:
        raise ValueError('Operation-level dispatch is not bound to the installed handler.')
    if request.package_id:
        from app.experiment_library import match_review
        native = match_review(request, native)
    if not draft_only:
        objective = environment.get('objective') or {}
        if (not isinstance(measurement, dict) or measurement.get('sha256') != objective.get('sha256')
                or not measurement.get('requirements')):
            raise ValueError('Current measurement requirements do not match the reviewed Objective.')
        environment['objective'] = {**objective, 'requirements': measurement['requirements']}
    return draft, inputs, native, environment, candidate


def contract(controller, request):
    from agents.analysis.research_protocols import PROTOCOLS
    from objectives.service import ObjectiveService
    draft, inputs, native, environment, candidate = reviewed_route(controller, request)
    state = controller._state
    service = controller._deps.agent_context.tools.resource('objective.service')
    if not isinstance(service, ObjectiveService):
        raise ValueError('The Objective service is unavailable.')
    active = service.store.load_binding(state.run_id)
    if active is None:
        raise ValueError('An approved active Objective is required for this Run.')
    compiled = service.approved_definition(active.objective_id, active.version)
    current_objective = environment.get('objective') or {}
    if (compiled.objective_hash != active.objective_hash or current_objective.get('objective_hash') != active.objective_hash
            or current_objective.get('holds') or not current_objective.get('sha256')):
        raise ValueError('The active Objective or current measurement readiness differs from the review.')
    requirements = current_objective.get('requirements')
    _recheck_measurement(controller, requirements)
    endpoints = candidate.protocol.endpoints
    if len(endpoints) != len(compiled.validation.metric_ids) or {e.metric for e in endpoints} != set(compiled.validation.metric_ids):
        raise ValueError('Every Objective and hard-constraint metric needs an exact reviewed endpoint.')
    protocols = []
    selectors = compiled.spec.metadata.get('experimental_protocols') or {}
    for endpoint in endpoints:
        metric = compiled.registry.get(endpoint.metric)
        protocol = PROTOCOLS.get(endpoint.metric)
        if (protocol is None or endpoint.unit != metric.unit or endpoint.unit != protocol.unit
                or endpoint.method != protocol.method or selectors.get(endpoint.metric) != protocol.method):
            raise ValueError('Metric units or measurement protocol differ from the approved Objective.')
        protocols.append({'metric': endpoint.metric, 'unit': metric.unit,
                          'parameters': protocol.parameters(compiled.spec), 'requires': list(protocol.requires)})
    setup = _setup(controller, inputs)
    objective = {'objective_id': active.objective_id, 'version': active.version,
                 'objective_hash': active.objective_hash, 'direction': compiled.spec.direction,
                 'expression': compiled.spec.expression, 'constraints': compiled.spec.constraints}
    body = {'schema': 'ax4lab.reviewed_run.v1', 'run_id': state.run_id, 'experiment_id': state.experiment_id,
            'session_id': state.active_session_id, 'mode': state.mode.value, 'goal': state.active_goal,
            'review_digest': draft['digest'], 'graph_digest': native['graph_digest'],
            'inputs_digest': fingerprint(inputs), 'setup': setup, 'objective': objective, 'protocols': protocols,
            'specimen_digest': fingerprint(state.current_experiment_spec),
            'legacy_objective_digest': fingerprint(state.current_experiment_objective),
            'measurement_digest': current_objective['sha256'],
            'source_context': _source_context(controller, compiled),
            'measurement_requirements_digest': fingerprint(requirements),
            'modules_digest': _modules_digest(controller, GraphConfig.model_validate(native['graph']))}
    return body, native


def resolution(controller, record):
    """Re-check the same authority at the existing approval endpoint."""
    try:
        body, _ = contract(controller, ReviewedPlanRequest.model_validate(record['request']))
        if fingerprint(body) != record.get('binding', {}).get('contract_digest'):
            raise ValueError('Reviewed numerical inputs or route changed; obtain a new approval.')
    except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
        return str(exc)
    return ''


async def start(controller, req, *, graph_id=None):
    from fastapi import HTTPException
    from graphs.schema import load_graph_config
    from app.main import _graph_config_digest, _require_ide_revision
    from graphs.version_store import GraphVersionStore
    from app.run_recovery import claim_recovery
    try:
        if req.mode != 'test' or req.backend is not None or req.fault != 'none' or req.fault_stage or req.goal is not None:
            raise ValueError('Reviewed Run requests cannot override mode, goal, backend or faults.')
        body, native = contract(controller, req.reviewed_plan)
        graph = GraphConfig.model_validate(native['graph'])
        if req.expected_graph_digest is not None or req.expected_module_digests is not None:
            _require_ide_revision(graph, req)
        if graph_id is not None and graph_id != graph.id:
            raise ValueError('The requested graph differs from the reviewed handler contract.')
        root = Path(controller._logger_bundle.run_dir)
        if (root / 'recovery/reviewed-run-claim.json').exists():
            raise ValueError('This Run was already claimed; reconcile its outcome without replay.')
        approvals = controller._state.run_metadata.setdefault('runtime_approvals', {})
        binding = {'contract_digest': fingerprint(body), 'run_id': body['run_id'],
                   'session_id': body['session_id'], 'review_digest': body['review_digest']}
        existing = approvals.get('reviewed_run')
        if req.reviewed_plan.approval_id is None:
            if existing and existing.get('binding') == binding and existing.get('status') != 'pending':
                raise ValueError('Use the explicit current approval receipt; resolved gates are not replayed.')
            if not existing or existing.get('binding') != binding:
                existing = pending_module_gate(binding, stage='idle', gate_key='reviewed_run',
                    title='Review exact plan, Setup and Objective for disconnected Run',
                    reason='Separate execution approval is required.', safety_class='disconnected_test')
                existing['source'] = 'reviewed_plan'
                existing['request'] = req.reviewed_plan.model_dump(exclude_none=True)
                approvals['reviewed_run'] = existing
                await controller.emit_runtime_event(event_type='approval.requested',
                    message=existing['title'], payload=existing)
            return {'ok': False, 'status': 'awaiting_approval', 'approval_id': existing['approval_id'], 'contract': body}
        if (not existing or existing.get('approval_id') != req.reviewed_plan.approval_id
                or existing.get('status') != 'approved' or existing.get('binding') != binding):
            raise ValueError('No separate approval matches this exact Run contract.')
        module_root = controller._active_graph_module_root()
        source_path = controller._active_graph_config_path or controller._paths.runtime_root / 'graphs/configs/atr_closed_loop.yaml'
        version = GraphVersionStore(Path(source_path), root / 'graph_versions').save_version(
            graph.id, native['graph'], reason='approved_disconnected_review', author='runtime_api')
        if graph_config_digest(load_graph_config(version['path'])) != body['graph_digest']:
            raise ValueError('The detached executable graph differs from its approved digest.')
        # This existing exclusive, fsynced claim is made before task creation. A crash
        # anywhere after it requires reconciliation, even if no handler was reached.
        claim_recovery(root, 'reviewed-run-claim.json', {**binding, 'approval_id': existing['approval_id'],
                       'graph_digest': body['graph_digest'], 'version_id': version['version_id']})
        controller._reviewed_graph_module_root = module_root
        controller._active_graph_config_path = Path(version['path'])
        controller._active_graph_id = graph.id
        controller._state.run_metadata['runtime_graph'] = {
            'graph_id': graph.id, 'config_path': version['path'], 'primary': graph.id == 'atr_closed_loop',
            'graph_hash': (_graph_config_digest(graph)
                           if req.reviewed_plan.package_id else body['graph_digest']), 'graph_version': graph.version,
            'graph_version_id': version['version_id'], 'graph_version_path': version['path']}
        controller._owner_catalog_run_id = None
        controller._state.run_metadata['reviewed_run'] = {**binding, 'approval_id': existing['approval_id'],
                                                        'status': 'claimed', 'graph_digest': body['graph_digest'],
            'objective_hash': body['objective']['objective_hash'], 'setup_digest': body['setup']['snapshot_digest'],
            'setup_revision': body['setup']['revision'], 'source_context_digest': fingerprint(body['source_context']), **{k: body[k] for k in
                ('modules_digest', 'specimen_digest', 'legacy_objective_digest', 'goal', 'experiment_id', 'measurement_requirements_digest')}}
        controller._run_task = asyncio.create_task(controller._run_live_or_test())
        return {'ok': True, 'status': 'started', 'run_id': body['run_id'],
                'approval_id': existing['approval_id'], 'contract_digest': binding['contract_digest']}
    except FileExistsError as exc:
        raise HTTPException(409, 'This Run was already claimed; reconcile without replay.') from exc
    except OSError as exc:
        raise HTTPException(409, 'Run admission persistence failed; reconcile without replay.') from exc
    except (ValueError, KeyError, TypeError, RuntimeError) as exc:
        raise HTTPException(409, str(exc)) from exc
