"""Describe the selected execution graph at the research conversation's admission boundary."""
from app.test_bo_settings import with_initial_design
from orchestrator.approval_binding import fingerprint, graph_config_digest


# Navigation can change while a proposal is open. These fields never reach Design.
_PRESENTATION_FIELDS = frozenset({
    "live_selected_view", "live_selected_graph_node_id", "live_selected_event_key",
    "live_selected_event_id", "live_selected_trace_id", "live_selected_node_id",
    "live_selected_event_type", "live_selected_report_section", "live_selected_report_section_text",
    "live_timeline_filter", "live_pinned_findings", "live_runtime_followup_queue_only", "live_followup_source",
})


def reviewed_constraints(constraints, agreed, policy):
    options = {key: value for key, value in (constraints or {}).items() if key not in _PRESENTATION_FIELDS}
    return with_initial_design({**options, **{k: v for k, v in agreed.items() if k != "goal"}, **policy})


def _review(controller, effective, graph):
    from app.scientific_review import measurement_plan
    if graph is None:
        graph = controller._active_graph_config()
    if graph is None:
        raise ValueError("The configured execution graph could not be loaded")
    identity = {"setup_revision": controller._setup_store().revision(),
                "options_digest": fingerprint(effective), "graph_digest": graph_config_digest(graph)}
    plan = measurement_plan(controller, graph, effective)
    if plan is not None:
        identity.update(measurement_plan_sha256=plan["sha256"], measurement_status=plan["status"])
    return identity, plan


def review_identity(controller, effective, graph=None):
    identity, _ = _review(controller, effective, graph)
    return identity


def research_review(controller, agreed, admitted, *, include_route):
    graph = controller._active_graph_config()
    if graph is None:
        raise ValueError("The configured execution graph could not be loaded")
    effective = controller._planning_start_readiness(goal=agreed["goal"], constraints=admitted,
                                                      include_history=False)["constraints"]
    identity, plan = _review(controller, effective, graph)
    if not include_route:
        return identity
    display_fields = ("material", "specimen_size_mm", "max_specimen_size_mm", "utm_fixture_limit_mm",
                      "max_print_time_min", "printer_model", "nozzle_diameter_mm", "layer_height_mm",
                      "initial_design_size")
    settings = {key: effective[key] for key in display_fields if key in effective and key not in agreed}
    if "start_immediately" in (effective.get("print") or {}):
        settings["start_print_on_dispatch"] = effective["print"]["start_immediately"]
    sources = dict.fromkeys([*graph.stage_dispatch, *graph.transitions,
        *(edge.metadata.get("from_stage") or edge.source for edge in graph.edges
          if edge.metadata.get("runtime_edge") == "logical_transition")])
    transitions = [{key: edge[key] for key in ("from_stage", "to_stage", "condition", "default")}
                   for stage in sources for edge in graph.transition_candidates(stage)]
    return {"identity": identity, **({"measurement_plan": plan} if plan is not None else {}),
            "settings": settings, "graph": {"id": graph.id, "version": graph.version,
            "entry": graph.entry_node, "transitions": transitions}}
