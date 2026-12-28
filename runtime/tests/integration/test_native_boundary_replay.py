"""Opt-in replay of one completed printer, scale, press and removal cycle.

Only read existing artifacts. Keep real bridge parsers and command construction,
intercepting the outgoing MQTT, serial and HTTP transports in this process.
"""

import asyncio
import json
import os
import time
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from device_bridges.lerobot import live_platen, saved_runs, task_console
from device_bridges.printer_fleet import bridge
from experiments import transfer_mass
from tests.integration.supplied_instrument import Instrument, reviewed_flow
from tests.integration.test_supplied_workcell import OfflineTools
from tests.unit.test_serial_service import rig as rig  # noqa: PLC0414


def printer(record, monkeypatch):
    draft = record["project_file_draft"]
    published = record["print_result"]["start"]
    assert published["published"] and draft["topic"] == published["topic"]
    assert draft["payload"]["print"]["url"] == published["url"]
    mqtt = Mock()
    mqtt.loop_start.side_effect = lambda: mqtt.on_connect(mqtt, None, {}, 0)
    mqtt.publish.return_value = SimpleNamespace(rc=0, mid=None)
    monkeypatch.setattr(bridge.mqtt, "Client", lambda *args, **kwargs: mqtt)
    config = bridge.BambuBridgeConfig()
    topic = config.mqtt.request_topic_template.format(serial="offline")
    result = bridge.BambuMqttReportClient(config).publish_project_file_command(
        host="printer.invalid",
        serial="offline",
        username="test",
        access_code="fixture",
        topic=topic,
        payload=draft["payload"],
        timeout_sec=1,
    )
    assert result["ok"] and result["command"] == published["command"] == "project_file"
    mqtt.publish.assert_called_once_with(topic, json.dumps(draft["payload"]), qos=1)


async def motion(root, binding, research, proof, monkeypatch):
    """Rebuild an initial submission. No historical retry grant is replayed."""
    run_id = proof["robot_run_id"]
    assert len(run_id) == 32 and set(run_id) <= set("0123456789abcdef")
    run = json.loads((root / (run_id + ".json")).read_text())
    task = run.pop("snapshot")
    assert run["research"] == {**research, "target": "physical"}
    calls = []

    def exchange(request):
        path = request.url.path
        assert request.url.host == "console.invalid"
        if path == "/api/session":
            return httpx.Response(200, json={"token": "offline"})
        assert request.headers["X-AX4LAB-Target"] == "physical"
        if request.method == "POST":
            assert path == "/api/runs" and request.headers["X-Rebot-Token"] == "offline"
            assert json.loads(request.content) == {
                k: run[k] for k in ("task_id", "mode", "revision", "research")
            }
            calls.append(path)
            return httpx.Response(200, json=run)
        assert request.method == "GET"
        reply = {
            "/api/tasks/" + task["id"]: {"task": task, "revision": run["revision"]},
            "/api/status": {
                "backend": {
                    "research_binding": 1,
                    "mode": "planning",
                    "ready": True,
                    "environment": "physical",
                }
            },
            "/api/runs": {"runs": []},
            "/api/runs/" + run_id: run,
        }
        return httpx.Response(200, json=reply[path])

    def client():
        return httpx.AsyncClient(
            transport=httpx.MockTransport(exchange), base_url="http://console.invalid"
        )

    monkeypatch.setattr(task_console, "_client", client)
    monkeypatch.setattr(live_platen, "observe", lambda provider: {"ready": True})
    payload = {
        "mtc_task": binding,
        "research": research,
        "runtime_mode": "live",
        "dry_run": False,
        "confirm_live_execute": True,
    }
    result = await saved_runs._call("start", payload)
    status = await saved_runs._call("status", dict(payload, robot_run_id=run_id))
    assert status == result and result["ok"] and result["status"] == "SUCCEEDED"
    assert result.get("utm_placement") == proof or result.get("utm_removal") == proof
    assert calls == ["/api/runs"]
    return result


