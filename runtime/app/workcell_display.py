"""Read-only, bounded projection; never poll a device or reuse another specimen's proof."""
from experiments import transfer_mass


def project(state):
    spec, meta = state.current_experiment_spec or {}, state.run_metadata
    prep = meta.get("rs_preparation") or {}
    if prep.get("run_id") != state.run_id:
        prep = {}
    # Before a specimen exists the admitted lane describes the inventory
    # check only, and must never be displayed as pickup evidence.
    stage = getattr(state, "stage", None)
    if (not spec.get("mtc_task") and prep.get("phase") == "checking" and prep.get("route")
            and getattr(stage, "value", stage) == "design"):
        spec = dict(mtc_task=prep.get("task"), fabrication_route=prep["route"])
    task = spec.get("mtc_task") or {}
    if not isinstance(task, dict) or task.get("task_id") not in transfer_mass.WEIGH:
        return None
    route = spec.get("fabrication_route") or {}
    if not isinstance(route, dict):
        return None
    specimen = spec.get("specimen_id")
    view = dict(phase=prep.get("phase"), connected=prep.get("connected", {}),
                specimen=specimen, task_id=task["task_id"], revision=task.get("revision"),
                station=route.get("station"), camera=route.get("camera"), printer=route.get("printer"))
    try:
        view["mass_g"] = transfer_mass.require(state)["mass_g"]
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    job = transfer_mass.job_id(meta.get("specimen_result") or {})
    if not specimen or not job or (meta.get("specimen_result") or {}).get("specimen_id") != specimen:
        return view
    scope = dict(run_id=state.run_id, experiment_id=state.experiment_id, specimen_id=specimen, print_job_id=job)
    from utils.utm_clear_cycle import current_clear, matches
    checks = meta.get("utm_verifications") or {}
    if matches(state, checks):
        view["verified"] = (checks.get("verification_1") or {}).get("confirmed") is True
        clearing = current_clear(state)
        if clearing:
            cleared = clearing.get("success") is True and (checks.get("verification_2") or {}).get("confirmed") is True
            view["removal"] = "Clear verified" if cleared else (
                "Unconfirmed" if clearing.get("success") is False else "Pending verification")
    signal = meta.get("vision_signal") or (state.latest_observations or {}).get("vision_signal") or {}
    requested = dict(scope, loop_id=state.loop_count, station=view["station"], camera_key=view["camera"],
                     task_id=view["task_id"], revision=view["revision"], evidence_kind="acquisition_request")
    if isinstance(signal, dict) and all(signal.get(k) == v for k,v in requested.items()):
        view["observation"] = "requested"
    record = meta.get("mtc_execution") or {}
    receipt = record.get("receipt") or {}
    run = record.get("robot_run_id")
    research = receipt.get("research") or {}
    scope.update(loop_id=f"loop-{state.loop_count}", target="physical")
    if (run and receipt.get("robot_run_id") == run and receipt.get("task_id") == view["task_id"]
            and receipt.get("revision") == view["revision"] and receipt.get("plan_only") is False
            and receipt.get("mode") == "planning" and all(research.get(k) == v for k,v in scope.items())):
        view["execution"] = receipt.get("status")
        nodes = receipt.get("node_states") or {}
        view["nodes"] = list(nodes.items())[:32]
        pickup = receipt.get("pickup_execution") or {}
        if pickup.get("robot_run_id") == run and nodes.get(pickup.get("observation_node_id")) == "SUCCESS":
            view["observation"] = "executed"
        view["placed"] = (receipt.get("utm_placement") or {}).get("robot_run_id") == run
    return view
