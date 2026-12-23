import json
import threading
import time
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from rebot_tasks.mtc_graph import PLANNER, SCHEMA, load_transfer_graph
from rebot_tasks.model import InvalidTask, from_xml, to_xml, validate
from rebot_tasks.mtc_spec import decode_spec, encode_spec
from rebot_tasks.store import Conflict
from test_recovery_ros import Transport, load_adapter
import test_server


TRANSFER = {'job_id': 'transfer_1', 'project_id': 'transfer-task', 'revision': 2,
            'side': 'auto', 'source': 'table', 'destination': 'printer_left', 'operation': 'run'}
GRAPH = {'schema': SCHEMA, 'stages': [
    {'id': 'task', 'name': 'GraspNet transfer', 'type': 'Task', 'parent': None},
    {'id': 'scene', 'name': 'Measured scene', 'type': 'FixedState', 'parent': 'task'},
    {'id': 'move', 'name': 'Move to pregrasp', 'type': 'MoveTo', 'parent': 'task', 'solver': 'OMPL'},
]}
EDITABLE = {'strategy': 'alternatives', 'branches': [{'id': 'custom', 'name': '다른 후보', 'stages': [
    {'id': 'approach', 'name': '접근 준비', 'target': 'pregrasp', 'solver': 'cartesian'},
]}]}
FACE_SEQUENCE = (
    ('pregrasp', 'seeded_ompl'), ('grasp', 'cartesian'), ('close', 'joint'), 'attach',
    ('lift', 'cartesian'), 'restore_source_collision', ('carry', 'seeded_ompl'),
    ('hover', 'cartesian'), ('place', 'cartesian'), ('open', 'joint'), 'detach',
    ('retreat', 'cartesian'), ('home', 'ompl'),
)


def face_transfer_spec():
    stages = []
    for index, step in enumerate(FACE_SEQUENCE):
        fields = {'action': step} if isinstance(step, str) else {'target': step[0], 'solver': step[1]}
        stages.append({'id': f'stage-{index}', 'name': f'이송 단계 {index}', **fields})
    return {'strategy': 'fallbacks', 'grasp_profile': 'specimen_faces',
            'branches': [{'id': 'candidate', 'name': 'UTM 시편 이송', 'stages': stages}]}


class FaceTransferSpecTests(unittest.TestCase):
    def test_successful_procedure_round_trips_for_physical_transfer(self):
        spec = face_transfer_spec()
        self.assertEqual(decode_spec(encode_spec(spec, physical=True), physical=True), spec)

    def test_utm_procedure_accepts_both_arms_and_auto_but_requires_the_same_route(self):
        task = {'schema_version': 1, 'id': 'utm', 'name': 'UTM', 'description': '', 'layout': {},
                'root': {'id': 'transfer', 'type': 'MtcTransfer', 'label': 'Transfer', 'children': [],
                         'params': {'arm': 'auto', 'source': 'table', 'destination': 'utm_platen',
                                    'operation': 'run', 'mtc': face_transfer_spec()}}}
        params = task['root']['params']
        for arm in ('left', 'right', 'auto'):
            with self.subTest(arm=arm):
                params['arm'] = arm
                self.assertEqual(from_xml(to_xml(task))['root']['params'], params)
        params['destination'] = 'scale_pan'
        with self.assertRaisesRegex(InvalidTask, 'from table to UTM'):
            validate(task)

    def test_reordered_procedure_can_only_be_planned(self):
        spec = face_transfer_spec()
        stages = spec['branches'][0]['stages']
        stages[7], stages[8] = stages[8], stages[7]
        self.assertEqual(decode_spec(encode_spec(spec)), spec)
        with self.assertRaisesRegex(ValueError, 'Plan only'):
            encode_spec(spec, physical=True)

    def test_changing_calibrated_solver_requires_plan_only(self):
        spec = face_transfer_spec()
        spec['branches'][0]['stages'][0]['solver'] = 'ompl'
        self.assertEqual(decode_spec(encode_spec(spec)), spec)
        with self.assertRaisesRegex(ValueError, 'Plan only'):
            encode_spec(spec, physical=True)

    def test_new_solver_is_restricted_to_face_pregrasp_and_carry(self):
        generic = deepcopy(EDITABLE)
        generic['branches'][0]['stages'][0]['solver'] = 'seeded_ompl'
        with self.assertRaisesRegex(ValueError, 'solver does not support'):
            encode_spec(generic)
        spec = face_transfer_spec()
        stages = spec['branches'][0]['stages']
        stages[7]['solver'] = 'seeded_ompl'
        with self.assertRaisesRegex(ValueError, 'solver does not support'):
            encode_spec(spec)
        stages[7]['solver'] = 'cartesian'
        stages[-1]['solver'] = 'cartesian'
        with self.assertRaisesRegex(ValueError, 'solver does not support'):
            encode_spec(spec)


