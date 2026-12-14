"""Pure admission policy. The caller supplies freshly observed, local instances."""
from __future__ import annotations

from device_bridges.printer_fleet.instances import LAN
from device_bridges.printer_fleet.monitoring import MqttMonitor


def eligible(candidate: dict, needs: dict) -> bool:
    if candidate.get("protocol") != LAN or not candidate.get("resource"):
        return False
    if candidate.get("claimed") or not all(candidate.get(k) is True for k in ("enabled", "verified", "ready")):
        return False
    for key in ("station", "material", "nozzle_diameter_mm", "preset"):
        if needs.get(key) not in (None, "") and candidate.get(key) != needs[key]:
            return False
    if needs.get("requires_support") and not candidate.get("supports"):
        return False
    try:
        if not 0 <= float(candidate["age_sec"]) <= MqttMonitor.MAX_AGE:
            return False
        if needs.get("size"):
            size, volume = needs["size"], candidate["volume"]
            if len(size) != 3 or len(volume) != 3 or not all(0 < float(x) <= float(y) for x, y in zip(size, volume)):
                return False
    except (KeyError, TypeError, ValueError):
        return False
    return True


def resolve(policy: dict, candidates: list[dict], needs: dict) -> dict:
    mode = policy.get("policy", "fixed")
    allowed = policy.get("allowed_profile_ids", []) if mode == "auto" else [policy.get("active_profile_id")]
    if mode not in {"fixed", "auto"} or not isinstance(allowed, list):
        raise ValueError("Invalid selection policy")
    for row in sorted(candidates, key=lambda x: (x.get("priority", 10), x["profile_id"])):
        if row["profile_id"] in allowed and eligible(row, needs):
            return {"printer_profile_id": row["profile_id"], "policy": mode,
                    **{k: row.get(k) for k in ("protocol", "station", "resource", "revision")}}
    return {"status": "waiting", "reason": "No approved printer is ready for this specimen and station"}
