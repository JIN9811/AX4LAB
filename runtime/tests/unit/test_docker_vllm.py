"""Standalone vLLM management. No real Docker, GPU, credentials or network."""
import httpx
import pytest

from backends.docker_vllm import DockerVLLM, configured_containers
from backends.vllm_client import VLLMBackend


@pytest.fixture
def standalone(monkeypatch):
    info = {
        "Id": "immutable-id", "State": {"Status": "exited"},
        "HostConfig": {"AutoRemove": False, "PortBindings": {
            "8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "31031"}]}},
        "Config": {"Entrypoint": ["vllm", "serve"], "Cmd": ["--served-model-name", "shared"]},
    }
    actions = []

    async def docker(path, *, post=False):
        if post:
            actions.append(path)
            info["State"]["Status"] = {"immutable-id/start": "running", "immutable-id/stop?t=45": "exited"}[path]
        else:
            assert path == "existing/json"
            return info

    async def models(request):
        assert str(request.url) == "http://127.0.0.1:31031/v1/models"
        if info.get("startup_error"):
            info["State"]["Status"] = "exited"
            raise httpx.ConnectError("Engine initialization failed")
        return httpx.Response(200, json={"data": [{"id": "shared"}]})

    monkeypatch.setattr(DockerVLLM, "_request", staticmethod(docker))
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(models), **kw))
    backend = VLLMBackend(docker_targets=configured_containers("existing"))
    endpoint = dict(id="lab", model="shared", provider="vllm",
                    base_url="http://127.0.0.1:31031/v1", management_id="docker:existing")
    backend._endpoint_routes = {"lab": endpoint, "other": {**endpoint, "id": "other", "management_id": ""}}
    return backend, info, actions


@pytest.mark.asyncio
async def test_explicit_actions_only_and_exact_endpoint(standalone):
    backend, _, actions = standalone
    ref = "endpoint:lab"
    await backend.prepare_model(ref)
    assert (await backend.managed_model_statuses())["models"][0]["state"] == "unloaded"
    with pytest.raises(ValueError, match="no startup"):
        await backend.load_model("endpoint:other")
    assert not actions
    for _ in range(2):
        assert (await backend.load_model(ref))["loaded"]
    assert backend.is_serving(ref)
    statuses = (await backend.managed_model_statuses())["models"]
    assert [(r["model"], r["state"]) for r in statuses] == [(ref, "loaded")]
    for _ in range(2):
        assert (await backend.unload_model(ref))["unloaded"]
    assert not backend.is_serving(ref)
    assert actions == ["immutable-id/start", "immutable-id/stop?t=45"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["port", "address", "model", "unlisted", "temporary"])
async def test_unrelated_or_disposable_containers_are_not_stopped(standalone, kind):
    backend, info, actions = standalone
    info["State"]["Status"] = "running"
    endpoint = backend._endpoint_routes["lab"]
    if kind == "port":
        endpoint["base_url"] = "http://localhost:9999/v1"
    if kind == "address":
        endpoint["base_url"] = "http://example.org:31031/v1"
    if kind == "model":
        endpoint["model"] = "different"
    if kind == "unlisted":
        endpoint["management_id"] = "docker:unregistered"
    if kind == "temporary":
        info["HostConfig"]["AutoRemove"] = True
    assert (await backend.managed_model_statuses())["models"][0]["state"] == "unknown"
    with pytest.raises((RuntimeError, ValueError)):
        await backend.unload_model("endpoint:lab")
    assert not actions


@pytest.mark.asyncio
async def test_startup_exit_fails_without_waiting_for_readiness_timeout(standalone):
    backend, info, _ = standalone
    info["startup_error"] = True
    with pytest.raises(RuntimeError, match="stopped during startup"):
        await backend.load_model("endpoint:lab")
    assert not backend.is_serving("endpoint:lab")


@pytest.mark.asyncio
async def test_load_diagnosis_only_uses_this_boot_and_does_not_forward_logs(monkeypatch):
    raw = ["private text\nFree memory on device cuda:0 (49.23/121.69 GiB) on startup is less than "
           "desired GPU memory utilization (0.42, 51.11 GiB)."]

    async def read(path):
        assert path.startswith("fixed-id/logs?") and "since=1735689600" in path
        return raw[0]

    monkeypatch.setattr(DockerVLLM, "_request", staticmethod(read))
    target = DockerVLLM("existing")
    info = {"Id": "fixed-id", "State": {"StartedAt": "2025-01-01T00:00:00.123456789Z", "Status": "exited"}}
    assert await target.startup_detail(info) == "Insufficient GPU memory. 49.23 GiB available, 51.11 GiB required."
    info["State"]["Status"] = "running"
    raw[0] = "private text\nLoading model from scratch..."
    assert await target.startup_detail(info) == "Loading model weights"
    raw[0] += "\nGPU KV cache size: 41,018 tokens"
    assert await target.startup_detail(info) == "Warming up inference"