class TransferHTTPTests(unittest.TestCase):
    setUp = test_server.ServerTests.setUp
    tearDown = test_server.ServerTests.tearDown
    req = test_server.ServerTests.req
    token = test_server.ServerTests.token

    def test_standalone_project_routes_are_retired_and_existing_files_are_preserved(self):
        old_dir = self.store.path / 'mtc_projects'
        old_dir.mkdir()
        old_file = old_dir / 'transfer-task.json'
        original = {'project': {'id': 'transfer-task', 'name': 'Transfer', 'arm': 'auto',
                                'source': 'table', 'destination': 'printer_left'},
                    'revision': 2, 'updated_at': '2026-11-30T00:00:00+00:00'}
        old_file.write_text(json.dumps(original))
        paths = '/api/mtc/projects', '/api/mtc/projects/transfer-task'
        for path in paths:
            self.assertEqual(self.req('GET', path)[0], 404)
        headers = {'X-Rebot-Token': self.token()}
        self.assertEqual(self.req('PUT', paths[1], {'project': original['project'], 'revision': 2}, headers)[0], 404)
        for operation in ('plan', 'run'):
            self.assertEqual(self.req('POST', f'{paths[1]}/{operation}', {'revision': 2}, headers)[0], 404)
        self.assertEqual(json.loads(old_file.read_text()), original)

    def test_transfer_status_is_read_only(self):
        status = {**TRANSFER, 'phase': 'CARRY', 'busy': True, 'assigned_side': 'left'}
        self.rt.mtc_transfer_status = lambda: status
        self.assertEqual(self.req('GET', '/api/mtc/status'), (200, status))
        self.assertEqual(self.req('POST', '/api/mtc/status', {}, {'X-Rebot-Token': self.token()})[0], 404)

    def test_transfer_graph_exports_native_description(self):
        route = '/api/mtc/transfer-graph'
        load_transfer_graph.cache_clear()
        self.addCleanup(load_transfer_graph.cache_clear)
        definition = {**GRAPH, 'editable': EDITABLE}
        with patch('rebot_tasks.mtc_graph.subprocess.run', return_value=SimpleNamespace(stdout=json.dumps(definition))) as describe:
            self.assertEqual(self.req('GET', route), (200, definition))
            self.assertEqual(self.req('GET', route), (200, definition))
        describe.assert_called_once_with([PLANNER, '--describe-transfer'], check=True,
                                         capture_output=True, text=True, timeout=3)

    def test_authored_rules_are_revisioned_and_round_trip_through_execution_xml(self):
        task = {'schema_version': 1, 'id': 'studio', 'name': 'Studio', 'description': '', 'layout': {},
                'root': {'id': 'transfer', 'type': 'MtcTransfer', 'label': 'Transfer', 'children': [],
                         'params': {'arm': 'auto', 'source': 'table', 'destination': 'utm_platen',
                                    'operation': 'plan', 'mtc': EDITABLE}}}
        code, saved = self.req('PUT', '/api/tasks/studio', {'task': task, 'revision': None},
                               {'X-Rebot-Token': self.token()})
        self.assertEqual(code, 200, saved)
        self.assertEqual(self.req('GET', '/api/tasks/studio')[1]['task']['root']['params']['mtc'], EDITABLE)
        xml = to_xml(saved['task'], execution_revision=saved['revision'])
        self.assertIn('mtc_spec=', xml)
        self.assertEqual(from_xml(xml)['root']['params'], task['root']['params'])
        task['root']['params']['operation'] = 'run'
        with self.assertRaisesRegex(InvalidTask, 'Plan only'):
            validate(task)


