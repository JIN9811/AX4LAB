"""Describe the selected execution graph at the research conversation's admission boundary."""
from app.test_bo_settings import with_initial_design
from app import planning_printer, planning_trial
from orchestrator.approval_binding import fingerprint, graph_config_digest


# Navigation can change while a proposal is open. These fields never reach Design.
_PRESENTATION_FIELDS = frozenset({
    "live_run_id", "live_experiment_id", "live_loop_id", "live_specimen_id", "live_mode", "live_stage",
    "live_is_running", "live_active_goal", "live_chat_target", "live_chat_target_mode", "live_chat_target_resolved",
    "live_chat_mode", "live_selected_agent", "live_selected_view", "live_selected_graph_node_id", "live_selected_event_key",
    "live_selected_event_id", "live_selected_trace_id", "live_selected_node_id",
    "live_selected_event_type", "live_selected_report_section", "live_selected_report_section_text",
    "live_timeline_filter", "live_pinned_findings", "live_runtime_followup_queue_only", "live_followup_source", "live_pending_id",
})


def reviewed_constraints(constraints, agreed, policy):
    # Neither GUI defaults nor test transport flags can configure an existing
    # part. Workcell inputs have their own independent, server-side review.
    if agreed.get("existing_specimen") is True:
        proposal = planning_trial.requested(agreed)
        return {"existing_specimen": True, "specimen_size_mm": agreed["specimen_size_mm"],
                **({planning_printer.KEY: agreed[planning_printer.KEY]} if planning_printer.KEY in agreed else {}),
                **({planning_trial.KEY: proposal} if proposal else {})}
    options = {key: value for key, value in (constraints or {}).items() if key not in _PRESENTATION_FIELDS}
    options.pop("existing_specimen", None)
    options.pop(planning_trial.KEY, None)
    options.pop(planning_printer.KEY, None)
    options.pop("qm100t_trial", None)
    # The count and order are operator-visible research inputs.
    options.pop("specimen_series", None)
    options.pop("specimen_series_sha256", None)
    from app.planning_schedule import FIELDS
    for key in FIELDS:
        options.pop(key, None)
    result = with_initial_design({**options, **{k: v for k, v in agreed.items() if k != "goal"}, **policy})
    # Only the operator's current structured input can assert support access.
    # Its inclusion in options_digest also makes a later edit invalidate review.
    result.pop("boundary_cleanup", None)
    if "boundary_cleanup" in options:
        if type(options["boundary_cleanup"]) is not bool:
            raise ValueError("boundary_cleanup must be boolean")
        result["boundary_cleanup"] = options["boundary_cleanup"]
    result.pop("support_removal_verified", None)
    if options.get("support_removal_verified") is True:
        result["support_removal_verified"] = True
    return result


def _catalog_search(controller, effective):
    """Read only the confirmed next-run Setup, never a draft or an archived study."""
    from workspaces.design.setup_domain import is_catalog_domain, reviewed_domain
    from workspaces.design.profile_reference import profile_reference
    from agents.bo.agent import BOAgent

    if not hasattr(controller, "_capture_pending_setup"):
        return None
    store, ids = controller._capture_pending_setup()
    domains = []
    settings = {}
    for key in ids:
        proposal = store.proposal(key)
        domain = proposal.get("values", {}).get("bo.parameter_space")
        controls = (proposal.get("validation") or {}).get("changes", {}).get("bo_agent", {})
        settings.update(controls)
        if is_catalog_domain(domain):
            if (proposal.get("status") != "confirmed" or proposal.get("target") != "next_run"
                    or controls.get("parameter_space") != domain):
                raise ValueError("Review and confirm the saved design search in Setup.")
            domains.append(domain)
    if not domains:
        return None
    if (len(domains) != 1 or profile_reference(effective) != profile_reference(domains[0])
            or effective.get("existing_specimen") or "specimen_series" in effective):
        raise ValueError("Select the same saved Design profile and revision as the confirmed BO Setup.")
    domain = reviewed_domain(domains[0], controller._paths.memory_root)
    values = dict(controller._state.run_metadata.get("bo_settings") or {})
    values.update(settings)
    size = effective.get("initial_design_size", values.get("initial_design_size", BOAgent.defaults()["initial_design_size"]))
    if size == "auto":
        from learning.bo_parameter_space import BOParameterSpace
        size = BOParameterSpace.from_mapping({domain["parameter"]: domain["bounds"]}).initial_design_size
    if type(size) is not int or size < 2:
        raise ValueError("Review the number of LHS specimens.")
    return dict(domain=domain, initial_design_size=size)


