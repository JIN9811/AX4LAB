import copy
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import test_server
from rebot_tasks.model import InvalidTask, from_xml, mtc_plan_types, to_xml, validate
from rebot_tasks.native_hints import hints
from rebot_tasks.runs import RunController
from rebot_tasks.store import Conflict, TaskStore
from test_model import task
from test_runs import Runtime


def mtc_task():
    return task({'id': 'native_plan', 'type': 'MtcTask', 'label': 'Native plan', 'children': [],
                 'params': {'mtc_task': {'group': 'right_arm', 'layout': {'current': {'x': 5, 'y': 7}},
                                         'nodes': [
                                             {'id': 'goal', 'type': 'FixedState', 'name': '목표', 'params': {'state': 'home'}},
                                             {'id': 'connect', 'type': 'Connect', 'name': '연결', 'params': {'solver': 'joint'}},
                                             {'id': 'current', 'type': 'FixedState', 'name': '시작', 'params': {'state': 'current'}},
                                         ], 'edges': [{'from': 'connect', 'to': 'goal'}, {'from': 'current', 'to': 'connect'}]}}})


class StandaloneMtcTests(unittest.TestCase):
    def test_native_hint_tracks_run_settings_without_editing_the_graph(self):
        doc = mtc_task()
        saved = {'task': doc, 'revision': 7}
        self.assertEqual(list(hints(saved)), [])
        doc['root']['params'].update(operation='run', velocity=.2, acceleration=.3)
        original = copy.deepcopy(saved)
        entry, = hints(saved)
        spec = ET.fromstring(to_xml(doc, execution_revision=7)).find('.//MtcTask').get('mtc_task_spec')
        self.assertEqual(entry, dict(node='native_plan', transfer='', spec=spec, velocity=.2, acceleration=.3))
        self.assertEqual(saved, original)

    def test_successor_hint_needs_an_adjacent_transfer_with_a_taught_endpoint(self):
        wire = """<root><BehaviorTree><Sequence>
            <Fallback>
              <Sequence><MtcTransfer name="carry" through_home_to="destination"/></Sequence>
              <MtcTransfer name="no_target"/>
            </Fallback>
            <Fallback>
              <MtcTask name="release" operation="run" mtc_task_spec="graph" velocity=".5" acceleration=".3"/>
              <MtcTask name="preview" operation="plan"/>
            </Fallback>
        </Sequence></BehaviorTree></root>"""
        saved = {'task': {'id': 'example'}, 'revision': 12}
        with patch('rebot_tasks.native_hints.to_xml', return_value=wire):
            self.assertEqual(list(hints(saved)), [dict(task='example', revision=12, transfer='carry',
                                                       node='release', spec='graph', velocity=.5, acceleration=.3)])
        with patch('rebot_tasks.native_hints.to_xml', return_value=wire.replace('</Fallback>', '</Fallback><Wait/>', 1)):
            self.assertEqual(list(hints(saved)), [])

    def test_optional_execution_ports_default_to_plan_and_round_trip(self):
        doc = mtc_task()
        wire = to_xml(doc, execution_revision=1)
        node = ET.fromstring(wire).find('.//MtcTask')
        self.assertEqual(node.get('operation'), 'plan')
        self.assertEqual(node.get('velocity'), '0.1')
        self.assertEqual(node.get('acceleration'), '0.1')
        tree = ET.fromstring(wire)
        for key in ('operation', 'velocity', 'acceleration'):
            tree.find('.//MtcTask').attrib.pop(key)
        params = from_xml(ET.tostring(tree, encoding='unicode'))['root']['params']
        self.assertEqual(params['operation'], 'plan')
        self.assertEqual(params['velocity'], .1)
        self.assertEqual(params['acceleration'], .1)
        doc['root']['params'].update(operation='run', velocity=.2, acceleration=.3)
        restored = from_xml(to_xml(doc, execution_revision=1))['root']['params']
        self.assertEqual({key: restored[key] for key in ('operation', 'velocity', 'acceleration')},
                         {'operation': 'run', 'velocity': .2, 'acceleration': .3})
        self.assertEqual(mtc_plan_types(doc), set())

    def test_execution_ports_reject_unknown_operation_and_invalid_scaling(self):
        for key, value in [('operation', 'execute'), ('operation', None),
                           *[(key, value) for key in ('velocity', 'acceleration')
                             for value in (0, -1, 1.01, True, '0.1', float('inf'), float('nan'))]]:
            with self.subTest(key=key, value=value):
                doc = mtc_task()
                doc['root']['params'][key] = value
                with self.assertRaises(InvalidTask):
                    validate(doc)

    def test_run_path_requires_fixed_start_without_changing_planning_paths(self):
        doc = mtc_task()
        graph = doc['root']['params']['mtc_task']
        graph['nodes'].append({'id': 'before', 'type': 'MoveTo', 'name': 'Before',
                               'params': {'pose': 'home', 'solver': 'joint'}})
        graph['edges'].append({'from': 'before', 'to': 'current'})
        to_xml(doc, execution_revision=1)
        doc['root']['params']['operation'] = 'run'
        with self.assertRaisesRegex(InvalidTask, 'start.*FixedState'):
            to_xml(doc, execution_revision=1)

    def test_native_run_requires_current_start_without_reordering_the_graph(self):
        doc = mtc_task()
        doc['root']['params']['mtc_task']['nodes'][-1]['params']['state'] = 'home'
        to_xml(doc, execution_revision=1)
        doc['root']['params']['operation'] = 'run'
        with self.assertRaisesRegex(InvalidTask, 'current'):
            to_xml(doc, execution_revision=1)

    def test_native_run_requires_motion_readiness_and_rejects_simulation(self):
        with tempfile.TemporaryDirectory() as scratch:
            store = TaskStore(scratch)
            doc = mtc_task()
            doc['root']['params']['operation'] = 'run'
            doc['root'] = {'id': 'sequence', 'type': 'Sequence', 'label': '', 'params': {},
                           'children': [doc['root'], {'id': 'wait', 'type': 'Wait', 'label': '',
                                                     'params': {'seconds': 0}, 'children': []}]}
            store.save('demo', doc, None)
            runtime = Runtime()
            runtime.health = lambda: {'mode': 'planning', 'connected': True, 'ready': False,
                                      'native_plan_ready': True, 'message': 'Motor torque is disabled.'}
            controller = RunController(store, runtime)
            with self.assertRaisesRegex(Conflict, 'Motor torque'):
                controller.start('demo', 1, 'planning')
            self.assertFalse(hasattr(runtime, 'args'))
            runtime.health = lambda: {'mode': 'simulation', 'connected': True, 'ready': True,
                                      'native_plan_ready': True}
            with self.assertRaisesRegex(Conflict, 'simulation'):
                controller.start('demo', 1, 'simulation')
            self.assertFalse(hasattr(runtime, 'args'))
            runtime.health = lambda: {'mode': 'planning', 'connected': True, 'ready': True,
                                      'native_plan_ready': True}
            run = controller.start('demo', 1, 'planning')
            self.assertFalse(run['plan_only'])
            node = ET.fromstring(runtime.args[1]).find('.//MtcTask')
            self.assertEqual(node.get('operation'), 'run')

    def test_visual_move_to_round_trips_and_requires_one_backend(self):
        for backend in ('graspnet', 'yolo_obb', 'yolo_foundationpose'):
            with self.subTest(backend=backend):
                doc = mtc_task()
                graph = doc['root']['params']['mtc_task']
                graph['nodes'] = [
                    {'id': 'current', 'type': 'FixedState', 'name': 'Current', 'params': {'state': 'current'}},
                    {'id': 'approach', 'type': 'MoveTo', 'name': 'Approach',
                     'params': {'backend': backend, 'target': 'pregrasp', 'solver': 'ompl'}},
                    {'id': 'grasp', 'type': 'MoveTo', 'name': 'Grasp',
                     'params': {'backend': backend, 'target': 'grasp', 'solver': 'cartesian'}},
                ]
                graph['edges'] = [{'from': 'current', 'to': 'approach'}, {'from': 'approach', 'to': 'grasp'}]
                decoded = from_xml(to_xml(doc, execution_revision=1))['root']['params']['mtc_task']
                self.assertEqual(decoded['nodes'], graph['nodes'])
                graph['nodes'][1]['params']['backend'] = (
                    'yolo_foundationpose' if backend == 'yolo_obb' else 'yolo_obb')
                self.assertIs(validate(doc), doc)
                with self.assertRaisesRegex(InvalidTask, 'one vision backend'):
                    to_xml(doc, execution_revision=1)

    def test_scene_relative_move_to_round_trips(self):
        doc = mtc_task()
        graph = doc['root']['params']['mtc_task']
        params = {'object': 'fixture', 'xyz_m': [.14, -.2, .25], 'quaternion_xyzw': [0, 0, 0, 1],
                  'solver': 'ompl', 'keepouts': [{'object': 'guard', 'xyz_m': [0, -.3, .1], 'size_m': [.2]*3}]}
        graph.update(nodes=[graph['nodes'][-1], {'id': 'goal', 'type': 'MoveTo', 'name': 'View', 'params': params}],
                     edges=[{'from':'current', 'to':'goal'}])
        self.assertEqual(from_xml(to_xml(doc, execution_revision=1))['root']['params']['mtc_task']['nodes'][1]['params'], params)
        for overrides in ({'object':''}, {'xyz_m':[1,2]}, {'xyz_m':[True,0,0]}, {'xyz_m':[11,0,0]},
                          {'quaternion_xyzw':[0,0,0,0]}, {'solver':'cartesian'}, {'keepouts':[{}]},
                          {'keepouts':[dict(params['keepouts'][0], size_m=[.1, 0, .1])]}):
            with self.subTest(overrides=overrides), self.assertRaises(InvalidTask):
                graph['nodes'][1]['params'] = {**params, **overrides}
                validate(doc)

    def test_draft_can_be_saved_and_imported_but_cannot_be_dispatched(self):
        doc = mtc_task()
        graph = doc['root']['params']['mtc_task']
        graph.update(nodes=[], edges=[], layout={})
        with tempfile.TemporaryDirectory() as scratch:
            store = TaskStore(scratch)
            store.save('demo', doc, None)
            self.assertEqual(store.get('demo')['task'], doc)
        self.assertEqual(from_xml(to_xml(doc))['root']['params']['mtc_task'], graph)
        with self.assertRaisesRegex(InvalidTask, 'Connect'):
            to_xml(doc, execution_revision=1)

    def test_execution_graph_follows_edges_and_round_trips(self):
        doc = mtc_task()
        wire = to_xml(doc, execution_revision=1)
        node = ET.fromstring(wire).find('.//MtcTask')
        self.assertEqual(set(node.attrib), {'name', 'mtc_task_spec', 'operation', 'velocity', 'acceleration'})
        graph = copy.deepcopy(doc['root']['params']['mtc_task'])
        graph['layout'] = {}
        self.assertEqual(from_xml(wire)['root']['params']['mtc_task'], graph)
        doc['root']['params']['mtc_task']['edges'].pop()
        self.assertIs(validate(doc), doc)
        with self.assertRaisesRegex(InvalidTask, 'Connect'):
            to_xml(doc, execution_revision=1)

    def test_rejects_cycles_unknown_links_and_nonfinite_relative_motion(self):
        for edge in ({'from': 'goal', 'to': 'current'}, {'from': 'goal', 'to': 'absent'},
                     {'from': 'current', 'to': 'goal'}):
            with self.subTest(edge=edge):
                doc = mtc_task()
                doc['root']['params']['mtc_task']['edges'].append(edge)
                with self.assertRaises(InvalidTask):
                    validate(doc)
        doc = mtc_task()
        graph = doc['root']['params']['mtc_task']
        graph['nodes'][0].update(type='MoveRelative', params={'frame': 'tool', 'axis': 'z', 'distance_m': float('inf')})
        with self.assertRaises(InvalidTask):
            validate(doc)

    def test_uses_native_readiness_without_transfer_worker_or_motor_torque(self):
        with tempfile.TemporaryDirectory() as scratch:
            store = TaskStore(scratch)
            store.save('demo', mtc_task(), None)
            runtime = Runtime()
            runtime.health = lambda: {'mode': 'planning', 'connected': True, 'ready': False,
                                      'plan_ready': False, 'native_plan_ready': True}
            controller = RunController(store, runtime)
            run = controller.start('demo', 1, 'planning')
            self.assertTrue(run['plan_only'])
            self.assertIn('MtcTask', runtime.args[1])
            runtime.done('SUCCEEDED', '')
            doc = store.get('demo')['task']
            doc['root'] = {'id': 'sequence', 'type': 'Sequence', 'label': '', 'params': {}, 'children': [doc['root'],
                           {'id': 'gripper', 'type': 'Gripper', 'label': '', 'params': {'arm': 'right', 'command': 'open'}, 'children': []}]}
            store.save('demo', doc, 1)
            with self.assertRaises(Conflict):
                controller.start('demo', 2, 'planning')


