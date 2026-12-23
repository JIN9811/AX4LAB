"""Select one eligible intake route across separately admitted supplied-specimen runs.

This is a proposal. The selected route still needs the normal run-scoped review,
printer reservation and Workcell tickets. Never reserve a speculative future lane.
"""

from collections import Counter
from copy import deepcopy
from math import isfinite

from experiments.device_assignment import resolve
from experiments.transfer_mass import WEIGH
from experiments.workcell import ROUTES


def result(status, **fields):
    return dict(status=status, non_actuating=True, dispatch_allowed=False, **fields)


def _available(candidate, route, revisions, held):
    task = route.get("task") or {}
    profile = candidate["profile_id"]
    station = candidate.get("station")
    camera = route.get("camera")
    return bool(
        station and route.get("station") == station
        and task.get("task_id") in WEIGH and ROUTES[task["task_id"]] == station
        and type(task.get("revision")) is int and task["revision"] > 0
        and task.get("target") == "physical" and task.get("mode") == "planning"
        and revisions.get(profile) and revisions[profile] == candidate.get("revision")
        and candidate.get("read_only") is False and candidate.get("claimed") is False
        and camera and candidate.get("camera_key") == camera
        and not held.intersection({station, "pickup:" + station, candidate.get("resource"),
                                   "camera:" + camera})
    )


def plan_next(*, policy, routes, candidates, occupied, size, limit, devices, completed):
    """Use the normal eligibility and priority rules within the fairest ready tier.

    completed is the ordered list of printer profile IDs from verified run receipts.
    A repeated profile is legal. A repeated run is rejected by the receipt reader.
    """
    if (type(limit) is not int or not 1 <= limit <= 100 or len(completed) > limit
            or len(size) != 3 or any(type(v) not in (int, float) or not isfinite(v) or v <= 0 for v in size)
            or any(not isinstance(v, str) or not v for v in completed)):
        raise ValueError("Invalid supplied specimen series")
    progress = dict(completed=len(completed), limit=limit)
    if len(completed) == limit:
        return result("complete", **progress)
    if not all(devices.get(role) for role in ("robot", "utm", "scale")):
        return result("waiting", **progress, reason="DEVICE_NOT_ASSIGNED")
    held = set(occupied)
    shared = {"utm_platen", "disposal", *(role + ":" + devices[role] for role in ("robot", "utm", "scale"))}
    if shared & held:
        return result("waiting", **progress, reason="WORKCELL_OCCUPIED", occupied=sorted(shared & held))

    by_printer = {route["printer"]: route for route in routes}
    if len(by_printer) != len(routes) or len({row["profile_id"] for row in candidates}) != len(candidates):
        raise ValueError("Ambiguous printer routes or candidates")
    usage = Counter(completed)
    recent = {p: i for i, p in enumerate(completed)}
    tiers = {}
    for candidate in candidates:
        key = candidate["profile_id"]
        route = by_printer.get(key)
        if route and _available(candidate, route, policy["revisions"], held):
            rank = usage[key], recent.get(key, -1)
            tiers.setdefault(rank, []).append(candidate)
    for rank in sorted(tiers):
        binding = resolve(policy, tiers[rank], {"size": size})
        if key := binding.get("printer_profile_id"):
            route = by_printer[key]
            resources = shared | {binding["resource"], "pickup:" + route["station"], "camera:" + route["camera"]}
            return result("proposed", **progress, ordinal=len(completed) + 1, route=deepcopy(route),
                          resources=sorted(resources), printer_revision=binding["revision"])
    return result("waiting", **progress, reason="NO_AVAILABLE_REVIEWED_ROUTE")
