"""Ten bounded waves on the same owner coordinator and separate inference lease."""
import asyncio
from collections import Counter
import gc
import json
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

import pytest
from agents.harness.journal import load_task_snapshots
from agents.harness.owner_lifecycle import run_owner_invocation
from agents.harness.tasks import HarnessCoordinator
from backends.llm_lease import LLMLeaseCoordinator
from orchestrator.state import OrchestratorState


@pytest.mark.asyncio
async def test_two_slot_pressure_faults_and_recovery_drain(tmp_path):
    from tools.repository_layout.sandbox import require_boundary
    require_boundary()
    pool, lease = HarnessCoordinator(), LLMLeaseCoordinator()
    started, samples, baseline = monotonic(), [], asyncio.all_tasks()
    for wave, fault in enumerate(("warmup", "queued_cancel", "active_cancel", "timeout", "provider",
                                  "stale_config", "stale_setup", "observer", "recovery", "drain")):
        async with asyncio.timeout(8):
            queued = asyncio.Event()
            held = [asyncio.Event() for _ in range(3)]
            release = [asyncio.Event() for _ in range(3)]
            sends, commits, bindings = Counter(), [], [{"revision": 1} for _ in range(3)]
            states = [OrchestratorState(run_id=f"run-{n}", experiment_id=f"exp-{n}", loop_count=wave) for n in range(3)]

            async def run(n):
                state = states[n]
                ctx = SimpleNamespace(harness_coordinator=pool, artifact_run_root=tmp_path,
                                      owner_task_binding=lambda _: bindings[n])

                def event(record):
                    if record["type"] == "execution.task.queued" and n == 2:
                        queued.set()
                    if fault == "observer" and n == 0:
                        raise RuntimeError("fixture observer unavailable")

                async def infer(check):
                    async with lease.acquire(5, state.run_id):
                        sends[n] += 1
                        held[n].set()
                        await release[n].wait()
                        if n == 0 and fault == "timeout":
                            async with asyncio.timeout(0):
                                await asyncio.Event().wait()
                        if n == 0 and fault == "provider":
                            raise ConnectionError("fixture provider failure")
                        check()
                        commits.append(n)
                        return state.experiment_id

                return await run_owner_invocation(SimpleNamespace(module_id="design", revision="g1"), state, ctx,
                    infer, invocation={"run_id": state.run_id, "loop_index": wave, "invocation_id": f"w{wave}-{n}"},
                    emit=event)

            tasks = []
            try:
                for n in (0, 1):
                    tasks.append(asyncio.create_task(run(n)))
                    signal = asyncio.create_task(held[n].wait())
                    try:
                        done, _ = await asyncio.wait({tasks[-1], signal}, return_when=asyncio.FIRST_COMPLETED)
                        if tasks[-1] in done:
                            await tasks[-1]
                            pytest.fail("owner returned before the inference barrier")
                    finally:
                        signal.cancel()
                        await asyncio.gather(signal, return_exceptions=True)
                tasks.append(asyncio.create_task(run(2)))
                await queued.wait()
                assert pool.status() == {"active_count": 2, "max_tasks": 2, "queued_count": 1}
                assert lease.status()["active_count"] == 2 and sends == {0: 1, 1: 1}
                if fault == "recovery":
                    for state in states:
                        rows = load_task_snapshots(tmp_path / state.run_id / "harness", run_id=state.run_id)
                        assert rows[-1]["status"] == "interrupted"
                    assert commits == []
                if fault == "queued_cancel":
                    tasks[2].cancel()
                elif fault == "active_cancel":
                    tasks[0].cancel()
                    await held[2].wait()
                    assert not tasks[1].done()
                elif fault == "stale_config":
                    bindings[2]["revision"] += 1
                elif fault == "stale_setup":
                    states[2].current_experiment_spec = {"revision": 2}
                for gate in release:
                    gate.set()
                results = await asyncio.gather(*tasks, return_exceptions=True)
                failed = {"active_cancel": (0, asyncio.CancelledError), "queued_cancel": (2, asyncio.CancelledError),
                          "timeout": (0, TimeoutError), "provider": (0, ConnectionError),
                          "stale_config": (2, ValueError), "stale_setup": (2, ValueError)}.get(fault)
                for n, result in enumerate(results):
                    if failed and n == failed[0]:
                        assert isinstance(result, failed[1]) and n not in commits
                    else:
                        assert result == f"exp-{n}" and commits.count(n) == 1
                skipped = {2} if fault in {"queued_cancel", "stale_config", "stale_setup"} else set()
                assert sends == {n: 1 for n in range(3) if n not in skipped}
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        assert pool.status()["active_count"] == pool.status()["queued_count"] == 0
        assert not pool._journals and not lease.status()["active_requests"] and not lease.status()["waiting"]
        assert asyncio.all_tasks() == baseline
        gc.collect()
        fds = len(list(Path("/proc/self/fd").iterdir()))
        rss = int(next(l for l in Path("/proc/self/status").read_text().splitlines() if l.startswith("VmRSS:")).split()[1])
        samples.append((fds, rss))
    assert len({fds for fds, _ in samples}) == 1
    print("PRESSURE", json.dumps({"elapsed_s": round(monotonic() - started, 2), "fd_rss_kib": samples,
          "journal_bytes": sum(p.stat().st_size for p in tmp_path.rglob("*.jsonl"))}))