class TransferROSTests(unittest.TestCase):
    def test_acquisition_uses_release_aware_service_not_manual_reset(self):
        self.observe()
        self.rt.requests = {}
        self.rt.specimen_reset_client = Transport()
        self.rt.prepare_pick_client = Transport()
        self.rt.prepare_pick_client.future.set_result(SimpleNamespace(success=False,message='Still attached'))
        with self.assertRaisesRegex(Conflict,'Still attached'):
            self.rt.prepare_pick()
        self.assertFalse(self.rt.specimen_reset_client.requests)

    def test_live_tracking_only_belongs_to_a_fresh_worker(self):
        tracking=dict(state='held',link='left_tcp',enabled=True,epoch='789')
        self.rt._mtc_status_message(SimpleNamespace(data=json.dumps(dict(timestamp=time.time(),busy=False,
            mtc_transfer=dict(phase='IDLE',busy=False),specimen_tracking=tracking))))
        self.assertEqual(self.rt.mtc_transfer_status()['specimen_tracking'],tracking)
        self.rt._mtc_heartbeat['received']-=30
        self.assertNotIn('specimen_tracking',self.rt.mtc_transfer_status())

    def test_live_tracking_drops_expired_centers_before_heartbeat_expires(self):
        tracking=dict(state='searching',link=None,enabled=True,epoch='789',observed_at=time.time()-2.,
                      frame='world',targets={'utm_platen':[-.28,.01,.104]})
        self.rt._mtc_status_message(SimpleNamespace(data=json.dumps(dict(timestamp=time.time(),busy=False,
            mtc_transfer=dict(phase='IDLE',busy=False),specimen_tracking=tracking))))
        self.assertEqual(self.rt.mtc_transfer_status()['specimen_tracking'],tracking)
        with patch.object(time,'time',return_value=time.time()+1.5):
            self.assertNotIn('targets',self.rt.mtc_transfer_status()['specimen_tracking'])

    def test_worker_recovery_survives_native_restart_and_blocks_ready(self):
        self.observe()
        self.rt._mtc_heartbeat['recovery_required']=True
        state=self.rt.health()
        self.assertTrue(state['recovery_required'])
        self.assertFalse(state['ready']);self.assertFalse(state['plan_ready'])
        self.assertFalse(state['native_plan_ready'])
        self.rt._mtc_heartbeat['recovery_required']=False
        self.assertTrue(self.rt.health()['ready'])

    def setUp(self):
        self.module = load_adapter()
        self.rt = self.module.RosRuntime.__new__(self.module.RosRuntime)
        self.rt.mode = 'planning'
        self.rt.lock = threading.RLock()
        self.rt.info = {'mode': 'planning', 'ready': True, 'busy': False}
        self.rt.info_time = time.monotonic()
        self.rt.action = SimpleNamespace(server_is_ready=lambda: True)
        self.rt.mtc_client = Transport()

    def observe(self, stamp=None, **fields):
        job = {'phase': 'IDLE', 'busy': False, **fields}
        self.rt._mtc_status_message(SimpleNamespace(data=json.dumps({
            'timestamp': time.time() if stamp is None else stamp, 'busy': job['busy'], 'mtc_transfer': job,
        })))

    def test_build_mismatch_blocks_dispatch_before_any_observation_move(self):
        self.observe()
        self.rt.expected_runtime_build = 'a' * 64
        self.rt.info['runtime_build_id'] = 'b' * 64
        state = self.rt.health()
        self.assertTrue(state['connected'])
        for flag in ('ready', 'plan_ready', 'native_plan_ready'):
            self.assertFalse(state[flag])
        self.assertIn('build mismatch', state['message'])
        self.rt.info['runtime_build_id'] = 'a' * 64
        self.assertTrue(self.rt.health()['ready'])

    def test_discovered_worker_reserves_workflow_until_first_fresh_heartbeat(self):
        self.rt.mtc_client.ready = False
        self.assertTrue(self.rt.health()['ready'])
        self.rt.mtc_client.ready = True
        self.assertFalse(self.rt.health()['ready'])
        self.observe()
        self.assertTrue(self.rt.health()['ready'])
        with patch.object(self.module, 'MTC_STATUS_MAX_AGE', 0):
            self.assertFalse(self.rt.health()['ready'])

    def test_active_heartbeat_blocks_workflow_and_stale_or_malformed_terminal_cannot_unlock(self):
        earlier = time.time() - .01
        self.observe(**TRANSFER, phase='CARRY', busy=True, assigned_side='left')
        self.assertFalse(self.rt.health()['ready'])
        self.assertTrue(self.rt.mtc_transfer_status()['busy'])
        self.observe(stamp=earlier, **TRANSFER, phase='DONE')
        self.observe(**{**TRANSFER, 'revision': True}, phase='DONE')
        self.assertFalse(self.rt.health()['ready'])
        self.observe(**TRANSFER, phase='DONE', detail='At destination', assigned_side='left')
        self.assertTrue(self.rt.health()['ready'])
        status = self.rt.mtc_transfer_status()
        self.assertEqual((status['phase'], status['message'], status['busy']), ('DONE', 'At destination', False))
        self.assertEqual((status['project_id'], status['revision'], status['side'], status['assigned_side']),
                         ('transfer-task', 2, 'auto', 'left'))

    def test_worker_disconnect_leaves_observed_active_transfer_unknown_and_blocks_mutations(self):
        self.observe(**TRANSFER, phase='CARRY', busy=True)
        self.rt.mtc_client.ready = False
        status = self.rt.mtc_transfer_status()
        self.assertEqual((status['phase'], status['busy'], status['unknown']), ('UNKNOWN', True, True))
        self.assertFalse(self.rt.health()['ready'])
        official_change = Transport()
        with self.assertRaises(Conflict):
            self.rt._grasp_request(official_change, object(), mutation=True)
        self.assertEqual(official_change.requests, [])
        self.assertEqual(self.rt.mtc_client.requests, [])

    def test_printer_pick_heartbeat_reserves_workflow_and_exposes_incomplete_plan(self):
        printer = {**TRANSFER, 'source': 'printer_left', 'destination': 'held_home',
                   'node_id': 'pick', 'run_id': 'run-123', 'operation': 'plan'}
        self.observe(**printer, phase='PRINTER_VIEW', busy=True, assigned_side='left')
        self.assertFalse(self.rt.health()['ready'])
        self.observe(**{**printer, 'source': 'table'}, phase='PLANNED')
        self.assertTrue(self.rt.mtc_transfer_status()['busy'])
        self.observe(**printer, phase='PLANNED', assigned_side='left', plan_complete=False,
                     detail='Fresh D405 observation required')
        status = self.rt.mtc_transfer_status()
        self.assertEqual((status['run_id'], status['plan_complete'], status['message']),
                         ('run-123', False, 'Fresh D405 observation required'))
        self.assertTrue(self.rt.health()['ready'])

    def test_native_solution_metadata_cannot_invalidate_worker_status(self):
        stage = {**GRAPH['stages'][-1], 'native_id': 4, 'waypoints': 15, 'duration_s': 1.2, 'solved': True}
        solution = {**GRAPH, 'arm': 'left', 'candidate': 2, 'stages': [*GRAPH['stages'][:-1], stage]}
        self.observe(**TRANSFER, phase='CARRY', busy=True, assigned_side='left', mtc_graph=solution)
        self.assertEqual(self.rt.mtc_transfer_status()['mtc_graph'], solution)
        self.observe(**TRANSFER, phase='CARRY', busy=True, assigned_side='left',
                     mtc_graph={**solution, 'stages': [{**stage, 'parent': 'unknown'}]})
        status = self.rt.mtc_transfer_status()
        self.assertNotIn('mtc_graph', status)
        self.assertEqual((status['phase'], status['busy']), ('CARRY', True))

    def test_simulation_does_not_reserve_workflow_from_worker_status(self):
        self.rt.mode = self.rt.info['mode'] = 'simulation'
        self.observe(**TRANSFER, phase='CARRY', busy=True)
        self.assertTrue(self.rt.health()['ready'])
        self.assertFalse(self.rt.mtc_transfer_status()['busy'])
        self.assertFalse(self.rt.mtc_transfer_status()['available'])
