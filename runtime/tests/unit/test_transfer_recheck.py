"""No bridge, network or actuator. Check the Equipment entry before any graph step."""
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from app.control.loop_tail import PlanningLoopTail
from orchestrator.state import Mode, OrchestratorState, Stage


def controller(root):
    state = OrchestratorState(run_id="trial", experiment_id="experiment", stage=Stage.EQUIPMENT, mode=Mode.LIVE)
    state.current_experiment_spec = {"specimen_id": "piece", "equipment_agentic_confirm_execute": True}
    return NS(_state=state, _is_planning_test_spec=lambda _:False, _planning_stage_label=lambda s:s.value,
              _planning_tail_stages=lambda _:set(Stage), _append_planning_message=AsyncMock(),
              _active_safety_sources=lambda:[], _deps=NS(run_root=root, agent_context=NS(paths=NS(memory_root=root))))


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["confirmed", "reserved", "claimed", "submitted", "verified"])
async def test_invalid_return_cannot_enter_equipment(tmp_path, status):
    c = controller(tmp_path)
    s = c._state
    s.run_metadata["scene_retry"] = dict(observation_return_proof="b"*64, status=status)
    step = AsyncMock()
    c._new_execution_run_loop = lambda **kwargs: NS(step=step)
    result = await PlanningLoopTail._run_planning_loop_tail(
        c, s.current_experiment_spec, resume_stage=Stage.EQUIPMENT, pause_after_equipment=True)
    step.assert_not_awaited()
    assert s.is_paused and not result["ok"] and result["decision"] == "transfer_review_required"


