"""Compare release decisions with the native ORC harness on a virtual clock.

Use the real model once for each distinct event state. Save the decisions and
inference times so paired timing replays need no model or device connections.
"""

import asyncio
import json
from pathlib import Path
from statistics import median

from experiments.equipment_scheduler import ReleaseForecast
from orchestrator.workcell_scheduler import choose


def forecast(inputs, n, *, print_s, test_s, unavailable_s=0):
    """At UTM start, the cell has accepted n-1 specimens. No future samples."""
    history = [row["durations"] for row in inputs["rows"]]

    def estimate(key):
        return median(row[key] for row in history if key != "decision" or row["decision"] > 10)

    release_s = test_s + median(x["seconds"] for x in inputs["mtc"] if x["side"] == "Unload")
    release_s += sum(estimate(k) for k in ("readback", "clear", "analysis", "decision", "guardian"))
    design = estimate("design")
    bo = n + 2 > 4

    cost = ReleaseForecast(
        print_s, test_s, estimate("prepare"), design, estimate("decision"), release_s - test_s
    )

    return {
        "event": "test_started",
        "testing": n,
        "printer": "P1" if n % 2 else "P2",
        "next_specimen": n + 2,
        "phase": "BO" if bo else "LHS",
        "printer_unavailable_s": unavailable_s,
        "utm_busy_s": test_s,
        "choices": cost.choices(
            measured=n - 1, pending=2, adaptive=bo, unavailable_s=unavailable_s
        ),
    }


async def collect(inputs, path, *, print_s=7200, test_s=1800):
    from agents.harness import native_engine
    from app.bootstrap import load_runtime
    from app.chat_attachment_routes import chat_options
    from orchestrator.state import Mode

    controller = load_runtime()
    controller._bind_planning_session(None)
    info = chat_options(controller)
    if controller._state.mode != Mode.TEST or info["provider"] != "vllm":
        raise RuntimeError("Collect virtual decisions in test mode with the local model server.")
    print("Native ORC", info["model"], info["provider"], flush=True)
    trace = {"model": info["model"], "source": inputs["source"], "decisions": []}
    try:
        for n, blocked in [(k, 0) for k in range(1, 9)] + [(4, 2700)]:
            facts = forecast(inputs, n, print_s=print_s, test_s=test_s, unavailable_s=blocked)
            answer = await choose(controller, facts)
            print(
                n,
                blocked,
                answer["choice"],
                answer["inference_s"],
                answer["reason"][:135],
                flush=True,
            )
            trace["decisions"].append(answer)
            path.write_text(json.dumps(trace, indent=2))
    finally:
        await native_engine.shutdown()


if __name__ == "__main__":
    import sys

    root = Path(sys.argv[1])
    asyncio.run(collect(json.loads((root / "inputs.json").read_text()), root / "decisions.json"))
