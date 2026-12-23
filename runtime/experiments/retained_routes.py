"""Validate a pair of workcell routes without changing the saved fleet policy."""

from experiments.workcell import ROUTES

PAIR = "paired_selection"


def compatible(manager, routes, target):
    """Read local profiles only. A single reviewed printer remains the fallback."""
    from device_bridges.printer_fleet import dispatch
    from utils.printer_profile import adapt_print_profile_for_provider, load_print_profile

    if manager is None or len(routes) != 2:
        return None
    try:
        policy = dispatch.snapshot(manager)
        keys = policy["allowed_profile_ids"]
        if not (
            policy["policy"] == "auto"
            and len(keys) == 2
            and target in keys
            and set(keys) == {r["printer"] for r in routes}
            and dispatch.requires_pickup_route(manager, policy["active_profile_id"], keys)
        ):
            return None
        materials = []
        resources = set()
        for route in routes:
            profile = manager.config.profile(route["printer"])
            if profile.station != route["station"] or profile.camera_key != route["camera"]:
                return None
            resources.add(dispatch.resource(profile))
            values = adapt_print_profile_for_provider(
                load_print_profile(manager.profile_root(profile) / "printer_profile.json"),
                profile.provider,
            )
            # The experiment uses one reviewed profile. Other job-local settings,
            # such as the LAN connection and finish, stay with their printer.
            materials.append(
                (
                    profile.provider,
                    profile.capabilities.get("model_family"),
                    profile.capabilities.get("build_volume_main_mm"),
                    {k: v for k, v in values.items() if k not in {"notes", "allow_ejection"}},
                )
            )
        if len(resources) == 2 and materials[0] == materials[1]:
            return policy
    except (ValueError, AttributeError, TypeError, KeyError, OSError):
        return None
    return None


def valid_pair(policy, routes):
    if not isinstance(policy, dict) or policy.get("policy") != "auto" or len(routes) != 2:
        return False
    ids = policy.get("allowed_profile_ids") or []
    revisions = policy.get("revisions") or {}
    if (
        len(ids) != 2
        or not all(isinstance(k, str) and k for k in ids)
        or set(ids) != set(revisions)
        or not all(revisions.values())
        or policy.get("active_profile_id") not in ids
        or set(ids) != {r.get("printer") for r in routes}
        or {r.get("station") for r in routes} != {"printer_left", "printer_right"}
    ):
        return False
    for r in routes:
        task = r.get("task") or {}
        if (
            not r.get("camera")
            or ROUTES.get(task.get("task_id")) != r["station"]
            or type(task.get("revision")) is not int
            or task["revision"] < 1
            or task.get("mode") != "planning"
            or task.get("target") != "physical"
        ):
            return False
    return True


def selected(routes, printer):
    matched = [r for r in routes if r.get("printer") == printer]
    if len(matched) != 1:
        raise ValueError("Select one of the reviewed printer routes")
    return matched[0]