def continued(root):
    """An isolated workcell with a sealed weight, two owner archives and one superseded transfer."""
    import time
    from agents.core.orchestrator.error_recovery import evidence
    from app import transfer_recheck as tr
    from utils.utm_clear_cycle import scope

    c = controller(root)
    s = c._state
    m, spec = s.run_metadata, s.current_experiment_spec
    run = root / s.run_id
    (run / "recovery").mkdir(parents=True)
    scale = dict(profile_id="scale", revision=1, session_id="new")
    task = dict(task_id=sorted(tr.transfer_mass.WEIGH)[0], target="physical", revision=1, mode="planning")
    spec.update(cas_scale=scale, mtc_task=task, specimen_size_mm=[50]*3, equipment_profile_id="utm")
    params = dict(x_mm=50., y_mm=50., z_mm=50., speed_mm_min=50., end_displacement_mm=35., load_range_kgf=2000)
    spec["qm100t_trial"] = tr.planned_trial(s, spec, dict(profile_id="utm", parameters=params, confirmed=True,
                                                         flow_digest="a"*64))
    m["specimen_result"] = dict(specimen_id="piece", print_job_id="published")
    source, final, approval, proof = "b"*32, "c"*32, "d"*32, "e"*64
    session = "first-" + approval
    research = dict(run_id=s.run_id, loop_id="loop-0", experiment_id=s.experiment_id,
                    specimen_id="piece", print_job_id="published")
    prior = dict(status="FAILED", research=research, mtc_task=task, robot_run_id=source,
                 receipt=dict(id=source, status="FAILED", xml_sha256="xml", error="No acquisition"))
    base = dict(run_id=s.run_id, loop_id=0, experiment_id=s.experiment_id, phase="post", stage="manipulation",
                agent="manipulation_agent", audit_log=dict(agent_attempt=dict(specimen_id="piece",task_id=task["task_id"])))
    failed = dict(base, created_at="2020", gate_id="old", decision="block", reason_code="AGENT_RESULT_FAILED",
                  alarms=[dict(reason_code="AGENT_RESULT_FAILED", severity="blocking", source_path="payload"),
                          dict(reason_code="MTC_EXECUTION_INCOMPLETE", severity="blocking",
                               source_path="payload.manipulation", message="No acquisition")])
    m["guardian_gates"] = [failed]
    m["guardian_recovery_wait"] = dict(scope(s), status="waiting", action="recover",
                                             graph_gate_pressure=tr.GuardianAgent._resolve_graph_gate_pressure(s))
    old = s.model_copy(deep=True)
    old.stage, old.is_paused = Stage.GUARDIAN, True
    old.current_experiment_spec["cas_scale"]["session_id"] = "prior"
    old.run_metadata.update(vision_operator_intervention=dict(placement_id="prior"), mtc_execution=prior,
                            manipulation_result=dict(session_id="first"))
    proposal = dict(status="reviewed", owner="orchestrator_agent", action="reobserve", tool="route_failure",
                    evidence=evidence(old, failed), call_id="choice", capability=dict(
                        proof=proof, source=source, operation="reobserve", owner="vision_agent"))
    doc = dict(schema="return_review.v1", snapshot=dict(state=old.model_dump(mode="json")),
               observation_return_proof=proof, review=proposal)
    (run / "recovery/return_review.json").write_text(json.dumps(dict(document=doc, digest=tr._digest(doc))))
    claim = dict(source=source, approval=approval, session="first", status="confirmed", resources=["utm_platen"],
                 step="previous", scale=scale, prior_scale=old.current_experiment_spec["cas_scale"],
                 observation_return_proof=proof, failed_gate_id="old", recovery_call_id="choice",
                 operator_confirmed=True, confirmed_at="2021-01-01T00:00:00+00:00",
                 checks=dict(robot_run_id=source, placement_id=approval, empty_return_confirmed=True,
                             hands_clear=True, specimen_placed=True, empty_pan=True, clear_platen=True))
    (run / "recovery/return_review.claim").write_text(json.dumps(claim))
    m["vision_operator_intervention"] = dict(placement_id=approval, status="resolved", hands_clear=True, specimen_placed=True)
    m["scene_retry"] = dict(claim, status="submitted", scope=tr._scope(s), replacement_step="replacement",
                            retry_session=session, prior_execution=prior)
    placement = dict(robot_run_id=final, node_id="load")
    at = time.time() - 1
    sample = dict(job_id="read", measurement_state="measured", node_id="load", weight_g=10.,
                  measurement_at=at, weight_sequences=[4,5,6], scale_profile_id="scale",
                  scale_revision=1, scale_session_id="new")
    receipt = dict(task, id=final, robot_run_id=final, execution_target="physical", status="SUCCEEDED",
                   research=dict(research,target="physical"), plan_only=False, retry_of=source,
                   retry_approval=approval, observation_return_proof=proof, xml_sha256="xml",
                   utm_placement=placement, finished_at="2022-01-01T00:00:00+00:00",
                   measurements=dict(read=sample), node_states=dict(load="SUCCESS"))
    m["mtc_execution"] = dict(research=research, mtc_task=task, robot_run_id=final, receipt=receipt,
                              status="SUCCEEDED", dry_run=False, confirm_live_execute=True)
    m["manipulation_result"] = act = dict(ok=True, session_id=session, workflow="saved_mtc", status="SUCCEEDED",
        plan_only=False, robot_run_id=final, mtc_task=task, research=research, utm_placement=placement,
        handoff_status="ready_for_equipment", completion_status="verified_complete",
        rollout_stop=dict(ok=True, status="STOPPED", session_id=session),
        observation=dict(vision_signal=dict(placement_id=approval)))
    rows = [dict(kind="measurement", received_at=at+i-6, sequence=i, valid=True, units=dict(weight="g"),
                 values=dict(weight=0 if i <= 3 else 10)) for i in range(1,7)]
    m["transfer_tare"] = rows[:3]
    tr.transfer_mass.seal(s, root, rows[:3], rows[3:])
    (run / "vision").mkdir()
    image = run / "vision/frame"
    image.write_bytes(b"offline")
    artifact = dict(scope(s), path=str(image), session_id=session, observation_id="frame", detected=True,
                    captured_at="2022-01-01T00:00:01+00:00")
    observation = dict(scope(s), session_id=session, rollout_stopped=True, detected=True, post_place_interlock=placement)
    m["utm_verifications"] = dict(scope(s), verification_1=dict(confirmed=True, status="confirmed",
                                                               evidence=observation, artifact=artifact))
    accepted = dict(run_id=s.run_id, loop_id=0, status="accepted", llm_used=True, scope_valid=True)
    data = {"manipulation":dict(manipulation=act, manipulation_decision=accepted, requested_next_stage="vision"),
            "vision":dict(observation=dict(observation_id="frame", anomaly=False, vision_manipulation_completion=observation),
                          vision_decision=accepted, manipulation_result_decision=accepted, requested_next_stage="equipment",
                          utm_completion_artifact_update=artifact)}
    for stage, payload in data.items():
        owner = stage + "_agent"
        attempt = dict(specimen_id="piece", task_id=task["task_id"] if stage=="manipulation" else "utm_placement")
        gate = dict(base, stage=stage, agent=owner, gate_id=stage, decision="allow", created_at="2022",
                    ok_for_next_stage=True, audit_log=dict(agent_attempt=attempt))
        m["guardian_gates"].append(gate)
        m[owner+"_payload"] = dict(payload, guardian_gate=gate)
        folder = run / "runtime/loops/loop-000001" / owner / "attempt-000002"
        folder.mkdir(parents=True)
        manifest = dict(scope(s), loop_index=0, experiment_id=s.experiment_id, agent=owner, stage=stage, status="completed")
        (folder / "manifest.json").write_text(json.dumps(manifest))
        (folder / "result.json").write_text(json.dumps(dict(status="completed", data=payload)))
    owner, identity = tr._identity(s)
    with tr.Workcell(root).transaction() as db, (run / "workcell.jsonl").open("w") as ledger:
        tr.Workcell._schema(db)
        db.execute("INSERT INTO cell_owners(resource,owner) VALUES('utm_platen',?)", (owner,))
        for task_id, status, ss in [("previous","superseded","first"), ("replacement","completed",session)]:
            db.execute("INSERT INTO cell_steps(id,owner,operation,status,session,ended) "
                       "VALUES(?,?, 'transfer',?,?,CURRENT_TIMESTAMP)", (task_id,owner,status,ss))
            for result in ("running", "unknown" if status=="superseded" else status):
                ledger.write(json.dumps(dict(identity,id=task_id,operation="transfer",status=result,resources=["utm_platen"]))+"\n")
    return c


