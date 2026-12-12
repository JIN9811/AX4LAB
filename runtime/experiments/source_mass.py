"""Bind received CAS evidence to an immutable reviewed specimen and SEA protocol."""
from pathlib import Path

from experiments.disconnected_lab import sea
from orchestrator.approval_binding import fingerprint
from utils.equipment_runtime_service import EquipmentRuntimeService


def scope(state, ctx, compiled):
    run_root = getattr(getattr(ctx, 'paths', None), 'run_root', None)
    if run_root is None:
        raise ValueError('A scoped Run archive is required for source-bound SEA')
    root = Path(run_root) / state.run_id
    context = sea.source_context(root, state, compiled)
    saved = state.run_metadata.get('reviewed_run') or {}
    approval = (state.run_metadata.get('runtime_approvals') or {}).get('reviewed_run') or {}
    if (approval.get('status') != 'approved' or saved.get('status') != 'claimed'
            or approval.get('approval_id') != saved.get('approval_id')
            or approval.get('binding', {}).get('contract_digest') != saved.get('contract_digest')
            or saved.get('run_id') != state.run_id or saved.get('experiment_id') != state.experiment_id
            or saved.get('session_id') != state.active_session_id
            or saved.get('objective_hash') != compiled.objective_hash
            or saved.get('source_context_digest') != fingerprint(context)
            or saved.get('specimen_digest') != fingerprint(state.current_experiment_spec)
            or saved.get('setup_digest') != fingerprint(state.run_metadata.get('experimental_setup_snapshot'))):
        raise ValueError('CAS mass requires the unchanged approved Run, Setup, Objective and final Design')
    window = state.current_experiment_spec.get('cas_measurement_window')
    identity = {'run_id': state.run_id, 'experiment_id': state.experiment_id,
                'specimen_id': state.current_experiment_spec.get('specimen_id'), 'loop_count': state.loop_count}
    if (not isinstance(window, dict) or set(window) != set(identity) | {'selection'}
            or {k: window.get(k) for k in identity} != identity or type(window['loop_count']) is not int):
        raise ValueError('Fresh CAS tare/gross selection for this exact Run and specimen is required')
    return root, context, {'identity': identity, 'source_context_digest': fingerprint(context),
                           'contract_digest': saved['contract_digest'], 'selection': window['selection']}


def matching_transfer(execution, identity, mass):
    """Link matching gross frames only. The reviewed CAS receipt owns the net mass."""
    if not isinstance(execution, dict) or mass.get('source') != 'received':
        return None
    run = execution.get('receipt') or {}
    research = run.get('research') or {}
    if (not run.get('robot_run_id') or run['robot_run_id'] != execution.get('robot_run_id')
            or run.get('mode') != 'planning' or run.get('plan_only') or run.get('status') != 'SUCCEEDED'
            or research.get('target') != 'physical' or research.get('loop_id') != f"loop-{identity['loop_count']}"
            or any(research.get(k) != identity[k] for k in ('run_id', 'experiment_id', 'specimen_id'))):
        return None
    selection = mass['selection']
    for sample in (run.get('measurements') or {}).values():
        if (sample.get('measurement_state') == 'measured' and sample.get('job_id')
                and sample.get('weight_sequences') == selection['gross']
                and all(sample.get('scale_' + key) == selection[key] for key in ('profile_id', 'session_id', 'revision'))):
            return {**{k: run[k] for k in ('robot_run_id', 'task_id', 'revision', 'xml_sha256')},
                    'job_id': sample['job_id'], 'gross_sequences': selection['gross']}
    return None


