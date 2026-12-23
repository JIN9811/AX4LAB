import copy
import tempfile
import unittest

from rebot_tasks.mtc_task import validate_graph, encode_graph, decode_graph
from rebot_tasks.model import from_xml, to_xml
from rebot_tasks.store import TaskStore
from test_model import task


def stage(ident, kind, params=None, children=None):
    result = dict(id=ident, name=ident, type=kind, params=params or {})
    if children is not None:
        result['children'] = children
    return result


def path(*nodes, group=None):
    result = dict(nodes=list(nodes), edges=[{'from': a['id'], 'to': b['id']}
                                           for a, b in zip(nodes, nodes[1:])], layout={})
    if group:
        result['group'] = group
    return result


def pose(monitor):
    return dict(frame='world', xyz_m=[0, 0, .3], quaternion_xyzw=[0, 0, 0, 1], monitor=monitor)


def ik(ident, generator):
    return stage(ident, 'ComputeIK', dict(group='right_arm', eef='right_gripper', ik_frame='right_tcp',
                                         max_solutions=8, min_solution_distance=.1, timeout=1), path(generator))


def specimen_graph():
    grasp = stage('grasp', 'GenerateGraspPose', dict(object='specimen', eef='right_gripper',
                  pregrasp='open', grasp='closed', angle_delta=.5, monitor='current'))
    place = stage('place', 'GeneratePlacePose', dict(object='specimen', **pose('attach')))
    return path(stage('current', 'CurrentState'),
                stage('allow', 'ModifyPlanningScene', dict(operation='allow_collision', object='specimen',
                      link='', links=['right_gripper_link1', 'right_gripper_link2'])),
                ik('grasp_ik', grasp),
                stage('attach', 'ModifyPlanningScene', dict(operation='attach', object='specimen',
                      link='right_tcp', links=[])),
                ik('place_ik', place),
                stage('detach', 'ModifyPlanningScene', dict(operation='detach', object='specimen',
                      link='right_tcp', links=[])),
                stage('forbid', 'ModifyPlanningScene', dict(operation='forbid_collision', object='specimen',
                      link='', links=['right_gripper_link1', 'right_gripper_link2'])), group='right_arm')


class NativeHierarchyTests(unittest.TestCase):
    def test_generated_pick_place_roundtrips_through_saved_task_and_execution_xml(self):
        graph = specimen_graph()
        graph['nodes'][2]['children']['layout']['grasp'] = dict(x=30, y=40)
        doc = task(dict(id='native', type='MtcTask', label='pick place', children=[],
                        params=dict(operation='run', velocity=.2, acceleration=.3, mtc_task=graph)))
        with tempfile.TemporaryDirectory() as folder:
            store = TaskStore(folder)
            store.save('demo', doc, None)
            self.assertEqual(store.get('demo')['task'], doc)
        restored = from_xml(to_xml(doc, execution_revision=1))['root']['params']['mtc_task']
        expected = copy.deepcopy(graph)
        expected['nodes'][2]['children']['layout'] = {}
        self.assertEqual(restored, expected)

    def test_every_parallel_container_preserves_authored_branch_order_and_groups(self):
        for kind in ('Alternatives', 'Fallbacks', 'Merger'):
            with self.subTest(kind=kind):
                branches = [stage(side, 'SerialContainer', children=path(
                    stage(side+'_move', 'MoveTo', dict(pose='home', solver='joint', group=side+'_arm'))))
                    for side in ('right', 'left')]
                container = stage('branches', kind, children=dict(nodes=branches, edges=[], layout={}))
                graph = path(stage('current', 'CurrentState'), container, group='both_arms')
                self.assertEqual(decode_graph(encode_graph(graph, require_path=True, physical=True)), graph)

    def test_nested_current_and_generic_pose_monitor_constructor_order(self):
        graph = path(stage('start', 'SerialContainer', children=path(stage('current', 'CurrentState'))),
                     ik('ik', stage('pose', 'GeneratePose', pose('current'))), group='right_arm')
        validate_graph(graph, require_path=True, physical=True)
        for monitor in ('ik', 'pose', 'absent'):
            invalid = copy.deepcopy(graph)
            invalid['nodes'][1]['children']['nodes'][0]['params']['monitor'] = monitor
            with self.subTest(monitor=monitor), self.assertRaisesRegex(ValueError, 'monitored'):
                validate_graph(invalid, require_path=True)

    def test_gui_can_save_incomplete_new_container_then_complete_it(self):
        graph = path(stage('serial', 'SerialContainer', children=path()), group='right_arm')
        self.assertEqual(decode_graph(encode_graph(graph)), graph)
        with self.assertRaises(ValueError):
            validate_graph(graph, require_path=True)
        graph['nodes'][0]['children'] = path(stage('current', 'CurrentState'))
        validate_graph(graph, require_path=True, physical=True)

    def test_hierarchy_rejects_cross_container_edges_duplicate_ids_and_wrong_wrapper(self):
        graph = specimen_graph()
        invalid = copy.deepcopy(graph)
        invalid['edges'][0]['to'] = 'grasp'
        with self.assertRaisesRegex(ValueError, 'same container'):
            validate_graph(invalid)
        invalid = copy.deepcopy(graph)
        invalid['nodes'][2]['children']['nodes'][0]['id'] = 'current'
        with self.assertRaisesRegex(ValueError, 'unique'):
            validate_graph(invalid)
        invalid = copy.deepcopy(graph)
        invalid['nodes'][2]['children']['nodes'] = [stage('wrong', 'CurrentState')]
        with self.assertRaisesRegex(ValueError, 'pose generator'):
            validate_graph(invalid)

    def test_new_parameter_ranges_are_enforced_before_native_dispatch(self):
        graph = specimen_graph()
        for field, value in [('group', 'right_gripper'), ('max_solutions', True), ('max_solutions', 8.5),
                             ('max_solutions', 101), ('timeout', 0), ('min_solution_distance', -1)]:
            invalid = copy.deepcopy(graph)
            invalid['nodes'][2]['params'][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                validate_graph(invalid, require_path=True)
        graph['nodes'][2]['params']['max_solutions'] = 8.0
        validate_graph(graph, require_path=True)
        graph['nodes'][1]['params']['links'] = []
        validate_graph(graph)
        with self.assertRaisesRegex(ValueError, 'collision links'):
            validate_graph(graph, require_path=True)