class RecordedInstrument(Instrument):
    """Match every command to a verified segment. No worker connection is opened."""

    def endpoint(self, request):
        if request.url.path != "/execute":
            return super().endpoint(request)
        assert request.method == "POST" and request.url.host == "qm.invalid"
        assert request.headers["X-Bridge-Token"] == "fixture-only"
        body = json.loads(request.content)
        record = self.segments[body["sequence_id"]]
        program = record["raw_result"]["program_id"]
        assert body["program_id"] == program and record["status"] == "verified_complete"
        assert all(body[k] == v for k, v in record["identity"].items())
        self.steps.append(body["sequence_id"])
        return httpx.Response(
            200,
            json={
                "ok": True,
                "status": "completed",
                "program_id": program,
                "sequence_id": body["sequence_id"],
            },
        )

    def replay(self, flow, research):
        root = Path(os.environ["AX4LAB_VERIFY_EQUIPMENT_EXECUTIONS"])
        self.segments = {}
        for path in root.glob("*/state.json"):
            record = json.loads(path.read_bytes())
            identity = record.get("identity") or {}
            key = identity.get("sequence_id") or ""
            if key.startswith(flow["flow_execution_id"] + "-"):
                assert key not in self.segments
                assert all(
                    identity[k] == research[k] for k in ("run_id", "specimen_id", "experiment_id")
                )
                self.segments[key] = record
        expected = []
        self.bridge.config.allow_live_execute = True
        blocks = [row for row in flow["transitions"] if row["phase"] == "skill"]
        for i, block in enumerate(blocks):
            key = f"{flow['flow_execution_id']}-{block['block_id']}-{i}"
            expected.append(key)
            segment = self.segments[key]
            (program,) = segment["metadata"]["skill_execution"]["completed_segments"]
            assert program.startswith(
                block["skill_id"] + "_" + block["skill_version"].replace(".", "_")
            )
            result = self.bridge.run(
                dict(
                    **segment["identity"],
                    program_id=program,
                    bridge_id="offline-worker",
                    runtime_mode="live",
                )
            )
            assert result["ok"], result.get("failure_code")
        assert self.steps == expected and len(self.segments) == len(expected)


def instrument(loop, evidence, research, tmp_path, monkeypatch):
    export = evidence["raw_data_export"]
    flow = evidence["equipment_skill_flow_execution"]
    assert flow["status"] == "completed"
    skills = [step["block_id"] for step in flow["transitions"] if step["phase"] == "skill"]
    assert skills == [block["id"] for block in reviewed_flow()["blocks"]]
    result = evidence["equipment_result"]
    assert result["specimen_id"] == export["specimen_id"] == research["specimen_id"]
    assert result["run_id"] == export["run_id"] == research["run_id"]
    worker = RecordedInstrument(tmp_path, result["identity"]["test_no"], monkeypatch)
    worker.replay(flow, research)
    worker.identity = {
        **result["identity"],
        "run_id": result["run_id"],
        "specimen_id": result["specimen_id"],
    }
    worker.started = result["data_acquisition"]["not_before_unix"]
    (csv,) = loop.glob("equipment_agent/*/files/" + export["sha256"] + "_*.csv")
    worker.csv = csv.read_bytes()
    assert export["validated"] and sha256(worker.csv).hexdigest() == export["sha256"]
    received = worker.bridge.collect_qm_raw_csv(
        dict(
            **worker.identity,
            not_before_unix=worker.started,
            test_type="Compression",
            equipment_profile_id="press",
            bridge_id="offline-worker",
            runtime_mode="live",
        )
    )
    assert received["ok"] and Path(received["result_file"]).read_bytes() == worker.csv
    assert worker.requests == ["/raw-data/settings", "/raw-data/collect", "/artifacts/qm-original"]
    return len(skills)


