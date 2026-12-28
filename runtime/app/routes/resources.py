"""Resources: AX4LAB web interface."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path


def _bytes_to_gb(value: int | float | None) -> float | None:
    """Convert bytes to GiB with stable rounding for UI display."""
    if value is None:
        return None
    return round(float(value) / (1024 ** 3), 2)


def _read_windows_ram_snapshot() -> dict[str, object]:
    """Read host RAM through the Windows API when /proc is unavailable."""
    if os.name != "nt":
        return {"status": "unknown", "message": "Windows RAM metrics unavailable on this OS"}

    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatusEx()
    status.dwLength = ctypes.sizeof(MemoryStatusEx)
    try:
        ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    except (AttributeError, OSError, ValueError):
        return {"status": "unknown", "message": "Windows RAM metrics unavailable"}
    if not ok:
        return {"status": "unknown", "message": "Windows RAM metrics unavailable"}

    total = int(status.ullTotalPhys)
    available = int(status.ullAvailPhys)
    if not total:
        return {"status": "unknown", "message": "RAM total unavailable"}
    used = max(total - available, 0)
    used_percent = round((used / total) * 100, 1)
    health = "error" if used_percent >= 92 else "warn" if used_percent >= 82 else "ready"
    return {
        "status": health,
        "total_bytes": total,
        "available_bytes": available,
        "used_bytes": used,
        "total_gb": _bytes_to_gb(total),
        "available_gb": _bytes_to_gb(available),
        "used_gb": _bytes_to_gb(used),
        "used_percent": used_percent,
        "source": "windows_api",
    }


def _read_ram_snapshot() -> dict[str, object]:
    """Read host RAM from /proc/meminfo without adding a psutil dependency."""
    if os.name == "nt":
        return _read_windows_ram_snapshot()

    values: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            if key in {"MemTotal", "MemAvailable", "MemFree"}:
                values[key] = int(rest.strip().split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        return {"status": "unknown", "message": "RAM metrics unavailable"}
    total = values.get("MemTotal")
    available = values.get("MemAvailable", values.get("MemFree", 0))
    if not total:
        return {"status": "unknown", "message": "RAM total unavailable"}
    used = max(total - available, 0)
    used_percent = round((used / total) * 100, 1)
    status = "error" if used_percent >= 92 else "warn" if used_percent >= 82 else "ready"
    return {
        "status": status,
        "total_bytes": total,
        "available_bytes": available,
        "used_bytes": used,
        "total_gb": _bytes_to_gb(total),
        "available_gb": _bytes_to_gb(available),
        "used_gb": _bytes_to_gb(used),
        "used_percent": used_percent,
    }


def _float_or_none(value: str) -> float | None:
    """Parse nvidia-smi numeric fields while tolerating N/A tokens."""
    clean = str(value or "").strip().replace("[", "").replace("]", "")
    if not clean or clean.upper() == "N/A":
        return None
    try:
        return float(clean)
    except ValueError:
        return None


def _resolve_nvidia_smi() -> str:
    """Resolve nvidia-smi with Windows-specific executable fallbacks."""
    candidates: list[Path] = []
    for executable in ("nvidia-smi", "nvidia-smi.exe"):
        found = shutil.which(executable)
        if found:
            candidates.append(Path(found))

    if os.name == "nt":
        system_root = os.getenv("SystemRoot") or os.getenv("windir") or "C:\\Windows"
        program_files = [os.getenv("ProgramFiles"), os.getenv("ProgramW6432"), os.getenv("ProgramFiles(x86)")]
        candidates.extend(
            [
                Path(system_root) / "System32" / "nvidia-smi.exe",
                Path(system_root) / "Sysnative" / "nvidia-smi.exe",
            ]
        )
        for root in program_files:
            if root:
                candidates.append(Path(root) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe")

    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
        except OSError:
            resolved = candidate
        key = str(resolved).casefold() if os.name == "nt" else str(resolved)
        if key in seen:
            continue
        seen.add(key)
        if resolved.is_file():
            return str(resolved)
    return ""


def bind_resources(services):
    def _read_nvidia_process_memory_mb(nvidia_smi: str) -> dict[str, float]:
        """Fallback GPU memory view for devices whose aggregate memory is reported as N/A."""
        try:
            result = subprocess.run([nvidia_smi], check=False, capture_output=True, text=True, timeout=services._NVIDIA_SMI_TIMEOUT_SEC)
        except (OSError, subprocess.TimeoutExpired):
            return {}
        memory_by_gpu: dict[str, float] = {}
        for line in result.stdout.splitlines():
            match = re.search(r"^\|\s*(\d+)\s+.*?\s+(\d+)MiB\s*\|$", line)
            if not match:
                continue
            gpu_index, memory_mib = match.groups()
            memory_by_gpu[gpu_index] = memory_by_gpu.get(gpu_index, 0.0) + float(memory_mib)
        return memory_by_gpu

    def _read_gpu_snapshot() -> dict[str, object]:
        """Read GPU/VRAM through nvidia-smi when present; degrade safely otherwise."""
        nvidia_smi = _resolve_nvidia_smi()
        if not nvidia_smi:
            return {"status": "unavailable", "message": "nvidia-smi not found", "gpus": []}
        query = "index,name,memory.total,memory.used,utilization.gpu,temperature.gpu"
        try:
            result = subprocess.run(
                [nvidia_smi, f"--query-gpu={query}", "--format=csv,noheader,nounits"],
                check=False,
                capture_output=True,
                text=True,
                timeout=services._NVIDIA_SMI_TIMEOUT_SEC,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            fallback = _last_good_gpu_snapshot(f"nvidia-smi telemetry delayed: {exc}")
            if fallback:
                return fallback
            return {"status": "unknown", "message": f"nvidia-smi failed: {exc}", "gpus": []}
        if result.returncode != 0:
            message = (result.stderr or result.stdout or "nvidia-smi returned non-zero").strip().splitlines()[0]
            fallback = _last_good_gpu_snapshot(f"nvidia-smi telemetry unavailable: {message}")
            if fallback:
                return fallback
            return {"status": "unknown", "message": message, "gpus": []}
        raw_rows = []
        needs_process_memory = False
        for line in result.stdout.splitlines():
            parts = [part.strip() for part in line.split(",")]
            if len(parts) < 6:
                continue
            if _float_or_none(parts[3]) is None:
                needs_process_memory = True
            raw_rows.append(parts[:6])

        process_memory = _read_nvidia_process_memory_mb(nvidia_smi) if needs_process_memory else {}
        gpus: list[dict[str, object]] = []
        for index, name, mem_total, mem_used, util, temp in raw_rows:
            total_mb = _float_or_none(mem_total)
            used_mb = _float_or_none(mem_used)
            if used_mb is None:
                used_mb = process_memory.get(index)
            util_percent = _float_or_none(util)
            temp_c = _float_or_none(temp)
            used_percent = round((used_mb / total_mb) * 100, 1) if total_mb and used_mb is not None else None
            status = "error" if used_percent is not None and used_percent >= 94 else "warn" if used_percent is not None and used_percent >= 86 else "ready"
            item: dict[str, object] = {
                "index": index,
                "name": name,
                "status": status,
                "memory_total_mb": round(total_mb, 1) if total_mb is not None else None,
                "memory_used_mb": round(used_mb, 1) if used_mb is not None else None,
                "memory_total_gb": round(total_mb / 1024, 2) if total_mb is not None else None,
                "memory_used_gb": round(used_mb / 1024, 2) if used_mb is not None else None,
                "memory_used_percent": used_percent,
                "utilization_percent": util_percent,
                "temperature_c": temp_c,
                "memory_source": "query" if _float_or_none(mem_used) is not None else "process_table" if used_mb is not None else "unavailable",
            }
            gpus.append(item)
        if not gpus:
            fallback = _last_good_gpu_snapshot("nvidia-smi telemetry parse returned no rows")
            if fallback:
                return fallback
            return {"status": "unknown", "message": "No GPU rows parsed from nvidia-smi", "gpus": []}
        worst = "error" if any(gpu["status"] == "error" for gpu in gpus) else "warn" if any(gpu["status"] == "warn" for gpu in gpus) else "ready"
        total_values = [float(gpu["memory_total_mb"]) for gpu in gpus if gpu.get("memory_total_mb") is not None]
        used_values = [float(gpu["memory_used_mb"]) for gpu in gpus if gpu.get("memory_used_mb") is not None]
        total_mb = sum(total_values) if total_values else None
        used_mb = sum(used_values) if used_values else None
        util_values = [float(gpu["utilization_percent"]) for gpu in gpus if gpu.get("utilization_percent") is not None]
        aggregate: dict[str, object] = {
            "memory_total_gb": round(total_mb / 1024, 2) if total_mb is not None else None,
            "memory_used_gb": round(used_mb / 1024, 2) if used_mb is not None else None,
            "memory_used_percent": round((used_mb / total_mb) * 100, 1) if total_mb and used_mb is not None else None,
            "utilization_percent": round(sum(util_values) / len(util_values), 1) if util_values else None,
        }
        snapshot = {
            "status": worst,
            "message": f"{len(gpus)} NVIDIA GPU(s)",
            "gpus": gpus,
            "aggregate": aggregate,
        }
        services._SYSTEM_RESOURCE_CACHE["last_good_gpu"] = snapshot
        return snapshot

    def _last_good_gpu_snapshot(message: str) -> dict[str, object]:
        """Return the previous successful GPU telemetry snapshot with a stale marker."""
        previous = services._SYSTEM_RESOURCE_CACHE.get("last_good_gpu")
        if not isinstance(previous, dict) or not previous.get("gpus"):
            return {}
        snapshot = dict(previous)
        snapshot["stale"] = True
        snapshot["message"] = f"{previous.get('message', 'GPU telemetry cached')} (cached; {message})"
        return snapshot

    def _system_resource_snapshot() -> dict[str, object]:
        """Return a short-lived cached host/GPU resource snapshot for Runtime IDE panels."""
        now = time.monotonic()
        cached_at = float(services._SYSTEM_RESOURCE_CACHE.get("updated_at_monotonic") or 0.0)
        if now - cached_at < 2.0 and isinstance(services._SYSTEM_RESOURCE_CACHE.get("payload"), dict):
            return dict(services._SYSTEM_RESOURCE_CACHE["payload"])
        payload = {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "ram": _read_ram_snapshot(),
            "gpu": _read_gpu_snapshot(),
        }
        from utils.workcell_capacity import publish
        publish(payload)
        services._SYSTEM_RESOURCE_CACHE["updated_at_monotonic"] = now
        services._SYSTEM_RESOURCE_CACHE["payload"] = payload
        return payload

    return _system_resource_snapshot
