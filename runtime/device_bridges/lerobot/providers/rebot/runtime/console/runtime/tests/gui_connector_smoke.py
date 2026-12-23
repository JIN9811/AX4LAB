#!/usr/bin/env python3
"""HTTP/Python client -> actual rclpy service transport; isolated fixture only.

Run in an isolated ROS domain with --network none. No motor node or devices.
"""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from rcl_interfaces.msg import SetParametersResult
from rcl_interfaces.srv import SetParameters
from rclpy.node import Node
from std_msgs.msg import String
from rebot_tasks.client import ConnectorClient
from rebot_tasks.ros_runtime import RosRuntime
from rebot_tasks.runs import RunController
from rebot_tasks.server import make_server
from rebot_tasks.store import TaskStore


class ConnectorTransportTests(unittest.TestCase):
    def test_capture_without_rviz_or_bt_action_server(self):
        runtime = RosRuntime('planning')
        fixture = Node('isolated_connector_capture_fixture')
        calls = []
        status = {'instance_id': 'fixture', 'revision': 0, 'recording': False,
                  'id': '', 'name': '', 'arm': '', 'samples': 0,
                  'duration_s': 0., 'message': 'Ready', 'outcome': 'idle'}
        publisher = fixture.create_publisher(String, '/teaching/trajectory/status', 10)

        def publish():
            status['timestamp'] = time.time()
            publisher.publish(String(data=json.dumps(status)))

        def save(request, response):
            fields = {p.name: p.value.string_value for p in request.parameters}
            self.assertEqual(fields, {'state_name': '집게포함', 'arm': 'both'})
            calls.append(('pose', fields))
            response.results = [SetParametersResult(successful=True, reason='Saved')]
            return response

        def record(request, response):
            fields = {p.name: p.value.string_value for p in request.parameters}
            calls.append(('record', fields))
            status['revision'] += 1
            if fields['action'] == 'start':
                status.update(recording=True, id='take_01', name=fields['name'],
                              arm=fields['arm'], outcome='recording', message='Recording')
            else:
                status.update(recording=False, outcome='saved', message='Saved')
            publish()
            response.results = [SetParametersResult(successful=True, reason=json.dumps(status))]
            return response

        fixture.create_service(SetParameters, '/teaching/save', save)
        fixture.create_service(SetParameters, '/teaching/trajectory', record)
        fixture.create_timer(.1, publish)
        runtime.executor.add_node(fixture)
        try:
            deadline = time.monotonic() + 8
            while not runtime.teaching_status()['available'] and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(runtime.teaching_status()['available'])
            with tempfile.TemporaryDirectory() as temporary:
                store = TaskStore(Path(temporary))
                server = make_server(('127.0.0.1', 0), store, RunController(store, runtime), runtime, Path(temporary))
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                try:
                    client = ConnectorClient('http://127.0.0.1:' + str(server.server_address[1]))
                    self.assertFalse(client.info()['connected'])  # No BT action server or RViz.
                    self.assertTrue(client.info()['capabilities']['pose_capture'])
                    self.assertTrue(client.save_pose('집게포함')['success'])
                    result = client.start_recording('팔과집게', arm='both')
                    self.assertTrue(result['recording'])
                    self.assertEqual(result['message'], 'Recording')
                    self.assertTrue(client.status()['recording'])
                    result = client.stop_recording()
                    self.assertFalse(result['recording'])
                    self.assertEqual(result['message'], 'Saved')
                    self.assertEqual(len(calls), 3)
                finally:
                    server.shutdown(); server.server_close(); thread.join()
        finally:
            runtime.executor.remove_node(fixture)
            fixture.destroy_node()
            runtime.close()


if __name__ == '__main__':
    unittest.main()