class StandaloneMtcHTTPTests(unittest.TestCase):
    setUp = test_server.ServerTests.setUp
    tearDown = test_server.ServerTests.tearDown
    req = test_server.ServerTests.req
    token = test_server.ServerTests.token

    def test_native_run_api_requires_real_motion_readiness(self):
        doc = mtc_task()
        doc['root']['params'].update(operation='run', velocity=.2, acceleration=.3)
        headers = {'X-Rebot-Token': self.token()}
        self.assertEqual(self.req('PUT', '/api/tasks/demo', {'task': doc, 'revision': None}, headers)[0], 200)
        self.rt.health = lambda: {'mode': 'planning', 'connected': True, 'ready': False,
                                  'native_plan_ready': True, 'message': 'Motor torque is disabled.'}
        status, result = self.req('POST', '/api/runs',
                                  {'task_id': 'demo', 'revision': 1, 'mode': 'planning'}, headers)
        self.assertEqual(status, 409)
        self.assertIn('Motor torque', result['error'])
        self.assertFalse(hasattr(self.rt, 'args'))
        self.rt.health = lambda: {'mode': 'planning', 'connected': True, 'ready': True,
                                  'native_plan_ready': True}
        status, result = self.req('POST', '/api/runs',
                                  {'task_id': 'demo', 'revision': 1, 'mode': 'planning'}, headers)
        self.assertEqual(status, 200, result)
        self.assertFalse(result['plan_only'])
        node = ET.fromstring(self.rt.args[1]).find('.//MtcTask')
        self.assertEqual(node.get('operation'), 'run')
        self.assertEqual(node.get('velocity'), '0.2')
        self.assertEqual(node.get('acceleration'), '0.3')

    def test_blank_draft_exports_but_validate_requires_a_connected_plan(self):
        doc = mtc_task()
        doc['root']['params']['mtc_task'].update(nodes=[], edges=[], layout={})
        headers = {'X-Rebot-Token': self.token()}
        status, stored = self.req('PUT', '/api/tasks/demo', {'task': doc, 'revision': None}, headers)
        self.assertEqual(status, 200, stored)
        status, result = self.req('POST', '/api/validate', {'task': doc}, headers)
        self.assertEqual(status, 200)
        self.assertFalse(result['valid'])
        self.assertEqual(result['errors'][0]['node_id'], 'native_plan')
        status, result = self.req('POST', '/api/validate', {'task': doc, 'draft': True}, headers)
        self.assertEqual(status, 200)
        self.assertTrue(result['valid'])
        self.assertEqual(from_xml(result['xml'])['root']['params'],
                         {**doc['root']['params'], 'operation': 'plan', 'velocity': .1, 'acceleration': .1})