@pytest.fixture
async def archived_tasks(monkeypatch, tmp_path):
    """Re-submit recorded selections to today's owner, using fresh proposal IDs.

    Only the model HTTP response is reconstructed here. No archived approval,
    prompt, credential or endpoint is sent to an external service.
    """
    from agents.base_agent import AgentContext
    from agents.harness.native_runtime import bind_providers
    from agents.harness.turn_trace import TurnTrace
    from agents.manipulation.decision import select_manipulation_tool
    from backends.llm_lease import LLMLeaseCoordinator
    from backends.model_router import ModelRouter
    from backends.vllm_client import VLLMBackend
    from graphs import load_module_config
    from orchestrator.module_context import ModuleRuntimeContext
    from orchestrator.state import Mode, OrchestratorState, Stage
    from scripts.orchestrator_verification_guard import VerificationGuard

    loop = Path(os.environ["AX4LAB_VERIFY_CYCLE"])
    tasks = {}
    module_file = Path(__file__).resolve().parents[2] / "graphs/modules/manipulation/module.yaml"
    module = load_module_config(module_file).model_dump(exclude_none=True)
    module["llm"] = {"backend": "vllm", "model": "endpoint:fixture"}
    backend = VLLMBackend()
    backend._endpoint_routes = {
        "fixture": {
            "provider": "vllm",
            "model": "recorded",
            "base_url": "https://replay.invalid/v1",
        }
    }
    router = ModelRouter({"models": {"worker": {"primary": "endpoint:fixture"}}})
    base = AgentContext(
        router,
        backend,
        backend,
        None,
        None,
        None,
        None,
        artifact_run_root=str(tmp_path),
        llm_lease=LLMLeaseCoordinator(),
    )
    trace = TurnTrace()
    submitted = []

    async def respond(client, url, **kwargs):
        assert url == "https://replay.invalid/v1/chat/completions"
        functions = {tool["function"]["name"]: tool["function"] for tool in kwargs["json"]["tools"]}
        action = functions["propose_saved_task"]
        (proposal,) = action["parameters"]["properties"]["proposal_id"]["enum"]
        args = {
            "proposal_id": proposal,
            "evidence_refs": record["evidence_refs"],
            "reason": record["reason"],
        }
        submitted.append(proposal)
        call = {
            "id": f"selection-{len(submitted)}",
            "type": "function",
            "function": {"name": action["name"], "arguments": json.dumps(args)},
        }
        msg = {"role": "assistant", "content": None, "tool_calls": [call]}
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"finish_reason": "tool_calls", "message": msg}]},
        )

    with VerificationGuard() as guard, monkeypatch.context() as patch, trace.bind():
        patch.setattr(httpx.AsyncClient, "post", respond)
        bind_providers({"vllm": backend})
        for path in sorted(loop.glob("manipulation_agent/attempt-*/result.json")):
            data = json.loads(path.read_text())["data"]
            if not (
                data.get("manipulation", {}).get("utm_placement")
                or data.get("utm_clear_execution", {}).get("removal_evidence")
            ):
                continue
            selection = data.get("utm_clear_execution", data)["manipulation_decision"]
            assert selection["status"] == "accepted"
            record = json.loads(selection["response"])
            assert record["tool"] == "lerobot.manipulation.start"
            binding = selection["evidence"]["skill_binding"]
            params = binding["configured_parameters"]
            research = params["research"]
            state = OrchestratorState(
                run_id=research["run_id"],
                experiment_id=research["experiment_id"],
                mode=Mode.LIVE,
                stage=Stage.MANIPULATION,
            )
            state.loop_count = selection["loop_id"]
            state.current_experiment_spec = {
                "specimen_id": research["specimen_id"],
                "mtc_task": params["mtc_task"],
            }
            ctx = ModuleRuntimeContext(base, module, Stage.MANIPULATION, state=state)
            result = await select_manipulation_tool(
                state, ctx, record["tool"], params, task_context=binding["task_contract"]
            )
            assert result["status"] == "accepted" and result["scope_valid"], result.get("error")
            assert result["request"]["arguments"] == {"proposal_id": submitted[-1]}
            task = result["evidence"]["task"]
            assert task == selection["evidence"]["task"]
            tasks[task["mtc_task"]["task_id"]] = task
        assert not guard.denied and len(submitted) == len(tasks) == 2
        if guard.engine:
            from agents.harness.native_engine import shutdown

            await shutdown()
            assert guard.native_starts == 1
            for kind in ("session", "model", "proposal", "checkpoint"):
                assert (
                    len(
                        [s for s in trace.steps if s["kind"] == kind and s["status"] == "completed"]
                    )
                    == 2
                )
        return tasks, sum(s["kind"] == "session" for s in trace.steps), guard.native_starts


