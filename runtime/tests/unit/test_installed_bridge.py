"""Only synthetic, synchronous handlers; no network or equipment."""
import json

import pytest

from device_bridges.module_contract import BridgeModule, BridgeTool
from experiments.resource_claims import ClaimStore
from mcp_tools.tool_registry import ToolRegistry
from orchestrator.langgraph_runtime import ModuleToolRegistryProxy
from orchestrator.state import Stage
from test_guardian_tool_shield import _state


def bridge(*tools, names=None):
    return BridgeModule("sample", "1.0.0", json.dumps({"tools": names or [x.name for x in tools]}),
                        install=lambda: tools)


def meter(log, *, approval="run-1", verified=True, resource="utm_platen"):
    def record(request):
        log.append(request)
        return {"ok": True, "terminal": True, "receipt": request["sample"] if verified else "wrong"}
    return BridgeTool("sample.measure", "equipment", "device", record, resources=(resource,),
        approval=lambda state, payload: approval if payload.get("sample") == "a" else None,
        verify=lambda approval, request, result: result.get("receipt") == request["sample"])


def scoped(tmp_path, tool, *, owner="equipment", state=None):
    reg = ToolRegistry()
    reg.install_bridges([bridge(tool)], memory_root=tmp_path)
    s = state or _state(Stage.EQUIPMENT)
    return ModuleToolRegistryProxy(reg, [tool.name], s.stage, state=s, module_id=owner)


def test_registry_all_or_nothing_and_no_descriptor_execution(tmp_path):
    reg = ToolRegistry()
    reg.register("existing", lambda p: p)
    read = BridgeTool("sample.query", "equipment", "read", lambda p: {"ok": True})
    for problem in (bridge(read), bridge(read, names=["bad"]),
                    bridge(BridgeTool("existing", "equipment", "read", lambda p: p))):
        with pytest.raises(ValueError):
            reg.install_bridges([bridge(read), problem], memory_root=tmp_path)
        assert reg.list_tools() == ["existing"]
    with pytest.raises(ValueError):
        BridgeTool("sample.bad", "equipment", "unknown", lambda p: p)
    with pytest.raises(ValueError):
        BridgeTool("sample.bad", "equipment", "device", lambda p: p)
    proxy = scoped(tmp_path, read)
    assert proxy.call(read.name)["ok"]
    with pytest.raises(PermissionError):
        proxy._base.call(read.name)
    with pytest.raises(ValueError):
        proxy._base.register(read.name, lambda _: {})


def test_no_unapproved_or_wrong_owner_and_paused_cannot_act(tmp_path):
    log = []
    tool = meter(log)
    for proxy in [scoped(tmp_path, tool, owner="design"), scoped(tmp_path, meter(log, approval=""))]:
        with pytest.raises(PermissionError):
            proxy.call(tool.name, {"approved": True, "sample": "a"})
    state = _state(Stage.EQUIPMENT)
    state.is_paused = True
    assert scoped(tmp_path, tool, state=state).call(tool.name, {"sample": "a"})["ok"] is False
    assert log == []


def test_mismatched_evidence_fences_resource_across_restart(tmp_path):
    log = []
    tool = meter(log, verified=False)
    with pytest.raises(ValueError, match="evidence"):
        scoped(tmp_path, tool).call(tool.name, {"sample": "a"})
    with pytest.raises(PermissionError):
        scoped(tmp_path, meter(log, approval="run-2")).call(tool.name, {"sample": "a"})
    assert len(log) == 1
    assert ClaimStore(tmp_path).busy("utm_platen")


def test_printer_reservation_and_extension_exclude_each_other(tmp_path):
    store = ClaimStore(tmp_path)
    action = dict(run_id="r", cycle=1, specimen_id="s", stage="specimen", operation="manual",
                  attempt=1, digest="digest")
    binding = dict(resource="printer:fixture", station="left", revision="1", printer_profile_id="p1")
    assert store.reserve(action, binding)["dispatch"]
    for resource in ("printer:fixture", "pickup:left"):
        with pytest.raises(PermissionError):
            store.begin_extension("bridge:1", (resource,))
    store.record(action, {"not_dispatched": True})
    store.begin_extension("bridge:1", ("printer:fixture",))
    assert not store.reserve(action, binding)["dispatch"]


def test_unknown_delivery_survives_restart_and_hides_foreign_tool(tmp_path):
    from dataclasses import replace
    def disconnect(_):
        raise TimeoutError("lost reply")
    tool = replace(meter([]), handler=disconnect)
    with pytest.raises(TimeoutError):
        scoped(tmp_path, tool).call(tool.name, {"sample": "a"})
    assert ClaimStore(tmp_path).busy("utm_platen")
    assert tool.name not in scoped(tmp_path, tool, owner="other").list_tools()


def test_verified_effect_releases_but_cannot_replay_same_authorization(tmp_path):
    tool = meter([])
    proxy = scoped(tmp_path, tool)
    assert proxy.call(tool.name, {"sample": "a"})["ok"]
    assert not ClaimStore(tmp_path).busy("utm_platen")
    with pytest.raises(PermissionError):
        scoped(tmp_path, tool).call(tool.name, {"sample": "a"})
    assert scoped(tmp_path, meter([], approval="run-2")).call(tool.name, {"sample": "a"})["ok"]


def test_existing_manual_entry_points_respect_graph_ownership_but_preserve_stop(tmp_path):
    from experiments.workcell import Workcell, Busy
    from test_workcell import sample
    cell = Workcell(tmp_path)
    ticket = cell.begin(sample(), "manipulation")
    cell.finish(ticket, "unknown")
    restarted = Workcell(tmp_path)
    for action in ("lerobot.rollout.start", "lerobot.replay.start", "lerobot.teleoperate.start",
                   "lerobot.record.start", "equipment.pyautogui.run"):
        with pytest.raises(Busy):
            restarted.check_manual_entry(action)
    for action in ("lerobot.rollout.stop", "lerobot.replay.status", "utm_stop_or_abort_v1"):
        restarted.check_manual_entry(action)
    assert "utm_platen" in restarted.occupied()


@pytest.mark.asyncio
async def test_manual_agentic_run_blocked_before_bridge_lookup(monkeypatch, tmp_path):
    from app import main
    from types import SimpleNamespace
    from experiments.workcell import Workcell
    from test_workcell import sample
    from fastapi import HTTPException
    monkeypatch.setattr(main, "RUNTIME_PATHS", SimpleNamespace(memory_root=tmp_path))
    monkeypatch.setattr(main, "_equipment_profile_registry", lambda: pytest.fail("accessed busy bridge"))
    Workcell(tmp_path).begin(sample(), "manipulation")
    with pytest.raises(HTTPException) as err:
        await main.post_equipment_profile_agentic_run("sample", main.EquipmentAgenticRunRequest(confirm_execute=True))
    assert err.value.status_code == 409 and err.value.detail == "WORKCELL_OCCUPIED"
