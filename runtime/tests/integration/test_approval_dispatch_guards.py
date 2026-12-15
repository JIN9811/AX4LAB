"""Exercise production API/preflight/serialization with the final transport denied."""
from copy import deepcopy
import hashlib
import inspect
import json
import os
from pathlib import Path
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.integration.test_orchestrator_setup_loop import actual_controller


@pytest.fixture(autouse=True)
def isolated_process(monkeypatch):
    from tools.repository_layout.sandbox import require_boundary, boundary_probe
    require_boundary()
    monkeypatch.setenv("AUTONOMOUS_BACKEND", "vllm")
    import subprocess
    original = subprocess.check_output
    def no_font_discovery(command, *args, **kwargs):
        if command in (["fc-list", "--help"], ["fc-list", "--format=%{file}\\n"]):
            raise FileNotFoundError("Offline fixture uses Matplotlib's bundled fonts")
        return original(command, *args, **kwargs)
    monkeypatch.setattr(subprocess, "check_output", no_font_discovery)
    return boundary_probe()


@pytest.fixture
def api(actual_controller, monkeypatch):
    controller, guard = actual_controller
    import app.bootstrap
    monkeypatch.setattr(app.bootstrap, "load_runtime", lambda: controller)
    from app import main
    monkeypatch.setattr(main, "controller", controller)
    monkeypatch.setattr(main, "RUNTIME_PATHS", controller._deps.paths)
    return TestClient(main.app), main, controller, guard


def evidence_root():
    """Keep optional browser replay captures outside the read-only source tree."""
    root = Path(os.environ.get("ATR_REVIEW_EVIDENCE_DIR", "/tmp/ax4lab-review-evidence"))
    root.mkdir(parents=True, exist_ok=True)
    return root


def evidence(name, value):
    root = evidence_root()
    (root / f"{name}.json").write_text(json.dumps(value, indent=2, default=str))


