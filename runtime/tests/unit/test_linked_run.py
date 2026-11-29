"""One native dispatcher. Only model replies, serial wire input and virtual equipment are synthetic."""
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from test_native_reviewed_cycle import install_review, isolated


def test_registry_operation_cannot_be_admitted_as_a_protocol():
    from app.route_authoring import measurement_method_issue
    registry = {"method":"demo.v1", "unit":"J/g"}
    endpoint = {"method":"demo.v1", "unit":"J/g", "operation":"evaluate"}
    assert measurement_method_issue(endpoint, registry) == "registry_operation"
    assert measurement_method_issue({**endpoint,"operation":None}, registry) is None
    assert measurement_method_issue(endpoint, None) is None


def test_registered_protocol_decoding_preserves_units_and_owner_choice(monkeypatch):
    from agents.core.orchestrator.experiment_route import inverse_route_response_schema
    import sys
    monkeypatch.setattr(sys, "path", [*sys.path, "/usr/lib/python3/dist-packages"])
    from jsonschema import Draft202012Validator
    inputs = {"source_policy":"operator_and_current_capabilities",
              "roles":{"entry":"idle","success":"complete","failure":"error"},
              "capabilities":{"analysis":{"operations":["objective_evaluation"]}},
              "metric_protocols":{"coverage":{"method":"covered_area.v1","unit":"mm2"}}}
    schema = inverse_route_response_schema(inputs).schema["$defs"]["OwnedEndpoint"]
    validator = Draft202012Validator(schema)
    selected = {"metric":"coverage","method":"covered_area.v1","unit":"mm2","operation":None,"stage":"analysis"}
    assert validator.is_valid(selected)
    assert not validator.is_valid({**selected, "operation":"objective_evaluation"})
    assert not validator.is_valid({**selected, "unit":"N"})
    assert validator.is_valid({"metric":"unpublished","method":None,"unit":"N","operation":None,"stage":"analysis"})


def test_planning_mode_fails_closed_when_attestation_is_missing(isolated, monkeypatch):
    from app.planning_recovery import planning_mode, ResearchRecoveryConflict
    from orchestrator.state import Mode
    assert planning_mode() == Mode.TEST
    monkeypatch.delenv("ATR_SANDBOX_HOST_NAMESPACES")
    with pytest.raises(ResearchRecoveryConflict):
        planning_mode()
    monkeypatch.delenv("AX4LAB_DISCONNECTED_LAB")
    assert planning_mode() == Mode.LIVE


def test_test_checkpoint_cannot_promote_to_live(isolated, tmp_path):
    from app.planning_recovery import restore_review, CHECKPOINT, ResearchRecoveryConflict
    from orchestrator.state import Mode, OrchestratorState
    state = OrchestratorState(run_id="new", experiment_id="unused", mode=Mode.LIVE)
    c = SimpleNamespace(_deps=SimpleNamespace(run_root=tmp_path), _planning_messages=[],
                        _run_task=None, _state=state, _planning_handoff_active=lambda:False, _test_scenario=SimpleNamespace(active=False))
    (tmp_path/CHECKPOINT).write_text(json.dumps(dict(version=1, token="fixture", status="ready",
                                                      session_id="fixture", review_mode="test")))
    with pytest.raises(ResearchRecoveryConflict, match="cannot be restored into Live"):
        restore_review(c, "fixture", limit=10)
    assert state.run_id == "new" and state.mode == Mode.LIVE


