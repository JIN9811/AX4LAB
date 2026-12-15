from types import SimpleNamespace

import pytest

from utils.equipment_profiles import EquipmentProfileRegistry, EquipmentProfileStore
from device_bridges.lab_equipment.service import LabEquipmentBridge, BridgeError


def test_adapter_is_explicit_and_scoped_to_a_registered_profile(tmp_path):
    store = EquipmentProfileStore(tmp_path)
    service = LabEquipmentBridge(SimpleNamespace(
        profile=lambda key: EquipmentProfileRegistry.default(memory_root=tmp_path).get(key)), tmp_path)
    unbound = store.create("QM100T", manufacturer="Qmesys", model="QM100T")
    with pytest.raises(BridgeError, match="No Lab Equipment module"):
        service.resolve(unbound.profile_id)
    custom = store.create("Compression A", equipment_module="qm100t")
    assert store.selected_id() != custom.profile_id
    assert custom.to_safe_dict()["equipment_module"] == "qm100t"
    result = service.capabilities(custom.profile_id)
    assert result["profile_ids"] == [custom.profile_id]
    assert result["branch_modules"][0]["profile_ids"] == [custom.profile_id]
    assert result["csv_source"] == "automatic_exact_test_sample_file"
    store.delete(custom.profile_id)
    with pytest.raises(BridgeError):
        service.resolve(custom.profile_id)
    with pytest.raises(ValueError):
        store.create("Other", equipment_module="fake.module")


@pytest.mark.asyncio
async def test_new_qm_uses_local_raw_preflight_and_does_not_apply_profile(tmp_path, monkeypatch):
    from app import main
    from device_bridges.windows_pyautogui import qm_collection
    monkeypatch.setattr(main, "RUNTIME_PATHS", SimpleNamespace(memory_root=tmp_path))
    created = await main.create_equipment_profile(main.EquipmentProfileCreateRequest(
        label="Station B", equipment_module="qm100t"))
    key = created["profile"]["profile_id"]
    assert (await main.get_equipment_profile_agentic_run(key))["bridge_api"].endswith(f"/{key}/bridge")
    monkeypatch.setattr(main, "_equipment_profile_state", lambda profile: {})
    monkeypatch.setattr(main, "_equipment_bridge_for_profile", lambda profile: profile)
    monkeypatch.setattr(main, "_equipment_skill_flow_payload", lambda profile: {"readiness": {"ready": False}, "flow":{"blocks":[]}})
    monkeypatch.setattr(main.LabEquipmentAgent, "_preflight_skill_flow_resources",
                        lambda **kw: {"ok":True, "bridge_id":"worker-A"})
    def inspect(bridge, payload):
        assert payload == {"bridge_id":"worker-A", "equipment_profile_id":key}
        return {"ok": False, "failure_code":"missing:" + bridge}
    monkeypatch.setattr(qm_collection, "preflight_qm_raw_csv", inspect)
    result = await main.post_equipment_profile_preflight(key, main.EquipmentPreflightRequest())
    assert result["readiness"]["blockers"] == ["missing:" + key, "EQUIPMENT_SKILL_FLOW_NOT_READY"]
    assert result["non_actuating"] and result["readiness"]["status"] == "blocked"


@pytest.mark.parametrize("version", ["0.5.2", "0.5.3"])
@pytest.mark.parametrize("fault", ["missing", "worker", "profile", "disabled", "draft", None])
def test_qm_checks_both_stop_skills_before_any_command(tmp_path, monkeypatch, version, fault):
    from agents.equipment import agent
    profile = EquipmentProfileStore(tmp_path).create("Station", equipment_module="qm100t").profile_id
    def get(self, skill, rev):
        manifest = dict(lifecycle="deployed", target_profile=profile, deployment={"bridge_id":"A"})
        if skill == "qm100t_stop" and rev == version:
            if fault == "missing":
                raise agent.SkillContractError("not installed")
            if fault == "worker":
                manifest["deployment"]["bridge_id"] = "B"
            if fault == "profile":
                manifest["target_profile"] = "other"
            if fault == "disabled":
                manifest["enabled"] = False
            if fault == "draft":
                manifest["lifecycle"] = "draft"
        return {"manifest":manifest}
    monkeypatch.setattr(agent.EquipmentSkillRegistry, "get", get)
    result = agent.LabEquipmentAgent._preflight_skill_flow_resources(
        profile_id=profile, memory_root=tmp_path, registry_root=str(tmp_path / "skills"),
        blocks=[dict(id="start",skill={"skill_id":"qm100t_start","skill_version":"0.5.0"})])
    assert result["ok"] is (fault is None)
    if fault:
        assert result["skill_id"] == "qm100t_stop" and result["skill_version"] == version


@pytest.mark.asyncio
async def test_qm_export_uses_same_profile_and_worker_as_measurement(tmp_path):
    from unittest.mock import AsyncMock, Mock
    from agents.equipment import qm100t_cycle as qm

    cycle = object.__new__(qm.Cycle)
    cycle.profile_id = EquipmentProfileStore(tmp_path).create("Station", equipment_module="qm100t").profile_id
    cycle.state = SimpleNamespace(run_id="r", experiment_id="e", current_experiment_spec={
        "specimen_id": "s", "qm100t_trial": {"confirmed": True}})
    cycle.scope = qm.canonical_sha256(cycle.state.current_experiment_spec["qm100t_trial"])
    cycle.cancelled = None
    cycle.started = 123
    cycle.values = {"test_no": "e", "sample_no": "0"}
    cycle.store = Mock()
    cycle.store.claim_dispatch.return_value = ({"execution_id":"step"}, True)
    cycle.read = AsyncMock(return_value={})
    agent = SimpleNamespace(
        _run_equipment_skill=AsyncMock(return_value=SimpleNamespace(success=True, data={})),
        _call_tool=AsyncMock(return_value={"ok":True}))
    await cycle.run(agent, None, {"skill_id":"qm100t_collect_raw", "_qm_worker":"worker-A"})
    _, tool, payload = agent._call_tool.await_args.args
    assert tool == "equipment.pyautogui.collect_qm_raw_csv"
    assert payload["equipment_profile_id"] == cycle.profile_id
    assert payload["bridge_id"] == "worker-A"
