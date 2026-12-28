"""Elapsed time cannot confirm or invalidate an observed print job."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.control import printer_wait
from app.controller import MainController
from experiments.specimen_queue import PrinterMonitorInterrupted


def sample(state="RUNNING", *, job="sample", task="42", progress=50, **extra):
    return dict(
        ok=True,
        device_screen={
            "progress_panel": dict(
                state=state, job_name=job, task_id=task, progress_percent=progress
            )
        },
        **extra,
    )


def setup(monkeypatch, snapshots):
    controller = MainController.__new__(MainController)
    controller._state = SimpleNamespace(
        run_id="run", loop_count=0, is_paused=False, run_metadata={}
    )
    controller._append_planning_message = AsyncMock()
    controller._read_specimen_printer_completion_status = AsyncMock(side_effect=snapshots)
    controller.PRINTER_COMPLETION_TRANSIENT_FAILURE_LIMIT = 3
    tick = SimpleNamespace(now=0)

    def clock():
        tick.now += 9 * 3600
        return tick.now

    monkeypatch.setattr(
        printer_wait,
        "asyncio",
        SimpleNamespace(get_running_loop=lambda: SimpleNamespace(time=clock), sleep=AsyncMock()),
    )
    spec = dict(specimen_id="sample")
    spc = dict(
        printer_path="installed_printer",
        slicer_result=dict(estimated_print_time_sec=900),
        print_result=dict(
            published=True,
            post_publish_status=dict(status="running", task_id="42", file_name="sample.gcode.3mf"),
        ),
    )
    return controller, controller._await_specimen_printer_completion_before_vision(spec, spc)


async def test_hours_over_eta_and_repeated_same_progress_are_not_failure_or_completion(monkeypatch):
    samples = [sample(progress=50)] * 10 + [sample(progress=100), sample("FINISH", progress=100)]
    c, waiting = setup(monkeypatch, samples)
    result = await waiting
    assert result["poll_count"] == 12 and result["task_id"] == "42"
    assert result["last_status"]["state"] == "FINISH" and len(result["samples"]) == 8
    assert not c._state.is_paused and "printer_wait_recovery" not in c._state.run_metadata


@pytest.mark.parametrize(
    "entry",
    [
        sample("PAUSE"),
        sample("PAUSED"),
        sample(
            "RUNNING",
            device_error="2A07008006",
            error_fields_observed=True,
            failure_code="BAMBU_DEVICE_ERROR",
        ),
    ],
)
async def test_firmware_pause_retains_binding_without_sending_a_new_job(monkeypatch, entry):
    c, waiting = setup(monkeypatch, [entry, sample("FINISH")])
    with pytest.raises(PrinterMonitorInterrupted):
        await waiting
    assert c._state.run_metadata["printer_wait_recovery"]["task_id"] == "42"
    assert c._state.is_paused
    assert c._state.run_metadata["printer_wait_recovery"]["reason"] == "printer_attention_required"
    assert c._read_specimen_printer_completion_status.await_count == 1


@pytest.mark.parametrize(
    "entry",
    [
        sample("UNKNOWN"),
        sample("IDLE"),
        sample("FINISH", task="77"),
        sample(job="another"),
        sample("COMMUNICATION_READY"),
    ],
)
async def test_lost_tracking_cannot_wait_forever_or_unlock_pickup(monkeypatch, entry):
    c, waiting = setup(monkeypatch, [entry] * 3 + [sample("FINISH")])
    with pytest.raises(PrinterMonitorInterrupted):
        await waiting
    assert c._state.run_metadata["printer_wait_recovery"]["task_id"] == "42"
    assert c._read_specimen_printer_completion_status.await_count == 3


async def test_matching_report_resets_consecutive_missing_status(monkeypatch):
    gap = sample("UNKNOWN")
    c, waiting = setup(monkeypatch, [gap, gap, sample(), gap, gap, sample("FINISH")])
    assert (await waiting)["poll_count"] == 6
    assert not c._state.is_paused


@pytest.mark.parametrize("state", ["FAILED", "CANCELLED", "ERROR", "ABORTED"])
async def test_failure_terminates_even_when_progress_is_nonzero(monkeypatch, state):
    c, waiting = setup(monkeypatch, [sample(state)])
    with pytest.raises(RuntimeError, match="failed"):
        await waiting
    assert not c._state.run_metadata.get("printer_wait_recovery")


def test_status_and_duration_queries_never_add_a_plan_limit():
    from app.control.design_inputs import DesignInputs
    owner = DesignInputs()
    for prompt in ("출력시간 242분 예상", "출력 시간 제한이 필요한 기능은 아닌듯", "출력 시간 10분 남았나?"):
        assert "max_print_time_min" not in owner._extract_design_values_from_text(prompt)
    assert owner._extract_design_values_from_text("최대 출력 시간 90분")["max_print_time_min"] == 90


async def test_transport_exceptions_use_existing_status_budget_and_keep_job(monkeypatch):
    c, waiting = setup(monkeypatch, [
        TimeoutError(), ConnectionResetError(), sample(), TimeoutError(), sample("FINISH")
    ])
    result = await waiting
    assert result["task_id"] == "42" and result["poll_count"] == 5
    assert not c._state.is_paused


async def test_transport_loss_keeps_original_job_for_resume(monkeypatch):
    c, waiting = setup(monkeypatch, [ConnectionError()] * 3)
    with pytest.raises(PrinterMonitorInterrupted):
        await waiting
    assert c._state.run_metadata["printer_wait_recovery"]["task_id"] == "42"
    assert c._state.is_paused