def test_actual_utm_api_stops_at_serialized_device_transport(api, tmp_path, monkeypatch, isolated_process):
    from device_bridges.windows_pyautogui.bridge import WindowsPyAutoGUIBridge, WindowsPyAutoGUIBridgeConfig
    from utils.equipment_profiles import EquipmentProfileRegistry, EquipmentProfileStore, build_execution_contract

    client, app, controller, guard = api
    monkeypatch.setattr(app, 'EQUIPMENT_RUNTIME_ROOT', controller._deps.paths.memory_root / 'equipment_runtime')
    controller._state.current_experiment_spec = {"specimen_id": "offline-design-001"}
    paths = controller._deps.paths
    catalog = EquipmentProfileStore(paths.memory_root)
    catalog.apply('utm_windows_v1')
    selected = EquipmentProfileRegistry.default(memory_root=paths.memory_root).get(catalog.selected_id())
    contract = build_execution_contract(selected, runtime_mode='live')
    devices = {
        'equipment': {'mode': 'live', 'windows_pyautogui': {'allow_live_execute': True,
            'artifact_dir': str(tmp_path / 'artifacts'), 'connection_memory_path': str(tmp_path / 'connection.json'),
            'utm_profile_memory_path': str(tmp_path / 'utm-profile.json')}}}
    bridge = WindowsPyAutoGUIBridge(WindowsPyAutoGUIBridgeConfig.from_devices_config(devices, paths=paths))
    assert bridge.config.equipment_profile_id == contract.profile_id == catalog.selected_id()
    assert contract.provider == 'windows_pyautogui'
    assert bridge.save_connection({"candidate_alias": "offline-recorder", "host": "192.0.2.42", "port": 8765,
                                   "token": "synthetic-offline-token", "select": True})["ok"]
    locators = {name: {"image_path": f"{name}.png"} for name in selected.required_locators}
    profile = {"program_id": contract.program_id, "export_glob": "*.csv",
               "require_screen_assertions": True, **contract.bridge_payload, "locators": locators}
    assert bridge.save_utm_profile(profile)["ok"]
    monkeypatch.setattr(app, "_equipment_bridge", lambda: bridge)
    captured = []

    def transport(_transport, request):
        assert request.url.host == "192.0.2.42"
        assert 'synthetic-offline-token' not in request.content.decode()
        body = json.loads(request.content) if request.content else None
        captured.append({"method": request.method, "path": request.url.path, "body": body,
                         "serialized_json": request.content.decode(),
                         "transmitted": False, "source": "offline_transport_fixture"})
        replies = {
            "/health": {"ok": True, "status": "ready", "pyautogui": {"available": True, "failsafe": True}},
            "/programs": {"ok": True, "programs": [{"program_id": profile["program_id"]}]},
            "/locators": {"ok": True, "locators": [{"name": name} for name in locators]},
            "/request-log": {"ok": True, "event_count": 0, "execute_event_seen": False},
        }
        if request.url.path == "/execute":
            # Capture the serialized production command, then refuse device delivery.
            return httpx.Response(503, json={"ok": False, "status": "offline_transport_blocked"}, request=request)
        assert request.method == "GET" and request.url.path in replies, str(request.url)
        return httpx.Response(200, json=deepcopy(replies[request.url.path]), request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", transport)
    route = "/api/equipment/windows/run-program"
    request = {**profile, "confirm_execute": False}
    denied = client.post(route, json=request)
    assert denied.status_code == 400 and captured == []

    unpaired = WindowsPyAutoGUIBridge(WindowsPyAutoGUIBridgeConfig(
        mode="live", allow_live_execute=True, artifact_dir=tmp_path / "unpaired-artifacts",
        connection_memory_path=tmp_path / "unpaired.json",
        utm_profile_memory_path=tmp_path / "utm-profile.json"))
    monkeypatch.setattr(app, "_equipment_bridge", lambda: unpaired)
    blocked = client.post(route, json={"program_id": profile["program_id"], "confirm_execute": True,
                                      "require_screen_assertions": True})
    assert blocked.status_code == 200 and not blocked.json()["ok"], blocked.text
    assert not any(row["path"] == "/execute" for row in captured)

    monkeypatch.setattr(app, "_equipment_bridge", lambda: bridge)
    response = client.post(route, json={**request, "confirm_execute": True})
    assert response.status_code == 200, response.text
    result = response.json()
    commands = [row for row in captured if row["path"] == "/execute"]
    evidence("utm-endpoint-progress", {"requests": captured, "result": result})
    assert len(commands) == 1, result
    assert result["ok"] is False and result["status"] == "effect_unknown"
    assert result["pre_execution_preflight"]["ready_for_autonomous_profile"] is True
    command = commands[0]["body"]
    assert command["run_id"] == controller._state.run_id
    assert command["specimen_id"] == "offline-design-001"
    assert command["program_id"] == contract.program_id
    assert commands[0]['method'] == 'POST' and commands[0]['path'] == '/execute'
    assert command['sequence'] == bridge.config.registered_programs[contract.program_id]['sequence']
    assert not any(row['path'].startswith('/computer-use/') for row in captured)
    assert guard.physical_call_count == 0 and not guard.denied
    # The next HTTP request constructs a fresh bridge against the same persistent store.
    restarted = WindowsPyAutoGUIBridge(bridge.config)
    monkeypatch.setattr(app, "_equipment_bridge", lambda: restarted)
    retry = client.post(route, json={**request, "confirm_execute": True})
    assert retry.status_code == 200 and not retry.json()['ok']
    assert retry.json()["dispatch_replayed"] and retry.json()["status"] == "effect_unknown"
    assert len([row for row in captured if row['path'] == '/execute']) == 1
    from device_bridges.windows_pyautogui.tools import register_equipment_tools
    from mcp_tools.tool_registry import ToolRegistry
    registry = ToolRegistry()
    register_equipment_tools(registry, devices, paths=paths)
    guard.allowed_tools.add("equipment.pyautogui.run")
    replay = registry.call("equipment.pyautogui.run", command)
    # DeviceJobQueue adds job/session metadata: same logical operation, different bytes.
    assert replay["execution_id"] == result["execution_id"]
    assert replay["failure_code"] == "UTM_DISPATCH_CONFLICT" and not replay["retryable"]
    assert len([row for row in captured if row["path"] == "/execute"]) == 1
    evidence("utm-endpoint", {"route": route, "stage": "equipment", "namespace": isolated_process,
        "approval_denied_status": denied.status_code, "preflight_rejection": blocked.json(),
        "requests": captured, "result": result, "physical_calls": 0,
        "same_confirmation_dispatch_attempts": 1, "tool_replay_same_claim": True, "worker_side_deduplication_verified": False,
        "selected_profile": selected.to_safe_dict(), "execution_contract": contract.to_safe_dict(),
        "profile_selection_source": "Isolated fixture catalogue; host saved selection is not exercised",
        "profile_version": "v1 in profile_id; no separate version field exists",
        "profile_sha256": hashlib.sha256(json.dumps(selected.to_safe_dict(), sort_keys=True).encode()).hexdigest(),
        "program_sha256": hashlib.sha256(json.dumps(bridge.config.registered_programs[contract.program_id], sort_keys=True).encode()).hexdigest(),
        "bridge_run_source_sha256": hashlib.sha256(inspect.getsource(WindowsPyAutoGUIBridge.run).encode()).hexdigest(),
        "skill_id": None, "skill_version": None,
        "skill_scope": "The selected setup macro route does not resolve or execute a versioned Skill package",
        "limitation": "Synthetic readiness; captured request is not a Windows worker or UTM execution."})




def test_active_approval_queue_survives_event_eviction_and_ignores_orphans(api, monkeypatch):
    client, app, controller, guard = api
    run_id = controller._state.run_id
    base = f"/api/runs/{run_id}/approvals"
    controller._state.run_metadata["runtime_approvals"] = {
        "gate": {"approval_id":"real","status":"pending","stage":"equipment"}}
    orphan = {"run_id":run_id,"type":"approval.requested","payload":{"approval_id":"orphan"}}
    monkeypatch.setattr(controller, "recent_events",lambda *a, **kw:[orphan])
    assert [item["approval_id"] for item in client.get(base).json()["pending"]] == ["real"]
    assert client.post(base+"/orphan/resolve",json={"decision":"approved"}).status_code == 404
    assert client.post(base+"/real/resolve",json={"decision":"approved"}).json()["ok"]
    assert client.post(base+"/real/resolve",json={"decision":"rejected"}).status_code != 200


@pytest.mark.parametrize("changed",["version","route","specimen","goal","module","relaxed_module","setup","objective","unchanged"])
def test_module_gate_requires_exact_reviewed_route_and_inputs(api, tmp_path, changed):
    import asyncio
    from tests.unit.test_langgraph_runtime import _approval_test_loop
    loop,state,agent,_ = _approval_test_loop(tmp_path)
    asyncio.run(loop.step())
    approvals = state.run_metadata["runtime_approvals"]
    gate = next(iter(approvals.values()))
    gate["status"] = "approved"
    state.is_paused = False
    if changed == "version":
        loop._graph_config.version = "1.9.8"
    elif changed == "route":
        loop._graph_config.transitions["design"] = "guardian"
    elif changed == "specimen":
        state.current_experiment_spec["specimen_id"] = "another"
    elif changed == "goal":
        state.active_goal = "New target"
    elif changed == "module":
        loop._module_configs["design"]["revision"] = "changed"
    elif changed == "relaxed_module":
        loop._module_configs["design"].update(id="renamed", safety={})
    elif changed == "setup":
        state.run_metadata["experimental_setup_snapshot"] = {"revision":2}
    elif changed == "objective":
        state.current_experiment_objective = {"version":2}
    asyncio.run(loop.step())
    if changed == "unchanged":
        assert agent.run_count == 1
    else:
        new = next(iter(approvals.values()))
        assert agent.run_count == 0 and new["status"] == "pending"
        assert new["approval_id"] != gate["approval_id"]
        assert new["binding"] != gate["binding"]


def test_stale_resolution_returns_a_reviewable_replacement(api, tmp_path, monkeypatch):
    import asyncio
    from tests.unit.test_langgraph_runtime import _approval_test_loop
    client, app, controller, _ = api
    loop, state, agent, _ = _approval_test_loop(tmp_path)
    monkeypatch.setattr(controller, "_state", state)
    monkeypatch.setattr(controller, "_new_execution_run_loop", lambda **kwargs: loop)
    asyncio.run(loop.step())
    base = f"/api/runs/{state.run_id}/approvals"
    first, = client.get(base).json()["pending"]
    state.active_goal = "revised strength objective"
    stale = client.post(f"{base}/{first['approval_id']}/resolve", json={"decision":"approved"})
    assert stale.status_code == 409 and state.is_paused
    replacement, = client.get(base).json()["pending"]
    assert replacement["approval_id"] != first["approval_id"]
    assert replacement["payload"]["binding"]["goal"] == state.active_goal
    assert agent.run_count == 0
    fresh = client.post(f"{base}/{replacement['approval_id']}/resolve",json={"decision":"approved"})
    assert fresh.status_code == 200 and not state.is_paused
    asyncio.run(loop.step())
    assert agent.run_count == 1


def test_operator_request_cannot_resume_an_execution_gate(api):
    client, app, controller, _ = api
    base = f"/api/runs/{controller._state.run_id}/approvals"
    controller._state.is_paused = True
    response = client.post(base,json={"title":"Review note","reason":"operator request","stage":"equipment"})
    assert response.status_code == 200
    approval_id = response.json()["approval_id"]
    resolved = client.post(f"{base}/{approval_id}/resolve",json={"decision":"approved"})
    assert resolved.json()["event"]["payload"]["runtime_gate"]["execution_gate"] is False
    assert controller._state.is_paused


def test_active_queue_allocation_with_recent_telemetry(api, monkeypatch):
    """Measure the query alone with identical inputs on the two existing read paths."""
    import gc
    import statistics
    import tracemalloc
    _, app, controller, _ = api
    run = controller._state.run_id
    for i in range(250):
        controller._trace.add({"run_id":run, "type":"progress", "payload":{"stage":"design",
                              "metrics":{"strength_mpa":1.5,"cycle":i},"values":list(range(8))}})
    for i in range(4):
        key = f"approval-{i}"
        record = {"approval_id":key,"status":"pending","stage":"design","title":key}
        controller._state.run_metadata.setdefault("runtime_approvals",{})[key] = record
        controller._trace.add({"run_id":run, "type":"approval.requested","payload":record})
    def measure():
        peaks = []
        for _ in range(5):
            gc.collect()
            tracemalloc.start()
            try:
                result = app._approval_events_for_run(run)
                peaks.append(tracemalloc.get_traced_memory()[1])
            finally:
                tracemalloc.stop()
            assert [r["approval_id"] for r in result["pending"]] == [f"approval-{i}" for i in range(4)]
        return statistics.median(peaks)
    active = measure()
    monkeypatch.setattr(app,"_current_run_id",lambda:"different-run")
    legacy = measure()
    assert active < legacy
    evidence("approval-allocations",{"telemetry_events":250,"pending":4,"repeats":5,
             "active_peak_bytes_median":active,"event_buffer_peak_bytes_median":legacy})


def test_manual_review_capacity_keeps_pending_execution_gates(api, monkeypatch):
    client, _, controller, _ = api
    monkeypatch.setitem(controller._deps.system_config, "event_buffer_size", 2)
    base = f"/api/runs/{controller._state.run_id}/approvals"
    records = controller._state.run_metadata.setdefault("runtime_approvals", {})
    records["execution"] = {"approval_id":"execution", "status":"pending"}
    def create():
        return client.post(base,json={"title":"Review","stage":"design"})
    first = create().json()["approval_id"]
    second = create().json()["approval_id"]
    assert create().status_code == 429
    assert client.post(f"{base}/{first}/resolve", json={"decision":"approved"}).status_code == 200
    assert create().status_code == 200
    assert len(records) == 3 and "execution" in records and second in records and first not in records
