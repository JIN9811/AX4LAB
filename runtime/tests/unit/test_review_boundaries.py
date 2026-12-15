"""Guard deployment, registration and artifact paths without operating equipment."""
import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from graphs.generated_adapter import (
    generated_adapter_enabled,
    validate_generated_adapter_source,
)

ADAPTER = """from agents.base_agent import AgentResult
async def run(state, ctx):
    return AgentResult(success=True, summary="ready")
"""


@pytest.mark.parametrize("source", [
    "print('unwanted load-time work')\n" + ADAPTER,
    ADAPTER.replace("    return", "    import os\n    return"),
    ADAPTER.replace("    return", "    import collections\n    return"),
    ADAPTER.replace("async def", "@decorator\nasync def"),
    ADAPTER.replace("state, ctx", "state, ctx, config=load()"),
    "class Unused:\n    init = configure()\n" + ADAPTER,
    "from . import helpers\n" + ADAPTER,
    ADAPTER.replace("    return", "    callback = open\n    return"),
])
def test_disallow_unreviewed_adapter_features(source):
    assert validate_generated_adapter_source(source)


def test_registration_only_matches_reviewed_source(tmp_path):
    root = tmp_path / "demo"
    root.mkdir()
    source = root / "handler.py"
    source.write_text(ADAPTER)
    module = {"handler": "module.generated_adapter", "metadata": {
        "generated_adapter_approved": True,
        "generated_adapter_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
    }}
    assert generated_adapter_enabled("demo", module, tmp_path)[0]
    source.write_text(ADAPTER.replace("ready", "different"))
    assert not generated_adapter_enabled("demo", module, tmp_path)[0]


def test_generated_adapter_never_imports_via_a_stale_bytecode_cache(tmp_path):
    from graphs.generated_adapter import load_generated_adapter_run
    module = tmp_path / "demo"
    module.mkdir()
    (module / "handler.py").write_text(ADAPTER)
    assert load_generated_adapter_run(tmp_path, "demo", expected_hash=hashlib.sha256(ADAPTER.encode()).hexdigest())
    with pytest.raises(RuntimeError):
        load_generated_adapter_run(tmp_path, "demo", expected_hash="0" * 64)


def test_server_default_is_local_and_explicit_bind_preserved(tmp_path):
    from utils.launcher_settings import load_launcher_settings
    root = Path(__file__).resolve().parents[2]
    assert load_launcher_settings(tmp_path, root, environ={}).host == "127.0.0.1"
    assert load_launcher_settings(tmp_path, root, environ={"AX4LAB_HOST": "0.0.0.0"}).host == "0.0.0.0"


@pytest.mark.parametrize("headers", [
    {"origin": "https://external.invalid"},
    {"origin": "null"},
    {"sec-fetch-site": "cross-site"},
    {"host": "untrusted.invalid", "origin": "http://untrusted.invalid"},
])
def test_reject_cross_site_before_route_dispatch(headers):
    from app.main import app
    c = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1212))
    assert c.post("/api/unknown-review-probe", headers=headers).status_code == 403
    assert c.post("/api/unknown-review-probe", headers={"origin": "http://localhost"}).status_code == 404
    assert c.post("/api/unknown-review-probe").status_code == 404


def test_remote_peer_needs_operator_configured_credential(monkeypatch):
    from app.main import app
    c = TestClient(app, base_url="http://localhost", client=("192.0.2.10", 1212))
    monkeypatch.delenv("AX4LAB_REMOTE_TOKEN", raising=False)
    assert c.get("/api/unknown-review-probe").status_code == 403
    monkeypatch.setenv("AX4LAB_REMOTE_TOKEN", "fixture-remote-credential")
    assert c.get("/api/unknown-review-probe", headers={"Authorization": "Bearer fixture-remote-credential"}).status_code == 404


def test_serve_previews_from_configured_data_roots_only(tmp_path):
    from tests.unit.test_lerobot_bridge import _bridge
    bridge = _bridge(tmp_path)
    root = bridge.config.dataset_root
    root.mkdir(exist_ok=True, parents=True)
    preview = root / "frame.png"
    preview.write_bytes(b"fixture")
    assert bridge.visualization_file_path(str(preview)) == preview
    outside = tmp_path / "source.png"
    outside.write_bytes(b"not a dataset")
    (root / "link.png").symlink_to(outside)
    private = root / ".settings"
    private.write_text("fixture")
    for path in [outside, private, root / "link.png"]:
        with pytest.raises(PermissionError):
            bridge.visualization_file_path(str(path))
    assert not bridge.browse_paths({"path": str(tmp_path)})["ok"]
    assert not bridge.browse_paths({"path": str(root / "link.png")})["ok"]


def test_artifact_response_restricts_active_content(tmp_path, monkeypatch):
    import app.main as main
    artifact = tmp_path / "report.html"
    artifact.write_text("<p>sample</p>")
    monkeypatch.setattr(main, "_safe_run_artifact_path", lambda *args: artifact)
    response = TestClient(main.app).get("/api/runs/sample/artifact-file/report.html")
    assert response.status_code == 200
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert "sandbox" in response.headers["content-security-policy"]


def test_model_manifest_disables_development_endpoints_and_unowned_services():
    import yaml
    path = Path(__file__).resolve().parents[2] / "deploy/nemoclaw-vllm.yaml"
    docs = list(yaml.safe_load_all(path.read_text()))
    selected = [doc["spec"]["selector"] for doc in docs if doc["kind"] == "Service"]
    deployments = [doc["spec"]["template"] for doc in docs if doc["kind"] == "Deployment"]
    assert selected == [item["metadata"]["labels"] for item in deployments]
    for item in deployments:
        assert item["spec"]["automountServiceAccountToken"] is False
        for container in item["spec"]["containers"]:
            assert all(e["name"] != "VLLM_SERVER_DEV_MODE" or e["value"] == "0" for e in container["env"])


def test_bridge_authorization_never_enters_tool_archive():
    from utils.agent_artifact_archive import _public
    payload = {"connection": {"internal_key": "private", "pairing_code": "private", "worker_id": "demo"}}
    assert _public(payload)["connection"] == {
        "worker_id": "demo", "internal_key": "[REDACTED]", "pairing_code": "[REDACTED]"}
