"""Production registry and real disk-backed claims with transport replaced locally."""
import pytest
from device_bridges.printer_fleet.bridge import PrinterDeviceBridgeManager, BambuConnectionMemory
from mcp_tools.printer_tools import register_printer_tools
from mcp_tools.tool_registry import ToolRegistry


@pytest.fixture
def cell(tmp_path, monkeypatch):
    profiles = {}
    for key in ("a", "b"):
        path = tmp_path / "memory" / "printers" / key / "connection.json"
        BambuConnectionMemory(path).save_from_payload(dict(host="example-"+key, serial="S"+key, access_code="test"))
        profiles[key] = dict(label="Same", protocol="bambu_lan_v1", station="bench",
                             verified=True, capabilities={"build_volume_main_mm": [100, 100, 100]})
    cfg = {"printer": dict(profiles=profiles, default_profile_id="a")}
    observed = []
    def fake(self, profile, payload, *, selection_reason):
        if payload.get("health_only"):
            return dict(ok=True, observed_job_state="IDLE", mqtt_snapshot={"cache_age_sec": 0})
        observed.append((profile.profile_id, self.profile_root().name))
        return dict(ok=True, status="PRINT_STARTED", print_result={"published": True,
                     "post_publish_status": {"task_id": "same-id", "status": "running"}})
    monkeypatch.setattr(PrinterDeviceBridgeManager, "_prepare_bambu", fake)
    manager = PrinterDeviceBridgeManager.from_devices_config(cfg, repo_root=tmp_path)
    def registry():
        registry = ToolRegistry()
        register_printer_tools(registry, cfg, repo_root=tmp_path)
        return registry
    req = dict(run_id="run", specimen_id="s", runtime_mode="live", print={"start_immediately": True},
               experiment_spec=dict(specimen_id="s", specimen_size_mm=[30]*3,
               printer_selection=dict(policy="fixed", active_profile_id="b", allowed_profile_ids=["b"], station="bench")))
    from device_bridges.printer_fleet.dispatch import snapshot
    manager.save_fleet_selection("b")
    req["experiment_spec"]["printer_selection"] = snapshot(manager)
    return manager, registry, req, observed


def test_binding_survives_default_switch(cell):
    manager, registry, req, observed = cell
    result = registry().call("printer.prepare", req)
    assert observed == [("b", "b")]
    assert result["device_assignment"]["printer_profile_id"] == "b"
    assert result["job"]["device"].startswith("printer:")
    manager.save_fleet_selection("a")
    from device_bridges.printer_fleet.dispatch import bound_manager
    assert bound_manager(manager, result["device_assignment"]).fleet_selection()[0].profile_id == "b"


def test_design_carries_authorized_selection(cell):
    from agents.design.agent import DesignAgent
    from orchestrator.state import OrchestratorState
    _, _, req, _ = cell
    state = OrchestratorState(run_id="run", experiment_id="test", current_experiment_spec=req["experiment_spec"])
    assert DesignAgent()._resolve_constraints(state)["printer_selection"] == req["experiment_spec"]["printer_selection"]


def test_nested_conflict(cell):
    _, registry, req, observed = cell
    result = registry().call("printer.prepare", dict(req, printer_profile_id="a"))
    assert not observed and result["status"] == "blocked"


def test_manual_race(cell):
    manager, registry, req, observed = cell
    registry().call("printer.prepare", req)
    from device_bridges.printer_fleet.dispatch import manual_intent
    manager.save_fleet_selection("b")
    with pytest.raises(ValueError):
        manual_intent(manager, "publish")
    assert len(observed) == 1


def test_recovery_does_not_republish(cell):
    manager, registry, req, observed = cell
    result = registry().call("printer.prepare", req)
    assert not registry().call("printer.prepare", req)["ok"]
    assert len(observed) == 1
    binding = result["device_assignment"]
    from device_bridges.printer_fleet.dispatch import reconcile
    assert reconcile(manager, binding, {"printer_profile_id": "a", "task_id": "same-id", "terminal": True})["status"] == "reconciliation_required"


@pytest.mark.parametrize("attack", ["unversioned", "widened", "unsupported"])
def test_approval_cannot_be_widened(cell, attack):
    manager, registry, req, observed = cell
    from device_bridges.printer_fleet.dispatch import snapshot
    manager.save_fleet_selection("b")
    policy = snapshot(manager)
    req["experiment_spec"]["printer_selection"] = policy
    if attack == "unversioned":
        policy.pop("revisions")
    elif attack == "widened":
        policy.update(policy="auto", allowed_profile_ids=["a", "b"])
    else:
        req["printing_requirements"] = {"support_required": True}
    assert not registry().call("printer.prepare", req)["ok"]
    assert not observed


def test_auto_uses_ready_instance_and_preserves_binding(cell, monkeypatch):
    manager, registry, req, observed = cell
    from device_bridges.printer_fleet.dispatch import snapshot
    from device_bridges.printer_fleet.management import save_policy
    save_policy(manager, "a", "auto", ["a", "b"])
    req["experiment_spec"]["printer_selection"] = snapshot(manager)
    prepare = PrinterDeviceBridgeManager._prepare_bambu
    def busy(self, profile, payload, **kwargs):
        if profile.profile_id == "a" and payload.get("health_only"):
            return dict(ok=True, observed_job_state="RUNNING")
        return prepare(self, profile, payload, **kwargs)
    monkeypatch.setattr(PrinterDeviceBridgeManager, "_prepare_bambu", busy)
    result = registry().call("printer.prepare", req)
    assert observed == [("b", "b")]
    assert result["device_assignment"]["printer_profile_id"] == "b"
