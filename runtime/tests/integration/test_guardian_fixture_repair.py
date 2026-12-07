"""Exercise an approval-bound inert workflow under the existing Guardian resume policy."""
import asyncio
import os
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from tests.integration.test_approval_dispatch_guards import api, isolated_process
from tests.integration.test_orchestrator_setup_loop import actual_controller
from tests.unit.test_langgraph_runtime import _approval_test_loop


@pytest.fixture
def rig(api, tmp_path, monkeypatch):
    client, _, controller, guard = api
    loop, state, design, events = _approval_test_loop(tmp_path)
    state.active_session_id = "fixture-session"
    state.active_goal = "Review the formatted label for a synthetic specimen"
    state.current_experiment_spec = {"specimen_id": "approval-gated", "task_id": "count-local-label"}
    monkeypatch.setattr(controller, "_state", state)
    monkeypatch.setattr(controller, "_new_execution_run_loop", lambda **kwargs: loop)
    monkeypatch.setattr(controller, "_plc_service_start_rejection", AsyncMock(return_value=None))
    asyncio.run(loop.step())
    pending, = client.get(f"/api/runs/{state.run_id}/approvals").json()["pending"]
    assert design.run_count == 0 and state.is_paused
    response = client.post(f"/api/runs/{state.run_id}/approvals/{pending['approval_id']}/resolve",
                           json={"decision": "approved"})
    assert response.status_code == 200, response.text
    assert not state.is_paused and not design.run_count
    yield controller, loop, design, events, guard, pending["approval_id"]
    assert guard.physical_call_count == 0


def test_recorded_patch_releases_exact_next_synthetic_step_once(rig):
    controller, loop, design, events, guard, approval = rig
    from tests.fixtures.guardian_label_rehearsal import rehearsal

    async def run():
        async with rehearsal(controller, loop, approval) as test:
            assert await test.fail() == "paused" and controller._state.is_paused
            assert not (await controller.resume())["ok"] and design.run_count == 0
            result = await test.repair(test.recorded())
            assert result == "advanced", test.trace
            assert design.run_count == 1 and controller._state.stage.value == "specimen"
            assert await test.repair(test.recorded()) == "held" and design.run_count == 1
            return test.trace
    trace = asyncio.run(run())
    failure, proposal, clearance, next_step, duplicate = trace
    assert clearance["proof"]["work_id"] == failure["attempt"]["work_id"]
    assert clearance["proof"]["attempt_id"] != failure["attempt"]["attempt_id"]
    assert clearance["failed_gate"] == failure["gate"] and clearance["proof"]["validated"] is True
    assert "diff-sha256:" + proposal["answer"]["diff"] in clearance["references"]
    assert next_step["checkpoint"] == "consumed" and duplicate["event"] == "held"
    outcome = {"trace": trace, "native_approval": approval, "next_design_calls": design.run_count,
               "final_stage": controller._state.stage.value, "physical_calls": guard.physical_call_count}
    target = Path("/tmp/guardian-fixture-evidence")
    if target.is_dir():
        (target / "transcript.json").write_text(json.dumps(outcome, indent=2, ensure_ascii=False))


