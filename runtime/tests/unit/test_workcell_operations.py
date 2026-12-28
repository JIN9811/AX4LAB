"""Cross-domain scheduling and suspended virtual transport regressions."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from app import virtual_series, virtual_checkpoint
from app.specimen_pipeline import project
from experiments.workcell_model import coordinates, history, predict, profile, commissioning
from experiments.workcell_estimates import read_history
from orchestrator.state import Mode, Stage
from orchestrator.workcell_scheduler import WorkcellCoordinator
from tests.unit.test_parallel_virtual_series import Cell
from tests.unit.test_workcell_coordination import ROUTES, SETTINGS

POLICY = dict(SETTINGS, adaptive=True, dynamic_assignment=True, record_window=3,
              optimization={"mode": "cost_aware"})


@pytest.mark.parametrize(("spec", "contract", "key"), [
    ({"pitch": 2, "wall": .2}, {"parameter_space": {"pitch": [1, 4], "wall": [.1, .4]}}, "pitch"),
    ({"geometry_request": {"geometry_id": "tire", "parameters": {"spokes": 12, "rim": 7}}},
     {"catalog_domain": {"parameter": "spokes", "family_sha256": "abc"}}, "spokes"),
    ({"geometry_request": {"geometry_id": "future", "parameters": {"fin_count": 9}}},
     {"parameter_space": {"fin_count": [8, 14]}}, "fin_count"),
])
def test_dynamic_assignment_any_family(spec, contract, key):
    params = coordinates(spec, contract, search_only=True)
    assert key in params
    if "catalog_domain" in contract:
        assert "rim" not in params
    costs = dict(SETTINGS["forecast"], load_s=10)
    common = dict(parameters=params, profile=profile(spec, contract), source="live")
    data = [dict(common, printer=p, print_s=s, material_g=6, duration_ratio=s/100)
            for p, s in (("right", 100), ("left", 200))]
    a, b = [predict(r, spec, contract, data, costs) for r in ROUTES]
    assert b["placed_s"] < a["placed_s"]
    calibrated = predict(ROUTES[0], dict(spec, slicer_result={"estimated_print_time_sec": 70}),
                         contract, data, costs)
    assert calibrated["print_s"] == 140
    assert predict(ROUTES[0], dict(spec, material="other"), contract, data, costs)["samples"] == 0
    replay = commissioning(10, [a, b], costs)
    assert replay["estimate"]["known_material_g"] == 60
    assert set(replay["outages"]) == {"left", "right"}


@pytest.mark.asyncio
async def test_both_modes_share_evidence_and_only_live_trains(tmp_path):
    spec = dict(specimen_id="part", geometry_type="example", variable=4.5)
    contract = dict(parameter_space=dict(variable=[4, 6]))
    state = Cell(tmp_path)._state
    state.mode = Mode.LIVE
    state.run_metadata.update(orchestrator_design_contract=contract)
    state.experiment_evaluations = [dict(candidate_id="other", specimen_geometry={"mass_g": 33}),
                                    dict(candidate_id="part", specimen_geometry={"mass_g": 8})]
    c = WorkcellCoordinator(state, ROUTES, POLICY, memory_root=tmp_path)
    await c.start(spec, 10)
    t = datetime.now(UTC)
    row = dict(n=1, spec=spec, route=ROUTES[1], status="accepted", changed=0, design=dict(variable=4.5),
               timing=dict(fabrication_started=t.isoformat(),
                           fabrication_finished=(t + timedelta(seconds=990)).isoformat()))
    project(state, dict(limit=10, width=2), [row])
    for _ in range(2):
        c.update(state.run_metadata["specimen_pipeline"], [row])
    await c.close()
    assert len(c.report["cost_samples"]) == 1
    assert c.report["cost_samples"][0]["material_g"] == 8
    assert read_history(tmp_path, ["right"])["right"]["print_s"] == 990
    path = tmp_path / "workcell_durations.sqlite3"
    snapshot = path.read_bytes()

    state.mode = Mode.TEST
    state.run_id = "replay"
    c = WorkcellCoordinator(state, ROUTES, POLICY, memory_root=tmp_path)
    await c.start(spec, 10)
    assert c.rank(ROUTES, spec, 1)[0]["printer"] == "right"
    assert c.rank(ROUTES, spec, 1, pinned=True)[0]["printer"] == "left"
    assert c.rank([ROUTES[0], dict(ROUTES[1], unavailable_s=8000)], spec, 1)[0]["printer"] == "left"
    c.update(state.run_metadata["specimen_pipeline"], [row])
    await c.close()
    assert "print_s" not in c.report["cost_samples"][-1]
    assert path.read_bytes() == snapshot


@pytest.mark.asyncio
async def test_queue_resume_reuses_ready_receipt_and_keeps_acceptance_order(tmp_path, monkeypatch):
    cell = Cell(tmp_path)
    state = cell._state
    state.mode = Mode.TEST
    monkeypatch.setattr(virtual_series, "_routes", lambda _: ROUTES)
    specs = [await cell._run_planning_design_stage(cycle_index=i) for i in range(1, 4)]
    state.current_experiment_spec = specs[0]
    state.stage = Stage.ANALYSIS
    rows = [dict(n=i+1, route=ROUTES[i % 2], spec=spec, status=status,
                 timing={}, design={"pitch": 3}, packet={"specimen_id": spec["specimen_id"]})
            for i, (spec, status) in enumerate(zip(specs, ("testing", "accepted", "ready")))]
    rows[1].update(accepted_order=1, changed=1)
    rows[2]["route"] = ROUTES[1]
    project(state, dict(limit=3, width=2), rows)
    state.run_metadata["specimen_pipeline"]["virtual"] = True
    virtual_checkpoint.capture(state, rows, {}, specs[0])
    assert len(state.run_metadata[virtual_checkpoint.KEY]["pending"]) == 2
    state.run_metadata = json.loads(json.dumps(state.run_metadata))
    checkpoint = virtual_checkpoint.load(state, 3)
    calls = []
    cell.accepted.append(2)

    async def tail(spec, *, cycle_index, resume_stage=None, **kwargs):
        calls.append((spec["specimen_id"], cycle_index, resume_stage))
        cell.accepted.append(cycle_index)
        return dict(ok=True, decision="continue" if cycle_index < 3 else "stop",
                    planned_final_stop=cycle_index == 3)

    cell._run_planning_loop_tail = tail
    await virtual_series.run(cell, None, {"parallel_printers": 2}, 3, checkpoint=checkpoint)
    assert calls == [("1", 2, Stage.ANALYSIS), ("3", 3, None)]
    assert [x["accepted_order"] for x in state.run_metadata["specimen_pipeline"]["items"]] == [2, 1, 3]
    assert virtual_checkpoint.KEY not in state.run_metadata


def test_bounded_history_and_pending_active_lease(tmp_path):
    fresh = [dict(run="campaign", printer="left", ordinal=n) for n in range(1000)]
    assert len(history(tmp_path, ["left"], fresh)) == 128
    assert len(history(tmp_path, ["left"], fresh[-4:])) == 128
    c = WorkcellCoordinator(Cell(tmp_path)._state, ROUTES, POLICY)
    active = dict(status="running")
    c.report["agents"] = [active] + [dict(status="completed") for _ in range(1000)]
    c.operations.compact()
    assert len(c.report["agents"]) == 4 and c.report["agents"][0] is active
    active["status"] = "completed"
    c.operations.compact()
    assert len(c.report["agents"]) == 3
    assert c.report["archived"]["agents"] == 998


def test_archived_payload_restores_once_and_redacts():
    from orchestrator.orchestrator_checkpoint import handoff_checkpoint, compact_consumed
    from utils.agent_artifact_archive import _public

    meta = {}
    payload = dict(stage="vision", api_key="private", prior="x" * 5000)
    for key in ("a", "b", "c"):
        handoff_checkpoint(meta, key, action="prepare", payload=payload)
        assert handoff_checkpoint(meta, key, action="consume")["consume_now"]
    handoff_checkpoint(meta, "active", action="prepare", payload=payload)
    for key, _, packed in compact_consumed(meta, keep=1):
        meta["orchestrator_checkpoints"][key] = packed
        assert _public(packed)["payload_secret"] == "[REDACTED]"
    ledger = meta["orchestrator_checkpoints"]
    assert ledger["active"]["payload"] == ledger["c"]["payload"] == payload
    assert len(json.dumps(ledger["b"])) < 1000
    restored = json.loads(json.dumps(meta))
    assert handoff_checkpoint(restored, "a", action="read")["payload"] == payload
    assert not handoff_checkpoint(restored, "a", action="consume")["consume_now"]


def test_saved_virtual_queue_isolated_from_live_journal(tmp_path):
    from app import saved_queue
    from types import SimpleNamespace
    from unittest.mock import patch

    cell = Cell(tmp_path)
    state = cell._state
    state.mode, state.stage, state.is_paused = Mode.TEST, Stage.ANALYSIS, True
    state.run_id = "20261228_040000_KST_planning_99999999"
    spec = dict(cell.spec, specimen_id="part")
    state.current_experiment_spec = spec
    row = dict(n=1, spec=spec, route=ROUTES[0], status="testing", design={}, timing={})
    project(state, dict(limit=5, width=2), [row])
    state.run_metadata["specimen_pipeline"]["virtual"] = True
    state.run_metadata["_planning_resume_context"] = {"total_cycles": 5}
    virtual_checkpoint.capture(state, [row], {}, spec)
    run = tmp_path / state.run_id
    run.mkdir()
    transcript = run / "live_planning_transcript.jsonl"
    transcript.write_text("{}\n")
    plan = dict(is_planning_busy=False, state=dict(run_id=state.run_id),
                planning_session_id=state.run_id, transcript_path=str(transcript))
    c = SimpleNamespace(_state=state, _active_graph_config=lambda: {})
    with patch("app.saved_queue.graph_config_digest", return_value="same-graph"):
        saved_queue.save(c, run, plan)
        restored, _ = saved_queue.load(c, run / "recovery/queue.json")
        assert virtual_checkpoint.load(restored, 5)["rows"][0]["spec"] == spec
        restored.mode = Mode.LIVE
        with pytest.raises(ValueError):
            virtual_checkpoint.load(restored, 5)


@pytest.mark.asyncio
async def test_failure_rate_only_counts_confirmed_failure_of_current_job(tmp_path):
    state = Cell(tmp_path)._state
    state.mode = Mode.LIVE
    state.run_metadata["orchestrator_design_contract"] = {"parameter_space": {"pitch": [1, 8]}}
    c = WorkcellCoordinator(state, ROUTES, POLICY, memory_root=tmp_path)
    row = dict(n=2, route=ROUTES[0], spec={"pitch": 6, "specimen_id": "part"}, packet={"print_job_id": "job"})
    await c.start(row["spec"], 5)
    event = dict(state="FAILED", task_id="job", job_matches_current=True)
    for wrong in (dict(state="PAUSE"), dict(state="communication_timeout"), dict(task_id="other"),
                  dict(job_matches_current=False)):
        c.operations.failed_print(row, {**event, **wrong})
    assert not c.report["cost_samples"]
    c.operations.failed_print(row, event)
    c.operations.failed_print(row, event)
    await c.close()
    assert len(c.report["cost_samples"]) == 1
    assert history(tmp_path, ["left"])[0]["failed"] is True


def test_process_history_separates_provider_revisions_and_measured_stages():
    request = dict(module_id="research", geometry_id="custom", provider_version="1", parameters={"pitch": 5})
    spec = dict(geometry_request=request)
    first = profile(spec, {})
    assert first != profile(dict(geometry_request=dict(request, provider_version="2")), {})
    assert first != profile(dict(geometry_request=dict(request, module_id="import")), {})
    assert first == profile(dict(geometry_request=dict(request, parameters={"pitch": 6})), {})
    estimates = [dict(printer="A", print_s=90, unavailable_s=0, prepare_s=10, load_s=15)]
    costs = dict(prepare_s=30, load_s=40, test_s=100, after_test_s=5)
    assert commissioning(1, estimates, costs)["estimate"]["elapsed_s"] == 220


def test_costs_follow_active_family_in_mixed_queue():
    from learning.bo_cost import run_cost_options

    from types import SimpleNamespace
    state = SimpleNamespace()
    state.current_experiment_spec = dict(geometry_request={"module_id": "one", "parameters": {"count": 8}})
    state.run_id = "example"
    samples = [dict(parameters={"count": 8}, material_g=g,
                    profile=profile(dict(geometry_request={"module_id": name, "parameters": {"count": 8}}), {}))
               for name, g in (("one", 20), ("two", 80))]
    state.run_metadata = dict(workcell_schedule=dict(run_id="example", optimization=POLICY["optimization"],
                                                      cost_samples=samples))
    assert run_cost_options(state)["cost_samples"] == samples[:1]
