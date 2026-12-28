"""Use the existing resource sampler. Never poll a device from the dispatch path."""

from time import monotonic

_snapshot = {}


def publish(payload):
    global _snapshot
    gpu = payload.get("gpu") or {}
    aggregate = {} if gpu.get("stale") else gpu.get("aggregate") or {}
    _snapshot = {
        "sampled_at": monotonic(),
        "ram_pct": payload["ram"].get("used_percent"),
        "gpu_pct": aggregate.get("utilization_percent"),
        "vram_pct": aggregate.get("memory_used_percent"),
    }


def capacity():
    from utils.compute_pool import compute_status

    pool = compute_status()
    metrics = _snapshot
    if monotonic() - metrics.get("sampled_at", -60) > 30:
        from app.routes.resources import _read_ram_snapshot

        metrics = {"ram_pct": _read_ram_snapshot().get("used_percent")}
    cpu_busy = pool.get("workers", 0) > 0 and pool.get("active", 0) >= pool["workers"]
    gpu_busy = (metrics.get("gpu_pct") or 0) >= 95 or (metrics.get("vram_pct") or 0) >= 94
    memory_busy = (metrics.get("ram_pct") or 0) >= 92
    return {
        "ram_pct": metrics.get("ram_pct"),
        "gpu_pct": metrics.get("gpu_pct"),
        "vram_pct": metrics.get("vram_pct"),
        "workers": pool["workers"],
        "active": pool.get("active", 0),
        "cpu_busy": cpu_busy,
        "gpu_busy": gpu_busy,
        "memory_busy": memory_busy,
        "conserve": cpu_busy or gpu_busy or memory_busy,
    }
