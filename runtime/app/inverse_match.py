"""Compare an independently authored edit program with installed logical routes after generation."""
from collections import Counter, defaultdict
from itertools import combinations, groupby
from operator import itemgetter

from graphs.agent_edits import AddNode, GraphEditProgram, authoring_palette
from orchestrator.approval_binding import fingerprint


def _pairs(pairs):
    return [list(pair) for pair in sorted(pairs)]


def _installed_routes(graph):
    routes = defaultdict(list)
    guards = []
    for source in sorted(graph.stage_dispatch):
        for row in graph.transition_candidates(source):
            target = row["to_stage"]
            role = row["metadata"]
            guard = None
            if not row["default"] or role.get("condition_key") or row["condition"] not in ("default", "always"):
                guard = {"source": source, "target": target, "condition": row["condition"],
                         "default": row["default"], "provenance": "installed"}
                for key in ("condition_key", "condition_value"):
                    if key in role:
                        guard[key] = role[key]
                guards.append(guard)
            routes[source, target].append(guard)
    return routes, guards


def _trace_itinerary(graph, itinerary, routes, *, typed):
    if itinerary is None:
        return [], []
    starts = {node.stage for node in graph.nodes
              if node.handler == "runtime.idle" and graph.stage_dispatch.get(node.stage) == node.id}
    if (len(itinerary) < 2 or itinerary[0] not in starts or itinerary[-1] not in graph.terminal_stages
            or itinerary[-1] == "error" or any(s in graph.terminal_stages for s in itinerary[:-1])):
        return ["Itinerary must start at the registered entry and finish at a successful terminal."], []
    if graph.metadata.get("safety", {}).get("guardian_required") and "guardian" not in itinerary:
        return ["The itinerary omits the required Guardian review."], []
    errors, guards = [], []
    for a, b in zip(itinerary, itinerary[1:]):
        options = routes.get((a, b), [])
        if not options or (len(options) != 1 and not typed):
            errors.append(f"Missing or ambiguous itinerary transition: {a} → {b}")
        elif len(options) > 1:
            # A representative itinerary names stages, not the outcome of a future observation.
            continue
        elif options[0] is not None:
            guards.append(options[0])
    return errors, guards


def _branch_precedence(expected, authored):
    # Native next_stage takes the first matching condition. Different-target choices may
    # overlap even when they inspect different fields on a single owner result.
    positions = {edge: i for i, edge in enumerate(authored)}
    for source, edges in groupby(expected, key=itemgetter(0)):
        for earlier, later in combinations(edges, 2):
            if earlier[1] != later[1] and positions[earlier] > positions[later]:
                return {"status": "changed", "source": source,
                        "expected_before": list(earlier[1:]), "expected_after": list(later[1:])}
    return {"status": "matched"}


def registered_decisions(graph):
    """Yield the ordered native decision contract without collapsing parallel ports."""
    for stage in graph.stage_dispatch:
        for row in graph.transition_candidates(stage):
            meta = row["metadata"]
            condition = row["condition"]
            if meta.get("condition_key"):
                value = meta.get("condition_value", True)
                condition = (f"{meta['condition_key']}:{value}" if isinstance(value, str)
                             else "!unrepresentable-state-value")
            else:
                edge = graph.edges[row["index"]] if row["index"] >= 0 else None
                aliases = {v for v in (meta.get("condition"), meta.get("transition_condition"),
                                       edge.condition if edge else None) if v}
                if len(aliases) > 1:
                    condition = "!conflicting-predicate-aliases"
                elif condition in ("default", "always", "continue"):
                    condition = ""
            yield stage, row["to_stage"], condition, row["default"]


def _logical_contract(program, graph):
    expected = Counter(registered_decisions(graph))
    authored = Counter((a.source, a.target, a.when or "", a.is_default)
                       for a in program.actions if not isinstance(a, AddNode))
    exact = authored == expected and all(n == 1 for n in expected.values())
    precedence = _branch_precedence(expected, authored) if exact else {"status": "incomplete"}
    logical = {"exact": exact,
            "matched": sum((authored & expected).values()), "expected": sum(expected.values()),
            "authored": sum(authored.values()),
            "missing": [list(edge) for edge in sorted((expected - authored).elements())],
            "extra": [list(edge) for edge in sorted((authored - expected).elements())]}
    return logical, precedence


