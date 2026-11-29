"""Compile an agent-authored edit program into an unactivated native Runtime IDE graph."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from graphs.compiler import ATRLangGraphCompiler
from graphs.review_catalog import review_handlers
from graphs.schema import GraphConfig, GraphEdge
from orchestrator.approval_binding import graph_config_digest

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=100)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=280)]


class EditAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class AddNode(EditAction):
    op: Literal["add_node"]
    stage: Identifier
    purpose: Description


class Connect(EditAction):
    op: Literal["connect"]
    source: Identifier
    target: Identifier
    reason: Description
    when: Annotated[str, StringConstraints(max_length=160,
                  pattern=r"^(requested|[a-z][a-z0-9_.-]{0,63}:[a-z][a-z0-9_.-]{0,95})$")] | None = None
    default_route: bool | None = None

    @property
    def is_default(self) -> bool:
        return self.default_route if self.default_route is not None else self.when is None

    @property
    def has_typed_selector(self) -> bool:
        return self.when not in (None, "requested") or self.default_route is not None

    @model_validator(mode="after")
    def valid_selector(self):
        if (self.when is None and not self.is_default) or (self.when == "requested" and self.is_default):
            raise ValueError("A conditional route needs a predicate; a legacy requested branch cannot be a default.")
        return self


class GraphEditProgram(EditAction):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    actions: list[Annotated[AddNode | Connect, Field(discriminator="op")]] = Field(min_length=1, max_length=96)


# Only established data-processing owners can be introduced from another template.
# The caller supplies the installed catalog; agent text cannot introduce a handler.
_EVIDENCE_MODULES = {"knowledge": "agent.knowledge_agent", "analysis": "agent.analysis_agent"}


def _linear_path(config):
    finishes = [n.id for n in config.nodes if n.handler == "runtime.step_complete"]
    if (config.metadata.get("executable_from_runtime_ide") is not False
            or config.metadata.get("safety", {}).get("guardian_required") is not False
            or config.metadata.get("runtime_planes") or len(finishes) != 1 or config.finish_nodes != finishes):
        return []
    if any(edge.metadata.get("runtime_edge") not in (None, "logical_transition") for edge in config.edges):
        return []
    if any(len(config.transition_candidates(stage)) != 1 for stage in config.transitions):
        return []
    entries = [n.stage for n in config.nodes if n.handler == "runtime.idle" and n.stage]
    if len(entries) != 1:
        return []
    chain = entries.copy()
    while chain[-1] in config.transitions:
        target = config.transitions[chain[-1]]
        if target in chain or len(chain) > 64:
            return []
        chain.append(target)
    if (chain[-1] == "error" or chain[-1] not in config.terminal_stages
            or set(chain) | set(config.terminal_stages) != set(config.stage_dispatch)):
        return []
    return chain


def _editable_nodes(config, catalog, linear):
    existing = {n.stage: n for n in config.nodes if n.kind == "agent" and n.stage and n.stage != "guardian"}
    choices = existing.copy()
    optional = set()
    if linear:
        last = linear[-2]
        if last == "knowledge" and last in existing and existing[last].handler == _EVIDENCE_MODULES[last]:
            optional.add(last)
        for donor in (catalog or {}).values():
            for node in donor.nodes:
                stage = node.stage
                if (stage in _EVIDENCE_MODULES and stage not in choices and node.kind == "agent"
                        and node.handler == _EVIDENCE_MODULES[stage] and node.module_id == f"modules/{stage}"
                        and node.id == stage and node.id not in config.node_ids):
                    choices[stage] = node
                    optional.add(stage)
    return choices, optional


def authoring_palette(config, catalog=None):
    """Expose bounded operations and the exact source topology to the model."""
    linear = _linear_path(config)
    choices, optional = _editable_nodes(config, catalog, linear)
    return {"mode": "editable_path" if linear else "retained_topology",
            "required_stages": sorted(choices.keys() - optional), "optional_stages": sorted(optional),
            "fixed_stages": sorted(config.stage_dispatch.keys() - choices.keys()),
            "default_connections": [list(pair) for pair in config.transitions.items()],
            "base_digest": graph_config_digest(config)}


def _check_connections(config, linear, optional, nodes, defaults, alternatives):
    if set(defaults) != nodes - set(config.terminal_stages):
        raise ValueError("Provide one default connection for every nonterminal stage.")
    if any(target not in nodes for target in defaults.values()):
        raise ValueError("Connection references an unavailable stage.")
    if not linear:
        if defaults != config.transitions or alternatives:
            raise ValueError("The protected graph's transitions and conditional guards must be retained.")
        return []
    order = [linear[0]]
    while order[-1] in defaults:
        target = defaults[order[-1]]
        if target in order:
            raise ValueError("The edited default path contains a cycle.")
        order.append(target)
    mandatory = [stage for stage in linear if stage not in optional]
    if ([s for s in order if s not in optional] != mandatory
            or set(order) | set(config.terminal_stages) != nodes
            or order[:len(mandatory)-1] != mandatory[:-1]):
        raise ValueError("The native draft must preserve all prerequisite stages and their order.")
    for source, target in alternatives:
        if source not in order or target not in order:
            raise ValueError("Alternative references an unavailable stage.")
        start, end = order.index(source), order.index(target)
        if end <= start + 1 or not set(order[start+1:end]).issubset(optional):
            raise ValueError("Alternative may bypass only optional reporting stages.")
    return order


def materialize(config: GraphConfig, program, *, agent_names, module_ids, catalog=None):
    """Apply structural operations without persisting a version or creating an executable run."""
    program = GraphEditProgram.model_validate(program)
    linear = _linear_path(config)
    available, optional = _editable_nodes(config, catalog, linear)
    fixed = config.stage_dispatch.keys() - available.keys()
    additions, defaults, alternatives = {}, {}, {}
    for action in program.actions:
        if isinstance(action, Connect) and action.has_typed_selector:
            raise ValueError("Typed predicates are available for agent-authored review only.")
        if isinstance(action, AddNode):
            if action.stage not in available or action.stage in additions:
                raise ValueError("Node is outside the editing palette or is already present.")
            additions[action.stage] = action
        elif action.when:
            pair = (action.source, action.target)
            if pair in alternatives:
                raise ValueError("Duplicate alternative connection.")
            alternatives[pair] = action
        else:
            if action.source in defaults:
                raise ValueError("Duplicate default connection.")
            defaults[action.source] = action
        if isinstance(action, Connect) and not {action.source, action.target} <= (fixed | additions.keys()):
            raise ValueError("Add the referenced node before creating its connection.")
    if not (available.keys() - optional).issubset(additions):
        raise ValueError("The agent omitted a required stage.")
    transitions = {s: a.target for s, a in defaults.items()}
    stages = fixed | additions.keys()
    order = _check_connections(config, linear, optional, stages, transitions, alternatives)

    edited = config.model_copy(deep=True)
    edited.name = program.title
    edited.metadata["executable_from_runtime_ide"] = False
    edited.transitions = transitions
    edited.nodes = [n for n in edited.nodes if not n.stage or n.stage in stages]
    edited.stage_dispatch = {s: n for s, n in edited.stage_dispatch.items() if s in stages}
    by_stage = {n.stage: n for n in edited.nodes if n.stage}
    originals = {n.id for n in edited.nodes}
    for stage, add in additions.items():
        if stage not in by_stage:
            node = available[stage].model_copy(deep=True)
            edited.nodes.append(node)
            by_stage[stage] = node
            edited.stage_dispatch[stage] = node.id
        by_stage[stage].description = add.purpose

    stage_ids = edited.stage_dispatch
    keep_ids = edited.node_ids
    retained, old_defaults = [], {}
    default_indices = {entry["index"] for stage in config.transitions
                       for entry in config.transition_candidates(stage) if entry["default"]}
    for index, edge in enumerate(edited.edges):
        if edge.source not in keep_ids or edge.target not in keep_ids:
            continue
        if edge.metadata.get("runtime_edge") == "logical_transition":
            source = edge.metadata.get("from_stage", edge.source)
            target = edge.metadata.get("to_stage", edge.target)
            if index in default_indices:
                old_defaults[source, target] = edge
                continue
        retained.append(edge)

    for stage, node in by_stage.items():
        if node.id not in originals:
            retained.extend([GraphEdge(source=edited.entry_node, target=node.id, condition=stage),
                             GraphEdge(source=node.id, target=edited.finish_nodes[0])])
    edge_indices = {}
    for action in [*defaults.values(), *alternatives.values()]:
        a, b = action.source, action.target
        edge = old_defaults.get((a,b)) if action.when is None else None
        if edge is None:
            condition = f"next_stage:{b}" if action.when else None
            edge = GraphEdge(source=stage_ids[a], target=stage_ids[b], condition=condition,
                             metadata={"runtime_edge":"logical_transition","from_stage":a,"to_stage":b,
                                       "default_transition": action.when is None})
        edge.label = action.reason
        edge_indices[(a, b, action.when)] = len(retained)
        retained.append(edge)
    edited.edges = retained
    if order:
        # Native cards are 184 px wide. Leave room for a visible wire between adjacent stages.
        origin = by_stage[order[0]].position
        for i, stage in enumerate(order):
            by_stage[stage].position = {"x": origin.get("x", 0.0) + 280 * i, "y": origin.get("y", 0.0)}
    compiler = ATRLangGraphCompiler(edited, review_handlers(agent_names), module_ids=set(module_ids))
    compiler.compile()
    # The IDE applies each operation to its native object, even for parallel edges between a pair.
    bindings = [{"node_id": stage_ids[a.stage]} if isinstance(a, AddNode)
                else {"edge_index": edge_indices[(a.source, a.target, a.when)]} for a in program.actions]
    return {"base_graph_id": config.id, "base_digest": graph_config_digest(config),
            "graph_digest": graph_config_digest(edited), "graph": edited.model_dump(mode="json"),
            "actions": [a.model_dump(exclude_none=True) for a in program.actions], "action_bindings": bindings}
