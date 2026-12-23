"""Resume verified Live measurements through the end of the planned experiment."""
import asyncio
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import stat

from app import compression_recovery as cr
from app.run_recovery import FinalReviewTools, PostprocessingTools, equipment_archive, claim_recovery, run_directory
from app.resume_routing import _guardian_resume_hold
from orchestrator.state import Mode, OrchestratorState, Stage
from utils.utm_clear_cycle import current_clear, clearance_missing, matches


def require(ok):
    if not ok:
        raise ValueError("Analysis requires the unchanged, verified post-disposal checkpoint.")


def _check(snapshot, plan, root, rid):
    run = run_directory(root, rid, exact_child=True)
    folder = run / 'recovery'
    s = OrchestratorState.model_validate(snapshot['state'])
    cr.idle(s)
    m, spec = s.run_metadata, s.current_experiment_spec
    require(s.mode == Mode.LIVE and s.stage == Stage.ANALYSIS and s.is_paused and s.run_id == rid
            and not snapshot['is_running'] and not plan['is_planning_busy'] and not spec.get('dry_run')
            and not folder.is_symlink() and not (folder/'qm_analysis.claim').exists()
            and Path(plan['transcript_path']).resolve().parent == cr._transcript_folder(root, rid, snapshot['state'], plan)
            and not any(m.get(k) for k in ('active_safety_sources', 'approval_blocked_stage', 'qm_analysis',
                        'orchestrator_pending_handoff', 'orchestrator_waiting_entry', 'specimen_pipeline')))
    loop = run / 'runtime/loops' / f'loop-{s.loop_count+1:06d}'
    for name in ('analysis_agent', 'knowledge_agent', 'bo_agent'):
        owner = s.agent_status.get(name)
        require(not (owner and owner.loop_id == s.loop_count) and not any((loop/name).glob('attempt-*')))
    incoming = m['orchestrator_incoming_handoff']
    require(incoming['stage'] == 'analysis' and incoming['run_id'] == rid and incoming['loop'] == s.loop_count)
    gate = m['guardian_gates'][-1]
    require(gate['experiment_id'] == s.experiment_id and gate['run_id'] == rid and gate['loop_id'] == s.loop_count
            and gate['stage'] == 'vision' and gate['phase'] == 'post' and gate['decision'] == 'allow'
            and cr.GuardianAgent._resolve_graph_gate_pressure(s)['status'] != 'fail')
    claim = folder/'platen_return.claim' if (folder/'platen_return.claim').exists() else folder/'qm_disposal.claim'
    proof = cr.read(claim)['proof']
    review = m['qm_disposal']
    clear = current_clear(s)
    release = m['fixture_release']
    require(matches(s, proof) and matches(s, release) and release['released'] is True
            and review['status'] == 'returned' and review['verified'] is True and review['decision'] == 'disposal_verified'
            and not review.get('error') and review['session_id'] == proof['session_id'] == clear['session_id']
            and proof['test_no'] == spec['qm100t_trial']['test_no'] and proof['task'] == spec['removal']
            and proof['transfer_id'] == m['mtc_execution']['robot_run_id']
            and clear['success'] is True and clear['state'] == 'done' and not clearance_missing(s))
    removal = m['mtc_clear_execution']
    receipt = removal['receipt']
    require(receipt['status'] == 'SUCCEEDED' and receipt['plan_only'] is False and receipt['execution_target'] == 'physical'
            and receipt['utm_removal'] == clear['removal_evidence']
            and receipt['robot_run_id'] == removal['robot_run_id'] == clear['removal_evidence']['robot_run_id']
            and removal['research']['experiment_id'] == s.experiment_id)
    vision = sorted((loop/'vision_agent').glob('attempt-*/result.json'))[-1]
    record = cr.read(vision)
    require(record['status'] == 'completed' and record['data']['requested_next_stage'] == 'analysis'
            and record['data']['utm_clear_execution'] == clear
            and record['data']['utm_verification_2']['record'] == m['utm_verifications']['verification_2'])
    result, data = equipment_archive(root, rid)
    export = data['raw_data_export']
    source = Path(export['path'])
    require(matches(s, export) and export['validated'] is True and source.is_file() and source.resolve() == source
            and source.is_relative_to(run.parent.parent/'artifacts') and source.suffix.lower() == '.csv'
            and cr.digest(source) == export['sha256'] == proof['csv_sha256'] == m['equipment_handoff']['sha256']
            and m['equipment_handoff']['ready_for_analysis'] is True and m['equipment_result']['status'] == 'verified_complete'
            and proof['workflow'] == data['equipment_workflow_execution_id'] == m['qm_result_review']['workflow']
            and m['qm_result_review']['model_accepted'] is True
            and export == m['equipment_agent_payload']['raw_data_export']
            and all(data[k] == m[k] == m['equipment_agent_payload'][k] and matches(s, m[k])
                    for k in ('equipment_result','equipment_handoff','utm_data_ready')))
    paths = [claim, result, vision, *cr.paths(run, plan)]
    return s, [cr.digest(f) for f in paths]


