"""Regression tests for pickup with a pre-positioned specimen. Local transport only."""
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile
from unittest.mock import AsyncMock, Mock

import pytest

from app import workcell_review as wc
from orchestrator.state import Mode
from tests.integration.test_supplied_workcell import admitted, position
from tests.unit.test_bambu_existing_specimen import fleet, invoke, request  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize("evidence", [{}, {"empty_bed_confirmed": False}, {"empty_bed_confirmed": True}])
async def test_review_preserves_only_explicit_legacy_evidence(monkeypatch, evidence):
    from app import main
    owner = SimpleNamespace(_state=SimpleNamespace(mode=Mode.LIVE))
    task = dict(task_id="printer-scale-utm-left", revision=13)
    route = dict(task=task, printer="bench", station="printer_left")
    v = dict(devices={}, size=[50]*3, existing_specimen=True, task=task, cas_scale={"profile_id":"cas"},
             removal={"task_id":"utm-pick-auto"}, device_revision="rev", routes=[route], revision="a"*64)
    config = SimpleNamespace(profiles={"bench": SimpleNamespace(verified=True)})
    scoped = Mock()
    manager = SimpleNamespace(config=config, for_profile=lambda profile: scoped)
    monkeypatch.setattr(wc, "preview", AsyncMock(return_value=v))
    monkeypatch.setattr(wc, "requirements", lambda owner: (True, True))
    monkeypatch.setattr("app.device_selection.ensure_idle", lambda owner: None)
    monkeypatch.setattr("device_bridges.printer_fleet.dispatch.manual_clearance", lambda scoped: False)
    monkeypatch.setattr(main, "_printer_bridge_manager", lambda: manager)
    monkeypatch.setattr(wc, "monotonic", lambda: 10)
    command = wc.Confirmation(pending_id="p", confirmed=True, revision=v["revision"], transfer_fit_confirmed=True,
                              empty_pan_confirmed=True, removal_confirmed=True, **evidence)
    assert (await wc.confirm(owner, command))["reviewed"]
    if evidence.get("empty_bed_confirmed"):
        scoped.save_bed_clear_evidence.assert_called_once_with(
            {"bed_clear_verified":True, "verification_method":"operator"})
    else:
        scoped.save_bed_clear_evidence.assert_not_called()
    monkeypatch.setattr(wc, "monotonic", lambda: 311)
    inputs = await wc.for_execution(owner, {"pending_id": "p"}, {"specimen_size_mm": [50]*3})
    assert inputs["schedule"]["routes"] == [route] and "empty_bed_confirmed" not in inputs
    monkeypatch.setattr(wc, "monotonic", lambda: 911)
    with pytest.raises(ValueError, match="Review setup"):
        await wc.for_execution(owner, {"pending_id": "p"}, {})


@pytest.mark.asyncio
@pytest.mark.parametrize("flags", [7, -1066969697])
async def test_registered_pickup_lowers_without_empty_plate_claim(fleet, flags):
    fleet.bed_clear_memory().path.unlink()
    fleet.mqtt_client.home_flag = flags
    state = admitted(fleet)
    await position(fleet, state)
    assert fleet.mqtt_client.command["command"] == "project_file"
    assert not fleet.bed_clear_memory().path.exists()


def reviewed(fleet):
    return {**request(fleet), "experiment_spec": admitted(fleet).current_experiment_spec}


@pytest.mark.parametrize("flags,code", [
    (3, "BAMBU_X2D_HOMING_UNVERIFIED"),
    (None, "BAMBU_X2D_HOMING_UNVERIFIED")])
def test_partial_or_unknown_home_still_prevents_dispatch(fleet, flags, code):
    payload = reviewed(fleet)
    fleet.bed_clear_memory().path.unlink()
    fleet.mqtt_client.home_flag = flags
    result = invoke(fleet, payload)
    assert result["failure_code"] == code
    assert not result["ok"] and not fleet.mqtt_client.command


def test_losing_home_after_upload_cannot_publish_a_lower_only_file(fleet, monkeypatch):
    payload = reviewed(fleet)
    fleet.bed_clear_memory().path.unlink()
    upload = type(fleet)._prepare_bambu_http_artifact_route
    def change(*args, **kwargs):
        result = upload(*args, **kwargs)
        fleet.mqtt_client.home_flag = -1066969704
        return result
    monkeypatch.setattr(type(fleet), "_prepare_bambu_http_artifact_route", change)
    assert invoke(fleet, payload)["failure_code"] == "BAMBU_X2D_HOMING_UNVERIFIED"
    assert not fleet.mqtt_client.command


@pytest.mark.asyncio
async def test_live_home_preview_uses_the_bridge_without_claim_or_upload(fleet, monkeypatch):
    monitor = fleet.mqtt_client.read_monitor_snapshot
    def read(**kwargs):
        status = monitor(**kwargs)
        status["report"]["print"].update(home_flag=fleet.mqtt_client.home_flag, print_error=0)
        return status
    monkeypatch.setattr(fleet.mqtt_client, "read_monitor_snapshot", read)
    fleet.bed_clear_memory().path.unlink()
    owner = SimpleNamespace(_state=SimpleNamespace(mode=Mode.LIVE))
    monkeypatch.setattr(wc, "requirements", lambda owner: (True, True))
    fleet.mqtt_client.home_flag = -1066969704
    status = wc._supplied_motion(fleet, "bench")
    assert status == dict(printer="bench", home_before_lower=True, failure_code="")
    # A read-only display value must not change a valid review or issue a motion.
    inputs = dict(size=[50]*3, existing_specimen=True)
    owner._workcell_review = ("rev", wc.monotonic()+900, inputs)
    preview = {"revision": "rev", "printer_motion": status, "issues": []}
    monkeypatch.setattr(wc, "preview", AsyncMock(return_value=preview))
    assert await wc.for_execution(owner, {"pending_id":"p"}, {}) == inputs
    del owner._workcell_review
    with pytest.raises(ValueError, match="Review setup"):
        await wc.for_execution(owner, {"pending_id":"p"}, {})
    fleet.mqtt_client.home_flag = -1066969697
    assert wc._supplied_motion(fleet, "bench") == dict(printer="bench", home_before_lower=False, failure_code="")
    fleet.mqtt_client.home_flag = 3
    assert not wc._supplied_motion(fleet, "bench")
    assert not fleet.mqtt_client.command and not fleet.bed_clear_memory().path.exists()


