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


def test_no_foreign_or_unbound_step_inherits_parent_tools(tmp_path):
    from types import SimpleNamespace
    from orchestrator.langgraph_runtime import ModuleRuntimeContext
    from dataclasses import replace
    read = BridgeTool("sample.query", "equipment", "read", lambda p: {"ok": True})
    reg = ToolRegistry()
    reg.install_bridges([bridge(read)], memory_root=tmp_path)
    base = SimpleNamespace(tools=reg, active_backend="offline")
    module = {"id": "equipment", "tools": [read.name]}
    ctx = ModuleRuntimeContext(base, module, Stage.EQUIPMENT, active_internal_step={"handler":"agent.design_agent"})
    assert read.name not in ctx.tools.list_tools()
    with pytest.raises(PermissionError):
        ctx.tools.call(read.name)
    with pytest.raises(ValueError):
        ToolRegistry().install_bridges([bridge(replace(read, owner="ghost"))], memory_root=tmp_path)


def test_manual_first_blocks_graph_until_matching_terminal_receipt(tmp_path):
    from experiments.workcell import Workcell, Busy
    from test_workcell import sample
    cell = Workcell(tmp_path)
    entry = cell.begin_manual("lerobot.rollout.start")
    with pytest.raises(Busy):
        Workcell(tmp_path).begin(sample(), "equipment")
    cell.record_manual(entry, {"session_id":"this", "status":"running", "ok":True})
    terminal = {"ok":True, "status":"COMPLETED", "session_id":"wrong",
                "port_lease":{"current_availability":"available"}}
    assert not cell.observe_manual("lerobot.rollout.status", terminal)
    with pytest.raises(Busy):
        Workcell(tmp_path).begin(sample(), "manipulation")
    assert Workcell(tmp_path).observe_manual("lerobot.rollout.status", dict(terminal, session_id="this"))
    assert cell.begin(sample(), "manipulation")


def test_lost_manual_reply_is_not_a_release(tmp_path):
    from experiments.workcell import Workcell, Busy
    from test_workcell import sample
    cell = Workcell(tmp_path)
    entry = cell.begin_manual("equipment.pyautogui.run")
    cell.record_manual(entry, {"ok":False, "status":"timeout"})
    with pytest.raises(Busy):
        Workcell(tmp_path).begin(sample(), "equipment")


@pytest.mark.parametrize("conflict", [{"safe_stop_recommended": True}, {"status": "failed"}])
def test_contradictory_terminal_hold(tmp_path, conflict):
    from dataclasses import replace
    tool = meter([])
    bad = replace(tool, handler=lambda req: {**tool.handler(req), **conflict})
    with pytest.raises(ValueError):
        scoped(tmp_path, bad).call(tool.name, {"sample":"a"})
    assert ClaimStore(tmp_path).busy("utm_platen")


def test_child_inherits_only_the_current_running_ticket(tmp_path):
    from types import SimpleNamespace
    from orchestrator.langgraph_runtime import ModuleRuntimeContext
    from orchestrator.step_receipt import StepReceipt
    state = _state(Stage.EQUIPMENT)
    state.current_experiment_spec = {"specimen_id":"sample", "execution_policy":{"lab_equipment":"execute"}}
    receipt = StepReceipt(state, "equipment", SimpleNamespace(memory_root=tmp_path), tmp_path)
    receipt.start()
    assert receipt.ticket
    log = []
    tool = meter(log)
    reg = ToolRegistry()
    reg.install_bridges([bridge(tool)], memory_root=tmp_path)
    module = {"id":"equipment", "tools":[tool.name]}
    current = [state]
    ctx = ModuleRuntimeContext(SimpleNamespace(tools=reg, active_backend="offline"), module, state.stage,
        state=state, bound_owner="equipment", is_current_state=lambda s: current[0] is s,
        current_module=lambda: module)
    ctx.tools.bind_running_step(receipt.ticket)
    current[0] = None
    with pytest.raises(PermissionError):
        ctx.tools.call(tool.name, {"sample":"a"})
    current[0] = state
    assert ctx.tools.call(tool.name, {"sample":"a"})["ok"]
    assert len(log) == 1
    assert receipt.cell.busy("utm_platen")
    receipt.cell.finish(receipt.ticket, "refused")
    assert not receipt.cell.busy("utm_platen")


