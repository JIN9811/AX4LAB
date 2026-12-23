"""Unrelated saved ejection settings cannot invalidate telemetry or a virtual print."""
import pytest

from device_bridges.printer_fleet import dispatch
from tests.unit.test_bambu_existing_specimen import fleet, invoke, request


@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("operation", ["health", "virtual", "reviewed_park", "physical_preflight"])
def test_finish_configuration_only_applies_to_operations_using_it(fleet, operation):
    fleet.autoejection_memory().path.write_text('{"post_print_action":"auto_eject","ejection_bed_c":42}')
    if operation == "physical_preflight":
        with pytest.raises(ValueError, match="Invalid post-print action"):
            fleet.prepare({"runtime_mode": "live", "execution_policy_mode": "preflight_only"})
    elif operation == "virtual":
        result = fleet.prepare({"runtime_mode": "test"})
        assert result["status"] == "VIRTUAL_BAMBU_READY" and not result["print_result"]["published"]
    elif operation == "health":
        result = fleet.health({"runtime_mode": "live", "force_mqtt_refresh": True})
        assert dispatch.fresh_state(result, fleet.config.default_profile)
        assert result["observed_job_state"] == "IDLE"
    else:
        result = invoke(fleet, request(fleet))
        assert result["ok"] and result["print_result"]["print_body_skipped"]
        assert result["print_result"]["post_print_action"] == "lower_bed"
        assert not result["ejection_result"]["actuation_performed"]
        return
    assert fleet.mqtt_client.command is None


@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("flag", ["health_only", "status_only"])
@pytest.mark.parametrize("valid", [True, False])
def test_disconnected_status_preserves_saved_finish_when_readable(fleet, flag, valid):
    fleet.config.default_profile.connection_memory_path.unlink()
    if not valid:
        fleet.autoejection_memory().path.write_text('{"post_print_action":"auto_eject","ejection_bed_c":42}')
    result = fleet.prepare({"runtime_mode": "live", flag: True})
    assert not result["ok"] and result["status"] == "connection_info_required"
    assert result["failure_code"] == "BAMBU_CONNECTION_INFO_REQUIRED"
    if valid:
        assert result["autoejection"] == fleet.autoejection_status()
    else:
        assert "autoejection" not in result
    assert fleet.mqtt_client.command is None


@pytest.mark.usefixtures("handoff_no_external")
def test_bad_physical_finish_cannot_leave_a_reservation(fleet):
    fleet.autoejection_memory().path.write_text('{"post_print_action":"auto_eject","ejection_bed_c":42}')
    payload = request(fleet)
    del payload["existing_specimen"]
    assert dispatch.admission(fleet, payload) == "printer:waiting"
    assert not dispatch.dispatch(fleet, payload)["ok"]
    assert not dispatch.ClaimStore(fleet.memory_root).path.exists()
    assert fleet.mqtt_client.command is None
