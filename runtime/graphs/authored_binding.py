"""Bind authored edges to installed handlers without publishing or authorizing execution."""
from collections import defaultdict
import re

from agents.core.orchestrator.experiment_route import validate_owned_operations
from graphs.agent_route_preview import compile_agent_route
from graphs.compiler import ATRLangGraphCompiler
from graphs.review_branch_evidence import _native_table
from graphs.review_catalog import review_handlers
from orchestrator.approval_binding import fingerprint, graph_config_digest


def materialize_review(config, candidate, inputs, *, review_digest, agent_names, module_ids):
    if not isinstance(review_digest, str) or not re.fullmatch(r'[0-9a-f]{64}', review_digest):
        raise ValueError("A sealed review identity is required.")
    validate_owned_operations(candidate, inputs)
    preview = compile_agent_route(candidate, inputs)
    stages = {row['id'] for row in preview['nodes']}
    if stages != set(config.stage_dispatch):
        raise ValueError("The authored stages do not match this installed runtime's dispatch bindings.")
    by_id = {node.id: node for node in config.nodes}
    for stage, node_id in config.stage_dispatch.items():
        node = by_id.get(node_id)
        if node is None or node.stage != stage:
            raise ValueError(f"No unique installed handler binding for {stage}.")
    grouped = defaultdict(list)
    for edge in preview['edges']:
        grouped[edge['source']].append(edge)
    edited = config.model_copy(deep=True)
    edited.name = candidate.graph_edit.title
    edited.transitions = {}
    # Dispatch/sidecar/device/evidence infrastructure is installed code. Only authored
    # logical transitions are replaced; no missing authored edge is filled from a template.
    edited.edges = [edge for edge in edited.edges if edge.metadata.get('runtime_edge') != 'logical_transition']
    for stage, rows in grouped.items():
        table = _native_table(stage, rows, inputs['capabilities'].get(stage, {}).get('predicates', []))
        edited.transitions.update(table.transitions)
        for edge, authored in zip(table.edges, rows, strict=True):
            edge.source = config.stage_dispatch[stage]
            edge.target = config.stage_dispatch[authored['target']]
            edge.label = authored['reason']
            edge.metadata.update(from_stage=stage, to_stage=authored['target'])
            edited.edges.append(edge)
    binding = {'review_digest': review_digest, 'program_digest': preview['program_digest'],
               'inputs_digest': fingerprint(inputs), 'base_graph_digest': graph_config_digest(config),
               'scientific_digest': fingerprint(candidate.model_dump(exclude_none=True))}
    edited.metadata['authored_review'] = binding
    edited.metadata['executable_from_runtime_ide'] = False
    compiler = ATRLangGraphCompiler(edited, review_handlers(agent_names), module_ids=set(module_ids))
    compiler.compile()
    # Registration is not a callable-operation dispatch contract. Retain the exact
    # requested operation as a hold until its installed invocation boundary is bound.
    holds = [{'stage': step.stage, 'operation': step.operation,
              'reason': 'The installed handler executes its owner pipeline; operation-level dispatch is not bound.'}
             for step in candidate.steps if step.operation is not None]
    return {'status': 'compiled_not_activated', 'execution_enabled': False, 'binding': binding,
            'graph_digest': graph_config_digest(edited), 'graph': edited.model_dump(mode='json'),
            'authored_edges': preview['edges'], 'operation_holds': holds}
