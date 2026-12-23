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
            return dict(ok=True, observed_job_state="IDLE", selected_printer={"profile_id":profile.profile_id},
                        mqtt_snapshot={"ok":True,"state_age_sec": 0})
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


@pytest.mark.parametrize("allow,dry", [(False,False), (True,True)])
def test_experiment_denies_physical_override(cell, allow, dry):
    from experiments.api import ExperimentRuntime
    _, registry, req, observed = cell
    result = ExperimentRuntime(registry()).evaluate(dict(run_id="run", candidate=dict(parameters=req),
        execution=dict(mode="live", bridge="printer", allow_physical=allow, dry_run=dry)))
    assert not observed and not result["ok"]


def test_definite_gate_refusal_releases_claim(cell, monkeypatch):
    manager, registry, req, _ = cell
    from device_bridges.printer_fleet.dispatch import resource
    from experiments.resource_claims import ClaimStore
    original = PrinterDeviceBridgeManager._prepare_bambu
    def fake(self, profile, payload, **kwargs):
        if payload.get("health_only"):
            return original(self, profile, payload, **kwargs)
        return dict(ok=False, print_result=dict(status="blocked", published=False, will_publish=False))
    monkeypatch.setattr(PrinterDeviceBridgeManager, "_prepare_bambu", fake)
    assert not registry().call("printer.prepare", req)["ok"]
    assert not ClaimStore(manager.memory_root).busy(resource(manager.config.profile("b")))


def test_waiting_raises_a_structured_printer_alert():
    from app.controller import MainController
    device, component, detail = MainController._hardware_alert_component(
        "printer", "printer.prepare", "PRINTER_ASSIGNMENT_UNAVAILABLE", "No approved printer")
    assert device == "printer" and component and detail


@pytest.mark.parametrize("flag", ["health_only", "status_only"])
def test_text_false_never_bypasses_admission(cell, flag):
    _, registry, req, observed = cell
    req.pop("experiment_spec")
    req[flag] = "false"
    assert not registry().call("printer.prepare", req)["ok"]
    assert not observed


@pytest.mark.parametrize("age", [None, 999])
def test_no_fresh_evidence_no_assignment(cell, monkeypatch, age):
    _, registry, req, observed = cell
    original = PrinterDeviceBridgeManager._prepare_bambu
    def fake(self, profile, payload, **kwargs):
        result = original(self, profile, payload, **kwargs)
        if payload.get("health_only"):
            result["mqtt_snapshot"] = {"ok": True}
            if age is not None:
                result["mqtt_snapshot"]["state_age_sec"] = age
        return result
    monkeypatch.setattr(PrinterDeviceBridgeManager, "_prepare_bambu", fake)
    assert registry().call("printer.prepare", req)["status"] == "waiting"
    assert not observed


def test_stale_vision_never_releases_assignment(cell):
    from types import SimpleNamespace
    from app.controller import MainController
    manager, registry, req, _ = cell
    result = registry().call("printer.prepare", req)
    from device_bridges.printer_fleet.dispatch import reconcile
    from experiments.resource_claims import ClaimStore
    binding = result["device_assignment"]
    reconcile(manager, binding, dict(terminal=True, task_id="same-id", printer_profile_id="b"))
    result.update(printer_path="physical_print", printer_completion_verified=True)
    controller = object.__new__(MainController)
    controller._bound_printer = lambda _: manager
    controller._state = SimpleNamespace(run_id="other", loop_count=42, current_experiment_spec={"specimen_id": "different"},
                                        run_metadata={"specimen_result": result})
    controller._merge_vision_completion_into_specimen_result({"spc_autoejection_confirmation":{"confirmed":True}})
    assert ClaimStore(manager.memory_root).busy(binding["resource"])


def test_retry_after_readiness_loss_before_any_effect(cell, monkeypatch):
    _, registry, req, observed = cell
    prepare = PrinterDeviceBridgeManager._prepare_bambu
    readings = iter(["IDLE","RUNNING","IDLE","IDLE"])
    def changing(self, profile, payload, **kwargs):
        result = prepare(self, profile, payload, **kwargs)
        if payload.get("health_only"):
            result["observed_job_state"] = next(readings)
        return result
    monkeypatch.setattr(PrinterDeviceBridgeManager, "_prepare_bambu", changing)
    assert registry().call("printer.prepare", req)["status"] == "waiting"
    assert not observed
    assert registry().call("printer.prepare", req)["ok"]
    assert observed == [("b","b")]


def test_interruption_keeps_lease_on_restart(cell, monkeypatch):
    manager, registry, req, observed = cell
    original = PrinterDeviceBridgeManager._prepare_bambu
    def interrupted(self, profile, payload, **kwargs):
        result = original(self, profile, payload, **kwargs)
        if not payload.get("health_only"):
            raise OSError("lost acknowledgement")
        return result
    monkeypatch.setattr(PrinterDeviceBridgeManager, "_prepare_bambu", interrupted)
    assert not registry().call("printer.prepare", req)["ok"]
    assert not registry().call("printer.prepare", req)["ok"]
    assert observed == [("b","b")]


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
