"""Recover the BO owner's run-scoped domain from its confirmed Setup and readback."""
from agents.bo.agent import BOAgent
from orchestrator.approval_binding import fingerprint
from utils.gyroid_contract import BOUNDS, validate_candidate


def checked_bo_domain(snapshot, proposal, run_id, memory_root, *, state=None):
    from workspaces.design.setup_domain import is_catalog_domain, reviewed_domain
    proposal_id = proposal["proposal_id"]
    if proposal.get("status") != "confirmed" or proposal.get("target") != "next_run":
        raise ValueError("Setup proposal is no longer confirmed for the next run")
    matching = [block for block in snapshot["blocks"] if block["block_id"] == proposal["block_id"]]
    if len(matching) != 1:
        raise ValueError("Missing or ambiguous BO Setup block")
    block = matching[0]
    validation = proposal["validation"]
    receipt = block["receipts"].get("bo_agent", {})
    domain = proposal["values"]["bo.parameter_space"]
    expected = validation["changes"]["bo_agent"]["parameter_space"]
    recorded = next((event["receipt"] for event in reversed(proposal["history"])
                     if event.get("event") == "application_recorded" and event.get("owner") == "bo_agent"
                     and event["receipt"].get("run_id") == run_id), None)
    if (recorded != receipt or block["confirmed_proposal_id"] != proposal_id or block["agreement_status"] != "confirmed"
            or block["application_status"] != "applied" or validation["status"] != "valid"
            or receipt.get("run_id") != run_id or receipt.get("status") != "applied"
            or receipt.get("request_id") != f"{proposal_id}:bo_agent:{run_id}"
            or receipt.get("owner") != "bo_agent" or domain != expected):
        raise ValueError("BO Setup approval or application receipt changed")
    request_digest = fingerprint(domain)
    if (fingerprint(block["confirmed_values"].get("bo.parameter_space")) != request_digest
            or fingerprint((receipt.get("expected") or {}).get("parameter_space")) != request_digest):
        raise ValueError("BO Setup domain does not match its confirmed request")
    if is_catalog_domain(domain):
        applied = reviewed_domain(domain, memory_root)
        if fingerprint(applied) != fingerprint(expected):
            raise ValueError("Catalog BO Setup domain requires review")
    else:
        if state is None or not isinstance(domain, dict) or set(domain) != set(BOAgent.DEFAULT_PARAMETER_SPACE):
            raise ValueError("BO Setup domain is incomplete or requires review")
        validation = BOAgent().validate_setup({"parameter_space": domain}, state)
        if validation["requires_confirmation"]:
            raise ValueError("BO Setup domain requires review")
        # The receipt keeps the reviewed JSON. Compare the applied values in the
        # owner's representation, where integral millimetres are stored as floats.
        applied = validation["values"]["parameter_space"]
    digest = fingerprint(expected)
    if fingerprint(applied) != digest:
        raise ValueError("BO Setup domain does not match its validated definition")
    for readback in (receipt.get("readback"), block.get("effective_values")):
        if not isinstance(readback, dict) or fingerprint(readback.get("parameter_space")) != digest:
            raise ValueError("BO Setup domain does not match its owner readback")
    return applied


def approved_bo_space(state, session, get_store, *, memory_root=None):
    from workspaces.design.setup_domain import is_catalog_domain
    metadata = state.run_metadata
    snapshot = metadata.get("experimental_setup_snapshot") or {}
    source = metadata.get("experimental_setup_source") or {}
    admission = snapshot.get("admission", {})
    ids = source.get("proposal_ids")
    if not source and not admission.get("proposal_ids"):
        if is_catalog_domain((metadata.get("bo_settings") or {}).get("parameter_space")):
            raise ValueError("Catalog Setup admission is missing for this run")
        return None, None
    if (not isinstance(ids, list) or not ids or len(set(ids)) != len(ids)
            or source.get("session_id") != session or not session
            or snapshot.get("run_id") != state.run_id or admission.get("proposal_ids") != ids
            or admission.get("status") != "admitted" or admission.get("blockers") != []):
        raise ValueError("Setup admission does not match this run and planning session")

    store = get_store()
    space = None
    revisions = {}
    for proposal_id in ids:
        proposal = store.proposal(proposal_id)
        if proposal.get("status") != "confirmed" or proposal.get("target") != "next_run":
            raise ValueError("Setup proposal is no longer confirmed for the next run")
        values = proposal["values"]
        if "bo.parameter_space" not in values:
            continue
        expected = checked_bo_domain(snapshot, proposal, state.run_id, memory_root, state=state)
        current = metadata.get("bo_settings")
        if not isinstance(current, dict) or fingerprint(current.get("parameter_space")) != fingerprint(expected):
            raise ValueError("BO Setup domain does not match its owner readback")
        if space is not None and space != expected:
            raise ValueError("Incompatible confirmed BO Setup domains")
        space = expected
        revisions[proposal_id] = proposal["revision"]
    if space is None:
        if is_catalog_domain((metadata.get("bo_settings") or {}).get("parameter_space")):
            raise ValueError("Catalog Setup admission has no confirmed BO proposal")
        return None, None
    return space, {"run_id": state.run_id, "session_id": session, "revisions": revisions,
                   "space_sha256": fingerprint(space)}