@pytest.mark.skipif(not os.getenv("AX4LAB_VERIFY_CYCLE"), reason="Requires local cycle evidence")
async def test_archived_cycle_at_device_transports(
    archived_tasks, handoff_no_external, tmp_path, monkeypatch, rig
):
    approved, sessions, starts = archived_tasks
    loop = Path(os.environ["AX4LAB_VERIFY_CYCLE"])
    root = Path(os.environ["AX4LAB_VERIFY_CONSOLE_RUNS"])

    def records(owner):
        for path in sorted(loop.glob(owner + "_agent/attempt-*/result.json")):
            yield json.loads(path.read_text())["data"]

    deliveries = list(records("manipulation"))
    (pickup,) = [
        d["manipulation"] for d in deliveries if d.get("manipulation", {}).get("utm_placement")
    ]
    (clear,) = [
        d["utm_clear_execution"]
        for d in deliveries
        if d.get("utm_clear_execution", {}).get("removal_evidence")
    ]
    (sample,) = pickup["measurements"].values()
    research = pickup["research"]
    assert research["run_id"] == loop.parents[2].name
    specimen = next(records("specimen"))["specimen_result"]
    print_result = specimen["experiment_evaluation"]["bridge_result"]
    assert print_result["specimen_id"] == research["specimen_id"]
    assert transfer_mass.job_id(specimen) == research["print_job_id"]
    printer(print_result, monkeypatch)
    tools = OfflineTools(rig, monkeypatch)
    tools.readings = iter(
        [b"0.00"] * 3 + [str(row["grams"]).encode() for row in sample["weight_samples"]]
    )
    binding = transfer_mass.binding(tools.scale)
    state = SimpleNamespace(
        run_id=research["run_id"],
        experiment_id=research["experiment_id"],
        mode="live",
        loop_count=int(loop.name.split("-")[-1]) - 1,
        run_metadata={"specimen_result": specimen},
        current_experiment_spec={
            "specimen_id": research["specimen_id"],
            "cas_scale": binding,
            "mtc_task": pickup["mtc_task"],
        },
    )
    ctx = SimpleNamespace(tools=tools, paths=SimpleNamespace(memory_root=tmp_path))
    tare = await asyncio.to_thread(transfer_mass.capture, state, ctx)
    start = approved[pickup["mtc_task"]["task_id"]]
    assert start["research"] == research and start["mtc_task"] == pickup["mtc_task"]
    result = await motion(root, start["mtc_task"], research, pickup["utm_placement"], monkeypatch)
    assert result["pickup_execution"] == pickup["pickup_execution"]
    assert result["measurements"] == pickup["measurements"]
    # Only the synthetic serial session, frame sequence and clock are fresh.
    gross = [await asyncio.to_thread(tools.scale.read, tools.cas["id"], 0.8) for _ in range(3)]
    assert tools.calls == [b"Z"] + [b"P"] * 6
    (reading,) = result["measurements"].values()
    reading.update(
        measurement_at=time.time(),
        weight_sequences=[r["sequence"] for r in gross],
        **{"scale_" + k: v for k, v in binding.items()},
    )
    state.run_metadata["mtc_execution"] = {
        "robot_run_id": result["robot_run_id"],
        "receipt": result,
    }
    transfer_mass.capture(state, ctx, tare)
    mass = transfer_mass.require(state, tmp_path)["mass_g"]
    assert mass == sample["weight_g"]
    count = instrument(loop, next(records("equipment")), research, tmp_path, monkeypatch)
    end = approved[clear["manipulation_decision"]["evidence"]["task"]["mtc_task"]["task_id"]]
    assert end["research"] == research
    await motion(root, end["mtc_task"], research, clear["removal_evidence"], monkeypatch)
    print(
        "BOUNDARY_REPLAY",
        json.dumps(
            {
                "run": research["run_id"],
                "cycle": loop.name,
                "mass_g": mass,
                "pickup": pickup["mtc_task"],
                "removal": end["mtc_task"],
                "qm_blocks": count,
                "native_saved_tasks": sessions,
                "engine_starts": starts,
                "mqtt": 1,
                "runs": 2,
                "cas": "Z PPP PPP",
                "raw_csv": "verified",
                "physical_transmissions": 0,
            }
        ),
    )
