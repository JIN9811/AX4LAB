"""In-memory worker and finite measurement source for the supplied-specimen contract."""
import asyncio
import base64
import json
import httpx
from hashlib import sha256
from pathlib import Path
import time

from agents.base_agent import AgentResult
from agents.equipment.agent import LabEquipmentAgent


def reviewed_flow():
    # Published QM flow v22. Pin the order, branches and revisions independently
    # of the implementation being tested. No workstation or worker identity.
    steps = [
        ("prepare_specimen", 8), ("select_return_3", 1), ("return_3", 1),
        ("observe_start_flash", 3), ("set_speed_range", 3), ("zero_before_start", 0),
        ("start", 1), ("monitor", 1), ("await_auto_return", 0), ("select_return_2", 2),
        ("return_2", 1), ("collect_raw", 0), ("next_specimen", 0),
    ]
    blocks = []
    for name, revision in steps:
        skill = "qm100t_" + name
        target = "__complete__" if name == "next_specimen" else "next"
        block = dict(id=skill, label=name, skill=dict(skill_id=skill, skill_version=f"0.5.{revision}"),
                     agentic=dict(task=name, completed=target, failed="__blocked__"), vision=dict(enabled=False))
        if name in ("monitor", "return_2"):
            branch = "qm100t_select_return_2" if name == "monitor" else "__stopped__"
            block["branches"] = [dict(condition="qm_no_contact", target=branch, enabled=True)]
        blocks.append(block)
    return dict(flow_id="offline", profile_id="press", version=22, enabled=True, agentic_task_id="", blocks=blocks)


class Instrument(LabEquipmentAgent):
    """Keep the real workflow, dispatch store, checks and result packet."""
    def __init__(self, directory, test_no, monkeypatch):
        super().__init__()
        from device_bridges.windows_pyautogui.bridge import WindowsPyAutoGUIBridge, WindowsPyAutoGUIBridgeConfig
        self.path = None
        config = WindowsPyAutoGUIBridgeConfig(artifact_dir=directory / "artifacts",
                                              connection_memory_path=directory / "connection.json")
        config.connection_memory_path.write_text(json.dumps({
            "candidates": {"offline-worker": {"bridge_url": "http://qm.invalid", "token": "fixture-only"}}}))
        self.bridge = WindowsPyAutoGUIBridge(config)
        self.requests = []
        client = httpx.Client
        monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(self.endpoint), **kw))
        self.test_no = test_no
        self.steps = []
        self.position = 531.37
        self.force = 0.
        self.load_range = 2000
        self.started = None
        self.collects = 0

    def _preflight_skill_flow_resources(self, **kwargs):
        assert kwargs["profile_id"] == "press"
        return dict(ok=True, equipment_module="qm100t", bridge_id="offline-worker")

    def reader(self, request):
        assert request["bridge_id"] == "offline-worker"
        assert request["equipment_profile_id"] == "press"

        def sample():
            return dict(ok=True, measurement=dict(
                valid=True, source="windows_native", session_id="controlled", received_at=time.time(),
                units=dict(disp2="mm", disp1="mm", load="kgf", load_range="kgf"),
                values=dict(disp1=0., disp2=self.position, load=self.force, load_range=self.load_range)))

        return sample

    async def _run_equipment_skill(self, state, ctx, request):
        assert request["_qm_worker"] == "offline-worker" and request["auto_recover"] is False
        assert request["runtime_context"] == dict(
            x="50", y="50", z="50", size="50×50", speed="50", end_disp="35",
            load_range_kgf="2000", test_no=self.test_no, sample_no="0")
        step = request["skill_id"]
        assert step not in self.steps
        self.steps.append(step)
        now = time.time()
        if step == "qm100t_return_3":
            self.position = 642.4
        elif step == "qm100t_start":
            self.started = now
        elif step == "qm100t_monitor":
            self.force = 2.
            await asyncio.sleep(.7)
        elif step == "qm100t_await_auto_return":
            self.force = 0.
        elif step == "qm100t_return_2":
            self.position = 531.37
        return AgentResult(success=True, summary="Offline worker",
                           data={"tool_results": [{"result": {"worker_started_at_unix": now}}]})

    async def _call_tool(self, ctx, tool, payload, *, state):
        assert tool == "equipment.pyautogui.collect_qm_raw_csv"
        assert self.collects == 0 and self.steps[-1] == "qm100t_collect_raw"
        self.collects += 1
        identity = dict(run_id=state.run_id, specimen_id=state.current_experiment_spec["specimen_id"],
                        test_no=self.test_no, sample_no="0")
        assert payload == dict(**identity, not_before_unix=self.started, test_type="Compression", runtime_mode="live",
                               equipment_profile_id="press", bridge_id="offline-worker")
        self.identity = identity
        csv = "Time,Load,Disp,Table\r\nsec,kgf,mm,mm\r\n"
        for i in range(351):
            displacement = i / 10
            force = min(displacement * 3000, 9000) if i <= 30 else 5000 + 700 * max(0, displacement - 25)
            csv += f"{displacement * 1.2:.2f},{force / 9.80665:.12f},{displacement:.1f},{642.4 + displacement:.1f}\r\n"
        self.csv = csv.encode()
        result = self.bridge.collect_qm_raw_csv(payload)
        assert result["ok"], (result.get("failure_code"), result.get("message"))
        self.path = Path(result["result_file"])
        return result

    def endpoint(self, request):
        assert request.url.host == "qm.invalid"
        assert request.headers["X-Bridge-Token"] == "fixture-only"
        self.requests.append(request.url.path)
        if request.url.path == "/raw-data/settings":
            assert request.method == "GET"
            settings = dict(directory="C:/RAW", filename_template="Compression_{test_no}_{sample_no}.csv")
            return httpx.Response(200, json=dict(ok=True, settings=settings))
        filename = f"Compression_{self.test_no}_0.csv"
        if request.url.path == "/raw-data/collect":
            assert request.method == "POST"
            assert json.loads(request.content) == dict(**self.identity, not_before_unix=self.started, stable_for_sec=2.)
            artifact = dict(artifact_id="qm-original", filename=filename, windows_path="C:/RAW/" + filename,
                            kind="utm_csv", sha256=sha256(self.csv).hexdigest())
            return httpx.Response(200, json=dict(ok=True, status="collected", run_id=self.identity["run_id"],
                                               specimen_id=self.identity["specimen_id"],
                                               identity=dict(test_no=self.test_no, sample_no="0"),
                                               output_artifacts=[artifact]))
        assert request.method == "GET" and request.url.path == "/artifacts/qm-original"
        return httpx.Response(200, json=dict(ok=True, filename=filename, content_base64=base64.b64encode(self.csv).decode()))
