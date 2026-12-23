"""Compile a reviewed topology directly from the registered agent's graph edits."""
from collections import defaultdict
from operator import or_
from typing import Annotated, TypedDict

from agents.core.orchestrator.experiment_route import InferredRoute
from graphs.agent_edits import AddNode
from orchestrator.approval_binding import fingerprint


class MissingAuthoredConnection(ValueError):
    """The submitted itinerary contains a hop with no matching native connection."""


class _PreviewState(TypedDict):
    inspected: Annotated[bool, or_]


def _review_only(_state):
    raise RuntimeError("Agent-authored review graphs have no execution handlers.")


def _reachable(start, adjacency, *, omit=None):
    pending, visited = list(start), set()
    while pending:
        stage = pending.pop()
        if stage != omit and stage not in visited:
            visited.add(stage)
            pending.extend(adjacency.get(stage, ()))
    return visited


def _compile(nodes, outgoing, entry, terminals):
    from langgraph.graph import END, StateGraph

    graph = StateGraph(_PreviewState)
    for stage in nodes:
        graph.add_node(stage, _review_only)
    graph.set_entry_point(entry)
    for source, choices in outgoing.items():
        if len(choices) == 1 and not choices[0].when:
            graph.add_edge(source, choices[0].target)
        else:
            # These are alternative hypotheses about transitions. Never schedule every successor
            # in parallel or interpret a natural-language reason as an executable predicate.
            # Key typed outcomes individually: two different results may both return to one stage.
            graph.add_conditional_edges(source, _review_only, {
                (edge.when if edge.when not in (None, "requested") else edge.target): edge.target for edge in choices
            })
    for terminal in terminals:
        graph.add_edge(terminal, END)
    return graph.compile()


