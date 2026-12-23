"""Summarize native choices separately from runtime invocations in an AX4LAB run.

A native response can name a function, or carry a provider finish reason without
a function body. A runtime tool start is neither proof of a native decision nor
proof that a device acted. Never return a prompt, call ID, argument or raw event.
"""

from collections import Counter
from functools import lru_cache
import json
import os
import re
from stat import S_ISREG

from app.run_recovery import run_directory

# Keep public summaries small even while the latest attempt is being appended.
_COLUMNS = (
    "runtime_calls",
    "status_queries",
    "native_responses",
    "functions",
    "provider_finishes",
    "executions",
)
_MAX_LINE = 2_000_000
_MAX_FILE = 24_000_000
_MAX_ATTEMPTS = 4096


def _obj(value):
    return value if isinstance(value, dict) else {}


def _stats():
    return dict.fromkeys(_COLUMNS, 0)


def _version(path):
    st = path.lstat()
    if not S_ISREG(st.st_mode):
        raise ValueError("Invalid archive file")
    return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)


def _open(path, version):
    handle = open(
        path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    )
    st = os.fstat(handle.fileno())
    if (
        not S_ISREG(st.st_mode)
        or (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size) != version
    ):
        handle.close()
        raise ValueError("Archive changed")
    return handle


@lru_cache(maxsize=1024)
def _identity(path, version, rid, relative, agent, loop, attempt):
    if version[-1] > 2_000_000:
        raise ValueError("Large manifest")
    with _open(path, version) as handle:
        manifest = _obj(json.load(handle))
    expected = dict(
        schema="atr.agent_artifact_execution.v1",
        run_id=rid,
        agent=agent,
        loop_number=loop + 1,
        loop_index=loop,
        attempt_index=attempt,
        manifest_path=f"{relative}/manifest.json",
        events_path=f"{relative}/events.jsonl",
    )
    if any(
        manifest.get(k) != v or type(manifest.get(k)) is not type(v) for k, v in expected.items()
    ):
        raise ValueError("Manifest does not match the requested attempt")
    eid = manifest.get("execution_id")
    if not isinstance(eid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", eid):
        raise ValueError("Invalid attempt")
    return eid, manifest.get("archive_status") != "complete"


def _direct(data):
    raw = data.get("response")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return
    response = _obj(raw)
    key = data.get("tool_call_id")
    if (
        not isinstance(key, str)
        or not key
        or len(key) > 256
        or response.get("id") != key
        or response.get("type") != "function"
    ):
        return
    f = _obj(response.get("function"))
    name = f.get("name")
    args = f.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (ValueError, RecursionError):
            return
    if (
        isinstance(name, str)
        and re.fullmatch(r"[A-Za-z_][\w.-]{0,79}", name, re.ASCII)
        and isinstance(args, dict)
    ):
        return (key, name)


def _finishes(data, rid, agent, loop):
    attempts = data.get("response_attempts")
    if (
        data.get("llm_used") is not True
        or data.get("owner") != agent
        or data.get("run_id") != rid
        or type(data.get("loop_id")) is not int
        or data.get("loop_id") != loop
        or not isinstance(attempts, list)
    ):
        return
    for a in attempts:
        a = _obj(a)
        digest = a.get("sha256")
        if (
            a.get("finish_reason") == "tool_calls"
            and isinstance(digest, str)
            and re.fullmatch(r"[a-f0-9]{64}", digest)
        ):
            yield digest


@lru_cache(maxsize=1024)
def _events(path, version, rid, agent, loop):
    # Only aggregates are retained. An append, rotation or replacement changes version.
    counts = _stats()
    counts["executions"] = 1
    grouped = {}
    calls = {}
    finishes = set()
    partial = version[-1] > _MAX_FILE
    with _open(path, version) as handle:
        remaining = min(_MAX_FILE, version[-1])
        while remaining:
            line = handle.readline(min(_MAX_LINE, remaining))
            if not line:
                partial = True
                break
            remaining -= len(line)
            if not line.endswith(b"\n"):
                partial = True
                # An uncommitted final record must not be counted. Skip oversized lines intact.
                while remaining and line and not line.endswith(b"\n"):
                    line = handle.readline(min(_MAX_LINE, remaining))
                    remaining -= len(line)
                continue
            try:
                event = _obj(json.loads(line))
            except (ValueError, RecursionError):
                partial = True
                continue
            kind = event.get("event")
            payload = _obj(event.get("payload"))
            data = _obj(payload.get("data"))
            if kind == "native_model_response":
                key = payload.get("response_id")
                names = payload.get("functions")
                if (
                    payload.get("schema") == "ax4lab.native_response.v1"
                    and isinstance(key, str)
                    and re.fullmatch(r"[0-9a-f]{32}", key)
                    and isinstance(names, list)
                    and names
                    and all(
                        isinstance(n, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", n)
                        for n in names
                    )
                ):
                    if grouped.setdefault(key, names) != names:
                        partial = True
                else:
                    partial = True
            elif kind == "tool_started":
                tool = payload.get("tool")
                if isinstance(tool, str) and tool:
                    counts["runtime_calls"] += 1
                    if tool.endswith(".status"):
                        counts["status_queries"] += 1
            elif kind == "decision_response":
                pair = _direct(data)
                if pair:
                    token, name = pair
                    if calls.setdefault(token, name) != name:
                        partial = True
            elif kind == "decision_result":
                finishes.update(_finishes(data, rid, agent, loop))
    if grouped:
        # New receipts count a response once. The same function can also appear
        # in a legacy owner log or its structured result within this execution.
        counts["functions"] = counts["native_responses"] = len(grouped)
        return (
            counts,
            Counter(n for batch in grouped.values() for n in batch).most_common(12),
            partial,
        )
    counts["functions"] = len(calls)
    counts["provider_finishes"] = len(finishes)
    counts["native_responses"] = len(calls) + len(finishes)
    return counts, Counter(calls.values()).most_common(12), partial


def _folders(path, pattern):
    if path.is_symlink() or not path.is_dir():
        return []
    return sorted(
        (child for child in path.iterdir() if re.fullmatch(pattern, child.name)), reverse=True
    )


def read(root, run_id):
    run = run_directory(root, run_id, exact_child=True)
    if not run.is_dir():
        raise FileNotFoundError("No such run")
    result = dict(
        _stats(),
        schema="ax4lab.tool_evidence.v1",
        run_id=run_id,
        partial=False,
        commands_confirmed=False,
        owners={},
        cycles={},
        incomplete_archives=0,
    )
    tree = run / "runtime" / "loops"
    if tree.resolve() != tree:
        raise ValueError("Invalid archive root")
    seen = set()
    considered = 0
    for folder in _folders(tree, r"loop-[0-9]{6}"):
        loop = int(folder.name[5:]) - 1
        if loop < 0 or folder.is_symlink():
            result["partial"] = True
            continue
        for owner in _folders(folder, r"[a-zA-Z0-9_]{1,64}_agent"):
            if owner.is_symlink():
                result["partial"] = True
                continue
            for path in _folders(owner, r"attempt-[0-9]{6}"):
                considered += 1
                if considered > _MAX_ATTEMPTS:
                    result["partial"] = True
                    return result
                if path.is_symlink() or path.resolve() != path:
                    result["partial"] = True
                    continue
                m = path / "manifest.json"
                e = path / "events.jsonl"
                try:
                    eid, incomplete = _identity(
                        m,
                        _version(m),
                        run_id,
                        path.relative_to(run).as_posix(),
                        owner.name,
                        loop,
                        int(path.name[8:]),
                    )
                    if eid in seen:
                        raise ValueError("Repeated execution")
                    stats, actions, partial = _events(e, _version(e), run_id, owner.name, loop)
                except (OSError, ValueError, RecursionError):
                    result["partial"] = True
                    continue
                seen.add(eid)
                name = owner.name.removesuffix("_agent")
                by_owner = result["owners"].setdefault(name, dict(_stats(), actions={}))
                cycle = result["cycles"].setdefault(str(loop), _stats())
                for col in _COLUMNS:
                    for group in (result, by_owner, cycle):
                        group[col] += stats[col]
                for action, count in actions:
                    group = by_owner["actions"]
                    if action in group or len(group) < 12:
                        group[action] = group.get(action, 0) + count
                result["partial"] |= partial
                result["incomplete_archives"] += int(incomplete)
    return result
