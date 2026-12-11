"""Tasks MtcTransfer leaf against a synthetic grasp worker and ROS services."""
import json
import threading
import time
import unittest

from rcl_interfaces.srv import SetParametersAtomically
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.parameter import Parameter
from rclpy.qos import DurabilityPolicy, QoSProfile
from std_msgs.msg import String

from planning_adapter_smoke import PlanningAdapterFixture


class MtcTransferLeaf(PlanningAdapterFixture):
    def setUp(self):
        super().setUp()
        self.job_id = 'fixture-transfer'
        self.launched = threading.Event()
        self.canceled = threading.Event()
        self.launch_requests, self.cancel_requests = [], []
        self.acceptance_delay = 0.
        self.terminal = 'CANCELED'
        group = ReentrantCallbackGroup()
        self.worker_state = self.node.create_publisher(
            String, '/grasp_search/status', QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.start_worker = self.node.create_service(
            SetParametersAtomically, '/grasp_search/mtc_transfer', self.start_transfer, callback_group=group)
        self.cancel_worker = self.node.create_service(
            SetParametersAtomically, '/grasp_search/mtc_transfer/cancel', self.cancel_transfer, callback_group=group)
        self.pause_service = self.node.create_client(SetParametersAtomically, '/bt_console/pause', callback_group=group)
        self.wait_for_metadata(plan_ready=True)

    def wait_for_metadata(self, **expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            info = self.metadata()
            if all(info.get(key) == value for key, value in expected.items()):
                return info
            time.sleep(.02)
        self.fail(f'Expected {expected} in runtime info, got {info}')

    def pause(self, paused, run='fixture'):
        self.assertTrue(self.pause_service.wait_for_service(timeout_sec=3))
        request = SetParametersAtomically.Request(parameters=[
            Parameter('run_id', value=run).to_parameter_msg(), Parameter('paused', value=paused).to_parameter_msg()])
        return self.wait(self.pause_service.call_async(request)).result

    def wait_for_node_state(self, node_id, state):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if any(event['node_id'] == node_id and event['status'] == state for event in map(json.loads, self.events)):
                return
            time.sleep(.01)
        self.fail(f'{node_id} did not reach {state}')

    @staticmethod
    def parameters(request):
        return {message.name: Parameter.from_parameter_msg(message).value for message in request.parameters}

    def start_transfer(self, request, response):
        parameters = self.parameters(request)
        self.launch_requests.append(parameters)
        self.launched.set()
        identity = {key: parameters[key] for key in ('node_id', 'run_id') if key in parameters}
        self.status('PLANNING', busy=True, **identity)
        time.sleep(self.acceptance_delay)
        response.result.successful = True
        response.result.reason = json.dumps(dict(
            job_id=self.job_id, project_id='fixture', revision=7, phase='QUEUED', **identity))
        return response

    def cancel_transfer(self, request, response):
        self.cancel_requests.append(self.parameters(request))
        self.canceled.set()
        time.sleep(.3)
        self.status(self.terminal, detail='Fixture confirmed stopped')
        response.result.successful = True
        return response

    def status(self, phase, *, busy=False, detail='', timestamp=None, **identity):
        job = dict(job_id=self.job_id, project_id='fixture', revision=7) | identity
        self.worker_state.publish(String(data=json.dumps(dict(
            timestamp=time.time() if timestamp is None else timestamp, busy=busy,
            recovery_required=phase == 'RECOVERY_REQUIRED',
            mtc_transfer=dict(job, phase=phase, busy=busy, detail=detail)))))

    @staticmethod
    def leaf(operation='plan', provenance=' task_id="fixture" revision="7"', *, name='transfer'):
        return f'<MtcTransfer name="{name}" arm="auto" source="table" destination="utm_platen" operation="{operation}"{provenance}/>'

    def test_plan_waits_for_fresh_matching_terminal(self):
        self.assertFalse(self.tree_goal(self.leaf(provenance='')).accepted)
        handle = self.tree_goal(self.leaf())
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        terminal = handle.get_result_async()
        for mismatch in (dict(job_id='previous'), dict(revision=6), dict(timestamp=time.time()-10), dict(busy=True)):
            self.status('PLANNED', **mismatch)
            time.sleep(.07)
            self.assertFalse(terminal.done())
        self.status('PLANNED', detail='Fixture transfer plan')
        result = self.wait(terminal)
        self.assertEqual(result.status, 4, result.result.return_message)
        self.assertEqual(self.launch_requests, [dict(project_id='fixture', revision=7, side='auto',
                                                     source='table', destination='utm_platen', operation='plan')])
        self.assertFalse(self.native_solutions)

    def test_gui_transfer_dispatches_printer_spec_and_backend_for_both_arms(self):
        for side in ('left', 'right'):
            with self.subTest(side=side):
                self.launched.clear()
                spec = 'eyJicmFuY2hlcyI6W119'
                tree = (f'<MtcTransfer name="printer-held-home" arm="{side}" source="printer_{side}" '
                        f'destination="held_home" operation="plan" vision_backend="graspnet" '
                        f'task_id="fixture" revision="7" mtc_spec="{spec}"/>')
                handle = self.tree_goal(tree, run='gui-transfer-' + side)
                self.assertTrue(handle.accepted)
                self.assertTrue(self.launched.wait(5))
                self.assertEqual(self.launch_requests[-1], dict(
                    project_id='fixture', revision=7, side=side, source='printer_' + side,
                    destination='held_home', operation='plan', mtc_spec=spec,
                    node_id='printer-held-home', vision_backend='graspnet'))
                self.status('PLANNED', node_id='printer-held-home')
                result = self.wait(handle.get_result_async())
                self.assertEqual(result.status, 4, result.result.return_message)
                self.assertFalse(self.native_solutions)

    def test_printer_pick_emits_reserved_route_and_requires_run_identity(self):
        printer = '<MtcPrinterPick name="pick" arm="auto" printer="printer_left" operation="plan" task_id="fixture" revision="7"/>'
        handle = self.tree_goal(printer, run='printer-preview')
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        self.assertEqual(self.launch_requests, [dict(
            project_id='fixture', revision=7, side='auto', source='printer_left', destination='held_home',
            operation='plan', mtc_spec='', node_id='pick', run_id='printer-preview', vision_backend='graspnet')])
        terminal = handle.get_result_async()
        self.status('PLANNED', node_id='pick', run_id='older-preview')
        time.sleep(.1)
        self.assertFalse(terminal.done())
        self.status('PLANNED', node_id='pick', run_id='printer-preview', detail='Exterior observation only')
        result = self.wait(terminal)
        self.assertEqual(result.status, 4, result.result.return_message)
        self.assertFalse(self.native_solutions)

    def test_printer_pick_dispatches_explicit_foundationpose_backend(self):
        printer = ('<MtcPrinterPick name="pick" arm="left" printer="printer_left" operation="plan" '
                   'vision_backend="yolo_foundationpose" task_id="fixture" revision="7"/>')
        handle = self.tree_goal(printer, run='foundationpose-preview')
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        self.assertEqual(self.launch_requests[0]['vision_backend'], 'yolo_foundationpose')
        self.assertEqual(self.launch_requests[0]['side'], 'left')
        self.status('PLANNED', node_id='pick', run_id='foundationpose-preview')
        result = self.wait(handle.get_result_async())
        self.assertEqual(result.status, 4, result.result.return_message)

    def test_torque_off_admits_only_a_complete_plan_tree(self):
        self.owner_enabled = False
        self.wait_for_metadata(ready=False, plan_ready=True)
        wait = '<RebotWait name="wait" seconds="0"/>'
        self.assertFalse(self.tree_goal(wait).accepted)
        self.assertFalse(self.tree_goal(self.leaf('run')).accepted)
        mixed = f'<Fallback name="fallback">{self.leaf()}{self.leaf("run", name="run-transfer")}</Fallback>'
        self.assertFalse(self.tree_goal(mixed).accepted)
        physical = f'<Fallback name="fallback">{self.leaf()}<RebotGripper name="grip" arm="left" command="open"/></Fallback>'
        self.assertFalse(self.tree_goal(physical).accepted)
        tree = f'<Sequence name="seq">{wait}<Repeat name="repeat" num_cycles="1"><RetryUntilSuccessful name="retry" num_attempts="1">{self.leaf()}</RetryUntilSuccessful></Repeat></Sequence>'
        handle = self.tree_goal(tree)
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        self.assertEqual([request['operation'] for request in self.launch_requests], ['plan'])
        self.status('PLANNED')
        result = self.wait(handle.get_result_async())
        self.assertEqual(result.status, 4, result.result.return_message)
        self.assertFalse(self.native_solutions)

    def test_plan_requires_fresh_feedback(self):
        self.wait_for_metadata(plan_ready=True)
        self.publish_measured = False
        self.wait_for_metadata(ready=True, plan_ready=False)
        self.assertFalse(self.tree_goal(self.leaf()).accepted)
        self.assertFalse(self.launched.is_set())

    def test_pause_wait_holds_next_leaf_until_resume(self):
        tree = f'<Sequence name="seq"><RebotWait name="hold" seconds=".8"/>{self.leaf()}</Sequence>'
        handle = self.tree_goal(tree)
        self.assertTrue(handle.accepted)
        self.wait_for_node_state('hold', 'RUNNING')
        self.assertFalse(self.pause(True, run='other').successful)
        ack = self.pause(True)
        self.assertTrue(ack.successful, ack.reason)
        self.assertEqual(json.loads(ack.reason), dict(run_id='fixture', pause_state='PAUSING', pause_revision=1))
        self.wait_for_metadata(run_id='fixture', pause_state='PAUSED', pause_revision=2)
        ack = self.pause(True)
        self.assertTrue(ack.successful, ack.reason)
        self.assertEqual(json.loads(ack.reason), dict(run_id='fixture', pause_state='PAUSED', pause_revision=2))
        self.assertFalse(self.launched.wait(1.0))
        ack = self.pause(False)
        self.assertTrue(ack.successful, ack.reason)
        self.assertEqual(json.loads(ack.reason), dict(run_id='fixture', pause_state='RUNNING', pause_revision=3))
        self.assertFalse(self.launched.wait(.2), 'Paused time consumed the Wait duration')
        self.assertTrue(self.launched.wait(5))
        self.status('PLANNED')
        result = self.wait(handle.get_result_async())
        self.assertEqual(result.status, 4, result.result.return_message)
        pause_events = [event for line in self.events if (event := json.loads(line))['event'] == 'pause']
        self.assertEqual([(event['status'], event['pause_revision']) for event in pause_events],
                         [('PAUSING', 1), ('PAUSED', 2), ('RUNNING', 3)])
        self.assertTrue(all(event['run_id'] == 'fixture' and event['node_id'] == '' for event in pause_events))
        self.assertFalse(self.pause(True).successful)

    def test_pause_preserves_repeat_duration(self):
        tree = '<RepeatFor name="repeat" seconds=".75"><RebotWait name="wait" seconds=".4"/></RepeatFor>'
        handle = self.tree_goal(tree)
        self.assertTrue(handle.accepted)
        self.wait_for_node_state('wait', 'RUNNING')
        self.assertTrue(self.pause(True).successful)
        self.wait_for_metadata(pause_state='PAUSED')
        time.sleep(.8)
        self.assertTrue(self.pause(False).successful)
        result = self.wait(handle.get_result_async())
        self.assertEqual(result.status, 4, result.result.return_message)
        self.wait_for_node_state('repeat', 'SUCCESS')
        successes = [event for event in map(json.loads, self.events)
                     if event['node_id'] == 'wait' and event['status'] == 'SUCCESS']
        self.assertEqual(len(successes), 2)

    def test_pause_allows_active_transfer_to_finish_then_cancel_while_paused(self):
        tree = f'<Sequence name="seq">{self.leaf("run")}{self.leaf("run", name="next-transfer")}</Sequence>'
        handle = self.tree_goal(tree)
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        ack = self.pause(True)
        self.assertTrue(ack.successful, ack.reason)
        self.wait_for_metadata(run_id='fixture', pause_state='PAUSING')
        self.assertFalse(self.canceled.wait(.15))
        self.status('DONE')
        self.wait_for_metadata(run_id='fixture', pause_state='PAUSED')
        time.sleep(.1)
        self.assertEqual(len(self.launch_requests), 1)
        self.assertFalse(any(event['node_id'] == 'next-transfer' and event['status'] == 'RUNNING'
                             for event in map(json.loads, self.events)))
        self.wait(handle.cancel_goal_async())
        result = self.wait(handle.get_result_async())
        self.assertEqual(result.status, 5, result.result.return_message)
        self.assertFalse(self.canceled.is_set())
        self.assertFalse(self.metadata()['busy'])
        replacement = self.tree_goal('<RebotWait name="wait" seconds=".5"/>', run='replacement')
        self.assertTrue(replacement.accepted)
        self.wait_for_metadata(run_id='replacement', pause_state='RUNNING', pause_revision=0)
        self.assertFalse(self.pause(True).successful)
        self.assertEqual(self.wait(replacement.get_result_async()).status, 4)

    def test_edited_transfer_forwards_spec_and_waits_for_matching_node(self):
        spec = 'eyJ2ZXJzaW9uIjoxfQ'
        handle = self.tree_goal(self.leaf(provenance=f' task_id="fixture" revision="7" mtc_spec="{spec}"'))
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        self.assertEqual(self.launch_requests, [dict(
            project_id='fixture', revision=7, side='auto', source='table', destination='utm_platen',
            operation='plan', mtc_spec=spec, node_id='transfer')])
        terminal = handle.get_result_async()
        for mismatch in ({}, dict(node_id='other-transfer')):
            self.status('PLANNED', **mismatch)
            time.sleep(.07)
            self.assertFalse(terminal.done())
        self.status('PLANNED', node_id='transfer', detail='Fixture edited plan')
        result = self.wait(terminal)
        self.assertEqual(result.status, 4, result.result.return_message)
        self.assertFalse(self.native_solutions)

    def test_halt_waits_for_matching_terminal(self):
        handle = self.tree_goal(self.leaf('run'))
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        start = time.monotonic()
        self.wait(handle.cancel_goal_async())
        self.assertTrue(self.canceled.wait(3))
        self.assertTrue(self.metadata()['busy'])
        result = self.wait(handle.get_result_async())
        self.assertEqual(result.status, 5, result.result.return_message)
        self.assertGreaterEqual(time.monotonic() - start, .28)
        self.assertEqual(self.cancel_requests, [dict(job_id=self.job_id)])
        self.assertFalse(self.metadata()['busy'])

    def test_run_does_not_accept_plan_completion(self):
        handle = self.tree_goal(self.leaf('run'))
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        self.status('PLANNED', detail='Only a plan is available')
        result = self.wait(handle.get_result_async())
        self.assertNotEqual(result.status, 4, result.result.return_message)
        self.assertIn('Only a plan is available', result.result.return_message)

    def test_recovery_terminal_blocks_fallback_and_new_tree(self):
        body = ('<Fallback name="fallback">' + self.leaf('run') +
                '<RebotGripper name="grip" arm="left" command="open"/></Fallback>')
        handle = self.tree_goal(body)
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        self.status('RECOVERY_REQUIRED', detail='Reconcile held specimen')
        result = self.wait(handle.get_result_async())
        self.assertNotEqual(result.status, 4, result.result.return_message)
        self.assertTrue(result.result.return_message.startswith('RECOVERY_REQUIRED:'))
        self.assertIn('Reconcile held specimen', result.result.return_message)
        self.assertFalse(self.native_started.is_set())
        self.assertFalse(self.metadata()['ready'])
        self.assertFalse(self.goal('replacement').accepted)

    def test_halt_surfaces_confirmed_recovery(self):
        self.terminal = 'RECOVERY_REQUIRED'
        handle = self.tree_goal(self.leaf('run'))
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        self.wait(handle.cancel_goal_async())
        self.assertTrue(self.canceled.wait(3))
        result = self.wait(handle.get_result_async())
        self.assertTrue(result.result.return_message.startswith('RECOVERY_REQUIRED:'), result.result.return_message)
        self.assertFalse(self.metadata()['ready'])

    def test_owner_health_cancellation_keeps_cause_in_recovery(self):
        self.terminal = 'RECOVERY_REQUIRED'
        handle = self.tree_goal(self.leaf('run'))
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        self.owner_enabled = False
        self.assertTrue(self.canceled.wait(3))
        result = self.wait(handle.get_result_async())
        self.assertIn('planning owner health', result.result.return_message)
        self.assertIn('torque disabled', result.result.return_message)
        self.assertIn('Fixture confirmed stopped', result.result.return_message)
        self.assertIn('planning owner health', self.metadata()['message'])
        self.assertFalse(self.metadata()['ready'])
        self.assertFalse(self.native_solutions)

    def test_worker_status_cancellation_keeps_cause_in_recovery(self):
        self.terminal = 'RECOVERY_REQUIRED'
        handle = self.tree_goal(self.leaf('run'))
        self.assertTrue(handle.accepted)
        self.assertTrue(self.launched.wait(5))
        self.assertTrue(self.canceled.wait(10))
        result = self.wait(handle.get_result_async())
        self.assertIn('worker status became unavailable', result.result.return_message)
        self.assertIn('Fixture confirmed stopped', result.result.return_message)
        self.assertFalse(self.metadata()['ready'])
        self.assertFalse(self.native_solutions)

    def test_ambiguous_acceptance_is_never_redispatched(self):
        self.acceptance_delay = 5.5
        handle = self.tree_goal(self.leaf('run'))
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async())
        self.assertTrue(result.result.return_message.startswith('UNKNOWN:'), result.result.return_message)
        self.assertTrue(self.canceled.wait(3))
        self.assertEqual(len(self.launch_requests), 1)
        self.assertEqual(self.cancel_requests, [dict(job_id=self.job_id)])
        self.assertFalse(self.goal('replacement').accepted)


if __name__ == '__main__':
    unittest.main(verbosity=2)
