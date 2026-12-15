"""Decision privacy and durability checks; no external inference or Neo4j."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from threading import Barrier
import time
import zipfile

import pytest

from agents.core.knowledge.context import possible_model_targets
from knowledge.graph_backend import JsonGraphBackend
from knowledge.graph_sync_worker import GraphSyncWorker
from knowledge.durable_outbox import DurableOutbox
from knowledge import source_extraction


def test_vllm_consent_depends_on_destinations_not_product_name():
    backend = SimpleNamespace(_base_url="http://127.0.0.1:8000/v1")
    ctx = SimpleNamespace(active_backend="vllm", primary_backends={"vllm": backend})
    assert possible_model_targets(ctx) == {"local"}
    backend._endpoint_routes = {"remote": {"base_url": "https://compute.invalid/v1"}}
    assert possible_model_targets(ctx) == {"remote"}
    backend._endpoint_routes["local"] = {"base_url": backend._base_url}
    assert possible_model_targets(ctx) == {"local", "remote"}
    del backend._endpoint_routes
    backend._model_base_urls = {"other": "http://192.0.2.10:8000/v1"}
    assert possible_model_targets(ctx) == {"local", "remote"}
    ctx._llm = {"backend": "openai"}
    assert "remote" in possible_model_targets(ctx)


@pytest.mark.asyncio
async def test_private_consent_includes_live_override_and_managed_host():
    from agents.base_agent import live_model_route
    backend = SimpleNamespace(_endpoint_routes={"local": {"base_url": "http://127.0.0.1/v1"}})
    ctx = SimpleNamespace(active_backend="vllm", primary_backends={"vllm": backend})
    assert possible_model_targets(ctx) == {"local"}
    with live_model_route(lambda: {"provider": "openai"}):
        assert "remote" in possible_model_targets(ctx)
    backend._endpoint_routes["local"]["management_id"] = "managed"
    backend._nemoclaw_runtime = SimpleNamespace(_node_host="192.0.2.34")
    assert "remote" in possible_model_targets(ctx)


def test_websocket_ingress_uses_the_same_boundary():
    from app.request_boundary import RequestBoundary
    from fastapi import FastAPI, WebSocket
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    app = FastAPI()
    app.add_middleware(RequestBoundary)

    @app.websocket("/updates")
    async def updates(socket: WebSocket):
        await socket.accept()
        await socket.send_text("ok")
        await socket.close()

    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1212))
    with pytest.raises(WebSocketDisconnect) as denied:
        with client.websocket_connect("ws://localhost/updates", headers={"Origin": "https://external.invalid"}):
            pytest.fail("cross-origin websocket was accepted")
    assert denied.value.code == 1008
    with client.websocket_connect("ws://localhost/updates", headers={"Origin": "http://localhost"}) as socket:
        assert socket.receive_text() == "ok"


@pytest.mark.parametrize("content", ['{"nodes":', '[]', '{"nodes": {}, "edges": []}', '{"nodes":[{}],"edges":[]}'])
def test_corrupt_mirror_survives_failed_write(tmp_path, content):
    path = tmp_path / "graph.json"
    path.write_text(content)
    graph = JsonGraphBackend(path)
    assert not graph.health()["ok"]
    with pytest.raises(ValueError):
        graph.upsert_nodes([{"id": "new"}])
    assert path.read_text() == content


def test_json_graph_updates_from_independent_writers(tmp_path):
    start = Barrier(8)
    path = tmp_path / "graph.json"
    def write(i):
        graph = JsonGraphBackend(path)
        start.wait()
        graph.upsert_nodes([{"id": f"entry-{i}"}])
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(16)))
    assert JsonGraphBackend(path).health()["node_count"] == 16


def test_two_workers_share_one_replay_claim(tmp_path):
    from tests.unit.test_knowledge_graph_sync import _queued
    outbox, item = _queued(tmp_path)
    calls = []
    start = Barrier(2)
    def apply(event):
        calls.append(event["event_id"])
        time.sleep(0.05)
        return SimpleNamespace(event_id=event["event_id"], as_dict=lambda: {"event_id": event["event_id"]})
    def sync(_):
        worker = GraphSyncWorker(DurableOutbox(outbox.root), SimpleNamespace(apply_event=apply))
        start.wait()
        return worker.sync_pending()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(sync, range(2)))
    assert sum(r.acknowledged for r in results) == 1
    assert calls == [item.event["event_id"]]


def test_docx_xml_read_has_an_explicit_bound(tmp_path, monkeypatch):
    path = tmp_path / "example.docx"
    with zipfile.ZipFile(path, "w") as doc:
        doc.writestr("word/document.xml", "<document><body><p><r><t>Hello</t></r></p></body></document>")
    original = zipfile.ZipExtFile.read
    def bounded(self, n=-1):
        assert 0 < n <= source_extraction.MAX_SOURCE_BYTES + 1
        return original(self, n)
    monkeypatch.setattr(zipfile.ZipExtFile, "read", bounded)
    assert "Hello" in source_extraction._docx_markdown(path)


def test_pending_copy_after_interrupted_ack_is_not_replayed(tmp_path):
    from tests.unit.test_knowledge_graph_sync import _queued
    outbox, item = _queued(tmp_path)
    path = outbox.root / "pending" / (item.item_id + ".json")
    saved = path.read_bytes()
    outbox.acknowledge(item.item_id, {"event_id": item.event["event_id"]})
    path.write_bytes(saved)
    reopened = DurableOutbox(outbox.root)
    assert reopened.pending() == []
    assert reopened.stats() == {"pending": 0, "acknowledged": 1, "dead_letter": 0}
