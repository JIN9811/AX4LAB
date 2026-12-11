#!/usr/bin/env python3
"""Real official BT.ROS2 action smoke; use isolated ROS_DOMAIN_ID=178 only."""
import json
import os
import socket
import time
import unittest
import rclpy
from action_msgs.msg import GoalStatus
from btcpp_ros2_interfaces.action import ExecuteTree
from rclpy.action import ActionClient
from std_msgs.msg import String
from std_srvs.srv import Trigger


def xml(body):
    return '<root BTCPP_format="4"><BehaviorTree ID="smoke">' + body + '</BehaviorTree></root>'


class Smoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('ROS_DOMAIN_ID') != '178':
            raise RuntimeError('smoke tests require isolated domain 178')
        rclpy.init()
        cls.node = rclpy.create_node('bt_console_smoke')
        cls.client = ActionClient(cls.node, ExecuteTree, '/bt_console/execute_tree')
        cls.events = []
        cls.sub = cls.node.create_subscription(String, '/bt_console/events', lambda m: cls.events.append(json.loads(m.data)), 100)
        if not cls.client.wait_for_server(timeout_sec=5):
            raise AssertionError('Official BT.ROS2 runtime action is unavailable')

    @classmethod
    def tearDownClass(cls):
        cls.node.destroy_node()
        rclpy.shutdown()

    def wait(self, future, timeout=6):
        end = time.monotonic() + timeout
        while not future.done() and time.monotonic() < end:
            rclpy.spin_once(self.node, timeout_sec=.02)
        self.assertTrue(future.done(), 'ROS operation did not reach a terminal response')
        return future.result()

    def goal(self, body, run='smoke_run'):
        return self.wait(self.client.send_goal_async(ExecuteTree.Goal(target_tree='smoke', payload=json.dumps({'run_id': run, 'xml': xml(body)}))))

    def test_01_metadata_and_no_auto_run(self):
        client = self.node.create_client(Trigger, '/bt_console/info')
        self.assertTrue(client.wait_for_service(timeout_sec=3))
        data = json.loads(self.wait(client.call_async(Trigger.Request())).message)
        self.assertEqual(data['mode'], 'simulation')
        self.assertTrue(data['ready'])
        self.assertFalse(data['busy'])
        self.assertFalse(self.events)
        with socket.socket() as monitor:
            self.assertNotEqual(monitor.connect_ex(("127.0.0.1", 1687)), 0, "Unused Groot2 monitor must remain disabled")

    def test_02_sequence_and_repeat_events(self):
        h = self.goal('<Sequence name="seq"><Repeat name="repeat" num_cycles="2"><RebotWait name="wait" seconds="0.05"/></Repeat><RebotGripper name="grip" arm="left" command="close"/></Sequence>', 'repeat_run')
        self.assertTrue(h.accepted)
        result = self.wait(h.get_result_async())
        self.assertEqual(result.status, GoalStatus.STATUS_SUCCEEDED)
        self.assertIn('workflow', result.result.return_message.lower())
        self.assertGreaterEqual(sum(e.get('node_id') == 'wait' and e.get('status') == 'SUCCESS' for e in self.events), 2)

    def test_03_duration_finishes_active_cycle(self):
        start = time.monotonic()
        h = self.goal('<RepeatFor name="repeat" seconds="0.10"><RebotWait name="wait" seconds="0.25"/></RepeatFor>')
        self.assertTrue(h.accepted)
        self.assertEqual(self.wait(h.get_result_async()).status, GoalStatus.STATUS_SUCCEEDED)
        self.assertGreaterEqual(time.monotonic() - start, .24)

    def test_04_cancel_and_reject_overlap(self):
        h = self.goal('<RebotWait name="wait" seconds="30"/>')
        self.assertTrue(h.accepted)
        self.assertFalse(self.goal('<RebotWait name="other" seconds="0"/>', 'overlap').accepted)
        cancel = self.wait(h.cancel_goal_async())
        self.assertTrue(cancel.goals_canceling)
        self.assertEqual(self.wait(h.get_result_async()).status, GoalStatus.STATUS_CANCELED)
        next_h = self.goal('<RebotWait name="again" seconds="0"/>', 'after_cancel')
        self.assertTrue(next_h.accepted)
        self.assertEqual(self.wait(next_h.get_result_async()).status, GoalStatus.STATUS_SUCCEEDED)

    def test_05_runtime_independent_restrictions(self):
        for bad in [
            '<Script name="script" code="x:=1"/>',
            '<RebotWait name="wait" seconds="{input}"/>',
            '<RebotWait name="wait" seconds="nan"/>',
            '<RebotWait name="wait" seconds="1" _skipIf="true"/>',
            '<Sequence name="s"><RebotWait name="dup" seconds="0"/><RebotWait name="dup" seconds="0"/></Sequence>',
            '<Parallel name="parallel"><RebotWait name="wait" seconds="0"/></Parallel>',
        ]:
            with self.subTest(bad=bad):
                self.assertFalse(self.goal(bad).accepted)


if __name__ == '__main__':
    unittest.main(verbosity=2)
