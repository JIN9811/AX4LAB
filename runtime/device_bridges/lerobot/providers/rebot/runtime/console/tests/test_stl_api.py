"""Exercise the loopback HTTP service and ROS adapter without starting a worker."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import socket
import struct
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from rebot_tasks.connector import ConnectorUnavailable
from rebot_tasks.store import Conflict
from rebot_tasks.stl_library import StlLibrary
import test_server
from test_recovery_ros import load_adapter, Service, Transport


STLS = '/api/grasp/stls'
NAME = '시험 모델.stl'
STL_ID = 'a' * 64
ITEM = {'id': STL_ID, 'name': NAME, 'size_bytes': 284, 'triangles': 4,
        'dimensions_m': [0.01, 0.02, 0.03], 'scale_to_m': 0.001, 'sha256': 'b' * 64}


def tetrahedron():
    a, b, c, d = (0, 0, 0), (10, 0, 0), (0, 20, 0), (0, 0, 30)
    faces = [(a, c, b), (a, b, d), (a, d, c), (b, c, d)]
    return bytes(80) + struct.pack('<I', 4) + b''.join(
        struct.pack('<12fH', 0, 0, 0, *p, *q, *r, 0) for p, q, r in faces)


class StlHttpTests(unittest.TestCase):
    req = test_server.ServerTests.req
    token = test_server.ServerTests.token
    tearDown = test_server.ServerTests.tearDown

    def setUp(self):
        test_server.ServerTests.setUp(self)
        self.auth = {'X-Rebot-Token': self.token()}
        self.upload_path = STLS + '?' + urlencode({'name': NAME, 'scale_to_m': '0.001'})

    def raw(self, payload, headers, path=None, *, early_eof=False):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            conn.putrequest('POST', path or self.upload_path)
            for name, value in headers:
                conn.putheader(name, value)
            conn.endheaders(payload)
            if early_eof:
                conn.sock.shutdown(socket.SHUT_WR)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def upload(self):
        payload = tetrahedron()
        code, result = self.raw(payload, [*self.auth.items(), ('Content-Type', 'model/stl'),
                                          ('Content-Length', str(len(payload)))])
        self.assertEqual(code, 201, result)
        return result

    def test_upload_returns_metadata_and_delete_removes_inactive_mesh(self):
        item = self.upload()
        self.assertEqual(item['name'], NAME)
        self.assertEqual(item['triangles'], 4)
        self.assertEqual(item['dimensions_m'], [.01, .02, .03])
        self.assertEqual(self.req('GET', STLS), (200, {'active_id': None, 'items': [item]}))
        target = STLS + '/' + item['id']
        self.assertEqual(self.req('DELETE', target, headers=self.auth), (200, {'deleted': item['id']}))
        self.assertEqual(self.req('DELETE', target, headers=self.auth)[0], 404)
        self.assertEqual(self.req('GET', STLS)[1], {'active_id': None, 'items': []})

    def test_upload_enforces_raw_length_and_media_type(self):
        for headers, code in [
            ([], 411), ([('Content-Length', '')], 400), ([('Content-Length', '-1')], 400),
            ([('Content-Length', '+1')], 400), ([('Content-Length', '1'), ('Content-Length', '1')], 400),
            ([('Content-Length', str(64 * 1024 * 1024 + 1))], 413),
            ([('Transfer-Encoding', 'chunked'), ('Content-Length', '0')], 400),
        ]:
            with self.subTest(headers=headers):
                status, _ = self.raw(b'', [*self.auth.items(), ('Content-Type', 'model/stl'), *headers])
                self.assertEqual(status, code)
        status, _ = self.raw(b'x', [*self.auth.items(), ('Content-Type', 'model/stl'),
                                    ('Content-Length', '8')], early_eof=True)
        self.assertEqual(status, 400)
        self.assertEqual(self.raw(b'{}', [*self.auth.items(), ('Content-Type', 'application/json'),
                                          ('Content-Length', '2')])[0], 415)

    def test_upload_rejects_bad_or_ambiguous_metadata_and_invalid_mesh(self):
        payload = tetrahedron()
        headers = [*self.auth.items(), ('Content-Type', 'application/octet-stream'),
                   ('Content-Length', str(len(payload)))]
        for query in ('name=q.stl', 'scale_to_m=1', 'name=q.stl&scale_to_m=nan',
                      'name=q.stl&scale_to_m=0', 'name=a.stl&name=b.stl&scale_to_m=1',
                      'name=q.stl&scale_to_m=1&unknown=x'):
            with self.subTest(query=query):
                self.assertEqual(self.raw(payload, headers, STLS + '?' + query)[0], 400)
        self.assertEqual(self.raw(b'not a mesh', [*self.auth.items(), ('Content-Type', 'model/stl'),
                                                  ('Content-Length', '10')])[0], 400)
        self.assertEqual(self.req('GET', STLS)[1]['items'], [])

    def test_mutations_share_session_and_origin_checks(self):
        target = STLS + '/' + STL_ID
        for method, path in [('POST', self.upload_path), ('POST', target + '/apply'), ('DELETE', target)]:
            for headers in ({}, {**self.auth, 'Origin': 'https://other.example'}):
                with self.subTest(method=method, headers=headers):
                    self.assertEqual(self.req(method, path, headers=headers)[0], 403)

    def test_apply_requires_idle_workflow_and_forwards_only_an_id(self):
        item = self.upload()
        ident = item['id']
        target = STLS + '/' + ident + '/apply'
        applied = {'active_id': ident, 'item': item}
        calls = []
        self.rt.apply_grasp_stl = lambda value: calls.append(value) or applied
        self.assertEqual(self.req('POST', target, {'path': '/tmp/other.stl'}, self.auth)[0], 400)
        with patch.object(self.runs, 'current', return_value={'status': 'RUNNING'}):
            self.assertEqual(self.req('POST', target, {}, self.auth)[0], 409)
        self.assertEqual(calls, [])
        self.assertEqual(self.req('POST', target, {}, self.auth), (200, applied))
        self.assertEqual(calls, [ident])
        # Only the search worker commits the selection, this test worker did not.
        self.assertIsNone(self.req('GET', STLS)[1]['active_id'])

    def test_delete_tracks_worker_selection_and_offline_apply_preserves_it(self):
        item = self.upload()
        target = STLS + '/' + item['id']
        with StlLibrary(self.store.path / 'stls').applying(item['id']):
            pass
        def offline(ident):
            raise ConnectorUnavailable('search worker offline')
        self.rt.apply_grasp_stl = offline
        self.assertEqual(self.req('POST', target + '/apply', {}, self.auth),
                         (503, {'error': 'search worker offline'}))
        self.assertEqual(self.req('DELETE', target, headers=self.auth)[0], 409)
        self.assertEqual(self.req('GET', STLS)[1]['active_id'], item['id'])

    def test_concurrent_workflow_start_and_reapply_rejected_while_waiting_for_worker(self):
        item = self.upload()
        entered, finish = threading.Event(), threading.Event()

        def apply(ident):
            entered.set()
            finish.wait(4)
            return {'active_id': ident, 'item': item}

        self.rt.apply_grasp_stl = apply
        target = STLS + '/' + item['id'] + '/apply'
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.req, 'POST', target, {}, self.auth)
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.req('GET', '/api/status')[0], 200)
                self.assertEqual(self.req('POST', target, {}, self.auth)[0], 409)
                self.assertEqual(self.req('POST', '/api/runs', {
                    'task_id': 'demo', 'revision': 1, 'mode': 'simulation'
                }, self.auth)[0], 409)
            finally:
                finish.set()
            self.assertEqual(pending.result()[0], 200)


class StlRosTests(unittest.TestCase):
    def setUp(self):
        self.module = load_adapter()
        self.runtime = self.module.RosRuntime.__new__(self.module.RosRuntime)
        self.assertTrue(hasattr(self.runtime, 'apply_grasp_stl'), 'Missing ROS STL apply operation.')
        self.runtime.mode = 'planning'
        self.runtime.lock = threading.RLock()
        self.runtime.stl_pending = None
        self.client = Transport()
        self.client.srv_type = Service
        self.runtime.stl_client = self.client

        def parameter(name, value):
            return SimpleNamespace(to_parameter_msg=lambda: (name, value))

        self.module.Parameter = parameter

    def reply(self, successful, details):
        self.client.future.set_result(SimpleNamespace(result=SimpleNamespace(
            successful=successful, reason=json.dumps(details))))

    def test_typed_request_and_acknowledgement_must_match_selected_id(self):
        self.reply(True, {'active_id': STL_ID, 'item': ITEM})
        self.assertEqual(self.runtime.apply_grasp_stl(STL_ID), {'active_id': STL_ID, 'item': ITEM})
        self.assertEqual(self.client.requests[0].parameters, [('stl_id', STL_ID)])
        with self.assertRaises(ConnectorUnavailable):
            self.runtime.apply_grasp_stl('c' * 64)

    def test_worker_rejections_surface_as_http_domain_errors(self):
        for code, exc in [(409, Conflict), (404, FileNotFoundError), (400, ValueError), (503, ConnectorUnavailable)]:
            with self.subTest(code=code):
                self.client = Transport()
                self.client.srv_type = Service
                self.runtime.stl_client = self.client
                self.reply(False, {'code': code, 'error': 'worker detail'})
                with self.assertRaisesRegex(exc, 'worker detail'):
                    self.runtime.apply_grasp_stl(STL_ID)

    def test_unavailable_service_or_simulation_does_not_dispatch(self):
        for mode, ready in [('simulation', True), ('planning', False)]:
            self.runtime.mode = mode
            self.client.ready = ready
            with self.assertRaises(ConnectorUnavailable):
                self.runtime.apply_grasp_stl(STL_ID)
        self.assertEqual(self.client.requests, [])

    def test_worker_disconnect_clears_lost_request_for_reconnected_worker(self):
        with patch.object(self.module, 'GRASP_MODEL_ACK_TIMEOUT', .001):
            with self.assertRaises(ConnectorUnavailable):
                self.runtime.apply_grasp_stl(STL_ID)
        self.client.ready = False
        with self.assertRaises(ConnectorUnavailable):
            self.runtime.apply_grasp_stl(STL_ID)
        self.client = Transport()
        self.client.srv_type = Service
        self.runtime.stl_client = self.client
        self.reply(True, {'active_id': STL_ID, 'item': ITEM})
        self.assertEqual(self.runtime.apply_grasp_stl(STL_ID)['active_id'], STL_ID)

    def test_timeout_reports_uncertain_result_without_retry(self):
        with patch.object(self.module, 'GRASP_MODEL_ACK_TIMEOUT', .01):
            with self.assertRaises(ConnectorUnavailable):
                self.runtime.apply_grasp_stl(STL_ID)
            with self.assertRaises(Conflict):
                self.runtime.apply_grasp_stl(STL_ID)
        self.assertEqual(len(self.client.requests), 1)
        self.runtime.info = {'mode': 'planning', 'ready': True, 'busy': False}
        self.runtime.action = SimpleNamespace(server_is_ready=lambda: True)
        self.runtime.info_time = time.monotonic()
        self.assertFalse(self.runtime.health()['ready'])
        self.reply(True, {'active_id': STL_ID, 'item': ITEM})
        self.assertTrue(self.runtime.health()['ready'])