def compile_agent_route(candidate: InferredRoute, inputs: dict) -> dict:
    """Return a JSON review projection. Never publish or return the compiled runnable."""
    if candidate.kind != "plan" or candidate.protocol is None or candidate.graph_edit is None:
        raise ValueError("A review graph needs a proposed experiment, protocol and graph edit.")
    capabilities, roles = inputs["capabilities"], inputs["roles"]
    if not {"entry", "success", "guard"} <= roles.keys() or len(set(roles.values())) != len(roles):
        raise ValueError("The scoped entry, Guardian and terminal roles are missing or ambiguous.")
    entry, guard, success = roles["entry"], roles["guard"], roles["success"]
    terminals = {success, roles.get("failure")} - {None}
    fixed = {stage: role for role, stage in roles.items()}
    program = candidate.graph_edit
    nodes, pairs, outgoing = {}, set(), defaultdict(list)
    default_indices = {}
    selector_indices = {}
    predicates = set()
    legacy_pairs = set()

    for index, action in enumerate(program.actions):
        if isinstance(action, AddNode):
            stage = action.stage
            if stage not in capabilities or stage in fixed or stage in nodes:
                raise ValueError(f"Unknown capability or repeated node: {stage}")
            nodes[stage] = {"id": stage, "role": "capability", "purpose": action.purpose}
            continue
        for stage in (action.source, action.target):
            if stage in fixed:
                nodes.setdefault(stage, {"id": stage, "role": fixed[stage]})
            elif stage not in nodes:
                raise ValueError(f"Connection references a node before it is added: {stage}")
        if action.source in terminals or action.target == entry:
            raise ValueError("A connection leaves a terminal or re-enters the entry.")
        pair = action.source, action.target
        selector = (*pair, action.when)
        if action.is_default and action.source in default_indices:
            first = default_indices[action.source]
            raise ValueError(f"Competing defaults for {action.source} at graph_edit.actions[{first}] "
                             f"and graph_edit.actions[{index}]. Each source may have at most one default.")
        if selector in selector_indices:
            first = selector_indices[selector]
            raise ValueError(f"Repeated connection {action.source} to {action.target} for {action.when or 'default'} "
                             f"at graph_edit.actions[{first}] and graph_edit.actions[{index}]. "
                             "Repeated itinerary visits reuse the same declared connection.")
        if pair in legacy_pairs or (action.when == "requested" and pair in pairs):
            raise ValueError("Repeated connection or competing default successor.")
        if action.when == "requested":
            legacy_pairs.add(pair)
        elif action.when is not None:
            published = capabilities.get(action.source, {}).get("predicates", [])
            if action.when not in published:
                raise ValueError(f"Unregistered predicate for {action.source}: {action.when}")
            if (action.source, action.when) in predicates:
                raise ValueError("One source predicate cannot select competing successors.")
            predicates.add((action.source, action.when))
        if action.is_default:
            default_indices[action.source] = index
        selector_indices[selector] = index
        pairs.add(pair)
        outgoing[action.source].append(action)

    adjacency, incoming = defaultdict(set), defaultdict(set)
    for source, target in pairs:
        adjacency[source].add(target)
        incoming[target].add(source)
    if not {entry, guard, success} <= nodes.keys():
        raise ValueError("The graph must include its entry, Guardian and successful terminal.")
    if set(nodes) != _reachable([entry], adjacency):
        raise ValueError("An authored node is unreachable from the entry.")
    used_terminals = terminals.intersection(nodes)
    if set(nodes) != _reachable(used_terminals, incoming):
        raise ValueError("An authored node has no path to a terminal.")
    if success in _reachable([entry], adjacency, omit=guard):
        raise ValueError("An authored success path bypasses the Guardian.")

    itinerary = [step.stage for step in candidate.steps]
    if itinerary[0] != entry:
        raise ValueError(f"Review itinerary starts at steps[0]={itinerary[0]}; scoped entry is {entry}.")
    if itinerary[-1] != success:
        raise ValueError(f"Review itinerary ends at last step={itinerary[-1]}; scoped success is {success}.")
    if guard not in itinerary:
        raise ValueError(f"Review itinerary omits the scoped guard stage {guard}.")
    if all(stage in fixed for stage in itinerary):
        raise ValueError("Review itinerary must include an authored capability stage.")
    for index, (source, target) in enumerate(zip(itinerary, itinerary[1:])):
        if (source, target) not in pairs:
            successors = ", ".join(sorted(adjacency[source])) or "(none)"
            predecessors = ", ".join(sorted(incoming[target])) or "(none)"
            raise MissingAuthoredConnection(
                f"Review itinerary has no authored edge from steps[{index}]={source} "
                f"to steps[{index + 1}]={target}. Authored successors of {source}: {successors}. "
                f"Authored predecessors of {target}: {predecessors}."
            )
    for item in [*candidate.steps, *candidate.protocol.endpoints]:
        if item.stage not in itinerary:
            raise ValueError("A measurement stage is missing from the proposed itinerary.")
        if item.operation and item.operation not in capabilities.get(item.stage, {}).get("operations", []):
            raise ValueError(f"Unregistered operation for {item.stage}: {item.operation}")

    _compile(nodes, outgoing, entry, used_terminals)
    edges = [action.model_dump(exclude={"op"}, exclude_none=True)
             for action in program.actions if not isinstance(action, AddNode)]
    typed = any("default_route" in edge or edge.get("when") not in (None, "requested") for edge in edges)
    signatures = [(edge["source"], edge["target"], edge.get("when", "default")) for edge in edges]
    if typed:
        signatures = [(*signature, edge.get("default_route", "when" not in edge))
                      for signature, edge in zip(signatures, edges)]
    topology = {"nodes": sorted((stage, row["role"]) for stage, row in nodes.items()), "edges": sorted(signatures)}
    return {"schema_version": "agent_route_preview.v1", "title": program.title, "nodes": list(nodes.values()),
            "edges": edges, "itinerary": itinerary, "program_digest": fingerprint(program.model_dump(exclude_none=True)),
            "topology_digest": fingerprint(topology), "compiler": "langgraph.StateGraph", "execution_enabled": False}
