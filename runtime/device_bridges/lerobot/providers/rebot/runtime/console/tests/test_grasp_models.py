import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

from rebot_tasks.connector import ConnectorUnavailable
from rebot_tasks.store import Conflict
from test_recovery_ros import load_adapter, Service, Transport
import test_server


BASE = '/api/grasp/models'
BACKENDS = {'graspnet': ['graspnet'], 'yolo_obb': ['yolo'],
            'yolo_foundationpose': ['yolo', 'foundationpose']}
NAMES = ('graspnet', 'yolo', 'foundationpose')


def snapshot(state):
    # An earlier worker only reports models for its active backend.
    return {'backend': 'yolo_obb', 'state': state, 'error': '',
            'models': {'yolo': {'loaded': state == 'ready', 'pid': 17 if state == 'ready' else None}}}


def partial_snapshot():
    return {'backend': 'yolo_foundationpose', 'state': 'partial', 'error': '',
            'models': {'graspnet': {'loaded': False, 'pid': None, 'version': None},
                       'yolo': {'loaded': True, 'pid': 17, 'version': '1.2.3'},
                       'foundationpose': {'loaded': False, 'pid': None, 'version': None}},
            'backends': BACKENDS}


class GraspModelBridgeTests(unittest.TestCase):
    def setUp(self):
        self.module = load_adapter()
        self.rt = self.module.RosRuntime.__new__(self.module.RosRuntime)
        self.rt.lock = threading.RLock()
        self.rt.mode = 'planning'
        paths = ['load', 'unload', 'status', *(f'backend/{backend}' for backend in BACKENDS),
                 *(f'{name}/{op}' for name in NAMES for op in ('load', 'unload'))]
        self.rt.grasp_model_clients = {path: Transport() for path in paths}

    def reply(self, op, value, success=True):
        self.rt.grasp_model_clients[op].future.set_result(
            SimpleNamespace(success=success, message=json.dumps(value)))

    def test_terminal_state_and_read_only_status_of_legacy_worker(self):
        self.reply('status', snapshot('unloaded'))
        self.assertEqual(self.rt.grasp_model_status(), {**snapshot('unloaded'), 'available': True})
        for op, expected in [('load', 'ready'), ('unload', 'unloaded')]:
            self.reply(op, snapshot(expected))
            self.assertEqual(self.rt.change_grasp_model(op)['state'], expected)
            self.assertEqual(len(self.rt.grasp_model_clients[op].requests), 1)

    def test_status_preserves_versions_and_dependencies_for_partial_backend(self):
        value = partial_snapshot()
        self.reply('status', value)
        self.assertEqual(self.rt.grasp_model_status(), {**value, 'available': True})

    def test_individual_and_backend_changes_check_only_their_requested_target(self):
        value = partial_snapshot()
        for operation in ('yolo/load', 'foundationpose/unload', 'backend/yolo_foundationpose'):
            with self.subTest(operation=operation):
                self.reply(operation, value)
                self.assertEqual(self.rt.change_grasp_model(operation), {**value, 'available': True})
        for operation in ('foundationpose/load', 'yolo/unload', 'backend/graspnet'):
            with self.subTest(operation=operation):
                self.reply(operation, value)
                with self.assertRaises(ConnectorUnavailable):
                    self.rt.change_grasp_model(operation)
        value['models'].pop('graspnet')
        value.pop('backends')
        self.reply('graspnet/unload', value)
        with self.assertRaises(ConnectorUnavailable):
            self.rt.change_grasp_model('graspnet/unload')

    def test_rejects_intermediate_response(self):
        self.reply('load', snapshot('loading'))
        with self.assertRaises(ConnectorUnavailable):
            self.rt.change_grasp_model('load')

    def test_timeout_blocks_workflows_and_changes_until_late_response(self):
        self.rt.info = {'mode': 'planning', 'ready': True, 'busy': False}
        self.rt.info_time = time.monotonic()
        self.rt.action = SimpleNamespace(server_is_ready=lambda: True)
        self.reply('status', partial_snapshot())
        with patch.object(self.module, 'GRASP_MODEL_ACK_TIMEOUT', .001), self.assertRaises(ConnectorUnavailable):
            self.rt.change_grasp_model('yolo/load')
        self.assertFalse(self.rt.grasp_model_clients['yolo/load'].future.cancelled())
        self.assertFalse(self.rt.health()['ready'])
        self.assertTrue(self.rt.grasp_model_status()['available'])
        with self.assertRaises(Conflict):
            self.rt.change_grasp_model('backend/yolo_obb')
        self.assertFalse(self.rt.grasp_model_clients['backend/yolo_obb'].requests)
        self.reply('yolo/load', partial_snapshot())
        self.assertTrue(self.rt.health()['ready'])

    def test_no_dispatch_outside_planning_or_without_service(self):
        self.rt.mode = 'simulation'
        self.assertFalse(self.rt.grasp_model_status()['available'])
        for op in ('load', 'yolo/load', 'backend/graspnet'):
            with self.assertRaises(ConnectorUnavailable):
                self.rt.change_grasp_model(op)
        self.rt.mode = 'planning'
        self.rt.grasp_model_clients['yolo/load'].ready = False
        with self.assertRaises(ConnectorUnavailable):
            self.rt.change_grasp_model('yolo/load')
        self.assertFalse(self.rt.grasp_model_clients['yolo/load'].requests)

    def test_stl_timeout_and_model_timeout_share_the_same_runtime_reservation(self):
        self.module.Parameter = lambda name, value: SimpleNamespace(to_parameter_msg=lambda: (name, value))
        self.rt.stl_client = Transport()
        self.rt.stl_client.srv_type = Service
        with patch.object(self.module, 'GRASP_MODEL_ACK_TIMEOUT', .001):
            with self.assertRaises(ConnectorUnavailable):
                self.rt.apply_grasp_stl('a' * 64)
            with self.assertRaises(Conflict):
                self.rt.change_grasp_model('graspnet/unload')
            self.assertFalse(self.rt.grasp_model_clients['graspnet/unload'].requests)
            self.rt.stl_client.future.set_result(SimpleNamespace())
            with self.assertRaises(ConnectorUnavailable):
                self.rt.change_grasp_model('graspnet/unload')
            with self.assertRaises(Conflict):
                self.rt.apply_grasp_stl('b' * 64)
        self.assertEqual(len(self.rt.stl_client.requests), 1)
        self.rt.grasp_model_clients['graspnet/unload'].ready = False
        self.reply('backend/yolo_foundationpose', partial_snapshot())
        self.assertEqual(self.rt.change_grasp_model('backend/yolo_foundationpose')['state'], 'partial')


