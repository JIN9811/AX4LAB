"""Direct native delegation. The host owns the run and all physical effects."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from pathlib import Path
from time import monotonic
from uuid import uuid4

from agents.harness.native_engine import engine
from agents.harness.native_gateway import recorded_app
from agents.harness.profiles import PREFIX, compile_profiles
from agents.harness.turn_trace import current
from mcp_tools.recorded_review import snapshot


def executable():
    """Respect explicit selection and resolve the user's default Node install in GUI services."""
    override = os.getenv("AX4LAB_AGENT_CLI")
    binary = shutil.which(override or "qwen")
    if override or binary:
        return binary
    # Non-login launchers do not source nvm. Never evaluate shell startup scripts.
    nvm = Path(os.getenv("NVM_DIR") or Path.home() / ".nvm")
    try:
        alias = (nvm / "alias/default").read_text(encoding="utf-8").strip().removeprefix("v")
    except (OSError, UnicodeError):
        return None
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,2}", alias):
        return None
    versions = []
    for path in (nvm / "versions/node").glob("v*"):
        version = path.name[1:]
        if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) and (
            version == alias or version.startswith(alias + ".")
        ):
            versions.append((tuple(map(int, version.split("."))), str(path / "bin")))
    for _, folder in sorted(versions, reverse=True):
        if shutil.which("node", path=folder) and (binary := shutil.which("qwen", path=folder)):
            return binary
    return None


def configure(home, profiles, base, token, *, server="archive"):
    config = home / ".qwen"
    (config / "agents").mkdir(parents=True)
    for name, profile in profiles.items():
        (config / "agents" / (name + ".md")).write_text(profile.definition(), encoding="utf-8")
    settings = {
        "agents": {"defaultBackground": False},
        "ui": {"enableFollowupSuggestions": False},
        "tools": {"toolSearch": {"enabled": False}},
        "memory": {"enableManagedAutoMemory": False, "enableManagedAutoDream": False},
        "mcpServers": {
            server: {
                "httpUrl": base + "/mcp",
                "trust": True,
                "headers": {"Authorization": "Bearer " + token},
            }
        },
    }
    if profiles:
        settings["mcpServers"][server]["includeTools"] = [p.tool.name for p in profiles.values()]
    (config / "settings.json").write_text(json.dumps(settings), encoding="utf-8")


def observe(event, profiles, tasks, calls):
    """Keep causal links from the native stream. Exclude private model text."""
    parent = event.get("parent_tool_use_id")
    trace = current.get()
    for part in event.get("message", {}).get("content", []):
        if not isinstance(part, dict):
            continue
        if part.get("type") == "tool_result":
            if trace:
                trace.end(
                    trace.native.get(part.get("tool_use_id")),
                    "failed" if part.get("is_error") else "completed",
                )
            call = calls.get(part.get("tool_use_id"))
            if call:
                call["status"] = "failed" if part.get("is_error") else "completed"
        if part.get("type") != "tool_use":
            continue
        name, cid = part["name"], part["id"]
        if name == "agent":
            owner = part["input"].get("subagent_type")
            if owner in profiles:
                if trace:
                    trace.start(
                        "delegation", owner, owner=owner, identity=cid, parent=parent or "root"
                    )
                tasks[cid] = {
                    "task_id": cid,
                    "parent_task_id": parent or "root",
                    "owner": owner,
                    "version": profiles[owner].version,
                }
        elif name.startswith(PREFIX) and parent in tasks:
            owner = tasks[parent]["owner"]
            if name == PREFIX + profiles[owner].tool.name:
                if trace:
                    trace.start(
                        "tool", profiles[owner].tool.name, owner=owner, identity=cid, parent=parent
                    )
                calls[cid] = {
                    "call_id": cid,
                    "task_id": parent,
                    "owner": owner,
                    "tool": name.removeprefix(PREFIX),
                    "status": "started",
                }


def _archive_event(data, profiles, tasks, calls):
    """Adapt ACP updates to the same parent and receipt IDs as recorded traces."""
    cid = data.get("toolCallId")
    if not cid:
        return
    meta = data.get("_meta") or {}
    if data.get("status") in ("completed", "failed"):
        part = {"type": "tool_result", "tool_use_id": cid, "is_error": data["status"] == "failed"}
    elif cid not in tasks and cid not in calls and meta.get("toolName"):
        part = {
            "type": "tool_use",
            "id": cid,
            "name": meta["toolName"],
            "input": data.get("rawInput") or {},
        }
    else:
        return
    observe(
        {"parent_tool_use_id": meta.get("parentToolCallId"), "message": {"content": [part]}},
        profiles,
        tasks,
        calls,
    )


async def review_cycle(
    root: Path,
    run_id: str,
    cycle: int,
    question: str,
    inference,
    *,
    modules=None,
    load_record=snapshot,
):
    start = monotonic()
    record = await asyncio.to_thread(load_record, root, run_id, cycle)
    profiles = compile_profiles(modules)
    binary = executable()
    if not profiles or not binary:
        raise RuntimeError("Native review requires an installed engine and review profiles.")
    tasks, calls, receipts = {}, {}, {}
    async with asyncio.timeout(180):
        async with (
            engine(binary, profiles) as worker,
            recorded_app(record, profiles, inference, receipts) as app,
        ):
            answer = await worker.turn(
                app,
                question,
                {PREFIX + p.tool.name for p in profiles.values()},
                lambda data: _archive_event(data, profiles, tasks, calls),
            )
    linked = []
    for call in calls.values():
        if call["tool"] in receipts and call["status"] == "completed":
            linked.append({**receipts[call["tool"]], "call_id": call["call_id"]})
    if not linked:
        raise RuntimeError("No recorded evidence was returned by the specialists.")
    return {
        "turn_id": uuid4().hex,
        "scope": "recorded",
        "run_id": run_id,
        "cycle": cycle,
        "answer": answer,
        "tasks": list(tasks.values()),
        "calls": list(calls.values()),
        "evidence": linked,
        "elapsed_ms": round((monotonic() - start) * 1000),
    }