@pytest.mark.asyncio
async def test_same_review_and_native_handoff(isolated, tmp_path, monkeypatch):
    from app import main
    from agents.base_agent import AgentContext
    from orchestrator.approval_binding import fingerprint
    from utils.test_mode_execution_profiles import is_resolved_all_virtual_bridge
    from test_analysis_cas_handoff import frames

    c = main.controller
    calls, attempts = [], []
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://127.0.0.1") as client:
            registry = Path("/tmp/memory_root/equipment_skills")
            packages = []
            if registry.is_dir():
                from utils.equipment_skill_runtime import validate_skill_package
                for manifest in registry.glob("*/*/manifest.json"):
                    packages.append(validate_skill_package(manifest.parent))
            c, _, transport, serial, profile, review = await install_review(client, tmp_path)
            state = c._state
            assert is_resolved_all_virtual_bridge(state.current_experiment_spec, mode=state.mode)
            runtime_bridge = c._deps.agent_context.tools.resource("equipment.bridge")
            scoped = {"runtime_mode":"test","virtual_bridge_simulation":True}
            assert not runtime_bridge._should_use_live(scoped,for_execution=False)
            configured_fixture = os.environ.get("AX4LAB_FIXTURE_CLEARANCE") == "1"
            if configured_fixture:
                # A synthetic profile exercises parameter propagation; it supplies no position observation.
                bridge = main._equipment_bridge_for_profile(main._equipment_profile_registry().selected_id)
                config = bridge.utm_profile_status()["profile"]
                assert "robot_entry_clearance_mm" not in config
                saved = bridge.save_utm_profile({**config, "robot_entry_clearance_mm":150})
                assert saved["profile"]["robot_entry_clearance_mm"] == 150
            for package in packages:
                for program in package["programs"]:
                    registered = runtime_bridge.register_program({**scoped,"program":program})
                    assert registered["ok"] and registered["mode"] == "simulator"
                    assert registered["program_sha256"] == package["manifest"]["program_sha256"][program["program_id"]]
            identity = dict(run_id=state.run_id, experiment_id=state.experiment_id,
                            specimen_id=state.current_experiment_spec["specimen_id"], loop_count=state.loop_count)
            # This fixture owns the virtual specimen before any tare/gross frames are produced.
            selection = frames(SimpleNamespace(balance_id=profile["id"], serial=serial, transport=transport))
            state.current_experiment_spec["cas_measurement_window"] = {**identity, "selection":selection}
            state.current_experiment_spec["equipment_profile_id"] = main._equipment_profile_registry().selected_id
            # Exact physical attribution is deliberately outside this synthetic custody model.
            draft = await review()
            request = {"mode":"test","reviewed_plan":{"session_id":c._planning_session_id,"review_digest":draft["digest"]}}
            issued = await client.post("/api/run/start", json=request)
            assert issued.status_code == 200, issued.text
            assert issued.json()["status"] == "awaiting_approval" and c._run_task is None
            aid = issued.json()["approval_id"]
            request["reviewed_plan"]["approval_id"] = aid
            assert (await client.post("/api/run/start",json=request)).status_code == 409
            assert not attempts and not calls

            async def recorded(ctx, task_type, prompt, **kwargs):
                calls.append(task_type)
                if task_type == "orchestrator_plan":
                    packet = json.loads(prompt)
                    assert packet["operation"] == "decide_orchestration"
                    options = packet["context"]["handoff_candidates"]
                    assert len(options) == 1 and "boundary:result" in packet["evidence"]
                    response = dict(tool="prepare_handoff", arguments={"candidate":options[0]},
                                    reason="Review this candidate under the bound fixture scope.",
                                    evidence_refs=["boundary:result"])
                elif task_type == "tool_formatting":
                    response = {"note":"Virtual compression only", "calls":[
                        {"tool":"equipment.pyautogui.health","payload":{}},
                        {"tool":"equipment.pyautogui.list_programs","payload":{}},
                        {"tool":"equipment.pyautogui.run","payload":{"program_id":"program1"}}]}
                else:
                    raise RuntimeError("No model receipt for " + task_type)
                return SimpleNamespace(text=json.dumps(response), model="recorded-fixture", raw={})

            monkeypatch.setattr(AgentContext, "complete", recorded)
            bridge = main._equipment_bridge_for_profile(state.current_experiment_spec["equipment_profile_id"])
            bridge_class = type(bridge)
            simulate = bridge_class._run_simulator
            sensors = None
            if os.environ.get("AX4LAB_FIXTURE_SENSOR_FRAMES") == "1":
                from native_sensors import SensorFrames
                sensors = SensorFrames(c._logger_bundle.run_dir,identity,state.active_session_id)
            def capture(instance, payload):
                attempts.append({"program":payload.get("program_id"),"run_id":payload.get("run_id"),
                                 "specimen_id":payload.get("specimen_id"),"sequence":payload.get("sequence_id")})
                result = simulate(instance, payload)
                return sensors.receive(instance,payload,result) if sensors else result
            monkeypatch.setattr(bridge_class, "_run_simulator", capture)

            from agents.equipment.agent import LabEquipmentAgent
            equipment_replies = []
            tools_seen = []
            original_tool = LabEquipmentAgent._call_tool
            async def observe_tool(agent, ctx, tool, payload, **kwargs):
                row = {"tool":tool, **{k:payload.get(k) for k in ("run_id","specimen_id","program_id","sequence_id")}}
                tools_seen.append(row)
                try:
                    outcome = await original_tool(agent, ctx, tool, payload, **kwargs)
                except Exception as exc:
                    row["error"] = type(exc).__name__
                    raise
                row.update({k:outcome[k] for k in ("ok","status","mode","failure_code") if k in outcome})
                return outcome
            monkeypatch.setattr(LabEquipmentAgent,"_call_tool",observe_tool)
            original_equipment_run = LabEquipmentAgent.run
            async def observe_equipment(agent, *args, **kwargs):
                result = await original_equipment_run(agent, *args, **kwargs)
                payload = result.data
                equipment_replies.append({"success": result.success, "summary": result.summary,
                    "failure":(payload.get("equipment_result") or {}).get("failure_code"),
                    "handoff":(payload.get("equipment_handoff") or {}).get("status"),
                    "output_fields":sorted(payload)})
                handoff = result.data.get("equipment_handoff") or {}
                equipment_replies[-1].update({k:handoff[k] for k in ("failure_code","block_id","message") if k in handoff})
                exc = result.data.get("equipment_skill_exception") or {}
                equipment_replies[-1]["skill_error"] = {k:exc[k] for k in ("code","failure_code","error_type","status","step_id") if k in exc}
                equipment_replies[-1]["device_receipt"] = state.run_metadata.get("analysis_mass_receipt")
                equipment_replies[-1]["postconditions"] = {k:result.data.get(k) for k in
                    ("raw_data_export","next_specimen_readiness","handoff_eligibility")}
                return result
            monkeypatch.setattr(LabEquipmentAgent, "run", observe_equipment)
            from agents.analysis.agent import AnalysisAgent
            from agents.bo.agent import BOAgent
            stage_results = []
            def observe(cls):
                run = cls.run
                async def wrapped(agent, runtime_state, ctx):
                    outcome = await run(agent,runtime_state,ctx)
                    data = outcome.data
                    stage_results.append({"agent":cls.__name__,"loop":runtime_state.loop_count,
                        "success":outcome.success,"summary":outcome.summary,
                        "failure_code":data.get("failure_code"),"output_fields":list(data),
                        "sea":(data.get("metrics") or {}).get("specific_energy_absorption_J_per_g")})
                    return outcome
                monkeypatch.setattr(cls,"run",wrapped)
            for cls in (AnalysisAgent,BOAgent):
                observe(cls)
            accepted = await client.post(f"/api/runs/{state.run_id}/approvals/{aid}/resolve",
                                         json={"decision":"approved","operator":"fixture-operator"})
            assert accepted.status_code == 200, accepted.text
            started = await client.post("/api/run/start",json=request)
            assert started.status_code == 200, started.text
            assert started.json()["contract_digest"] == fingerprint(issued.json()["contract"])
            for _ in range(100):
                if state.is_paused or state.run_metadata.get("orchestrator_waiting_entry") or c._run_task.done():
                    break
                await asyncio.sleep(.1)
            from experiments.source_mass import received_mass
            ctx = c._deps.agent_context
            try:
                receipt = received_mass(state,ctx,ctx.tools.resource("objective.service").compiled_for_run(state.run_id))
                mass = {"source":receipt["mass"]["source"], "kg":receipt["mass"]["net_kg"]}
            except ValueError as exc:
                mass = {"hold":str(exc)}
            meta = state.run_metadata
            evidence = dict(run_id=state.run_id, stage=state.stage.value, review=draft["digest"],
                approval_id=aid, run_contract=started.json()["contract_digest"], model_boundary=calls, transport=attempts, agent_tools=tools_seen, loop=state.loop_count, preloaded_programs=sum(len(p["programs"]) for p in packages),
                owner_results=equipment_replies, waiting=meta.get("orchestrator_waiting_entry"), checkpoint_status=[r.get("status") for r in meta.get("orchestrator_checkpoints",{}).values()],
                gates=[(r.get("stage"),r.get("phase"),r.get("reason_code")) for r in meta.get("guardian_gates",[])],
                equipment=(meta.get("equipment_result") or {}).get("failure_code"), mass_readback=mass,
                pause=meta.get("pause_reason"), evaluations=len(state.experiment_evaluations), cas_transmissions=len(transport.sent))
            if packages:
                record = ctx.tools.resource("equipment_runtime").get(equipment_replies[0]["device_receipt"])
                assert record["metadata"]["identity"] == identity
                assert record["completion"]["sha256"] == fingerprint(record["raw_result"])
                assert record["lifecycle"] == "COMPLETED"
                result = record["raw_result"]
                assert result["source"] == "synthetic" and result["unit"] == "kg"
                assert result["net_kg"] == pytest.approx(.0125)
                evidence["original_mass"] = {k:result[k] for k in ("source","unit","net_kg")}
                evidence["original_mass"].update(execution_id=record["execution_id"], identity=identity, sha256=record["completion"]["sha256"])
            evidence["synthetic_clearance_profile"] = configured_fixture
            evidence["synthetic_sensor_frames"] = sensors.events if sensors else []
            evidence["downstream_agents"] = stage_results
            evidence["blocked_gates"] = [{k:r.get(k) for k in ("stage","phase","decision","reason_code","alarms")}
                for r in meta.get("guardian_gates",[]) if r.get("reason_code") not in ("OK",None)]
            clearance = meta.get("utm_clear_execution") or {}
            verifications = meta.get("utm_verifications") or {}
            evidence["specimen_clearance"] = {k:clearance.get(k) for k in
                ("run_id","loop_id","specimen_id","state","success","failure_code")}
            evidence["specimen_clearance"]["observations"] = {
                key:(verifications.get(key) or {}).get("confirmed") for key in ("verification_1","verification_2")}
            Path("/snapshot/native.json").write_text(json.dumps(evidence,indent=2,default=str))
            if sensors:
                assert len(sensors.events) == 3 and sensors.events[0]["sha256"] == sensors.events[1]["sha256"]
                assert equipment_replies[0]["postconditions"]["raw_data_export"]["validated"] is True
                assert any(g["stage"] == "analysis" and g["decision"] == "safe_stop" and
                           any(alarm.get("source_path") == "utm_clear_execution" for alarm in g["alarms"])
                           for g in evidence["blocked_gates"])
                assert evidence["evaluations"] == 0 and not stage_results
            assert calls and "consumed" in evidence["checkpoint_status"], evidence
            sequences = [cmd.get("sequence") for cmd in attempts]
            assert not transport.sent and len(sequences) == len(set(sequences))
            if state.loop_count == identity["loop_count"]:
                assert mass == {"source":"synthetic","kg":pytest.approx(.0125)}, evidence
            else:
                assert "exact Run and specimen" in mass["hold"], evidence
            assert (await client.post("/api/run/start",json=request)).status_code == 409
    finally:
        if c._run_task and not c._run_task.done():
            c._run_task.cancel()
            await asyncio.gather(c._run_task,return_exceptions=True)
        if main.existing_serial_owner(): main.existing_serial_owner().shutdown()


def test_registered_utm_macro_has_no_compression_measurement(isolated, tmp_path):
    from tests.unit.test_equipment_pyautogui_bridge import _bridge
    bridge = _bridge(tmp_path)
    program = {"schema":"atr.pyautogui_program.v1", "program_id":"utm_fixture_prepare_segment",
               "program_type":"macro","enabled":True,"sequence":[{"action":"wait","seconds":.1}]}
    scope = {"runtime_mode":"test","virtual_bridge_simulation":True}
    assert bridge.register_program({**scope,"program":program})["mode"] == "simulator"
    received = bridge.run({**scope,"program_id":program["program_id"],"run_id":"fixture","specimen_id":"coupon"})
    assert received["ok"] and received["program_type"] == "macro"
    assert not received.get("result_file") and not list(tmp_path.rglob("*.csv"))
