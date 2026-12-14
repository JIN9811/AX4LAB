"""Simulator must isolate even a request with stale physical options."""
import pytest
from device_bridges.simulator.printer_sim import PrinterSimulator


@pytest.mark.parametrize("path", ["physical_print", "installed_printer", "virtual"])
def test_virtual_has_no_transfer_or_motion(tmp_path, path):
    sim = PrinterSimulator(repo_root=tmp_path)
    payload = {"test_printer_path": path, "allow_test_printer_live": True,
               "runtime_mode": "live", "test_printer_transport": "real"}
    result = sim.execute("prepare", payload)
    assert result["ok"] and not result["physical_transport"]
    assert not result["print_result"]["published"]
    assert not result["ejection_result"]["physical_actuation"]
    assert payload["runtime_mode"] == "live"
    assert sim.execute("health", {})["ok"]
    assert not sim.execute("unknown", {})["ok"]