@pytest.mark.parametrize("method", ["camera", "vision"])
def test_cold_start_retains_existing_machine_observation_support(fleet, method):
    fleet.mqtt_client.home_flag = -1066969704
    fleet.save_bed_clear_evidence(dict(bed_clear_verified=True, verification_method=method))
    before = fleet.bed_clear_memory().path.read_bytes()
    response = invoke(fleet, reviewed(fleet))
    assert response["ok"] and response["print_result"]["home_before_lower"]
    assert before == fleet.bed_clear_memory().path.read_bytes()


@pytest.mark.asyncio
async def test_workcell_get_keeps_telemetry_out_of_shared_configuration(monkeypatch):
    from app import experiment_library, main
    config = {"revision":"rev", "existing_specimen":True, "routes":[{"printer":"bench"}], "issues":[]}
    motion = {"printer":"bench", "home_before_lower":True, "failure_code":wc.PrinterMotionUnavailable.code}
    read = Mock(return_value=motion)
    monkeypatch.setattr(wc, "preview", AsyncMock(return_value=config))
    monkeypatch.setattr(wc, "_supplied_motion", read)
    monkeypatch.setattr(main, "_printer_bridge_manager", lambda: "manager")
    monkeypatch.setattr(experiment_library, "local", lambda req: None)
    view = await experiment_library.review_workcell(None, SimpleNamespace(headers={}), "p")
    assert view["printer_motion"] == motion and "printer_motion" not in config
    read.assert_called_once_with("manager", "bench")
    owner = SimpleNamespace(_state=SimpleNamespace(mode=Mode.LIVE),
                            _workcell_review=("rev", wc.monotonic()+900, {"size":[50]*3}))
    monkeypatch.setattr(wc, "requirements", lambda owner: (True,True))
    assert (await wc.for_execution(owner, {"pending_id":"p"}, {}))["size"] == [50]*3
    assert read.call_count == 1


@pytest.mark.parametrize("flags", [-1066969704, 0xC0675598])
def test_reviewed_lower_bed_uses_home_program_without_manual_observation(fleet, flags):
    # An ordinary supplied pickup has no outstanding post-ejection release.
    payload = reviewed(fleet)
    fleet.bed_clear_memory().path.unlink()
    fleet.mqtt_client.home_flag = flags
    result = invoke(fleet, payload)
    assert result["ok"] and result["print_result"]["published"]
    assert result["print_result"]["home_before_lower"] is True
    assert result["print_result"]["print_body_skipped"] is True
    assert result["print_result"]["post_print_action"] == "lower_bed"
    command = fleet.mqtt_client.command
    assert command["command"] == "project_file"
    with ZipFile(Path(result["upload"]["artifact"]["export_path"])) as archive:
        lines = archive.read(command["param"]).decode().splitlines()
    commands = [code for line in lines if (code := line.partition(";")[0].strip())]
    assert commands == ["G21", "G90", "G28", "M400", "G1 Z256 F600", "M400 P100", "M73 P100 R0"]
    assert not fleet.bed_clear_memory().path.exists()


def test_pending_ejection_is_still_checked_after_file_preparation(fleet, monkeypatch):
    payload = reviewed(fleet)
    fleet.mqtt_client.home_flag = -1066969704
    upload = type(fleet)._prepare_bambu_http_artifact_route

    def pending(*args, **kwargs):
        result = upload(*args, **kwargs)
        fleet.save_bed_clear_evidence({"bed_clear_required": True, "bed_clear_verified": False})
        return result

    monkeypatch.setattr(type(fleet), "_prepare_bambu_http_artifact_route", pending)
    result = invoke(fleet, payload)
    assert result["failure_code"] == "BAMBU_POST_EJECT_BED_NOT_CLEAR"
    assert not result["ok"] and not fleet.mqtt_client.command

@pytest.mark.parametrize("case", ["error", "in_progress", "retained"])
def test_registered_cold_pickup_still_honors_live_state(fleet, monkeypatch, case):
    payload = reviewed(fleet)
    fleet.bed_clear_memory().path.unlink()
    fleet.mqtt_client.home_flag = -1066969704
    read = fleet.mqtt_client.read_snapshot

    def report(**kwargs):
        data = read(**kwargs)
        if case == "error":
            data["report"]["print"]["print_error"] = 1
        elif case == "in_progress":
            data["report"]["print"]["gcode_state"] = "RUNNING"
        else:
            data["retained"] = True
        return data

    monkeypatch.setattr(fleet.mqtt_client, "read_snapshot", report)
    result = invoke(fleet, payload)
    assert not result["ok"] and not fleet.mqtt_client.command
    assert result["failure_code"] == ("BAMBU_X2D_HOMING_UNVERIFIED" if case == "retained"
                                      else "BAMBU_PRINTER_SAFE_STATE_NOT_VERIFIED")