def received_mass(state, ctx, compiled):
    root, context, binding = scope(state, ctx, compiled)
    runtime = ctx.tools.resource('equipment_runtime')
    if not isinstance(runtime, EquipmentRuntimeService):
        raise ValueError('Canonical equipment evidence store is unavailable')
    reference = state.run_metadata.get('analysis_mass_receipt')
    if reference:
        record = runtime.get(reference)
    else:
        existing_owner = ctx.tools.resource('serial.existing_owner')
        owner = existing_owner() if callable(existing_owner) else None
        if owner is None:
            raise ValueError('Existing CAS owner is unavailable; Analysis never connects a device')
        mass = owner.mass_window(binding['selection'])
        if state.mode.value != 'live':
            mass['source'] = 'synthetic'
        identity = binding['identity']
        record = runtime.begin(sequence_id='cas-mass:' + fingerprint(binding),
            **{k: identity[k] for k in ('run_id', 'experiment_id', 'specimen_id')},
            profile_id=binding['selection']['profile_id'], mode=state.mode.value,
            worker={'worker_id': 'serial.received_mass'},
            execution_ref={'type': 'program', 'program_id': 'cas.received_mass.v1'}, metadata=binding)
        if not record.get('idempotent'):
            for prior, following in [('RESOLVING', 'PREFLIGHT'), ('PREFLIGHT', 'EXECUTING'), ('EXECUTING', 'VERIFYING')]:
                record = runtime.transition(record['execution_id'], following, expected_lifecycle=prior)
            record = runtime.transition(record['execution_id'], 'COMPLETED', expected_lifecycle='VERIFYING',
                raw_result=mass, completion={'status': 'verified_received_mass', 'sha256': fingerprint(mass)},
                evidence=[{'kind': 'received_mass', 'sha256': fingerprint(mass)}])
    # A partial receipt is never resumed automatically, even though this reader sends nothing.
    if (record.get('lifecycle') != 'COMPLETED' or record.get('metadata') != binding
            or record.get('completion', {}).get('status') != 'verified_received_mass'
            or record.get('completion', {}).get('sha256') != fingerprint(record.get('raw_result'))):
        raise ValueError('CAS evidence is incomplete, changed or foreign; reconcile without replay')
    mass = record['raw_result']
    if mass.get('selection') != binding['selection'] or mass.get('unit') != 'kg' or sea.number(mass.get('net_kg')) <= 0:
        raise ValueError('Invalid source-specific CAS mass receipt')
    state.run_metadata['analysis_mass_receipt'] = record['execution_id']
    transfer = matching_transfer(state.run_metadata.get('mtc_execution'), binding['identity'], mass)
    return {'context': context, 'binding': binding, 'mass': mass, 'execution_id': record['execution_id'],
            'transfer': transfer,
            'sha256': record['completion']['sha256'], 'root': root}


def curve_evidence(receipt, source_meta, equipment_result, runtime):
    """Use the original unit-bearing CSV; inline curves cannot replace its evidence."""
    from experiments.disconnected_lab.provenance import record_bytes
    import hashlib
    identity = receipt['binding']['identity']
    if (any(equipment_result.get(k) != identity[k] for k in ('run_id', 'specimen_id'))
            or type(equipment_result.get('loop_id')) is not int or equipment_result['loop_id'] != identity['loop_count']
            or equipment_result.get('status') != 'verified_complete' or equipment_result.get('ok') is not True):
        raise ValueError('UTM completion does not belong to this Run, specimen and cycle')
    execution = runtime.get(equipment_result.get('execution_id', ''))
    if (execution.get('lifecycle') != 'COMPLETED'
            or any(execution.get('identity', {}).get(k) != identity[k] for k in ('run_id', 'specimen_id'))
            or execution.get('identity', {}).get('sequence_id') != equipment_result.get('sequence_id')
            or execution.get('completion', {}).get('status') != 'worker_acknowledged'):
        raise ValueError('UTM completion receipt is missing, foreign or outcome unknown')
    if execution.get('mode') == 'virtual' and (equipment_result.get('mode') != 'simulator'
            or equipment_result.get('synthetic') is not True or equipment_result.get('actuation_performed') is not False):
        raise ValueError('A virtual UTM receipt cannot become measured evidence')
    path = Path(source_meta.get('path') or '')
    artifact = equipment_result.get('data_integrity') or {}
    if artifact.get('local_path') != str(path) or equipment_result.get('result_file') != str(path):
        raise ValueError('UTM raw path differs from the bridge artifact')
    try:
        relative = path.relative_to(receipt['root'])
    except ValueError as exc:
        raise ValueError('SEA needs an original CSV inside this Run archive') from exc
    checksum = hashlib.sha256(record_bytes(receipt['root'], relative)).hexdigest()
    if artifact.get('sha256') != checksum:
        raise ValueError('Original UTM CSV changed after bridge completion')
    curve = sea.source_curve(receipt['root'], {'path': relative.as_posix(), 'sha256': checksum}, 'utm')
    work = sea.loading_work(curve, receipt['context']['sea']['interval_mm'][1])
    return curve, checksum, work
