"""Summarize scheduler events from an AX4LAB log without saving messages or task arguments."""

import json
from datetime import datetime
from pathlib import Path
from statistics import median


def summarize(path):
    ready = {}
    waits = []
    modules = {}
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if "execution.task." not in line:
                continue
            event = json.loads(line)
            if not event["event_type"].startswith("execution.task."):
                continue
            action = event["event_type"].split(".")[-1]
            data = event["payload"]
            time = datetime.fromisoformat(event["timestamp"])
            key = data["task_id"]
            if action == "queued":
                ready[key] = time
            elif action == "running" and key in ready:
                waits.append((time - ready.pop(key)).total_seconds() * 1000)
            elif action == "completed" and data.get("native_sessions"):
                # Native counters are cumulative at each transition, including resumes.
                row = modules.setdefault(data["module_id"], {"sessions": 0, "native_ms": 0})
                row["sessions"] += data["native_sessions"]
                row["native_ms"] += data["native_ms"]
    waits.sort()
    return {
        "module_totals": dict(sorted(modules.items(), key=lambda x: -x[1]["native_ms"])),
        "starts": len(waits),
        "median_queue_ms": round(median(waits), 3) if waits else None,
        "p95_queue_ms": round(waits[int(0.95 * (len(waits) - 1))], 3) if waits else None,
        "sum_queue_ms": round(sum(waits), 3),
    }


if __name__ == "__main__":
    import sys

    print(json.dumps(summarize(Path(sys.argv[1])), indent=2))