@pytest.mark.parametrize("scenario", [
    "hardware", "data", "config", "unknown", "foreign_target", "wrong_scope", "wrong_diff", "extra_field",
    "bad_classification", "failed_tests", "unapproved", "unrelated_hold", "changed_setup", "changed_specimen",
    "wrong_attempt", "unknown_after_pause", "diff_changed", "test_report_changed", "candidate_changed",
    "claimed_before_review", "restore_without_ticket", "scope_changed_during_resume", "staging_collision",
    "diff_changed_during_resume", "scope_changed_during_reply",
])
def test_ineligible_or_uncertain_work_remains_paused(rig, monkeypatch, scenario):
    from tests.fixtures.guardian_label_rehearsal import BROKEN, Hold, Rehearsal, rehearsal, read_file
    from policies.guardian_gate import guardian_gate

    controller, loop, design, _, _, approval = rig

    async def run():
        async with rehearsal(controller, loop, approval) as test:
            await test.fail(scenario if scenario in {"hardware", "data", "config", "unknown"} else "software")
            edits = {"foreign_target": {"target": "other-helper.sql"}, "wrong_scope": {"scope": "0" * 64},
                     "wrong_diff": {"diff": "0" * 64}, "extra_field": {"command": "not-a-supported-field"},
                     "bad_classification": {"classification": "equipment_fault"}, "failed_tests": {"recipe": "count_bytes"}}
            if scenario == "unapproved":
                next(iter(test.state.run_metadata["runtime_approvals"].values()))["status"] = "pending"
            if scenario == "unrelated_hold":
                gate = guardian_gate(state=test.state, stage="design", phase="pre",
                                     payload={"safe_stop_recommended": True})
                await loop._record_guardian_gate_result(gate)
            if scenario == "changed_setup":
                test.state.run_metadata["experimental_setup_snapshot"] = {"revision": 7}
            if scenario == "changed_specimen":
                test.state.current_experiment_spec["specimen_id"] = "another"
            if scenario == "wrong_attempt":
                failed = next(g for g in test.state.run_metadata["guardian_gates"] if g["gate_id"] == test.failure)
                failed["audit_log"]["agent_attempt"]["attempt_id"] = "different-attempt"
            if scenario == "unknown_after_pause":
                test.checkpoint("prepare", {"effect": "unconfirmed"})
                test.checkpoint("defer", {"gate": test.failure})
            if scenario in {"diff_changed", "test_report_changed", "candidate_changed", "restore_without_ticket"}:
                assert await test.stage(test.recorded()) == "tested"
                if scenario == "restore_without_ticket":
                    fresh = Rehearsal(controller, loop, approval, test.root)
                    fresh.failure = test.failure
                    assert await fresh.repair(fresh.recorded()) == "held"
                    with pytest.raises(Hold):
                        await fresh.finish()
                else:
                    filename = {"diff_changed": "change.diff", "test_report_changed": "tests.json",
                                "candidate_changed": "candidate.sql"}[scenario]
                    (test.root / filename).write_bytes(b"changed")
                    with pytest.raises(Hold):
                        await test.finish()
            elif scenario == "claimed_before_review":
                from app.run_recovery import claim_recovery
                claim_recovery(test.root, "repair.claim", {"unknown": True})
            elif scenario in {"scope_changed_during_resume", "diff_changed_during_resume"}:
                async def changed():
                    if scenario == "diff_changed_during_resume":
                        (test.root / "change.diff").write_bytes(b"stale proof")
                    else:
                        test.state.run_metadata["experimental_setup_snapshot"] = {"revision": 8}
                    return None
                monkeypatch.setattr(controller, "_plc_service_start_rejection", AsyncMock(side_effect=changed))
            elif scenario == "scope_changed_during_reply":
                from tests.fixtures.guardian_label_rehearsal import RecordedGemma
                complete = RecordedGemma.complete

                async def stale(recorder, request):
                    answer = await complete(recorder, request)
                    test.state.active_goal = "Another synthetic goal"
                    return answer

                monkeypatch.setattr(RecordedGemma, "complete", stale)
            elif scenario == "staging_collision":
                (test.root / "candidate.sql").write_bytes(b"unexpected existing file")
            assert await test.repair(test.recorded(**edits.get(scenario, {}))) == "held"
            if scenario == "scope_changed_during_reply":
                assert not (test.root / "recovery/repair.claim").exists()
            if scenario == "staging_collision":
                assert (test.root / "candidate.sql").read_bytes() == b"unexpected existing file"
            assert test.state.is_paused and not design.run_count
            assert test.checkpoint()["status"] == "deferred" and not (test.root / "recovery/design.claim").exists()
            if scenario not in {"scope_changed_during_resume", "diff_changed_during_resume"}:
                assert read_file(test.helper) == BROKEN
    asyncio.run(run())


def test_fixture_disabled_without_dedicated_sandbox_flag(rig, monkeypatch):
    from tests.fixtures.guardian_label_rehearsal import Hold, rehearsal
    controller, loop, design, _, _, approval = rig
    monkeypatch.delenv("AX4LAB_GUARDIAN_LABEL_FIXTURE")
    async def run():
        with pytest.raises(Hold):
            async with rehearsal(controller, loop, approval):
                pytest.fail("The recovery fixture must not be available here")
    asyncio.run(run())
    assert design.run_count == 0 and controller._run_task is None


def test_contending_repair_submissions_share_one_outcome(rig):
    from tests.fixtures.guardian_label_rehearsal import rehearsal
    controller, loop, design, _, _, approval = rig
    async def run():
        async with rehearsal(controller, loop, approval) as test:
            await test.fail()
            results = await asyncio.gather(test.repair(test.recorded()), test.repair(test.recorded()))
            assert sorted(results) == ["advanced", "held"] and design.run_count == 1
            assert sum(event["event"] == "guardian_resolved" for event in test.trace) == 1
    asyncio.run(run())


def process_start_ticks():
    # PID and namespace inode numbers can both be recycled after the first sandbox exits.
    return int(Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19])


