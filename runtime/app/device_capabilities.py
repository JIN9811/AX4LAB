"""Read-only handling evidence. Nothing here can bind, approve or run a task."""
import asyncio
import json
import re

from fastapi import HTTPException

from experiments.device_selection import RS, role_error, selection


from experiments.workcell import ROUTES, route
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def _index(rows):
    if not isinstance(rows, list):
        raise ValueError("Invalid task index")
    tasks, ambiguous = {}, set()
    for row in rows:
        if not isinstance(row, dict) or row.get("archived_at") or row.get("archived"):
            continue
        key, revision = row.get("id"), row.get("revision")
        if not isinstance(key, str) or not ID.fullmatch(key):
            continue
        if type(revision) is not int or revision < 1 or key in tasks:
            # Never guess which revision to dispatch. Unrelated routes stay usable.
            ambiguous.add(key)
            continue
        tasks[key] = {"id": key, "revision": revision}
    return [tasks[k] for k in sorted(tasks.keys() - ambiguous)]


def _saved_rows(folder):
    for path in folder.glob("*.json"):
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
                continue
            item = json.loads(path.read_bytes())
            if not item.get("archived_at") and not item.get("archived"):
                yield {"id": item["task"]["id"], "revision": item.get("revision")}
        except (OSError, KeyError, TypeError, AttributeError, ValueError, RecursionError):
            continue


def _saved():
    """Same offline directory as the registered Rebot provider; no network or ROS."""
    try:
        from device_bridges.lerobot.providers.rebot.provider import RebotProvider
        folder = RebotProvider().paths.runtime_root / ".runtime/task-console/tasks"
        if not folder.is_dir():
            return None
        return _index(list(_saved_rows(folder)))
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


async def _removal_candidate(source, tasks):
    """Prefer the dual-arm route. Never silently switch tasks after a failed review."""
    from experiments.removal import REMOVAL_TASKS
    from device_bridges.lerobot.saved_runs import removal_identity
    index = {t["id"]: t["revision"] for t in tasks}
    task_id = next((key for key in REMOVAL_TASKS if key in index), None)
    if not task_id or source not in ("live_index", "offline_index"):
        return None, None
    revision = index[task_id]
    identity = None
    if source == "live_index":
        identity = await removal_identity(revision, task_id)
        if not identity:
            return None, None
    return dict(task_id=task_id, revision=revision, target="physical", mode="planning"), identity


async def review(service, snapshot):
    roles = snapshot["roles"]
    robot = roles["robot"]["selected"]
    source, tasks = await _inventory() if robot == RS else ("not_applicable", [])
    removal, identity = await _removal_candidate(source, tasks) if robot == RS else (None, None)
    if snapshot["revision"] != service.snapshot()["revision"]:
        raise HTTPException(409, "Device selection changed. Ask again.")
    spec = getattr(service.current()._state, "current_experiment_spec", None) or {}
    view = _project(robot, spec, source, tasks, _station(roles["printer"]),
                    root=service.current()._paths.memory_root)
    if robot == RS and source == "live_index":
        view["transfer"]["routes"] = reviewed_routes(roles["printer"], tasks)
    cell = route(snapshot, service.current()._paths.memory_root)
    if removal and view["clearance"]["blocker"] == "RS_CLEARANCE_TASK_REQUIRED":
        if source == "live_index":
            view["clearance"].update(task=removal, identity=identity, status="review_required", blocker=None,
                                     automatic_removal_available=True)
            cell["reasons"].remove("RS_CLEARANCE_TASK_REQUIRED")
            cell["clearance"].update(status="review_required")
        else:
            view["clearance"].update(candidate=removal, status="offline_unverified")
    return {**view, "roles": roles, "revision": snapshot["revision"], "workcell": cell}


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
    view["clearance"].update(status="requires_live_review", automatic_removal_available=None)
    view.pop("tasks")
    view["transfer"] = {k: view["transfer"][k] for k in ("operation", "requires")}
    return {"handling": view}
