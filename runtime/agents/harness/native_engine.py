"""Warm native processes with one isolated ACP session per assignment."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import tempfile
from contextlib import asynccontextmanager
from contextvars import Context, copy_context
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import PlainTextResponse

from policies.guardian_recovery import NativeTransportError

from .native_gateway import serve_local
from .profiles import ROOT

# Each worker is leased exclusively between session/new and a confirmed close.
# Keep a second owner process only after parallel work actually used the pair.
# Prewarm and archive review continue to retain a single idle worker.
_workers = set()
_EXCLUDED = (
    "ask_user_question,enter_plan_mode,exit_plan_mode,skill,send_message,"
    "enter_worktree,exit_worktree,task_stop,list_agents,record_artifact,"
    "report_findings,read_file,edit,notebook_edit,run_shell_command,get_goal,update_goal"
)


class Engine:
    def __init__(self, binary, profiles):
        self.loop = asyncio.get_running_loop()
        self.binary = binary
        self.profiles = profiles
        self.ready = self.loop.create_future()
        self.busy = False
        self.turns = 0
        self.lease_task = None
        self.stopping = False
        self.reader = None
        self.binding = None
        self.process = None
        self.serial = 0
        self.token = secrets.token_urlsafe(32)
        self.lifetime = asyncio.create_task(self._serve(), context=Context())
        _workers.add(self)
        self.lifetime.add_done_callback(_workers.discard)

    @property
    def alive(self):
        return not self.stopping and not self.lifetime.done() and (not self.process or self.process.returncode is None)

    async def _dispatch(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await Starlette()(scope, receive, send)
        if not self.binding:
            return await PlainTextResponse("No assignment.", 409)(scope, receive, send)
        app, context = self.binding
        # Uvicorn outlives each request. Restore only the *current* assignment's trace.
        await asyncio.create_task(app(scope, receive, send), context=context.copy())

    async def _serve(self):
        from .native_session import configure

        archive = bool(self.profiles)
        prefix = "ax-review-" if archive else "ax-owner-"
        try:
            with tempfile.TemporaryDirectory(prefix=prefix) as folder:
                self.home = Path(folder)
                async with serve_local(self._dispatch, self.token) as (base, token):
                    configure(
                        self.home,
                        self.profiles,
                        base,
                        token,
                        server="archive" if archive else "owner",
                    )
                    env = {
                        k: os.environ[k]
                        for k in ("PATH", "LANG", "SYSTEMROOT", "TMP", "TEMP")
                        if k in os.environ
                    }
                    env.update(
                        HOME=folder,
                        USERPROFILE=folder,
                        OPENAI_API_KEY=token,
                        CI="true",
                        NO_COLOR="1",
                        QWEN_CODE_NO_RELAUNCH="1",
                    )
                    env["PATH"] = (
                        str(Path(self.binary).parent) + os.pathsep + env.get("PATH", os.defpath)
                    )
                    command = [
                        self.binary,
                        "--approval-mode",
                        "default",
                        "--auth-type",
                        "openai",
                        "--openai-base-url",
                        base + "/v1",
                        "--model",
                        "ax4lab",
                        "--exclude-tools=" + ("" if archive else "agent,") + _EXCLUDED,
                        "--core-tools=" + ("agent" if archive else "none"),
                        "--chat-recording=false",
                        "--telemetry=false",
                        "--acp",
                        "--system-prompt",
                        ROOT
                        if archive
                        else "Use the assigned AX4LAB owner instructions and only its offered proposals.",
                    ]
                    if archive:
                        command.extend(["--allowed-tools=agent", "--max-subagent-depth", "1"])
                    self.process = await asyncio.create_subprocess_exec(
                        *command,
                        env=env,
                        cwd=folder,
                        limit=2**21,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    try:
                        async with asyncio.timeout(25):
                            await self._rpc(
                                "initialize", {"protocolVersion": 1, "clientCapabilities": {}}
                            )
                        self.ready.set_result(None)
                        await self.process.wait()
                    finally:
                        if self.process.returncode is None:
                            try:
                                self.process.kill()
                            except ProcessLookupError:
                                pass
                            # Drain a long ACP message even if the reader was
                            # cancelled mid-frame and the subprocess pipe paused.
                            await self.process.communicate()
        except Exception as exc:
            if not self.ready.done():
                self.ready.set_exception(exc)
            else:
                logging.getLogger(__name__).exception("Native engine exited unexpectedly")
        finally:
            if not self.ready.done():
                self.ready.cancel()

    async def _send(self, payload):
        stream = self.process.stdin
        stream.write(json.dumps(payload).encode() + b"\n")
        await stream.drain()

    async def _rpc(self, method, params, update=None):
        self.serial += 1
        await self._send({"jsonrpc": "2.0", "id": self.serial, "method": method, "params": params})
        while True:
            self.reader = asyncio.current_task()
            try:
                line = await self.process.stdout.readline()
            finally:
                self.reader = None
            if not line:
                raise NativeTransportError("Native engine exited during " + method)
            event = json.loads(line)
            if "method" in event:
                if "id" in event:
                    # No client workspace, extra prompt queue or permission grants.
                    await self._send(
                        {
                            "jsonrpc": "2.0",
                            "id": event["id"],
                            "error": {"code": -32601, "message": "Unsupported client method"},
                        }
                    )
                elif (
                    update
                    and event["method"] == "session/update"
                    and event["params"]["sessionId"] == params["sessionId"]
                ):
                    update(event["params"]["update"])
                continue
            if event.get("id") != self.serial or "error" in event:
                raise NativeTransportError("Native engine failed during " + method)
            return event["result"]

    async def turn(self, app, prompt, names, on_update=None):
        chunks = []

        def update(data):
            if data.get("sessionUpdate") == "agent_message_chunk" and not (
                data.get("_meta") or {}
            ).get("parentToolCallId"):
                chunks.append(data["content"].get("text", ""))
            if on_update:
                on_update(data)

        async with app.router.lifespan_context(app):
            self.binding = app, copy_context()
            try:
                async with asyncio.timeout(25):
                    session = await self._rpc(
                        "session/new", {"cwd": str(self.home), "mcpServers": []}
                    )
                    sid = session["sessionId"]
                    if names:
                        # A connected server can still be discovering its tools.
                        query = {
                            "sessionId": sid,
                            "serverName": "archive" if self.profiles else "owner",
                        }
                        while True:
                            catalog = await self._rpc("qwen/status/workspace/mcp/tools", query)
                            if {t["name"] for t in catalog["tools"]} == names:
                                break
                            await asyncio.sleep(0.005)
                done = await self._rpc(
                    "session/prompt",
                    {"sessionId": sid, "prompt": [{"type": "text", "text": prompt}]},
                    update,
                )
                async with asyncio.timeout(5):
                    closed = await self._rpc("qwen/control/session/close", {"sessionId": sid})
                if (
                    done.get("stopReason") != "end_turn"
                    or not closed.get("closed")
                    or closed.get("sessionId") != sid
                ):
                    raise NativeTransportError("Native session did not finish cleanly.")
            finally:
                self.binding = None
        text = "".join(chunks).replace(self.token, "[redacted]")
        if not text.strip():
            raise NativeTransportError("Native engine returned no answer.")
        self.turns += 1
        return text

    async def stop(self):
        if self.stopping:
            await asyncio.gather(self.lifetime, return_exceptions=True)
            return
        self.stopping = True
        # Only one coroutine may read stdout at a time. During explicit
        # shutdown an ACP reader can still be waiting in the delivery task.
        if self.reader and self.reader is not self.lifetime and not self.reader.cancelling():
            self.reader.cancel()
        if self.process is None or self.process.returncode is None:
            self.lifetime.cancel()
        await asyncio.gather(self.lifetime, return_exceptions=True)


def _idle_workers(binary, profiles):
    loop = asyncio.get_running_loop()
    return [
        w for w in tuple(_workers)
        if w.loop is loop and w.binary == binary and w.profiles == profiles
        and not w.busy and w.alive
    ]


@asynccontextmanager
async def engine(binary, profiles=None):
    profiles = profiles or {}
    worker = next(iter(_idle_workers(binary, profiles)), None) or Engine(binary, profiles)
    worker.lease_task = asyncio.current_task()
    worker.busy = True
    try:
        await asyncio.shield(worker.ready)
        yield worker
    except BaseException:
        # Never send a partially completed prompt to another worker.
        await worker.stop()
        raise
    else:
        idle = _idle_workers(binary, profiles)
        capacity = 2 if not profiles and worker.turns and any(w.turns for w in idle) else 1
        if len(idle) >= capacity:
            await worker.stop()
        else:
            worker.busy = False
    finally:
        worker.lease_task = None


async def prewarm(binary, profiles=None):
    """Initialize ACP without a prompt, provider call, model load or device action."""
    async with engine(binary, profiles) as worker:
        return worker.process.pid


async def shutdown():
    loop = asyncio.get_running_loop()
    workers = [w for w in tuple(_workers) if w.loop is loop]
    leases = {w.lease_task for w in workers if w.lease_task and w.lease_task is not asyncio.current_task()}
    # Cancel before terminating ACP. A deliberate shutdown cannot be mistaken
    # for a transient disconnect and start a replacement engine.
    for task in leases:
        if not task.done() and not task.cancelling():
            task.cancel()
    await asyncio.gather(*(w.stop() for w in workers))
