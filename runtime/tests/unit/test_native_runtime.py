"""Regression checks for the Live and graph inference entry point."""

import asyncio
import hashlib
import os
from copy import copy

import pytest

from agents.harness import native_runtime
from agents.harness.turn_trace import TurnTrace
from app.system_changes import snippet
from backends.llm_backend import BaseLLMBackend, LLMResponse, routed_completion


def test_system_distinguishes_the_active_form_from_an_adjacent_one(tmp_path):
    path = "web/templates/planning.html"
    target = tmp_path / "runtime" / path
    target.parent.mkdir(parents=True)
    target.write_text('<form id="primary">message-target</form><form id="second">approve</form>')
    result = snippet(tmp_path, "unused", path, "message-target", "")
    assert result["source"] == '<form id="primary">message-target</form>'
    assert result["source_sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert not result["editable"] and "source_revision" not in result

    target.write_text(
        "message " * 1200
        + '<form id="primary"><input id="message-target"></form><form id="secondary">approve</form>'
    )
    result = snippet(tmp_path, "unused", path, "", "Which message-target in planning.html?")
    assert 'id="message-target"' in result["source"] and "approve" not in result["source"]


class Adapter(BaseLLMBackend):
    def __init__(self):
        self.calls = []
        self.endpoint = "default"

    @routed_completion
    async def complete(self, **kwargs):
        self.calls.append((self.endpoint, kwargs))
        return await self.respond()


@pytest.mark.asyncio
async def test_standalone_and_probe_paths_are_preserved(monkeypatch):
    client = Adapter()

    async def reply():
        return LLMResponse("OK", "fixture")

    client.respond = reply
    monkeypatch.setattr(native_runtime, "executable", lambda: None)
    native_runtime.bind_providers({"fixture": client})
    assert client.native_session is None
    assert (await client.complete()).text == "OK"
    monkeypatch.setattr(native_runtime, "executable", lambda: "unavailable")
    native_runtime.bind_providers({"fixture": client})
    assert (await client.complete(metadata={"task_type": "connection_check"})).text == "OK"
    assert len(client.calls) == 2


@pytest.mark.skipif(
    os.getenv("AX4LAB_VERIFY_NATIVE_SESSIONS") != "1", reason="Installed engine required"
)
@pytest.mark.parametrize("outcome", ["completed", "failed", "cancelled"])
@pytest.mark.asyncio
async def test_live_session_uses_the_calling_endpoint_once(outcome):
    from scripts.orchestrator_verification_guard import VerificationGuard

    client = Adapter()
    started = asyncio.Event()

    async def reply():
        started.set()
        if outcome == "failed":
            raise LookupError("Endpoint no longer bound")
        if outcome == "cancelled":
            await asyncio.Future()
        return LLMResponse("Sample answer", "fixture", {"usage": 12})

    client.respond = reply
    trace = TurnTrace()
    with VerificationGuard() as guard, trace.bind(), native_runtime.native_scope("system"):
        native_runtime.bind_providers({"fixture": client})
        bound = copy(client)
        bound.endpoint = "assigned"
        args = {
            "model": "fixture",
            "system_prompt": "Role\n",
            "user_prompt": "/help @test\n\t #42 · 🔨",
        }
        task = asyncio.create_task(bound.complete(**args))
        if outcome == "cancelled":
            await asyncio.wait_for(started.wait(), 15)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        elif outcome == "failed":
            with pytest.raises(LookupError, match="Endpoint no longer bound"):
                await task
        else:
            assert await task == LLMResponse("Sample answer", "fixture", {"usage": 12})
        from agents.harness.native_engine import shutdown

        await shutdown()
        assert guard.native_starts == 1 and not guard.denied
    assert bound.calls == [("assigned", args)]
    assert [step["kind"] for step in trace.steps] == ["session", "model"]
    assert all(step["owner"] == "system" and step["status"] == outcome for step in trace.steps)


@pytest.mark.skipif(
    os.getenv("AX4LAB_VERIFY_NATIVE_SESSIONS") != "1", reason="Installed engine required"
)
@pytest.mark.asyncio
async def test_prewarm_reuses_one_process_and_replaces_an_exited_worker():
    from agents.harness.native_engine import engine, prewarm, shutdown
    from scripts.orchestrator_verification_guard import VerificationGuard

    adapter = Adapter()

    async def reply():
        return LLMResponse(adapter.calls[-1][1]["user_prompt"], "fixture")

    adapter.respond = reply
    with VerificationGuard() as guard:
        native_runtime.bind_providers({"fixture": adapter})
        try:
            first = await prewarm(guard.engine)
            assert guard.native_starts == 1 and not adapter.calls
            for target in ("chat", "orc", "system"):
                with native_runtime.native_scope(target):
                    result = await adapter.complete(
                        model="fixture", system_prompt="Role", user_prompt=target
                    )
                    assert result.text == target
                assert await prewarm(guard.engine) == first
            assert len(adapter.calls) == 3 and guard.native_starts == 1
            async with engine(guard.engine) as worker:
                assert worker.binding is None
                worker.process.kill()
                await worker.process.wait()
            result = await adapter.complete(
                model="fixture", system_prompt="Role", user_prompt="fresh"
            )
            assert result.text == "fresh" and len(adapter.calls) == 4
            assert guard.native_starts == 2 and not guard.denied
        finally:
            await shutdown()
        assert not worker.home.exists()


@pytest.mark.skipif(
    os.getenv("AX4LAB_VERIFY_NATIVE_SESSIONS") != "1", reason="Installed engine required"
)
@pytest.mark.asyncio
async def test_overlapping_assignments_keep_separate_bindings_and_retire_extra_worker():
    from agents.harness.native_engine import engine, prewarm, shutdown
    from scripts.orchestrator_verification_guard import VerificationGuard

    with VerificationGuard() as guard:
        try:
            pid = await prewarm(guard.engine)
            async with engine(guard.engine) as first:
                assert first.process.pid == pid
                async with engine(guard.engine) as second:
                    assert second.process.pid != pid
                    assert first.home != second.home and first.token != second.token
            assert guard.native_starts == 2 and not guard.denied
            assert first.process.returncode is not None and not first.home.exists()
            assert await prewarm(guard.engine) == second.process.pid
        finally:
            await shutdown()