def test_colliding_wire_aliases_are_refused():
    from agents.harness.owner_decision import OwnerDecision
    from types import SimpleNamespace
    names = {"lerobot.rollout.start":{}, "propose_configured_rollout":{}}
    with pytest.raises(ValueError, match="alias"):
        OwnerDecision._bindings(SimpleNamespace(settings=SimpleNamespace(allowed_tools=list(names))), names)


@pytest.mark.asyncio
async def test_physical_console_relay_obeys_shared_ownership(tmp_path, monkeypatch):
    from app import main
    from experiments.workcell import Workcell
    from test_workcell import sample
    from device_bridges.lerobot import manipulation_api as api
    from types import SimpleNamespace
    from fastapi import HTTPException
    from starlette.requests import Request
    monkeypatch.setattr(main, "RUNTIME_PATHS", SimpleNamespace(memory_root=tmp_path))
    Workcell(tmp_path).begin(sample(), "equipment")
    async def transport(*args, **kwargs):
        pytest.fail("sent while busy")
    monkeypatch.setattr(api.ConsoleTransport, "request", transport)
    async def receive():
        return {"type":"http.request","body":b'{"mode":"physical"}'}
    req = Request({"type":"http","method":"POST","headers":[],"path":"/runs","scheme":"http",
                   "query_string":b"", "client":("127.0.0.1",1234),"server":("localhost",80)},receive)
    with pytest.raises(HTTPException) as err:
        await api.relay("runs", req)
    assert err.value.status_code == 409


def test_recovery_ack_is_not_completion(tmp_path):
    from experiments.workcell import Workcell
    cell = Workcell(tmp_path)
    key = cell.begin_manual("rs.recovery.start")
    active = dict(success=True, busy=True, incident_id="x", attempt_id="a", available=True)
    assert not cell.record_manual(key, active, synchronous=True)
    assert not cell.observe_manual("rs.recovery.status", dict(active, busy=False, attempt_id="b"))
    assert cell.observe_manual("rs.recovery.status", dict(active, busy=False))


def test_manual_manipulation_uses_matching_rollout_terminal(tmp_path):
    from experiments.workcell import Workcell
    cell = Workcell(tmp_path)
    key = cell.begin_manual("lerobot.manipulation.start")
    cell.record_manual(key, dict(workflow="rollout", session_id="a", status="running"))
    assert cell.observe_manual("lerobot.rollout.status", dict(
        ok=True, status="STOPPED", session_id="a", port_lease={"current_availability":"available"}))


def test_manual_local_precheck_is_a_proven_no_send(tmp_path):
    from experiments.workcell import Workcell
    cell = Workcell(tmp_path)
    key = cell.begin_manual("lerobot.rollout.start")
    refused = dict(ok=False, status="blocked", session_id="", failure_code="LEROBOT_DEVICE_PORT_REQUIRED",
                   step_trace=[dict(step="PRECHECK", status="blocked")])
    assert cell.record_manual(key, refused)
    assert not cell.busy("utm_platen")


def test_utm_readback_does_not_claim_an_unseen_command(tmp_path):
    from device_bridges.windows_pyautogui.dispatch import send_once
    from utils.equipment_runtime_service import EquipmentRuntimeService
    store = EquipmentRuntimeService(tmp_path)
    command = dict(run_id="run", specimen_id="sample", sequence_id="seq", program_id="utm_compression_start_v1")
    assert send_once(store, "live", "test", "worker", command, None) is None
    assert store.list() == []