class GraspModelHTTPTests(unittest.TestCase):
    setUp = test_server.ServerTests.setUp
    tearDown = test_server.ServerTests.tearDown
    req = test_server.ServerTests.req
    token = test_server.ServerTests.token

    def test_status_and_validated_routes(self):
        calls = []
        value = {**partial_snapshot(), 'available': True}
        self.rt.grasp_model_status = lambda: value
        self.rt.change_grasp_model = lambda op: calls.append(op) or value
        self.assertEqual(self.req('GET', BASE + '/status'), (200, value))
        header = {'X-Rebot-Token': self.token()}
        for op, data, suffix in [('load', {}, 'load'), ('unload', {}, 'unload'),
                                 *((f'{name}/{op}', {}, f'{name}/{op}') for name in NAMES
                                   for op in ('load', 'unload')),
                                 *(('backend', {'backend': b}, f'backend/{b}') for b in BACKENDS)]:
            with self.subTest(op=op, data=data):
                self.assertEqual(self.req('POST', BASE + '/' + op, data)[0], 403)
                with patch.object(self.runs, 'current', return_value={'status': 'RUNNING'}):
                    self.assertEqual(self.req('POST', BASE + '/' + op, data, header)[0], 409)
                self.assertEqual(self.req('POST', BASE + '/' + op, data, header), (200, value))
                self.assertEqual(calls, [suffix])
                calls.clear()

        for op, data, code in [('load', {'backend': 'other'}, 400), ('yolo/unload', {'force': True}, 400),
                               ('backend', {}, 400), ('backend', {'backend': []}, 400),
                               ('backend', {'backend': 'other'}, 400), ('backend', {'backend': 'graspnet', 'x': 1}, 400),
                               ('other/load', {}, 404), ('backend/graspnet', {}, 404), ('yolo/other', {}, 404)]:
            with self.subTest(op=op, data=data):
                self.assertEqual(self.req('POST', BASE + '/' + op, data, header)[0], code)
        self.assertFalse(calls)

    def test_model_change_reserves_workflow_start_and_stl_apply(self):
        entered, finish = threading.Event(), threading.Event()

        def change(op):
            entered.set()
            finish.wait(4)
            return partial_snapshot()

        self.rt.change_grasp_model = change
        header = {'X-Rebot-Token': self.token()}
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.req, 'POST', BASE + '/yolo/load', {}, header)
            try:
                self.assertTrue(entered.wait(2))
                for path, body in [(BASE + '/backend', {'backend': 'yolo_obb'}),
                                   ('/api/grasp/stls/' + 'a' * 64 + '/apply', {}),
                                   ('/api/runs', {'task_id': 'demo', 'revision': 1, 'mode': 'simulation'})]:
                    self.assertEqual(self.req('POST', path, body, header)[0], 409)
            finally:
                finish.set()
            self.assertEqual(pending.result()[0], 200)
