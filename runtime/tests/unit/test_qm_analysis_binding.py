"""The curve admitted to Analysis must still be the original QM collection."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace

import pytest

from agents.analysis.agent import AnalysisAgent
from agents.equipment.qm100t_cycle import planned_trial
from orchestrator.state import Mode, OrchestratorState, Stage
from tests.unit.test_analysis_agent import _CtxStub


@pytest.fixture
def measured(tmp_path):
    state = OrchestratorState(run_id="run", experiment_id="experiment", mode=Mode.LIVE, stage=Stage.ANALYSIS)
    spec = state.current_experiment_spec = dict(specimen_id="sample", specimen_size_mm=[50.] * 3,
                                                equipment_profile_id="qm", candidate_id="a")
    trial = spec["qm100t_trial"] = planned_trial(state, spec, dict(confirmed=True, profile_id="qm",
        flow_digest="c" * 64, parameters=dict(x_mm=50., y_mm=50., z_mm=50., end_displacement_mm=35.,
                                              speed_mm_min=50., load_range_kgf=2000)))
    path = tmp_path / ("Compression_" + trial["test_no"] + "_0.csv")
    path.write_text("Time,Load,Disp,Table\nsec,kgf,mm,mm\n" +
                    "".join(f"{i},{i + 1},{i},{500 + i}\n" for i in range(36)))
    digest = sha256(path.read_bytes()).hexdigest()
    ids = dict(run_id="run", specimen_id="sample", loop_id=0)
    test = dict(test_no=trial["test_no"], sample_no="0")
    stamp = dict(**ids, **test, artifact_id="csv-1", test_type="Compression", sha256=digest)
    acquisition = dict(**stamp, linux_path=str(path), not_before_unix=1., identity_source="qm_exact_filename_and_local_sha256")
    artifact = dict(**stamp, kind="utm_csv", local_path=str(path), local_parse_ok=True, remote_sha256=digest)
    result = dict(**ids, tool="equipment.pyautogui.collect_qm_raw_csv", identity=test, ok=True,
                  status="verified_complete", result_file=str(path), utm_csv_path=str(path),
                  data_acquisition=acquisition, output_artifacts=[artifact])
    packet = dict(**ids, schema="utm_data_ready.v1", status="ready", sha256=digest, validated=True,
                  path=str(path), linux_path=str(path), result_file=str(path), artifact_id="csv-1")
    handoff = {**packet, "status": "ready_for_analysis", "ready_for_analysis": True}
    state.run_metadata.update(equipment_result=result, utm_data_ready=packet, equipment_handoff=handoff)
    ctx = _CtxStub()
    ctx.paths = SimpleNamespace(memory_root=tmp_path / "memory", run_root=tmp_path / "runs")
    return state, ctx, path


def check_held(result):
    assert not result.success
    assert result.data["analysis"]["failure_code"] == "QM_MEASUREMENT_EVIDENCE_CHANGED"
    assert not result.data["bo_observation"]["ok_for_bo"]
    assert result.data["bo_observation"]["objective_score"] is None and not result.data["metrics"]
    assert not result.data["analysis"]["analysis_artifacts"]


async def test_current_raw_export_is_verified_for_downstream_evidence(measured):
    state, ctx, path = measured
    before = deepcopy(state.run_metadata)
    result = await AnalysisAgent().run(state, ctx)
    assert result.success, result.summary
    assert state.run_metadata["equipment_result"] == before["equipment_result"]
    evidence = next(ref for ref in result.data["analysis"]["artifact_refs"] if ref.get("verified_export"))
    assert evidence["verified_export"]["sha256"] == sha256(path.read_bytes()).hexdigest()
    assert evidence["verified_export"]["artifact_id"] == "csv-1"


@pytest.mark.parametrize("change", [
    "readable_edit", "other_file", "artifact_digest", "packet_digest", "acquisition_digest",
    "missing_packet", "different_trial", "inline", "specimen", "other_loop", "artifact_id", "duplicate",
])
async def test_measurement_mismatch_holds_before_decisions(change, measured):
    state, ctx, path = measured
    meta = state.run_metadata
    result = meta["equipment_result"]
    if change == "readable_edit":
        path.write_text(path.read_text().replace("1,2,1,", "1,9,1,"))
    elif change == "other_file":
        other = path.with_name("other.csv")
        other.write_bytes(path.read_bytes())
        result["result_file"] = str(other)
    elif change == "artifact_digest":
        result["output_artifacts"][0]["remote_sha256"] = "a" * 64
    elif change == "packet_digest":
        meta["utm_data_ready"]["sha256"] = "b" * 64
    elif change == "acquisition_digest":
        result["data_acquisition"]["sha256"] = "f" * 64
    elif change == "missing_packet":
        del meta["utm_data_ready"]
    elif change == "different_trial":
        result["identity"]["test_no"] = "E-previous"
    elif change == "inline":
        result["utm_data"] = [dict(time_s=i, displacement_mm=i, force_N=i*7) for i in range(36)]
    elif change == "specimen":
        result["data_acquisition"]["specimen_id"] = "other"
    elif change == "other_loop":
        meta["equipment_handoff"]["loop_id"] = 1
    elif change == "artifact_id":
        meta["utm_data_ready"]["artifact_id"] = "other"
    elif change == "duplicate":
        result["output_artifacts"] *= 2
    check_held(await AnalysisAgent().run(state, ctx))
    assert ctx.prompts == []


@pytest.mark.parametrize("change", ["file", "identity"])
async def test_evidence_rechecked_after_processing_even_in_json_protocol(measured, change):
    state, ctx, path = measured
    original = ctx.complete

    async def review(*args, **kwargs):
        decision = await original(*args, **kwargs)
        if change == "file":
            path.write_bytes(path.read_bytes() + b"36,36,36,536\n")
        else:
            state.run_metadata["utm_data_ready"]["artifact_id"] = "replaced"
        return decision

    ctx.complete = review
    check_held(await AnalysisAgent().run(state, ctx))
    assert ctx.prompts
