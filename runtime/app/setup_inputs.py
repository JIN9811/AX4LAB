"""Reusable parts of the selected graph and its Experimental Setup.

A saved experiment revision owns the graph, including the exact edges, nodes
and module bindings. Rebuild proposals in the new session using that graph's
registered owners, rather than restoring the previous execution's ledger.
"""
from copy import deepcopy

from agents.core.orchestrator.capabilities import OwnerCatalog
from app.planning_dialogue import PREFIX
from orchestrator.setup_application import SetupApplication


def _owner_fields(catalog, state):
    result = {}
    for row in catalog.describe(state, None):
        descriptor = row.get("setup") or {}
        if not descriptor.get("write_enabled"):
            continue
        for field in descriptor.get("fields", []):
            if not field.get("review_only"):
                result.setdefault(field["id"], set()).add(row["owner"])
    return result


def snapshot(owner, blocks):
    """Collect explicit proposals only. Defaults and device review tickets stay local."""
    from app import main
    graph = owner._active_graph_config()
    if not graph or graph.id != owner._active_graph_id:
        raise ValueError("Refresh the selected experiment before saving its setup.")
    package = graph.metadata.get("experimental_package") or {}
    pinned = bool(getattr(owner, "_experiment_selection", None))
    layout = {
        "id": graph.id, "name": package.get("display_name") or graph.name,
        "version": package.get("version") or graph.version,
        "digest": main._graph_config_digest(graph),
        "nodes": len(graph.nodes), "edges": len(graph.edges),
        "stages": list(graph.stage_dispatch),
    }
    explicit = [b for b in blocks if not b["topic_key"].startswith(PREFIX)
                and (b.get("current_draft_proposal_id") or b.get("confirmed_proposal_id"))]
    editable = _owner_fields(owner._planning_setup_catalog(), owner._state) if explicit else {}
    drafts, review = [], []
    for block in explicit:
        key = block["topic_key"]
        values = (block["draft_values"] if block.get("current_draft_proposal_id")
                  else block["confirmed_values"])
        if (set(block["owners"]) != editable.get(key) or key.startswith("settings.")
                or not isinstance(values, dict) or set(values) != {key}):
            review.append(key)
            continue
        drafts.append({"topic": key, "owners": list(block["owners"]), "value": deepcopy(values[key])})
    return {"graph": layout, "pinned": pinned, "owner_inputs": drafts, "review_required": review}


def validate(owner, graph, doc):
    """Check the destination before switching the active session or touching its files."""
    from app import main
    if "graph" in doc:
        layout = doc["graph"]
        if layout["id"] != graph.id or layout["digest"] != main._graph_config_digest(graph):
            raise ValueError("The selected LangGraph revision changed. Open its saved version in Run Control.")
    drafts = doc.get("owner_inputs", [])
    if not drafts:
        return
    catalog = OwnerCatalog(owner._deps.agent_registry, graph,
                           graph_root=owner._paths.runtime_root / "graphs").snapshot()
    state = owner._new_state(owner._state.mode)
    editable = _owner_fields(catalog, state)
    application = SetupApplication(owner._setup_store(), catalog)
    seen = set()
    for row in drafts:
        key = row["topic"]
        if (key in seen or key.startswith(("settings.", PREFIX)) or not row["owners"]
                or set(row["owners"]) != editable.get(key)):
            raise ValueError("Review the Experimental Setup fields for this graph.")
        seen.add(key)
        changes, _, _ = application._split({"values": {key: row["value"]}}, row, state)
        application._validate(changes, state)


def draft_card(pending, setup, run_id):
    """Display an uncommitted Chat draft, using the same inputs as its next review."""
    from app.planning_dialogue import missing_inputs

    if not (pending and pending.get("kind") == "conversation"
            and pending.get("purpose") in {"provide_inputs", "run_review"}
            and setup.get("session_id") and setup.get("revision") is not None):
        return None
    request = pending.get("request") or {}
    inputs = request.get("agreed_inputs")
    if not isinstance(inputs, dict) or not inputs:
        return None
    values, proposals = {}, 0
    for block in setup["blocks"]:
        if block["topic_key"].startswith(PREFIX):
            values.update(block.get("draft_values") or {})
        elif block.get("current_draft_proposal_id") and block.get("editable"):
            proposals += 1
    if values != inputs:
        return None
    trial = inputs.get("requested_trial")
    geometry = inputs.get("geometry_request") or {}
    series = inputs.get("specimen_series") or []
    return {
        "session_id": setup["session_id"], "setup_revision": setup["revision"], "run_id": run_id,
        "stage": pending["purpose"], "source": "setup" if request.get("saved_setup_id") else "chat",
        "missing": missing_inputs(inputs), "owner_drafts": proposals, "goal": inputs.get("goal"),
        "existing_specimen": inputs.get("existing_specimen") is True,
        "geometry": (inputs.get("geometry_type") or geometry.get("geometry_id")
                     or inputs.get("design_profile_id") or inputs.get("experiment_domain")),
        "material": inputs.get("material"),
        "size_mm": inputs.get("specimen_size_mm") or geometry.get("specimen_size_mm"),
        "series_length": len(series), "specimen_count": inputs.get("specimen_count"),
        "initial_design_size": inputs.get("initial_design_size"),
        "parallel_printers": inputs.get("parallel_printers"),
        "trial": {k: trial[k] for k in ("speed_mm_min", "load_range_kgf", "end_displacement_mm")
                  if isinstance(trial, dict) and k in trial},
    }