def save(snapshot, plan, root, rid):
    _, files = _check(snapshot, plan, root, rid)
    body = dict(schema='qm_analysis.v1', snapshot=snapshot, plan=plan, files=files)
    claim_recovery(run_directory(root, rid, exact_child=True), 'qm_analysis.json',
                   dict(body=body, digest=cr._digest(body)))


def load(root, memory, rid):
    path = run_directory(root, rid, exact_child=True)/'recovery/qm_analysis.json'
    require(path.resolve() == path and stat.S_IMODE(path.stat().st_mode) == 0o600)
    envelope = cr.read(path)
    body = envelope['body']
    require(body['schema'] == 'qm_analysis.v1' and envelope['digest'] == cr._digest(body))
    s, files = _check(body['snapshot'], body['plan'], root, rid)
    require(files == body['files'])
    return s, body['plan']


async def restore(c, rid):
    cr.inactive(c)
    require(c._state.stage == Stage.IDLE)
    state, plan = load(c._deps.run_root, None, rid)
    cr.inactive(c)
    require(c._state.stage == Stage.IDLE)
    cr.install_session(c, state, plan)
    return dict(ok=True, status='held', run_id=rid, actuation_performed=False)


async def resume(c):
    return await resume_postprocessing(c, Stage.ANALYSIS, load)


async def resume_postprocessing(c, stage, loader):
    """On the final planned cycle, let the graph finish its remaining reviews."""
    from app.saved_runs import ERRORS
    require(stage in (Stage.ANALYSIS, Stage.KNOWLEDGE, Stage.BO))
    key = f"qm_{stage.value}"
    async with c._error_resume_lock:
        s = c._state
        rid = s.run_id
        root = c._deps.run_root
        try:
            if rejection := await c._plc_service_start_rejection():
                return rejection
            saved, _ = await asyncio.to_thread(loader, root, None, rid)
            revision = None
            if stage == Stage.KNOWLEDGE:
                from app import qm_analysis_quality
                revision = await asyncio.to_thread(qm_analysis_quality.prepare, saved, Path(root))
            spec = deepcopy(s.current_experiment_spec)
            total = c._planning_cycle_limit(spec)
            require(c._state is s and s == saved and s.stage == stage and not _guardian_resume_hold(c) and not c._active_safety_sources()
                    and not c._planning_handoff_active() and not c._planning_request_lock.locked()
                    and not c.snapshot()['is_running'] and not c._is_planning_test_spec(spec)
                    and total == s.run_metadata['planning_cycle_contract']['total_cycles'])
            cycle = s.loop_count + 1
            final_cycle = cycle == total
            claim_recovery(run_directory(root, rid, exact_child=True), key + '.claim',
                           dict(run_id=rid, loop_id=s.loop_count, sha256=s.run_metadata['equipment_handoff']['sha256']))
        except ERRORS as exc:
            return dict(ok=False, status='blocked', run_id=rid, message=str(exc))

        async def perform():
            context = c._deps.agent_context
            review = {}
            finished = False
            try:
                require(c._state is s and s == saved and not c._active_safety_sources() and not _guardian_resume_hold(c))
                tools = FinalReviewTools if final_cycle else PostprocessingTools
                c._deps.agent_context = replace(context, tools=tools(context.tools))
                s.run_metadata[key] = review
                review['status'] = 'submitted'
                if revision is not None:
                    review["quality_review"] = qm_analysis_quality.apply(s, revision)
                    await c._emit_control_event("qm_analysis.quality_review", "Verified planned endpoint.",
                                                dict(review["quality_review"]))
                    require(c._state is s and not c._active_safety_sources() and not _guardian_resume_hold(c))
                s.is_paused = False
                # Only the ordinary graph can complete the cycle and record Guardian's decision.
                boundary = {} if final_cycle else {f"pause_after_{stage.value}": True}
                result = await c._run_planning_loop_tail(
                    spec, cycle_index=cycle, total_cycles=total, resume_stage=stage, **boundary)
                review['decision'] = result['decision']
                finished = (final_cycle and result.get('ok') is True and s.stage == Stage.COMPLETE
                            and s.loop_count == total and not s.is_paused
                            and (result['decision'] == 'continue' or result.get('planned_final_stop') is True))
            except Exception as exc:
                review['error'] = f'{type(exc).__name__}: {exc}'
            finally:
                c._deps.agent_context = context
                if c._state is s:
                    s.is_paused = not finished
                    review['status'] = 'returned'
                    s.run_metadata[key] = review
                    await c._emit_control_event(key + '.returned', f'{stage.value.title()} continuation returned.', dict(review))
        c._set_planning_handoff_task(asyncio.create_task(perform()))
        return dict(ok=True, status='postprocessing' if final_cycle else stage.value + '_only', run_id=rid)
