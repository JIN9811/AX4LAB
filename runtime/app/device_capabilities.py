"""Read-only handling evidence. Nothing here can bind, approve or run a task."""
import asyncio
import json
import re

from fastapi import HTTPException

from experiments.device_selection import RS, role_error, selection


from experiments.workcell import ROUTES, route
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def _index(rows):
    if not isinstance(rows, list) or len(rows) > 256:
        raise ValueError("Invalid task index")
    tasks = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid task")
        if row.get("archived_at") or row.get("archived"):
            continue
        key, revision = row.get("id"), row.get("revision")
        if (not isinstance(key, str) or not ID.fullmatch(key) or key in tasks
                or type(revision) is not int or revision < 1):
            raise ValueError("Invalid task identity")
        tasks[key] = {"id": key, "revision": revision}
    return [tasks[k] for k in sorted(tasks)]


def _saved():
    """Same offline directory as the registered Rebot provider; no network or ROS."""
    try:
        from device_bridges.lerobot.providers.rebot.provider import RebotProvider
        folder = RebotProvider().paths.runtime_root / ".runtime/task-console/tasks"
        if not folder.is_dir():
            return None
        rows = []
        for path in folder.glob("*.json"):
            if path.is_symlink() or path.stat().st_size > 2_000_000 or len(rows) >= 256:
                return None
            item = json.loads(path.read_bytes())
            if item.get("archived_at"):
                continue
            rows.append({"id": item["task"]["id"], "revision": item["revision"]})
        return _index(rows)
    except (ImportError, OSError, KeyError, TypeError, AttributeError, ValueError):
        return None


async def _inventory():
    from device_bridges.lerobot import task_console
    from device_bridges.lerobot.console_transport import ConsoleTransport
    try:
        result = await ConsoleTransport(task_console._client).request(
            "GET", "/tasks", target="physical", timeout_s=1.5)
        page = task_console._response(result.as_httpx())
        return "live_index", _index(page["tasks"])
    except (HTTPException, ValueError, KeyError, TypeError):
        saved = await asyncio.to_thread(_saved)
        return ("offline_index", saved) if saved is not None else ("unknown", [])


def _project(robot, spec, source, tasks, station=None, *, root=None):
    view = {"non_actuating": True, "authority": "review_only", "inventory": source,
            "tasks": tasks, "robot": robot}
    if robot != RS:
        return {**view, "executor": "lerobot" if robot else None,
                "clearance": {"status": "replay_unverified" if robot else "no_robot"}}
    candidates = [dict(row, pickup=ROUTES[row["id"]]) for row in tasks if row["id"] in ROUTES]
    match = next((row for row in tasks if station and ROUTES.get(row["id"]) == station), None)
    pin = spec.get("mtc_task")
    binding = "missing"
    if pin is not None:
        binding = "unverified"
        if isinstance(pin, dict) and match and source == "live_index":
            valid = (pin.get("task_id") == match["id"] and type(pin.get("revision")) is int
                     and pin["revision"] == match["revision"] and pin.get("target") == "physical"
                     and pin.get("mode") == "planning" and spec.get("lerobot_profile_id") == RS)
            binding = "revision_matched" if valid else "mismatch"
    blocker = (role_error({}, root, "robot", clearance=True, executor=robot)
               if root is not None else "RS_CLEARANCE_TASK_REQUIRED")
    removal_unavailable = blocker == "RS_CLEARANCE_TASK_REQUIRED"
    view.update(executor="saved_mtc",
                transfer={"operation": "transfer_to_utm", "candidates": candidates,
                          "station": station, "match": match,
                          "requires": ["verified_printer_station", "pinned_task_revision", "specimen_fit",
                                       "specimen_on_utm_platen_verification"],
                          "binding": binding, "size_compatibility": "unverified"},
                clearance={"status": "unsupported" if removal_unavailable else "unverified",
                           "blocker": blocker, "required_operation": "clear_utm_to_disposal",
                           "automatic_removal_available": False if removal_unavailable else None,
                           "required_for_unattended_cycles": True,
                           "after_removal": {"signal": "utm_fixture_clear_verified", "fresh": "required",
                                             "performs_removal": False}})
    return view


def reviewed_routes(group, tasks):
    """Match each *writable* pickup independently of the editor's active bed."""
    from experiments.transfer_mass import WEIGH
    pins = {ROUTES[t["id"]]: dict(task_id=t["id"], revision=t["revision"], mode="planning", target="physical")
            for t in _index(tasks) if t["id"] in WEIGH}
    mode = group.get("policy")
    return [dict(printer=p["profile_id"], station=p["station"], camera=p["camera_key"], task=pins[p["station"]])
            for p in group["options"] if p.get("verified") and p.get("enabled") and not p.get("read_only")
            and p.get("camera_key") and p.get("station") in pins and p["profile_id"] in group["allowed"]
            and (mode == "auto" or mode == "fixed" and p["profile_id"] == group["selected"])]


def _station(group):
    row = next((p for p in group["options"] if p["profile_id"] == group["selected"]), {})
    if (group.get("policy") == "fixed" and row.get("enabled") and row.get("verified")
            and not row.get("read_only") and group["selected"] in group["allowed"]
            and row.get("station") in ("printer_left", "printer_right")):
        return row["station"]
    return None


async def review(service, snapshot):
    roles = snapshot["roles"]
    robot = roles["robot"]["selected"]
    source, tasks = await _inventory() if robot == RS else ("not_applicable", [])
    if snapshot["revision"] != service.snapshot()["revision"]:
        raise HTTPException(409, "Device selection changed. Ask again.")
    spec = getattr(service.current()._state, "current_experiment_spec", None) or {}
    view = _project(robot, spec, source, tasks, _station(roles["printer"]),
                    root=service.current()._paths.memory_root)
    if robot == RS and source == "live_index":
        view["transfer"]["routes"] = reviewed_routes(roles["printer"], tasks)
    return {**view, "roles": roles, "revision": snapshot["revision"],
            "workcell": route(snapshot, service.current()._paths.memory_root)}


def planning_review(controller, choices=None):
    """ORC may route externally. Only describe the installed contract, never a private task index."""
    from app.device_selection import saved_robot
    paths = getattr(controller, "_paths", None)
    root = getattr(paths, "memory_root", None)
    if choices is None:
        choices = selection(root) if root is not None else {}
    robot = choices.get("robot")
    if "robot" not in choices and root is not None:
        robot = saved_robot(paths)
    if robot != RS:
        return {}
    view = _project(RS, {}, "not_queried", [])
    view.pop("tasks")
    view["transfer"] = {k: view["transfer"][k] for k in ("operation", "requires")}
    return {"handling": view}
