"""Recognize the RS dual-arm pickup and disposal task without modifying it."""
from experiments.removal import AUTO_TASK, DISPOSAL_POSES


def task_model():
    """Load the configured task validator only for a concrete Rebot task."""
    from importlib import import_module

    try:
        return import_module(".providers.rebot.runtime.console.rebot_tasks.model", package=__package__)
    except ImportError as exc:
        raise ValueError("Rebot task validator is unavailable. Check the installed provider.") from exc


def _path(node, arm, kinds):
    if node["type"] != "MtcTask" or node["params"].get("operation") != "run":
        raise ValueError("Expected an executable MTC task")
    graph = node["params"]["mtc_task"]
    nodes = graph["nodes"]
    if (graph["group"] != arm + "_arm" or [n["type"] for n in nodes] != kinds
            or {(e["from"], e["to"]) for e in graph["edges"]} !=
               {(a["id"], b["id"]) for a, b in zip(nodes, nodes[1:])}):
        raise ValueError("Unexpected MTC arm or stage path")
    return nodes


def removal_paths(task):
    """Check BOTH alternatives, including graph edges, before starting either one."""
    if task["id"] != AUTO_TASK:
        raise ValueError("Unexpected removal task")
    root = task["root"]
    select, release = root["children"]
    if (root["type"] != "Sequence" or any(n["type"] != "Fallback" or len(n["children"]) != 2
                                         for n in (select, release))):
        raise ValueError("Expected pickup and release fallbacks")
    paths = {}
    for i, (arm, pose) in enumerate(DISPOSAL_POSES):
        branch = select["children"][i]
        view, pick = branch["children"]
        drop = release["children"][i]
        p = pick["params"]
        if (branch["type"] != "Sequence" or pick["type"] != "MtcTransfer"
                or p.get("operation") != "run" or p.get("arm") != arm
                or p.get("source") != "utm_platen" or p.get("destination") != "held_home"
                or p.get("through_home_to") != pose):
            raise ValueError("Unexpected platen pickup")
        _, _, ik = _path(view, arm, ["CurrentState", "Connect", "ComputeIK"])
        if (ik["params"]["group"] != arm + "_arm" or ik["params"]["eef"] != arm + "_gripper"
                or ik["params"]["ik_frame"] != arm + "_camera_color_optical_frame"
                or [n["type"] for n in ik["children"]["nodes"]] != ["GeneratePose"]):
            raise ValueError("Unexpected pickup observation")
        start, opening, detach, home = _path(drop, arm, ["FixedState", "MoveTo", "ModifyPlanningScene", "MoveTo"])
        if (start["params"]["state"] != "current"
                or opening["params"]["group"] != arm + "_gripper" or opening["params"]["pose"] != "open"
                or detach["params"]["operation"] != "detach" or detach["params"]["link"] != arm + "_tcp"
                or detach["params"]["object"] != "grasp_search_specimen"
                or home["params"]["group"] != arm + "_arm" or home["params"]["pose"] != "home"):
            raise ValueError("Expected release, detach and HOME on the pickup arm")
        paths[arm] = (pose, branch["id"], view["id"], pick["id"], drop["id"])
    return paths


def motion_evidence(run):
    """A finished motion is not proof of an empty platen; VIS supplies that separately."""
    task, states = run["snapshot"], run["node_states"]
    if (run.get("execution_target", "physical") != "physical" or run.get("mode") != "planning"
            or type(run.get("revision")) is not int or run["revision"] < 1):
        return None
    try:
        task_model().to_xml(task, execution_revision=run["revision"], require_mtc_path=True)
        paths = removal_paths(task)
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    root = task["root"]
    if not all(states.get(n["id"]) == "SUCCESS" for n in (root, *root["children"])):
        return None
    for arm, (pose, branch, view, pick, drop) in paths.items():
        if all(states.get(k) == "SUCCESS" for k in (branch, view, pick, drop)):
            if any(states.get(k) == "SUCCESS" for other, (_, b, _, p, d) in paths.items()
                   if other != arm for k in (b, p, d)):
                return None
            return dict(arm=arm, destination=pose, node_id=drop, pickup_node_id=pick,
                        source="mtc_terminal_disposal", robot_run_id=run["id"])
    return None