@pytest.mark.skipif(os.environ.get("AX4LAB_LABEL_PHASE") != "interrupt", reason="Run the two-process recovery check")
def test_interrupt_after_install_before_guardian_proof(rig, monkeypatch):
    from tests.fixtures.guardian_label_rehearsal import RECIPES, read_file, rehearsal, sha, write_new

    controller, loop, design, _, guard, approval = rig
    transfer = Path("/tmp/guardian-fixture-transfer")

    async def run():
        async with rehearsal(controller, loop, approval) as test:
            assert await test.fail() == "paused"
            # Save the last completed checkpoint before any repair or attestation.
            write_new(transfer / "paused-state.json", test.state.model_dump_json().encode())
            scope = test.validate()

            async def interrupt():
                assert read_file(test.helper) == RECIPES["count_characters"]
                raise InterruptedError("Injected interruption before Guardian evidence")

            monkeypatch.setattr(test, "attest", interrupt)
            assert await test.repair(test.recorded()) == "held"
            assert test.trace[-1]["reason"] == "Injected interruption before Guardian evidence"
            assert test.validate() == scope and test.ticket is None and test.state.is_paused
            assert not (test.root / "recovery/design.claim").exists()
            assert design.run_count == guard.physical_call_count == 0
            receipt = {
                "scope": scope, "approval": approval, "gate": test.failure,
                "checkpoint": test.checkpoint(), "run": test.state.run_id,
                "claim_sha256": sha(read_file(test.root / "recovery/repair.claim")),
                "helper_sha256": sha(read_file(test.helper)),
                "process_start_ticks": process_start_ticks(),
            }
            write_new(transfer / "interrupted.json", json.dumps(receipt).encode())

    asyncio.run(run())


@pytest.mark.skipif(os.environ.get("AX4LAB_LABEL_PHASE") != "restore", reason="Run the two-process recovery check")
def test_restore_claim_in_fresh_process(api, tmp_path, monkeypatch):
    from orchestrator.state import OrchestratorState
    from tests.fixtures.guardian_label_rehearsal import Hold, Rehearsal, read_file, sha, write_new

    client, _, controller, guard = api
    transfer = Path("/tmp/guardian-fixture-transfer")
    original = json.loads(read_file(transfer / "interrupted.json"))
    state = OrchestratorState.model_validate_json((transfer / "paused-state.json").read_bytes())
    loop, _, design, _ = _approval_test_loop(tmp_path)
    loop._state = state
    monkeypatch.setattr(controller, "_state", state)
    monkeypatch.setattr(controller, "_new_execution_run_loop", lambda **kwargs: loop)
    monkeypatch.setattr(controller, "_plc_service_start_rejection", AsyncMock(return_value=None))
    test = Rehearsal(controller, loop, original["approval"], transfer / "capsule")
    test.failure = original["gate"]
    assert process_start_ticks() > original["process_start_ticks"]
    assert controller._run_task is None and test.ticket is None
    assert state.run_id == original["run"] and test.validate() == original["scope"]
    response = client.post(f"/api/runs/{state.run_id}/resume")
    assert response.status_code == 200 and response.json()["status"] == "blocked"

    async def check():
        assert await test.repair(test.recorded()) == "held"
        assert "already claimed" in test.trace[-1]["reason"]
        with pytest.raises(Hold, match="No uninterrupted verified proposal"):
            await test.finish()

    asyncio.run(check())
    assert test.validate() == original["scope"] and state.is_paused
    assert test.checkpoint() == original["checkpoint"]
    assert sha(read_file(test.root / "recovery/repair.claim")) == original["claim_sha256"]
    assert sha(read_file(test.helper)) == original["helper_sha256"]
    assert not (test.root / "recovery/design.claim").exists()
    assert design.run_count == guard.physical_call_count == 0
    outcome = {
        "interruption": "after disposable helper replacement, before Guardian evidence",
        "fresh_python_process": True, "prior_start_ticks": original["process_start_ticks"],
        "restored_start_ticks": process_start_ticks(), "same_scope": original["scope"],
        "original_gate": test.failure, "approval": test.approval, "checkpoint": test.checkpoint()["status"],
        "resume_status": response.json()["status"], "repair_retry": test.trace[-1],
        "same_helper_and_claim": True, "next_design_calls": design.run_count,
        "physical_calls": guard.physical_call_count,
    }
    write_new(Path("/tmp/guardian-fixture-evidence/recovery.json"),
              json.dumps(outcome, ensure_ascii=False, indent=2).encode())


def test_ineligible_request_cannot_pause_an_unrelated_active_stage(rig):
    from tests.fixtures.guardian_label_rehearsal import rehearsal

    controller, loop, design, _, _, approval = rig

    async def run():
        async with rehearsal(controller, loop, approval) as test:
            assert await test.repair(test.recorded()) == "held"
            assert not test.state.is_paused and not design.run_count

    asyncio.run(run())


def test_unisolated_preflight_is_rejected_before_fixture_work(rig, monkeypatch):
    from tests.fixtures.guardian_label_rehearsal import Hold, rehearsal

    controller, loop, design, _, _, approval = rig

    async def unexpected_check():
        pytest.fail("The fixture must not call a replacement preflight")

    monkeypatch.setattr(controller, "_plc_service_start_rejection", unexpected_check)

    async def run():
        with pytest.raises(Hold):
            async with rehearsal(controller, loop, approval):
                pytest.fail("A fixture with an unverified transport boundary was admitted")

    asyncio.run(run())
    assert controller._run_task is None and design.run_count == 0