def _review(controller, effective, graph):
    from app.scientific_review import measurement_plan
    if graph is None:
        graph = controller._active_graph_config()
    if graph is None:
        raise ValueError("The configured execution graph could not be loaded")
    identity = {"setup_revision": controller._setup_store().revision(),
                "options_digest": fingerprint(effective), "graph_digest": graph_config_digest(graph)}
    from app.planning_schedule import requested
    # The displayed values and identity must describe one reading of the
    # selected printer, trial and schedule. Re-read on the next turn.
    details = {}
    for key, digest, value in (
        ("requested_schedule", "schedule_sha256", requested(effective)),
        (planning_printer.KEY, "printer_request_sha256", planning_printer.requested(controller, effective)),
        (planning_trial.KEY, "trial_request_sha256", planning_trial.requested(effective)),
        ("catalog_search", "catalog_search_sha256", _catalog_search(controller, effective)),
    ):
        if value:
            identity[digest] = fingerprint(value)
            details[key] = value
    plan = measurement_plan(controller, graph, effective)
    if plan is not None:
        identity.update(measurement_plan_sha256=plan["sha256"], measurement_status=plan["status"])
    return identity, plan, details


def review_identity(controller, effective, graph=None):
    identity, _, _ = _review(controller, effective, graph)
    return identity


def research_review(controller, agreed, admitted, *, include_route):
    graph = controller._active_graph_config()
    if graph is None:
        raise ValueError("The configured execution graph could not be loaded")
    effective = controller._planning_start_readiness(goal=agreed["goal"], constraints=admitted,
                                                      include_history=False)["constraints"]
    identity, plan, series = _review(controller, effective, graph)
    if not include_route:
        return identity
    display_fields = ("material", "specimen_size_mm", "max_specimen_size_mm", "utm_fixture_limit_mm",
                      "max_print_time_min", "printer_model", "nozzle_diameter_mm", "layer_height_mm",
                      "initial_design_size")
    settings = {key: effective[key] for key in display_fields if key in effective and key not in agreed}
    if effective.get("existing_specimen") is True:
        settings = {"existing_specimen": True, "specimen_size_mm": effective["specimen_size_mm"],
                    "specimen_count": 1, "design_stl": "reference_only", "start_print_on_dispatch": False}
    elif "start_immediately" in (effective.get("print") or {}):
        settings["start_print_on_dispatch"] = effective["print"]["start_immediately"]
    sources = dict.fromkeys([*graph.stage_dispatch, *graph.transitions,
        *(edge.metadata.get("from_stage") or edge.source for edge in graph.edges
          if edge.metadata.get("runtime_edge") == "logical_transition")])
    transitions = [{key: edge[key] for key in ("from_stage", "to_stage", "condition", "default")}
                   for stage in sources for edge in graph.transition_candidates(stage)]
    if "boundary_cleanup" in effective:
        series["boundary_cleanup"] = effective["boundary_cleanup"]
    if "specimen_series" in effective:
        from workspaces.design.series import preview
        series["specimen_series"] = preview(effective, controller._paths.memory_root)
    return {"identity": identity, **({"measurement_plan": plan} if plan is not None else {}), **series,
            "settings": settings, "graph": {"id": graph.id, "version": graph.version,
            "entry": graph.entry_node, "transitions": transitions}}
