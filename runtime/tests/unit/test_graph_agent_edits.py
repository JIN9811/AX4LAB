from pathlib import Path

import pytest

from graphs.agent_edits import GraphEditProgram, authoring_palette, materialize
from graphs.review_catalog import config_items, module_ids
from graphs.schema import GraphConfig
from orchestrator.approval_binding import graph_config_digest


ROOT = Path(__file__).resolve().parents[2] / "graphs"


@pytest.fixture
def graph_library():
    return {key: graph for key, _, graph in config_items(ROOT / "configs", "atr_closed_loop")}


def edit(library, graph_id, authored):
    agents = {n.handler.removeprefix("agent.") for g in library.values() for n in g.nodes if n.handler.startswith("agent.")}
    return materialize(library[graph_id], authored, agent_names=agents,
                       module_ids=module_ids(ROOT / "modules"), catalog=library)


def program(stages, defaults, branches=()):
    nodes = [{"op": "add_node", "stage": stage, "purpose": f"Review the output of {stage}."} for stage in stages]
    edges = [{"op": "connect", "source": source, "target": target, "reason": "Provide the preceding stage result."}
             for source, target in defaults]
    return {"title": "Packaging experiment", "actions": nodes + edges + [
        {"op": "connect", "source": source, "target": target, "when": "requested", "reason": "Allow the owner to request this branch."}
        for source, target in branches]}


def edit(library, key, proposal):
    names = {n.handler[6:] for graph in library.values() for n in graph.nodes if n.handler.startswith('agent.')}
    return materialize(library[key], proposal, agent_names=names, module_ids=module_ids(ROOT / 'modules'), catalog=library)


def test_model_actions_choose_different_native_structures_from_same_base(graph_library):
    base = graph_library['printer_pipeline']
    digest = graph_config_digest(base)
    first = program(['specimen'], [('idle','specimen'),('specimen','complete')])
    second = program(['specimen','knowledge'], [('idle','specimen'),('specimen','knowledge'),('knowledge','complete')],
                     [('specimen','complete')])
    assert 'knowledge' in authoring_palette(base, graph_library)['optional_stages']
    a = edit(graph_library, base.id, first)
    b = edit(graph_library, base.id, second)
    assert a['graph_digest'] != b['graph_digest']
    assert graph_config_digest(base) == a['base_digest'] == b['base_digest'] == digest
    g = GraphConfig.model_validate(b['graph'])
    assert g.stage_dispatch['knowledge'] == 'knowledge' and g.metadata['safety'] == base.metadata['safety']
    assert g.next_stage('specimen') == 'knowledge'
    assert g.next_stage('specimen', state_metadata={'requested_next_stage':'complete'}) == 'complete'
    assert g.metadata['executable_from_runtime_ide'] is False
    assert g.stage_dispatch['error'] == base.stage_dispatch['error']
    assert b['graph_digest'] == graph_config_digest(g)
    assert b['actions'] == second['actions']
    assert len(b['action_bindings']) == len(second['actions'])
    for action, target in zip(second['actions'], b['action_bindings'], strict=True):
        if action['op'] == 'add_node':
            assert target == {'node_id': g.stage_dispatch[action['stage']]}
        else:
            edge = g.edges[target['edge_index']]
            assert (edge.source, edge.target) == (g.stage_dispatch[action['source']], g.stage_dispatch[action['target']])
            assert edge.label == action['reason']
            assert edge.metadata['runtime_edge'] == 'logical_transition'
            assert (edge.condition == 'next_stage:' + action['target']) == ('when' in action)


@pytest.mark.parametrize('bad', ['foreign', 'skip', 'terminal', 'duplicate', 'disconnected', 'unknown_action', 'condition'])
def test_reject_unbound_graph_action(graph_library, bad):
    proposal = program(['vision','manipulation'], [('idle','vision'),('vision','manipulation'),('manipulation','complete')])
    if bad == 'foreign':
        proposal['actions'][0]['stage'] = 'unregistered_motor'
    elif bad == 'skip':
        proposal['actions'].append({'op':'connect','source':'idle','target':'manipulation','reason':'Skip vision','when':'requested'})
    elif bad == 'terminal':
        proposal['actions'][-1]['target'] = 'error'
    elif bad == 'duplicate':
        proposal['actions'].append(proposal['actions'][0])
    elif bad == 'disconnected':
        del proposal['actions'][-1]
    elif bad == 'unknown_action':
        proposal['actions'].append({'op':'run','command':'execute'})
    else:
        proposal['actions'][-1]['when'] = 'arbitrary predicate'
    with pytest.raises(ValueError):
        edit(graph_library, 'lerobot_pick_place', proposal)


def test_protected_closed_loop_retains_conditional_guards_and_does_not_copy_main_into_runtime(graph_library):
    base = graph_library['atr_closed_loop']
    palette = authoring_palette(base, graph_library)
    props = program(palette['required_stages'], base.transitions.items())
    original = graph_config_digest(base)
    edited = GraphConfig.model_validate(edit(graph_library,base.id,props)['graph'])
    for s in ('guardian','vision','manipulation'):
        for decision in ('continue','stop','error'):
            assert edited.next_stage(s, guardian_decision=decision) == base.next_stage(s, guardian_decision=decision)
    assert graph_config_digest(base) == original
    assert edited.metadata['safety'] == base.metadata['safety']
    props['actions'][-1]['target'] = 'complete'
    with pytest.raises(ValueError):
        edit(graph_library,base.id,props)