@pytest.mark.asyncio
async def test_fresh_authorized_transfer_retires_only_its_original_failure(tmp_path):
    from app.transfer_recheck import before_equipment
    c = continued(tmp_path)
    m = c._state.run_metadata
    await before_equipment(c)
    await before_equipment(c)
    assert m["guardian_recovery_wait"]["status"] == "resolved"
    assert m["scene_retry"]["status"] == "verified"
    assert [g["decision"] for g in m["guardian_gates"]] == ["block","allow","allow"]
    assert m["guardian_gates"][0]["audit_log"]["resolved_by"] == "vision"
    assert c._state.current_experiment_spec["equipment_agentic_confirm_execute"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["hold", "stop", "claim", "image", "receipt", "cas", "approval", "other", "ledger"])
async def test_unrelated_actions_never_retire_a_hold(tmp_path, case):
    from app.transfer_recheck import before_equipment
    c = continued(tmp_path)
    m = c._state.run_metadata
    if case == "hold":
        m["guardian_gates"].append(dict(m["guardian_gates"][0], gate_id="second"))
    elif case == "stop":
        c._state.stop_requested = True
    elif case == "claim":
        (tmp_path/"trial/recovery/return_review.claim").write_text("{}")
    elif case == "image":
        (tmp_path/"trial/vision/frame").unlink()
    elif case == "receipt":
        m["mtc_execution"]["receipt"]["retry_of"] = "foreign"
    elif case == "cas":
        m["transfer_mass"]["mass_g"] = 11.
    elif case == "approval":
        c._state.current_experiment_spec["equipment_agentic_confirm_execute"] = False
    elif case == "other":
        m["utm_verifications"]["verification_1"]["evidence"]["session_id"] = "another task"
    elif case == "ledger":
        (tmp_path/"trial/workcell.jsonl").write_text("")
    with pytest.raises((KeyError, ValueError)):
        await before_equipment(c)
    assert m["guardian_recovery_wait"]["status"] == "waiting"
    assert "resolved_by" not in m["guardian_gates"][0]["audit_log"]