def _catalog_scope(controller):
    from workspaces.design.setup_domain import is_catalog_domain
    state = controller._state
    space, binding = approved_bo_space(state, controller._planning_session_id, controller._setup_store,
                                       memory_root=controller._paths.memory_root)
    boundary = state.run_metadata.get("orchestrator_planning_boundary") or {}
    if (is_catalog_domain(space) or "bo_setup_binding" in boundary) and boundary.get("bo_setup_binding") != binding:
        raise ValueError("Planning and Setup admission bindings disagree")
    return space, binding


def catalog_review(controller):
    """Project the active applied receipt for the existing BO workspace."""
    from workspaces.design.setup_domain import is_catalog_domain
    state = controller._state
    if not is_catalog_domain((state.run_metadata.get("bo_settings") or {}).get("parameter_space")):
        return None
    try:
        space, binding = _catalog_scope(controller)
        if not is_catalog_domain(space) or not binding or len(binding["revisions"]) != 1 or state.mode.value != "test":
            raise ValueError("A single current catalog Setup in test mode is required")
    except (ValueError, KeyError, OSError, TypeError) as exc:
        return {"status": "hold", "reason": str(exc)}
    return {"status": "reviewed", "setup_proposal_id": next(iter(binding["revisions"])),
            **{k: space[k] for k in ("parameter", "bounds", "unit", "design_profile_revision")}}


def catalog_study_scope(controller, run, proposal_id):
    from workspaces.design.setup_domain import is_catalog_domain
    state = controller._state
    space, binding = _catalog_scope(controller)
    if space is None and proposal_id is None:
        return None
    if not is_catalog_domain(space) or state.mode.value != "test" or run != state.run_id:
        raise ValueError("A matching catalog Setup admission in the active test run is required")
    if not proposal_id or set(binding["revisions"]) != {proposal_id}:
        raise ValueError("The exact reviewed catalog Setup proposal is required")
    return {"domain": space, "binding": binding}


def apply_reviewed_bounds(constraints, space):
    """Project continuous limits without turning a fixed BO coordinate into a new range."""
    for field, variable in BOUNDS.items():
        domain = space[variable]
        if field in constraints and constraints[field] != domain:
            raise ValueError(f"Design and approved BO Setup disagree on {field}")
        if len(domain) == 2:
            constraints[field] = list(domain)
        else:
            constraints.pop(field, None)
    for key, domain in space.items():
        if key in constraints and len(domain) == 1 and not _same_coordinate(constraints[key], domain[0]):
            raise ValueError(f"Design and approved BO Setup disagree on {key}")
    if space["geometry_type"] != ["gyroid"] or space["tpms_thickness"] != [0.0]:
        raise ValueError("Approved Setup requires geometry or an independent TPMS level unsupported by wall_cell_v1")
    if constraints.get("preferred_geometry_type", space["geometry_type"][0]) != space["geometry_type"][0]:
        raise ValueError("Design geometry conflicts with approved BO Setup")
    validate_candidate(constraints, space)


def _same_coordinate(actual, expected):
    return actual == expected and isinstance(actual, bool) == isinstance(expected, bool)


def validate_setup_point(point, space):
    if not isinstance(point, dict) or set(point) != set(space):
        raise ValueError("BO candidate is incomplete for the approved Setup")
    validate_candidate(point, space)
    for key, domain in space.items():
        if len(domain) == 1 and not _same_coordinate(point[key], domain[0]):
            raise ValueError(f"BO candidate changed fixed Setup coordinate {key}")
