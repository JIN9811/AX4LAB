"""Explicit Load can recover its existing cluster without creating a server."""
import asyncio
import json

import pytest

from backends.nemoclaw_vllm_runtime import ManagedVLLMModel, NemoClawVLLMRuntime


def manager():
    return NemoClawVLLMRuntime(enabled=True, cluster_container="existing-cluster",
        namespace="models", startup_timeout_s=0.01,
        models={"local": ManagedVLLMModel(deployment="existing-model", node_port=31001)})


class ExistingCluster:
    def __init__(self, *, running=False, missing=False, ready=True, available=True):
        self.running, self.missing, self.ready, self.available = running, missing, ready, available
        self.commands = []

    async def run(self, cmd, *, timeout_s):
        self.commands.append(cmd)
        if cmd[:2] == ["docker", "inspect"]:
            if self.missing:
                raise RuntimeError("No such container: existing-cluster")
            return json.dumps({"Running": self.running, "Status": "running" if self.running else "exited"})
        if cmd[:2] == ["docker", "start"]:
            assert cmd[-1] == "existing-cluster"
            await asyncio.sleep(0)
            self.running = True
            return "existing-cluster"
        assert cmd[:6] == ["docker", "exec", "existing-cluster", "kubectl", "-n", "models"]
        if not self.running:
            raise RuntimeError("container is not running")
        if "--raw=/readyz" in cmd:
            if not self.ready:
                raise RuntimeError("API not ready")
            return "ok"
        if cmd[6:9] == ["get", "deployment", "existing-model"]:
            return json.dumps({"spec": {"replicas": 1}, "status": {
                "availableReplicas": int(self.available), "readyReplicas": int(self.available)}})
        if "wait" in cmd:
            raise RuntimeError("model did not become available")
        if "scale" in cmd:
            return "scaled"
        raise AssertionError(f"Unexpected command: {cmd}")


@pytest.mark.asyncio
async def test_load_recovers_existing_stopped_cluster_once(monkeypatch):
    runtime, cluster = manager(), ExistingCluster()
    monkeypatch.setattr(runtime, "_run", cluster.run)
    results = await asyncio.gather(runtime.load_model("local"), runtime.load_model("local"))
    assert all(r["loaded"] for r in results)
    assert sum(c[:2] == ["docker", "start"] for c in cluster.commands) == 1
    assert not any("run" in c or "create" in c for c in cluster.commands)


@pytest.mark.asyncio
async def test_load_reuses_running_cluster(monkeypatch):
    runtime, cluster = manager(), ExistingCluster(running=True)
    monkeypatch.setattr(runtime, "_run", cluster.run)
    assert (await runtime.load_model("local"))["loaded"]
    assert not any(c[:2] == ["docker", "start"] for c in cluster.commands)


@pytest.mark.asyncio
async def test_missing_cluster_is_not_created(monkeypatch):
    runtime, cluster = manager(), ExistingCluster(missing=True)
    monkeypatch.setattr(runtime, "_run", cluster.run)
    with pytest.raises(RuntimeError, match="No such container"):
        await runtime.load_model("local")
    assert all(c[:2] == ["docker", "inspect"] for c in cluster.commands)


@pytest.mark.asyncio
async def test_status_and_automatic_prepare_do_not_start_cluster(monkeypatch):
    runtime, cluster = manager(), ExistingCluster()
    monkeypatch.setattr(runtime, "_run", cluster.run)
    assert (await runtime.model_statuses())["models"][0]["loaded"] is False
    with pytest.raises(RuntimeError, match="not running"):
        await runtime.ensure_model("local")
    assert not any(c[:2] == ["docker", "start"] for c in cluster.commands)


@pytest.mark.asyncio
async def test_cluster_readiness_failure_is_bounded_and_does_not_scale(monkeypatch):
    runtime, cluster = manager(), ExistingCluster(ready=False)
    monkeypatch.setattr(runtime, "_run", cluster.run)
    with pytest.raises(RuntimeError, match="cluster.*ready"):
        await runtime.load_model("local")
    assert not any("scale" in c for c in cluster.commands)


@pytest.mark.asyncio
async def test_model_readiness_failure_is_not_success(monkeypatch):
    runtime, cluster = manager(), ExistingCluster(running=True, available=False)
    monkeypatch.setattr(runtime, "_run", cluster.run)
    with pytest.raises(RuntimeError, match="model did not become available"):
        await runtime.load_model("local")


@pytest.mark.asyncio
async def test_disappearing_model_after_ready_is_not_reported_loaded(monkeypatch):
    runtime, cluster = manager(), ExistingCluster(running=True)
    monkeypatch.setattr(runtime, "_run", cluster.run)

    async def status_after_restart():
        return {"models": [{"model": "local", "loaded": False, "state": "loading"}]}

    monkeypatch.setattr(runtime, "model_statuses", status_after_restart)
    with pytest.raises(RuntimeError, match="not ready"):
        await runtime.load_model("local")


@pytest.mark.asyncio
async def test_retained_terminal_pods_do_not_hold_a_load_or_unload(monkeypatch):
    runtime = manager()
    pods = [{"metadata": {"name": "old"}, "status": {"phase": "Failed", "reason": "Evicted"}},
            {"metadata": {"name": "done"}, "status": {"phase": "Succeeded"}}]

    async def kubectl(*args, timeout_s):
        return json.dumps({"items": pods} if args[1] == "pods" else {})

    monkeypatch.setattr(runtime, "_kubectl", kubectl)
    await runtime._wait_for_deployment_pods_deleted("existing-model", timeout_s=0)
    pods.append({"metadata": {"name": "active"}, "status": {"phase": "Running"}})
    with pytest.raises(RuntimeError, match=r"terminate: \['active'\]"):
        await runtime._wait_for_deployment_pods_deleted("existing-model", timeout_s=0)


@pytest.mark.asyncio
async def test_disk_pressure_on_every_node_reports_scheduler_reason(monkeypatch):
    runtime = manager()
    key = "node.kubernetes.io/disk-pressure"
    nodes = [{"spec": {"taints": [{"key": key, "effect": "NoSchedule"}]}}]
    pod = {}

    async def kubectl(*args, timeout_s):
        return json.dumps({"items": nodes} if args[1] == "nodes" else {"spec": {"template": {"spec": pod}}})

    monkeypatch.setattr(runtime, "_kubectl", kubectl)
    with pytest.raises(RuntimeError, match="DiskPressure"):
        await runtime._check_disk_pressure("existing-model")
    pod["tolerations"] = [{"key": key, "operator": "Exists"}]
    await runtime._check_disk_pressure("existing-model")
    pod.clear()
    nodes.append({"spec": {}})
    await runtime._check_disk_pressure("existing-model")
