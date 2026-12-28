"""Small teaching utilities. Routing, MCP reads, observation and decisions live in AX4LAB."""
import asyncio
from contextlib import contextmanager
import html
import json
import logging
import os
import sys
import warnings
from pathlib import Path
from uuid import uuid4

import httpx
from IPython.display import HTML, display

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parents[1]
DATA = HERE / "data"
SCHEMAS = {}
ORIGIN = os.environ.get("AX4LAB_WORKSHOP_ORIGIN", "http://127.0.0.1:7861")
sys.path.insert(0, str(RUNTIME))
warnings.filterwarnings("ignore", message='Field name "schema".*', module="experiments.schemas")
for name in ("httpx", "uvicorn.error", "mcp.server.lowlevel.server",
             "mcp.server.streamable_http", "mcp.server.streamable_http_manager"):
    logging.getLogger(name).setLevel(logging.WARNING)


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def capture(label):
    return load(f"traces/{label}.json")


def table(headers, rows):
    """A compact HTML table that works in a narrow notebook pane."""
    def cells(tag, values):
        return "".join(f'<{tag} style="text-align:left;padding:6px 10px;white-space:normal;'
                       f'overflow-wrap:anywhere">{html.escape(str(v) if v is not None else "unknown")}</{tag}>'
                       for v in values)
    body = "".join(f'<tr>{cells("td", row)}</tr>' for row in rows)
    display(HTML('<table style="margin:5px 0;font-size:13px;line-height:1.4">'
                 f'<thead><tr>{cells("th", headers)}</tr></thead><tbody>{body}</tbody></table>'))


def connection():
    """Use an explicitly chosen local endpoint, or the configured local model on this workstation."""
    from agents.harness.native_gateway import Inference
    from agents.harness.native_session import executable
    from backends.llm_lease import LLMLeaseCoordinator
    if not executable():
        raise RuntimeError("Install the native reviewer or select replay in Setup.")
    from lab_profile import read_profile
    profile = read_profile()
    url = os.environ.get("AX4LAB_WORKSHOP_BASE_URL") or profile.base_url
    model = os.environ.get("AX4LAB_WORKSHOP_MODEL") or profile.model
    if not url:
        response = httpx.get(ORIGIN + "/api/runtime/llm-connections",
                             timeout=5, trust_env=False)
        response.raise_for_status()
        rows = [row for row in response.json()["local_models"]
                if row.get("base_url") and row.get("served_model")
                and (not model or row["served_model"] == model)]
        if len(rows) != 1:
            raise RuntimeError("Select one local model with AX4LAB_WORKSHOP_MODEL or use replay.")
        url, model = rows[0]["base_url"], rows[0]["served_model"]
    if not model:
        raise ValueError("Set AX4LAB_WORKSHOP_MODEL for the chosen endpoint.")
    return Inference(url, model, LLMLeaseCoordinator(), os.getenv("AX4LAB_WORKSHOP_TOKEN", ""))


def publish(lesson, mode, record, *, question="", turn=None, profiles=None, note="", status="complete"):
    """Project one bounded view into this launcher's room. Standalone kernels need no server."""
    directory = os.getenv("AX4LAB_WORKSHOP_FEED")
    if not directory:
        return
    view = {
        "session": Path(directory).name, "lesson": lesson, "mode": mode,
        "origin": "Package review" if lesson == 12 else "Room settings" if lesson == 10 else "Synthetic campaign" if lesson >= 4 else "Isolated design" if lesson == 3 else ("Teaching snapshot" if record.get("run_id") == "workshop" else "Local archive"),
        "run": record["run_id"], "cycle": record["cycle"], "sample": record.get("specimen_id"),
        "question": question, "note": note, "status": status,
        "profiles": {name: {"prompt": p.prompt, "tool": p.tool.name, "version": p.version,
                            "schema": SCHEMAS.get(p.tool.name)}
                     for name, p in (profiles or {}).items()},
    }
    turn = turn or {}
    for key in ("turn_id", "answer", "tasks", "calls", "evidence", "branches", "study"):
        if key in turn:
            view[key] = turn[key]
    view["evidence"] = [{k: item.get(k) for k in ("owner", "call_id", "tool", "card", "data")}
                        for item in view.get("evidence", [])]
    folder = Path(directory)
    target = folder / f"{lesson}.json"
    view["revision"] = uuid4().hex
    tmp = folder / (view["revision"] + ".tmp")
    tmp.write_text(json.dumps(view, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    tmp.replace(target)


def show(label, turn):
    print(label, "·", turn["turn_id"][:10])
    print(turn["answer"])
    table(["Specialist", "MCP tool", "Result", "Source card"],
          ((c["owner"], c["tool"], c["status"],
            next((i["card"] for i in turn["evidence"] if i["call_id"] == c["call_id"]), None))
           for c in turn["calls"]))


def export_comparison(report):
    directory = Path.cwd() / "results"
    directory.mkdir(exist_ok=True)
    filename = directory / ("comparison-" + uuid4().hex[:10] + ".json")
    filename.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return filename


@contextmanager
def follow(trace, record, profiles, question):
    """Mirror metadata while the model is busy. Never submit or retry a turn."""
    def report(status, **extra):
        publish(1, "New inference", record, question=question, profiles=profiles, status=status, **extra)

    async def poll():
        revision = 0
        while True:
            if revision != trace.revision:
                snapshot = trace.snapshot()
                revision = snapshot["revision"]
                tasks, calls = [], []
                for step in snapshot["steps"]:
                    if step["kind"] == "delegation":
                        tasks.append(dict(owner=step["owner"], task_id=step["id"]))
                    if step["kind"] == "tool":
                        calls.append(dict(owner=step["owner"], tool=step["name"],
                                          status=step["status"], task_id=step["parent"], call_id=step["id"]))
                report("running", turn={"tasks": tasks, "calls": calls})
            await asyncio.sleep(0.2)

    report("running")
    worker = asyncio.create_task(poll()) if os.getenv("AX4LAB_WORKSHOP_FEED") else None
    try:
        yield
    except BaseException:
        trace.finish("interrupted")
        report("interrupted", note="Check the notebook. Replay is available in Setup.")
        raise
    finally:
        if worker:
            worker.cancel()