def _compare(program, graph, catalog, itinerary, require_predicates):
    if len(graph.stage_dispatch) > 64 or len(graph.edges) > 512:
        raise ValueError("The installed graph exceeds the bounded comparison size.")
    palette = authoring_palette(graph, catalog)
    fixed = set(palette["fixed_stages"])
    expected_stages = set(graph.stage_dispatch) - fixed
    expected_defaults = set(graph.transitions.items())
    added, defaults, default_sources, requested = set(), set(), set(), set()
    typed = require_predicates or any(not isinstance(a, AddNode) and a.has_typed_selector for a in program.actions)
    issues = []
    for position, action in enumerate(program.actions, 1):
        if isinstance(action, AddNode):
            if action.stage in added:
                issues.append(f"Action {position} repeats a node.")
            added.add(action.stage)
        else:
            pair = (action.source, action.target)
            if not set(pair) <= (added | fixed):
                issues.append(f"Action {position} connects a stage before it exists.")
            if action.when == "requested":
                # A requested bypass is not evidence of a particular installed guard predicate.
                if pair in requested:
                    issues.append(f"Action {position} repeats a requested branch.")
                requested.add(pair)
            if action.is_default:
                if action.source in default_sources:
                    issues.append(f"Action {position} repeats a default source.")
                defaults.add(pair)
                default_sources.add(action.source)

    routes, guards = _installed_routes(graph)
    path_errors, path_guards = _trace_itinerary(graph, itinerary, routes, typed=typed)
    issues.extend(path_errors)
    matched = defaults & expected_defaults
    logical, precedence = _logical_contract(program, graph)
    defaults_exact = added == expected_stages and defaults == expected_defaults
    return {"graph_id": graph.id, "graph_version": graph.version, "base_digest": palette["base_digest"],
            "exact": not issues and defaults_exact and not requested and (not typed or precedence["status"] == "matched"),
            "default_topology_exact": defaults_exact, "logical_contract": logical, "branch_precedence": precedence,
            "missing_nodes": sorted(expected_stages - added), "extra_nodes": sorted(added - expected_stages),
            "missing_defaults": _pairs(expected_defaults - defaults), "extra_defaults": _pairs(defaults - expected_defaults),
            "matched_defaults": _pairs(matched), "matched_default_count": len(matched),
            "extra_requested": _pairs(requested), "issues": issues,
            "retained_conditionals": guards, "retained_conditional_count": len(guards),
            "itinerary_conditionals": path_guards}


def compare_proposal(program, configs, *, reference_id=None, itinerary=None, require_predicates=False):
    """Compare after authoring. Legacy default-only records have a separately reported predicate match."""
    program = GraphEditProgram.model_validate(program)
    sealed = program.model_dump(mode="json", exclude_none=True)
    if len(configs) > 24 or any(key != graph.id for key, graph in configs.items()):
        raise ValueError("The installed graph catalog is ambiguous or too large.")
    if reference_id is not None and reference_id not in configs:
        raise ValueError("The selected reference graph is unavailable.")
    if itinerary is not None and (not isinstance(itinerary, (list, tuple)) or len(itinerary) > 32
                                  or any(not isinstance(s, str) or not 0 < len(s) <= 100 for s in itinerary)):
        raise ValueError("Invalid comparison itinerary.")
    keys = [reference_id] if reference_id is not None else sorted(configs)
    comparisons = [_compare(program, configs[key], configs, itinerary, require_predicates) for key in keys]
    matches = [record["graph_id"] for record in comparisons if record["exact"]]
    status = "matched" if len(matches) == 1 else "ambiguous" if matches else "divergent"
    return {"status": status, "graph_id": matches[0] if len(matches) == 1 else None,
            "program_digest": fingerprint(sealed), "comparisons": comparisons}
