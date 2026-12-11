"""Full console HTTP → ROS BT → MTC planning → synthetic native result, domain 178."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from urllib.error import URLError

from geometry_msgs.msg import Pose
from moveit_msgs.msg import AttachedCollisionObject
from moveit_task_constructor_msgs.action import ExecuteTaskSolution
from shape_msgs.msg import SolidPrimitive

from planning_adapter_smoke import PlanningAdapter
from trajectory_smoke import JOINTS, SRDF, URDF
from rebot_tasks.client import ConnectorClient

CONSOLE = Path(__file__).resolve().parents[2]
TCP = ''.join(f'<link name="{side}_tcp"/><joint name="{side}_tool" type="fixed">'
              f'<parent link="link0"/><child link="{side}_tcp"/></joint>' for side in ('left','right'))


class HeldTransport(PlanningAdapter):
    urdf, srdf = URDF.replace('</robot>', TCP + '</robot>'), SRDF
    joints = JOINTS

    def setUp(self):
        self.positions = [-.3, 0., 0., 0., 0., 0., -.2, .2]
        self.attachment = 'left_tcp'
        super().setUp()
        writer = Path(os.environ['BT_WAREHOUSE_FIXTURE'])
        for name, angle in [('specimen_clearance', .16), ('HOME', .02)]:
            sample = self.root/'pose.json'
            sample.write_text(json.dumps(dict(state_name=name, names=JOINTS, positions=[angle, *self.positions[1:]])))
            subprocess.run([str(writer), str(self.database), str(sample)], check=True)
        self.api = ConnectorClient('http://127.0.0.1:8787', timeout=2)
        server = subprocess.Popen([sys.executable, '-m', 'rebot_tasks.server', '--mode', 'planning',
                                   '--data', str(self.root/'data'), '--static', str(self.root)])
        self.addCleanup(self.stop_api, server)
        self.wait_ready()
        self.task = json.loads((CONSOLE/'examples'/'held-specimen-return.json').read_text())
        self.rev = self.api.request('/tasks/'+self.task['id'], 'PUT', dict(task=self.task, revision=None))['revision']

    @staticmethod
    def stop_api(server):
        server.terminate()
        try: server.wait(timeout=22)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()

    def wait_ready(self):
        end = time.monotonic() + 12
        while time.monotonic() < end:
            try:
                if self.api.request('/status')['backend']['ready']: return
            except URLError: pass
            time.sleep(.05)
        self.fail('HTTP console did not see a ready BT planning runtime')

    def scene_response(self, request, response):
        super().scene_response(request, response)
        if self.attachment:
            item = AttachedCollisionObject(link_name=self.attachment)
            item.object.id = 'grasp_search_specimen'
            item.object.header.frame_id = self.attachment
            item.object.primitives = [SolidPrimitive(type=SolidPrimitive.SPHERE, dimensions=[.01])]
            pose = Pose()
            pose.position.z, pose.orientation.w = .15, 1.
            item.object.primitive_poses = [pose]
            response.scene.robot_state.attached_collision_objects = [item]
        return response

    def native_execute(self, handle):
        if self.behavior == 'abort':
            self.native_solutions.append(handle.request.solution)
            result = ExecuteTaskSolution.Result()
            result.error_code.val = -4
            handle.abort()
            return result
        result = super().native_execute(handle)
        if result.error_code.val == 1:
            for sub in handle.request.solution.sub_trajectory:
                traj = sub.trajectory.joint_trajectory
                if traj.points:
                    for name, value in zip(traj.joint_names, traj.points[-1].positions):
                        self.positions[JOINTS.index(name)] = value
            if self.behavior == 'success' and self.lose_after_first:
                self.attachment = None
        return result

    def start_run(self, behavior='success', attachment='left_tcp', lose_after_first=False):
        self.wait_ready()
        self.native_solutions.clear()
        self.native_started.clear()
        self.behavior, self.attachment, self.lose_after_first = behavior, attachment, lose_after_first
        return self.api.request('/runs', 'POST', dict(task_id=self.task['id'], revision=self.rev, mode='planning'))['id']

    def terminal(self, ident, expected):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            run = self.api.request('/runs/'+ident)
            if run['status'] in ('SUCCEEDED','FAILED','CANCELED','UNKNOWN'):
                self.assertEqual(run['status'], expected, run)
                self.assertTrue(run['finished_at'])
                self.assertIsNone(self.api.request('/status')['active_run'])
                self.assertEqual(self.api.request('/runs')['runs'][0]['id'], ident)
                return run
            time.sleep(.05)
        self.fail('No terminal result in the HTTP console')

    def test_console_outcomes(self):
        run = self.terminal(self.start_run(), 'SUCCEEDED')
        self.assertEqual([run['node_states'][n] for n in ('clearance','return_home')], ['SUCCESS']*2)
        self.assertEqual(len(self.native_solutions), 2)
        for solution, expected in zip(self.native_solutions, (.16, .02)):
            paths = [s.trajectory.joint_trajectory for s in solution.sub_trajectory if s.trajectory.joint_trajectory.points]
            self.assertEqual(len(paths), 1)
            self.assertEqual(set(paths[0].joint_names), set(JOINTS[:6]))
            self.assertAlmostEqual(paths[0].points[-1].positions[paths[0].joint_names.index('left_joint1')], expected, places=3)

        for wrong in (None, 'right_tcp'):
            with self.subTest(attachment=wrong):
                run = self.terminal(self.start_run(attachment=wrong), 'FAILED')
                self.assertIn('clearance: Expected grasp_search_specimen attached to left_tcp', run['error'])
                self.assertEqual(self.native_solutions, [])

        run = self.terminal(self.start_run(lose_after_first=True), 'FAILED')
        self.assertIn('return_home: Expected grasp_search_specimen', run['error'])
        self.assertEqual(len(self.native_solutions), 1)

        run = self.terminal(self.start_run(behavior='abort'), 'FAILED')
        self.assertIn('clearance: Native MTC execution failed', run['error'])
        self.assertEqual(len(self.native_solutions), 1)

        ident = self.start_run(behavior='cancel_delayed')
        self.assertTrue(self.native_started.wait(8))
        self.assertEqual(self.api.request('/runs/'+ident+'/cancel','POST',{})['status'], 'CANCELING')
        self.assertTrue(self.native_canceled.wait(3))
        self.terminal(ident, 'CANCELED')
        self.assertEqual(len(self.native_solutions), 1)


if __name__ == '__main__':
    unittest.main(defaultTest='HeldTransport.test_console_outcomes', verbosity=2)
